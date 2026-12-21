/**
 * Strict URL validation helpers for outbound links and image sources.
 * Never permits javascript:, data:, http:, or credentialed URLs.
 */

export function isSafeHttpsUrl(value: string | null | undefined): value is string {
  if (!value || typeof value !== "string") {
    return false;
  }
  const trimmed = value.trim();
  if (!trimmed || /\s/.test(trimmed)) {
    return false;
  }
  try {
    const parsed = new URL(trimmed);
    return (
      parsed.protocol === "https:" &&
      Boolean(parsed.hostname) &&
      !parsed.username &&
      !parsed.password
    );
  } catch {
    return false;
  }
}

export function isSafeImageSrc(value: string | null | undefined): value is string {
  if (!value || typeof value !== "string") {
    return false;
  }
  const trimmed = value.trim();
  if (!trimmed || /[\s\p{Cc}]/u.test(trimmed)) {
    return false;
  }
  if (trimmed.startsWith("/")) {
    if (trimmed.startsWith("//") || trimmed.includes("\\")) {
      return false;
    }
    const pathPart = trimmed.split(/[?#]/, 1)[0];
    if (pathPart.split("/").includes("..")) {
      return false;
    }
    return true;
  }
  return isSafeHttpsUrl(trimmed);
}
