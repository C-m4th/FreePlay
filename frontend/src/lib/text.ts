import { isSafeHttpsUrl } from "./urls";

export type TextSegment =
  { kind: "text"; value: string } | { kind: "link"; value: string; href: string };

const TRAILING_PUNCT_CHARS = new Set([".", ",", ";", ":", "!", "?"]);
const CLOSING_DELIM_CHARS = new Set([")", "]", "}", '"', "'", ">"]);

/**
 * Removes a duplicated trailing disclaimer string from a chat answer when the
 * backend already appends the disclaimer inside `answer`.
 */
export function stripTrailingDisclaimer(answer: string, disclaimer: string): string {
  const trimmedAnswer = answer.trim();
  const trimmedDisclaimer = disclaimer.trim();
  if (!trimmedDisclaimer || !trimmedAnswer.endsWith(trimmedDisclaimer)) {
    return trimmedAnswer;
  }
  return trimmedAnswer.slice(0, trimmedAnswer.length - trimmedDisclaimer.length).trimEnd();
}

function isValidBoundaryAfter(text: string, endIndex: number): boolean {
  if (endIndex >= text.length) {
    return true;
  }
  const next = text[endIndex];
  if (/\s/.test(next) || CLOSING_DELIM_CHARS.has(next)) {
    return true;
  }
  if (TRAILING_PUNCT_CHARS.has(next)) {
    const afterPunct = text[endIndex + 1];
    return afterPunct === undefined || /\s/.test(afterPunct) || CLOSING_DELIM_CHARS.has(afterPunct);
  }
  return false;
}

/**
 * Splits plain text into literal text spans and link tokens matching ONLY exact
 * validated HTTPS URLs present in `allowedUrls`. Zero HTML or Markdown parsing.
 */
export function tokenizeAllowedClaimUrls(
  text: string,
  allowedUrls: ReadonlySet<string>,
): TextSegment[] {
  if (!text) {
    return [];
  }
  const candidates = Array.from(allowedUrls)
    .filter((url) => isSafeHttpsUrl(url))
    .sort((a, b) => b.length - a.length);

  if (candidates.length === 0) {
    return [{ kind: "text", value: text }];
  }

  const segments: TextSegment[] = [];
  let cursor = 0;

  while (cursor < text.length) {
    let bestIndex = -1;
    let bestUrl = "";

    for (const url of candidates) {
      let searchFrom = cursor;
      while (searchFrom < text.length) {
        const idx = text.indexOf(url, searchFrom);
        if (idx === -1) {
          break;
        }
        const beforeOk = idx === 0 || /\s|[("'<]/.test(text[idx - 1]);
        const afterOk = isValidBoundaryAfter(text, idx + url.length);
        if (beforeOk && afterOk) {
          if (bestIndex === -1 || idx < bestIndex) {
            bestIndex = idx;
            bestUrl = url;
          }
          break;
        }
        searchFrom = idx + 1;
      }
    }

    if (bestIndex === -1) {
      segments.push({ kind: "text", value: text.slice(cursor) });
      break;
    }

    if (bestIndex > cursor) {
      segments.push({ kind: "text", value: text.slice(cursor, bestIndex) });
    }
    segments.push({ kind: "link", value: bestUrl, href: bestUrl });
    cursor = bestIndex + bestUrl.length;
  }

  return segments;
}
