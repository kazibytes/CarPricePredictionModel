/**
 * Content-Security-Policy for the production build, injected as a <meta> tag by vite.config.ts.
 *
 * The page needs nothing but its own script and stylesheet and one API origin, so everything else is
 * denied: no inline script, no eval, no third-party anything, no framing of forms or base-URL tricks.
 * (React sets the range bar's position through the CSSOM, which style-src does not restrict, so no
 * 'unsafe-inline' is needed.) `frame-ancestors` cannot be set from a <meta> tag; X-Frame-Options in
 * vercel.json covers it.
 */
export function apiOrigin(apiUrl: string | undefined): string | null {
  if (!apiUrl) return null;
  try {
    const url = new URL(apiUrl);
    return url.protocol === "https:" || url.hostname === "localhost" || url.hostname === "127.0.0.1"
      ? url.origin
      : null;
  } catch {
    return null;
  }
}

export function buildCsp(apiUrl: string | undefined): string {
  const connect = ["'self'", apiOrigin(apiUrl)].filter(Boolean).join(" ");
  return [
    "default-src 'none'",
    "script-src 'self'",
    "style-src 'self'",
    "img-src 'self' data:",
    "font-src 'self'",
    `connect-src ${connect}`,
    "base-uri 'none'",
    "form-action 'none'",
    "object-src 'none'",
  ].join("; ");
}
