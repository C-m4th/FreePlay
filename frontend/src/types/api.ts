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
  active_games_count: number;
  pending_broadcast_count: number;
  enabled_channels: string[];
  last_checked_at: string | null;
  last_checked_display: string | null;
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
}

export interface BroadcastHistoryResponse {
  items: BroadcastHistoryItem[];
  total: number;
}
