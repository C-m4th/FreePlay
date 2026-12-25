export type SortOption = "best" | "newest" | "ending";

export type SummaryBadge = "AI summary" | "Store data";

export interface GameItem {
  id: number;
  title: string;
  store: string;
  source: string;
  source_id: string;
  source_attribution: string | null;
  claim_url: string | null;
  image_url: string | null;
  worth: string | null;
  genres: string[];
  platforms: string[];
  first_seen: string;
  updated_at: string;
  status: string;
  offer_category: string;
  offer_category_label: string;
  needs_base_game: boolean;
  store_display: string;
  platform_display: string | null;
  end_date_iso: string | null;
  end_date_display: string;
  summary_display: string;
  summary_is_fallback: boolean;
  summary_label: string;
  summary_badge: SummaryBadge;
  is_gamerpower_attributed: boolean;
  source_label: string;
}

export interface GameListResponse {
  items: GameItem[];
  total: number;
}

export interface GameFacetsResponse {
  total: number;
  categories: Record<string, number>;
  stores: Record<string, number>;
}

export interface PortalCategoryTab {
  id: string;
  label: string;
  categories: string[];
}

export interface PortalStoreChip {
  slug: string;
  label: string;
}

export interface PortalConfig {
  app_name: string;
  demo_mode: boolean;
  ai_configured: boolean;
  gamerpower_url: string;
  telegram_channel_url: string | null;
  discord_invite_url: string | null;
  last_checked_at: string | null;
  last_checked_display: string | null;
  categories: PortalCategoryTab[];
  stores: PortalStoreChip[];
}

export type ChatStatus = "answered" | "not_in_metadata" | "off_topic" | "blocked";

export interface ChatRequest {
  question: string;
  game_id?: number | null;
}

export interface ChatResponse {
  answer: string;
  status: ChatStatus;
  game_ids: number[];
  is_fallback: boolean;
  disclaimer: string;
  claim_urls?: string[];
}

export interface AdminLoginResponse {
  access_token: string;
  token_type: string;
  expires_in_minutes: number;
}

export type ChannelHealthStatus = "disabled" | "ok" | "degraded";

export interface ChannelHealth {
  name: string;
  enabled: boolean;
  status: ChannelHealthStatus;
  connected: boolean;
  mode: string;
  consecutive_failures: number;
  last_error: string | null;
}

export interface AdminChannelsHealthResponse {
  checked_at: string;
  channels: ChannelHealth[];
}

export interface AdminSummaryResponse {
  demo_mode: boolean;
  demo_allow_live_send: boolean;
  database_ok: boolean;
  ai_configured: boolean;
  scheduler_enabled: boolean;
  active_games_count: number;
  pending_broadcast_count: number;
  enabled_channels: string[];
  last_checked_at: string | null;
  last_checked_display: string | null;
  last_ingestion_at: string | null;
  last_ingestion_display: string | null;
  last_enrichment_at: string | null;
  last_enrichment_display: string | null;
  last_broadcast_at: string | null;
  last_broadcast_display: string | null;
  broadcast_totals: Record<string, number>;
}

export interface BroadcastHistoryItem {
  id: number;
  game_id: number;
  game_title: string;
  store_display: string;
  channel_name: string;
  status: string;
  attempts: number;
  error_message: string | null;
  sent_at: string;
  sent_at_display: string;
}

export interface BroadcastHistoryResponse {
  items: BroadcastHistoryItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface BroadcastNowRequest {
  dry_run: boolean;
  confirm?: boolean;
  channel_names?: string[] | null;
  game_ids?: number[] | null;
  override_flood_guard?: boolean;
  max_age_hours?: number | null;
  limit?: number | null;
  retry_abandoned?: boolean;
}

export interface BroadcastPreviewTarget {
  game_id: number;
  title: string;
  store_display: string;
  offer_category_label: string;
  channels: string[];
}

export interface BroadcastDryRunResponse {
  dry_run: true;
  demo_mode: boolean;
  demo_allow_live_send: boolean;
  live_send_blocked: boolean;
  blocked_reason: string | null;
  flood_guard_applied: boolean;
  max_age_hours: number | null;
  limit: number | null;
  enabled_channels: string[];
  targets: BroadcastPreviewTarget[];
  games_by_channel?: Record<string, number[]>;
  total_games: number;
  abandoned_retry_count?: number;
}

export interface ChannelSweepSummary {
  channel_name: string;
  sent: number;
  failed: number;
  abandoned: number;
  deferred: number;
  skipped: number;
}

export interface ChannelDeliveryOutcome {
  game_id: number;
  channel_name: string;
  status: string;
  attempts_this_sweep: number;
  total_attempts: number;
  external_message_id: string | null;
  error: string | null;
}

export interface BroadcastSweepReport {
  started_at: string;
  finished_at: string;
  actor: string;
  enabled_channels: string[];
  games_considered: number;
  enriched_count: number;
  enrichment_error: string | null;
  sent_count: number;
  failed_count: number;
  abandoned_count: number;
  deferred_count: number;
  skipped_count: number;
  retried_abandoned_count: number;
  outcomes: ChannelDeliveryOutcome[];
}

export interface BroadcastExecuteResponse {
  dry_run: false;
  override_flood_guard: boolean;
  report: BroadcastSweepReport;
  channel_summaries: ChannelSweepSummary[];
}
