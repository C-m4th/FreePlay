"""Fault-isolated multi-channel alert fan-out dispatcher with backoff and flood guards."""

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from typing import Literal, Protocol

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, sessionmaker

from app.ai.client import GeminiClient
from app.ai.summarizer import GameSummarizer
from app.channels.base import (
    Channel,
    ChannelError,
    ChannelPermanentError,
    ChannelRateLimitError,
)
from app.channels.manager import ChannelManager
from app.core.config import Settings
from app.core.db import session_scope
from app.core.logging import sanitize_error_message
from app.core.repositories import (
    AuditLogRepository,
    BroadcastLogRepository,
    GameRepository,
)
from app.core.visibility import is_game_publicly_visible
from app.models.game import utc_now

logger = logging.getLogger("freeplay.broadcast.dispatcher")

_UNSET = object()


class BroadcastAlreadyRunningError(RuntimeError):
    """Raised when a manual broadcast is requested while another sweep holds the lock."""


DeliveryStatus = Literal[
    "sent",
    "failed",
    "abandoned",
    "deferred",
    "skipped_sent",
    "skipped_abandoned",
    "skipped_expired",
]


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


class AdminAlertNotifier(Protocol):
    """Minimal protocol satisfied by AdminAlertService without circular imports."""

    async def record_failure(
        self,
        component: str,
        error: BaseException | str,
        *,
        actor: str = "system",
    ) -> bool:
        """Record a component failure and optionally send an admin alert."""

    def record_success(self, component: str) -> None:
        """Reset consecutive failure tracking on component recovery."""


class ChannelDeliveryOutcome(BaseModel):
    """Result for one (game, channel) delivery attempt sequence."""

    game_id: int
    channel_name: str
    status: DeliveryStatus
    attempts_this_sweep: int = 0
    total_attempts: int = 0
    external_message_id: str | None = None
    error: str | None = None


class BroadcastSweepReport(BaseModel):
    """Aggregate report returned by BroadcastDispatcher.dispatch_pending / broadcast_now."""

    started_at: datetime
    finished_at: datetime
    actor: str
    enabled_channels: list[str] = Field(default_factory=list)
    games_considered: int = 0
    enriched_count: int = 0
    enrichment_error: str | None = None
    sent_count: int = 0
    failed_count: int = 0
    abandoned_count: int = 0
    deferred_count: int = 0
    skipped_count: int = 0
    retried_abandoned_count: int = 0
    outcomes: list[ChannelDeliveryOutcome] = Field(default_factory=list)


