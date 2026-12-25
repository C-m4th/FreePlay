import { useEffect } from "react";

/**
 * Injects <meta name="robots" content="noindex"> while an admin view is mounted
 * and restores the previous tag state on unmount so the public portal stays indexable.
 */
export function useNoIndex(): void {
  useEffect(() => {
    const existing = document.head.querySelector('meta[name="robots"]');
    if (existing instanceof HTMLMetaElement) {
      const previousContent = existing.content;
      existing.content = "noindex";
      return () => {
        existing.content = previousContent;
      };
    }

    const meta = document.createElement("meta");
    meta.name = "robots";
    meta.content = "noindex";
    document.head.appendChild(meta);
    return () => {
      meta.remove();
    };
  }, []);
}
