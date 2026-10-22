const KEY = "carprice.client_id";

function randomId(): string {
  const bytes = new Uint8Array(8);
  crypto.getRandomValues(bytes);
  return "web-" + Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

/**
 * A random id per browser, used server-side only for abuse checks. Contains nothing about the user.
 * localStorage can be unavailable (private mode, blocked storage): fall back to a per-page id.
 */
let memoryId: string | undefined;

export function getClientId(): string {
  try {
    const existing = window.localStorage.getItem(KEY);
    if (existing && /^[A-Za-z0-9_-]{1,64}$/.test(existing)) return existing;
    const created = randomId();
    window.localStorage.setItem(KEY, created);
    return created;
  } catch {
    memoryId ??= randomId();
    return memoryId;
  }
}
