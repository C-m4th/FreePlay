"""Thresholded, cooldown-protected Telegram admin alerts for repeated system failures."""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.db import session_scope
from app.core.logging import sanitize_error_message
from app.core.repositories import AuditLogRepository

logger = logging.getLogger("freeplay.broadcast.admin_alerts")


class AdminTelegramSender(Protocol):
    """Minimal interface required from TelegramChannel for sending admin alerts."""

    async def send_admin_text(self, text: str) -> str | None:
        """Send an operational alert message to TELEGRAM_ADMIN_CHAT_ID."""


@dataclass
class _ComponentAlertState:
    consecutive_failures: int = 0
    last_alert_at: float | None = None
    last_error: str | None = None


class AdminAlertService:
    """Sends sanitized Telegram alerts after repeated failures with cooldown suppression."""

    def __init__(
        self,
        settings: Settings,
        *,
        telegram_channel: AdminTelegramSender | None = None,
        session_factory: sessionmaker[Session] | None = None,
        monotonic_clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._telegram_channel = telegram_channel
        self._session_factory = session_factory
        self._monotonic = monotonic_clock
        self._states: dict[str, _ComponentAlertState] = {}

    def get_failure_count(self, component: str) -> int:
        """Return current consecutive failure count for a component."""
        state = self._states.get(component)
        return state.consecutive_failures if state is not None else 0

    def record_success(self, component: str) -> None:
        """Reset consecutive failure count when a component succeeds."""
        state = self._states.get(component)
        if state is None:
            return
        state.consecutive_failures = 0
        state.last_error = None

    def _record_audit(
        self,
        *,
        event_type: str,
        actor: str,
        message: str,
        details: dict[str, object],
    ) -> None:
        if self._session_factory is None:
            return
        try:
            with session_scope(self._session_factory) as session:
                AuditLogRepository.record(
                    session,
                    event_type=event_type,
                    actor=actor,
                    message=message,
                    details=details,
                )
        except Exception:
            logger.exception("Failed to persist admin alert audit log (%s).", event_type)

    async def record_failure(
        self,
        component: str,
        error: BaseException | str,
        *,
        actor: str = "system",
    ) -> bool:
        """Record a component failure and alert the admin once threshold + cooldown allow."""
        sanitized = sanitize_error_message(error, self._settings)
        state = self._states.setdefault(component, _ComponentAlertState())
        state.consecutive_failures += 1
        state.last_error = sanitized

        threshold = self._settings.admin_alert_failure_threshold
        if state.consecutive_failures < threshold:
            return False

        return await self._deliver_alert(
            component,
            state,
            alert_text=(
                f"[FreePlay Alert] Component '{component}' failed "
                f"{state.consecutive_failures} consecutive times.\n"
                f"Latest error: {sanitized}"
            ),
            summary_detail=sanitized,
            actor=actor,
        )

    async def send_alert(
        self,
        component: str,
        message: BaseException | str,
        *,
        actor: str = "system",
    ) -> bool:
        """Send an immediate cooldown-protected admin alert (for circuit-breaker aborts)."""
        sanitized = sanitize_error_message(message, self._settings)
        state = self._states.setdefault(component, _ComponentAlertState())
        state.consecutive_failures += 1
        state.last_error = sanitized
        return await self._deliver_alert(
            component,
            state,
            alert_text=f"[FreePlay Alert] Component '{component}': {sanitized}",
            summary_detail=sanitized,
            actor=actor,
        )

    async def _deliver_alert(
        self,
        component: str,
        state: _ComponentAlertState,
        *,
        alert_text: str,
        summary_detail: str,
        actor: str,
    ) -> bool:
        now_mono = float(self._monotonic())
        cooldown = float(self._settings.admin_alert_cooldown_seconds)
        if state.last_alert_at is not None and (now_mono - state.last_alert_at) < cooldown:
            logger.debug(
                "Suppressing admin alert for '%s' during cooldown (%ds).",
                component,
                int(cooldown),
            )
            return False

        admin_chat_id = (self._settings.telegram_admin_chat_id or "").strip()
        if (
            not self._settings.enable_telegram
            or not admin_chat_id
            or self._telegram_channel is None
        ):
            logger.debug(
                "Admin alert skipped for '%s': Telegram admin notifications are not active.",
                component,
            )
            return False

        try:
            msg_id = await self._telegram_channel.send_admin_text(alert_text)
        except Exception as exc:  # noqa: BLE001 - admin alert faults must never crash caller
            delivery_error = sanitize_error_message(exc, self._settings)
            logger.error("Failed to send Telegram admin alert for '%s': %s", component, delivery_error)
            self._record_audit(
                event_type="admin.alert_failed",
                actor=actor,
                message=f"Failed to deliver admin alert for '{component}'",
                details={
                    "component": component,
                    "consecutive_failures": state.consecutive_failures,
                    "latest_error": summary_detail,
                    "delivery_error": delivery_error,
                },
            )
            return False

        if msg_id is None:
            logger.warning(
                "Telegram admin alert for '%s' was not sent (bot or admin chat unavailable).",
                component,
            )
            return False

        state.last_alert_at = now_mono
        self._record_audit(
            event_type="admin.alert_sent",
            actor=actor,
            message=f"Sent Telegram admin alert for '{component}'",
            details={
                "component": component,
                "consecutive_failures": state.consecutive_failures,
                "message_id": msg_id,
                "error": summary_detail,
            },
        )
        return True
