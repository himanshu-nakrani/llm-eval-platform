// Detection is intentionally limited to credential, email, and URL-userinfo
// shapes. Ordinary words such as api, auth, customer, raw, pii, and
// confidential are not sensitive on their own.
// Keep these expressions aligned with app.privacy.contains_sensitive_text.
// They are detection-only, so none of them needs global state.
const sensitiveTextPatterns = [
  /\b(?:bearer|basic)\s+[^\s,;]+/i,
  /\b(?:authorization|proxy[-_ ]authorization|cookie|set[-_ ]cookie|auth)\b\s*:\s*[^\r\n]*/i,
  /\b(?:api[_ -]?key|apikey|x[_ -]?api[_ -]?key|access[_ -]?key|secret[_ -]?key|private[_ -]?key|client[_ -]?secret|password|passwd|passphrase|pwd|secret|token|access[_ -]?token|refresh[_ -]?token|auth[_ -]?token|api[_ -]?token|session[_ -]?token|key|credentials?)\b\s*[:=]\s*(?:"[^"]*"|'[^']*'|[^\s,;]+)/i,
  /(?<![A-Za-z0-9])(?:sk|pk)(?:[_-](?:live|test))?[_-][A-Za-z0-9][A-Za-z0-9_-]{2,}(?![A-Za-z0-9])/i,
  /\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b/,
  /\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b/i,
  /\bhttps?:\/\/[^/\s:@]+:[^/\s@]+@/i,
];

export function containsSensitiveText(value: unknown): boolean {
  return (
    typeof value === "string" &&
    value.length > 0 &&
    sensitiveTextPatterns.some((pattern) => pattern.test(value))
  );
}

export type HttpAdapterUrlResult =
  | { success: true; url: URL }
  | { success: false; message: string };

const authorityPattern = /^[A-Za-z][A-Za-z0-9+.-]*:\/\/([^\/?#]*)/;

export function validateHttpAdapterUrl(value: string): HttpAdapterUrlResult {
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    return {
      success: false,
      message: "HTTP adapter URLs must be valid absolute URLs",
    };
  }

  if (!["http:", "https:"].includes(url.protocol)) {
    return {
      success: false,
      message: "HTTP adapter URLs must use http or https",
    };
  }

  const authority = authorityPattern.exec(value)?.[1];
  if (!authority || !url.hostname) {
    return {
      success: false,
      message: "HTTP adapter URLs must include a hostname",
    };
  }
  if (authority.includes("@") || url.username || url.password) {
    return {
      success: false,
      message: "HTTP adapter URLs must not include username or password credentials",
    };
  }
  // URL.search/hash are empty for a bare trailing ? or #, so inspect the
  // original value as well as parsing it.
  if (value.includes("?")) {
    return {
      success: false,
      message: "HTTP adapter URLs must not include a query string",
    };
  }
  if (value.includes("#")) {
    return {
      success: false,
      message: "HTTP adapter URLs must not include a fragment",
    };
  }
  if (containsSensitiveText(value)) {
    return {
      success: false,
      message: "HTTP adapter URLs must not contain sensitive text",
    };
  }

  return { success: true, url };
}
