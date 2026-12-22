import { ExternalLink } from "lucide-react";
import { Link } from "react-router-dom";
import type { PortalConfig } from "../types/api";
import { isSafeHttpsUrl } from "../lib/urls";

interface FooterProps {
  config: PortalConfig | null;
}

const DEFAULT_GAMERPOWER_URL = "https://www.gamerpower.com";

/**
 * Mandatory GamerPower attribution footer plus config-driven Telegram/Discord links.
 * Hides any channel link that is unset or fails strict HTTPS validation.
 */
export function Footer({ config }: FooterProps) {
  const gamerpowerUrl =
    config && isSafeHttpsUrl(config.gamerpower_url)
      ? config.gamerpower_url
      : DEFAULT_GAMERPOWER_URL;
  const telegramUrl =
    config && isSafeHttpsUrl(config.telegram_channel_url) ? config.telegram_channel_url : null;
  const discordUrl =
    config && isSafeHttpsUrl(config.discord_invite_url) ? config.discord_invite_url : null;

  return (
    <footer className="mt-12 border-t border-slate-800 bg-slate-950/90">
      <div className="mx-auto flex max-w-7xl flex-col items-start justify-between gap-4 px-4 py-6 text-sm text-slate-400 sm:flex-row sm:items-center sm:px-6 lg:px-8">
        <div className="space-y-1">
          <p>
            Giveaway data powered by{" "}
            <a
              href={gamerpowerUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 font-semibold text-emerald-400 underline decoration-emerald-500/40 underline-offset-2 hover:text-emerald-300 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 rounded-sm"
            >
              GamerPower
              <ExternalLink className="h-3 w-3" aria-hidden="true" />
            </a>
            , CheapShark, and official RSS feeds.
          </p>
          <p className="text-xs text-slate-500">
            FreePlay never auto-claims or scrapes storefronts. Always verify final specs and expiry
            on the official store page.
          </p>
        </div>

        <nav aria-label="Footer links" className="flex flex-wrap items-center gap-3">
          {telegramUrl && (
            <a
              href={telegramUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 transition-colors hover:border-emerald-500/50 hover:text-emerald-300 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
            >
              Telegram Alerts
              <ExternalLink className="h-3 w-3" aria-hidden="true" />
            </a>
          )}
          {discordUrl && (
            <a
              href={discordUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 transition-colors hover:border-emerald-500/50 hover:text-emerald-300 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
            >
              Discord Server
              <ExternalLink className="h-3 w-3" aria-hidden="true" />
            </a>
          )}
          <Link
            to="/admin"
            className="text-xs text-slate-500 underline-offset-2 transition-colors hover:text-slate-300 hover:underline focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 rounded-sm"
          >
            Admin
          </Link>
        </nav>
      </div>
    </footer>
  );
}