class BroadcastDispatcher:
    """Dispatches active, unexpired giveaways across enabled channels with isolation."""

    def __init__(
        self,
        channel_manager: ChannelManager,
        session_factory: sessionmaker[Session],
        settings: Settings,
        *,
        gemini_client: GeminiClient | None = None,
        admin_alerts: AdminAlertNotifier | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rng: Callable[[], float] = random.random,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._channel_manager = channel_manager
        self._session_factory = session_factory
        self._settings = settings
        self._gemini_client = gemini_client
        self._admin_alerts = admin_alerts
        self._sleep = sleep
        self._rng = rng
        self._clock = clock
        self._lock = asyncio.Lock()

    @property
    def is_busy(self) -> bool:
        """Return True while a broadcast sweep currently holds the dispatcher lock."""
        return self._lock.locked()

    def _now(self) -> datetime:
        return _as_utc(self._clock())

    def _compute_backoff_delay(self, attempt_idx: int) -> float:
        base = float(self._settings.broadcast_retry_base_seconds)
        cap = float(self._settings.broadcast_retry_max_seconds)
        exp_cap = min(base * (2 ** (attempt_idx - 1)), cap)
        sample = max(0.0, min(1.0, float(self._rng())))
        jitter_factor = 0.5 + 0.5 * sample
        return min(exp_cap * jitter_factor, cap)

    def _select_channels(self, channel_names: Sequence[str] | None) -> list[Channel]:
        enabled = self._channel_manager.enabled_channels
        if channel_names is None:
            return enabled
        requested = {name.strip().lower() for name in channel_names if name and name.strip()}
        return [channel for channel in enabled if channel.name.lower() in requested]

    def _notify_success(self, channel_name: str) -> None:
        if self._admin_alerts is None:
            return
        try:
            self._admin_alerts.record_success(f"channel:{channel_name}")
        except Exception:
            logger.exception("Failed to notify AdminAlertNotifier of recovery for %s.", channel_name)

    async def _notify_failure(self, channel_name: str, reason: str, *, actor: str) -> None:
        if self._admin_alerts is None:
            return
        try:
            await self._admin_alerts.record_failure(
                f"channel:{channel_name}",
                reason,
                actor=actor,
            )
        except Exception:
            logger.exception("Failed to notify AdminAlertNotifier of failure for %s.", channel_name)

    async def dispatch_pending(
        self,
        *,
        actor: str = "scheduler",
        game_ids: Sequence[int] | None = None,
        channel_names: Sequence[str] | None = None,
        max_age_hours: int | None | object = _UNSET,
        limit: int | None | object = _UNSET,
        pacing_seconds: float | None = None,
        retry_abandoned: bool = False,
        gemini_client: GeminiClient | None = None,
        fail_if_busy: bool = False,
    ) -> BroadcastSweepReport:
        """Fan out pending active games across enabled channels under a concurrency lock."""
        if fail_if_busy and self._lock.locked():
            raise BroadcastAlreadyRunningError(
                "A live broadcast is already in progress. Please wait for it to finish."
            )
        async with self._lock:
            started_at = self._now()
            selected_channels = self._select_channels(channel_names)
            selected_names = [channel.name for channel in selected_channels]
            if not selected_channels:
                return BroadcastSweepReport(
                    started_at=started_at,
                    finished_at=self._now(),
                    actor=actor,
                    enabled_channels=[],
                )

            eff_max_age: int | None = (
                self._settings.broadcast_max_age_hours
                if max_age_hours is _UNSET
                else max_age_hours  # type: ignore[assignment]
            )
            eff_limit: int | None = (
                self._settings.broadcast_max_per_sweep
                if limit is _UNSET
                else limit  # type: ignore[assignment]
            )
            eff_pacing = (
                float(self._settings.broadcast_send_delay_seconds)
                if pacing_seconds is None
                else max(0.0, float(pacing_seconds))
            )

            retried_abandoned_count = 0
            if retry_abandoned:
                with session_scope(self._session_factory) as session:
                    reset_pairs = BroadcastLogRepository.reset_abandoned(
                        session,
                        channel_names=selected_names,
                        game_ids=game_ids,
                        now=self._now(),
                    )
                    retried_abandoned_count = len(reset_pairs)
                    AuditLogRepository.record(
                        session,
                        event_type="broadcast.retry_abandoned",
                        actor=actor,
                        message=(
                            f"Re-queued {retried_abandoned_count} abandoned broadcast row(s) "
                            f"for retry (triggered by {actor})"
                        ),
                        details={
                            "actor": actor,
                            "channels": selected_names,
                            "game_ids": list(game_ids) if game_ids is not None else None,
                            "reset_count": retried_abandoned_count,
                            "reset_targets": [
                                {"game_id": gid, "channel": ch} for gid, ch in reset_pairs
                            ],
                        },
                    )

            with session_scope(self._session_factory) as session:
                pending_games = BroadcastLogRepository.list_pending_games_for_channels(
                    session,
                    channel_names=selected_names,
                    now=self._now(),
                    max_age_hours=eff_max_age,
                    limit=eff_limit,
                    game_ids=game_ids,
                )
                pending_game_ids = [game.id for game in pending_games]

            enriched_count = 0
            enrichment_error: str | None = None
            active_gemini = gemini_client or self._gemini_client
            if pending_game_ids and active_gemini is not None:
                try:
                    summarizer = GameSummarizer(self._settings, client=active_gemini)
                    enriched_count, enrichment_error = await summarizer.enrich_game_ids(
                        self._session_factory,
                        pending_game_ids,
                        timeout_seconds=self._settings.broadcast_enrich_timeout_seconds,
                    )
                except Exception as exc:  # noqa: BLE001 - AI faults must never block dispatch
                    enrichment_error = sanitize_error_message(exc, self._settings)
                    logger.warning(
                        "Pre-broadcast AI enrichment failed (%s); falling back to templates.",
                        enrichment_error,
                    )

            outcomes: list[ChannelDeliveryOutcome] = []
            attempted_previous_game = False

            for game_id in pending_game_ids:
                if attempted_previous_game and eff_pacing > 0:
                    await self._sleep(eff_pacing)

                attempted_this_game = False
                for channel in selected_channels:
                    outcome = await self._deliver_game_to_channel(
                        game_id,
                        channel,
                        actor=actor,
                    )
                    outcomes.append(outcome)
                    if outcome.status in ("sent", "failed", "abandoned", "deferred"):
                        attempted_this_game = True

                if attempted_this_game:
                    attempted_previous_game = True

            sent_count = sum(1 for item in outcomes if item.status == "sent")
            failed_count = sum(1 for item in outcomes if item.status == "failed")
            abandoned_count = sum(1 for item in outcomes if item.status == "abandoned")
            deferred_count = sum(1 for item in outcomes if item.status == "deferred")
            skipped_count = sum(
                1
                for item in outcomes
                if item.status in ("skipped_sent", "skipped_abandoned", "skipped_expired")
            )

            return BroadcastSweepReport(
                started_at=started_at,
                finished_at=self._now(),
                actor=actor,
                enabled_channels=selected_names,
                games_considered=len(pending_game_ids),
                enriched_count=enriched_count,
                enrichment_error=enrichment_error,
                sent_count=sent_count,
                failed_count=failed_count,
                abandoned_count=abandoned_count,
                deferred_count=deferred_count,
                skipped_count=skipped_count,
                retried_abandoned_count=retried_abandoned_count,
                outcomes=outcomes,
            )

    async def _deliver_game_to_channel(
        self,
        game_id: int,
        channel: Channel,
        *,
        actor: str,
    ) -> ChannelDeliveryOutcome:
        now = self._now()
        with session_scope(self._session_factory) as session:
            game = GameRepository.get_by_id(session, game_id)
            if not is_game_publicly_visible(session, game, now=now, check_end_date=True):
                return ChannelDeliveryOutcome(
                    game_id=game_id,
                    channel_name=channel.name,
                    status="skipped_expired",
                )

            existing = BroadcastLogRepository.get_for_game_channel(
                session, game_id=game_id, channel_name=channel.name
            )
            if existing is not None and existing.status == "sent":
                return ChannelDeliveryOutcome(
                    game_id=game_id,
                    channel_name=channel.name,
                    status="skipped_sent",
                    total_attempts=existing.attempts,
                )
            if existing is not None and existing.status == "abandoned":
                return ChannelDeliveryOutcome(
                    game_id=game_id,
                    channel_name=channel.name,
                    status="skipped_abandoned",
                    total_attempts=existing.attempts,
                )

            prior_attempts = existing.attempts if existing is not None else 0
            max_total = self._settings.broadcast_max_total_attempts
            if prior_attempts >= max_total:
                BroadcastLogRepository.record_outcome(
                    session,
                    game_id=game_id,
                    channel_name=channel.name,
                    status="abandoned",
                    attempts_delta=0,
                    error_message=existing.error_message if existing else "Max attempts reached",
                    now=now,
                )
                AuditLogRepository.record(
                    session,
                    event_type="broadcast.abandoned",
                    actor=actor,
                    message=(
                        f"Abandoned broadcast of game {game_id} on {channel.name} "
                        f"after {prior_attempts} attempts"
                    ),
                    details={
                        "game_id": game_id,
                        "channel": channel.name,
                        "total_attempts": prior_attempts,
                    },
                )
                return ChannelDeliveryOutcome(
                    game_id=game_id,
                    channel_name=channel.name,
                    status="abandoned",
                    total_attempts=prior_attempts,
                )

        max_in_sweep = min(self._settings.broadcast_max_retries, max_total - prior_attempts)
        max_cap = float(self._settings.broadcast_retry_max_seconds)
        real_attempts = 0
        last_error: str | None = None
        deferred = False

        for attempt_idx in range(1, max_in_sweep + 1):
            attempt_now = self._now()
            with session_scope(self._session_factory) as session:
                fresh_game = GameRepository.get_by_id(session, game_id)
                if not is_game_publicly_visible(
                    session, fresh_game, now=attempt_now, check_end_date=True
                ):
                    if real_attempts > 0:
                        BroadcastLogRepository.record_outcome(
                            session,
                            game_id=game_id,
                            channel_name=channel.name,
                            status="failed",
                            attempts_delta=real_attempts,
                            error_message=last_error,
                            now=attempt_now,
                        )
                    return ChannelDeliveryOutcome(
                        game_id=game_id,
                        channel_name=channel.name,
                        status="skipped_expired",
                        attempts_this_sweep=real_attempts,
                        total_attempts=prior_attempts + real_attempts,
                    )
                session.expunge(fresh_game)

            try:
                result = await channel.send_alert(fresh_game)
            except ChannelRateLimitError as exc:
                sanitized = sanitize_error_message(
                    exc.sanitized_reason or exc,
                    self._settings,
                )
                retry_after = float(exc.retry_after) if exc.retry_after is not None else 0.0
                if retry_after > max_cap:
                    # Deferral exceeding the in-sweep cap must NOT count as a real attempt.
                    deferred = True
                    last_error = sanitized
                    with session_scope(self._session_factory) as session:
                        AuditLogRepository.record(
                            session,
                            event_type="broadcast.deferred",
                            actor=actor,
                            message=(
                                f"Deferred broadcast of game {game_id} on {channel.name} "
                                f"(retry_after={retry_after:.1f}s > cap={max_cap:.1f}s)"
                            ),
                            details={
                                "game_id": game_id,
                                "channel": channel.name,
                                "attempt": attempt_idx,
                                "counted_attempt": False,
                                "retry_after": retry_after,
                                "retry_cap": max_cap,
                                "total_attempts": prior_attempts + real_attempts,
                                "error": sanitized,
                            },
                        )
                    break

                real_attempts += 1
                last_error = sanitized
                with session_scope(self._session_factory) as session:
                    AuditLogRepository.record(
                        session,
                        event_type="broadcast.attempt_failed",
                        actor=actor,
                        message=(
                            f"Broadcast attempt {attempt_idx} rate-limited for game {game_id} "
                            f"on {channel.name}"
                        ),
                        details={
                            "game_id": game_id,
                            "channel": channel.name,
                            "attempt": attempt_idx,
                            "counted_attempt": True,
                            "retryable": True,
                            "retry_after": retry_after,
                            "total_attempts": prior_attempts + real_attempts,
                            "error": sanitized,
                        },
                    )
                if attempt_idx < max_in_sweep:
                    if retry_after > 0:
                        await self._sleep(retry_after)
                    continue
                break
            except ChannelPermanentError as exc:
                real_attempts += 1
                sanitized = sanitize_error_message(
                    exc.sanitized_reason or exc,
                    self._settings,
                )
                last_error = sanitized
                with session_scope(self._session_factory) as session:
                    AuditLogRepository.record(
                        session,
                        event_type="broadcast.attempt_failed",
                        actor=actor,
                        message=(
                            f"Permanent broadcast failure for game {game_id} on {channel.name}"
                        ),
                        details={
                            "game_id": game_id,
                            "channel": channel.name,
                            "attempt": attempt_idx,
                            "counted_attempt": True,
                            "retryable": False,
                            "permanent": True,
                            "total_attempts": prior_attempts + real_attempts,
                            "error": sanitized,
                        },
                    )
                # Permanent errors make one attempt per sweep (no in-sweep retries).
                break
            except Exception as exc:  # noqa: BLE001 - isolate unexpected channel failures
                real_attempts += 1
                raw_err = exc.sanitized_reason if isinstance(exc, ChannelError) else exc
                sanitized = sanitize_error_message(raw_err, self._settings)
                last_error = sanitized
                with session_scope(self._session_factory) as session:
                    AuditLogRepository.record(
                        session,
                        event_type="broadcast.attempt_failed",
                        actor=actor,
                        message=(
                            f"Broadcast attempt {attempt_idx} failed for game {game_id} "
                            f"on {channel.name}"
                        ),
                        details={
                            "game_id": game_id,
                            "channel": channel.name,
                            "attempt": attempt_idx,
                            "counted_attempt": True,
                            "retryable": True,
                            "total_attempts": prior_attempts + real_attempts,
                            "error": sanitized,
                        },
                    )
                if attempt_idx < max_in_sweep:
                    delay = self._compute_backoff_delay(attempt_idx)
                    if delay > 0:
                        await self._sleep(delay)
                    continue
                break
            else:
                real_attempts += 1
                total = prior_attempts + real_attempts
                sent_at = self._now()
                with session_scope(self._session_factory) as session:
                    BroadcastLogRepository.record_outcome(
                        session,
                        game_id=game_id,
                        channel_name=channel.name,
                        status="sent",
                        attempts_delta=real_attempts,
                        error_message=None,
                        now=sent_at,
                    )
                    AuditLogRepository.record(
                        session,
                        event_type="broadcast.sent",
                        actor=actor,
                        message=f"Broadcast game {game_id} to {channel.name}",
                        details={
                            "game_id": game_id,
                            "channel": channel.name,
                            "attempt": attempt_idx,
                            "total_attempts": total,
                            "external_message_id": result.external_message_id,
                            "mode": result.mode,
                        },
                    )
                self._notify_success(channel.name)
                return ChannelDeliveryOutcome(
                    game_id=game_id,
                    channel_name=channel.name,
                    status="sent",
                    attempts_this_sweep=real_attempts,
                    total_attempts=total,
                    external_message_id=result.external_message_id,
                )

        total = prior_attempts + real_attempts
        outcome_now = self._now()
        if deferred and total < max_total:
            with session_scope(self._session_factory) as session:
                BroadcastLogRepository.record_outcome(
                    session,
                    game_id=game_id,
                    channel_name=channel.name,
                    status="failed",
                    attempts_delta=real_attempts,
                    error_message=last_error,
                    now=outcome_now,
                )
            return ChannelDeliveryOutcome(
                game_id=game_id,
                channel_name=channel.name,
                status="deferred",
                attempts_this_sweep=real_attempts,
                total_attempts=total,
                error=last_error,
            )

        if total >= max_total:
            with session_scope(self._session_factory) as session:
                BroadcastLogRepository.record_outcome(
                    session,
                    game_id=game_id,
                    channel_name=channel.name,
                    status="abandoned",
                    attempts_delta=real_attempts,
                    error_message=last_error,
                    now=outcome_now,
                )
                AuditLogRepository.record(
                    session,
                    event_type="broadcast.abandoned",
                    actor=actor,
                    message=(
                        f"Abandoned broadcast of game {game_id} on {channel.name} "
                        f"after {total} attempts"
                    ),
                    details={
                        "game_id": game_id,
                        "channel": channel.name,
                        "total_attempts": total,
                        "error": last_error,
                    },
                )
            await self._notify_failure(
                channel.name,
                last_error or "Broadcast abandoned after max retries",
                actor=actor,
            )
            return ChannelDeliveryOutcome(
                game_id=game_id,
                channel_name=channel.name,
                status="abandoned",
                attempts_this_sweep=real_attempts,
                total_attempts=total,
                error=last_error,
            )

        with session_scope(self._session_factory) as session:
            BroadcastLogRepository.record_outcome(
                session,
                game_id=game_id,
                channel_name=channel.name,
                status="failed",
                attempts_delta=real_attempts,
                error_message=last_error,
                now=outcome_now,
            )
        await self._notify_failure(
            channel.name,
            last_error or "Broadcast failed",
            actor=actor,
        )
        return ChannelDeliveryOutcome(
            game_id=game_id,
            channel_name=channel.name,
            status="failed",
            attempts_this_sweep=real_attempts,
            total_attempts=total,
            error=last_error,
        )
