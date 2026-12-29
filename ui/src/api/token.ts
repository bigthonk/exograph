// The tab's bearer token.
//
// `exograph ui` prints a link with the token after `#token=`: a browser never sends
// what follows `#` to a server, nor in a Referer. On load the token is moved into this
// tab's session storage and taken out of the address bar, so it is not bookmarked,
// shared in a screenshot, or kept in history. Under `serve --http --ui` the person
// pastes their own credential's token instead; it is kept the same way. Session
// storage ends with the tab: nothing is left on disk for the next user of the browser.

const KEY = 'exograph.token';

/** Accept the printed link without navigating away or sending another server's token. */
export function tokenFromInput(input: string): string | null {
  let token = input.trim();
  if (token.includes('://') || token.includes('#')) {
    try {
      const url = new URL(token);
      if (url.origin !== window.location.origin || url.protocol !== window.location.protocol)
        return null;
      token = new URLSearchParams(url.hash.slice(1)).get('token')?.trim() ?? '';
    } catch {
      return null;
    }
  }
  // Check bearer syntax before storage. A decoded newline, for example, makes
  // fetch reject the header before the server can return a 401 and clear it.
  return /^[A-Za-z0-9._~+/-]+=*$/.test(token) ? token : null;
}

/** Takes a token from the address bar's `#token=...`, if there is one, and stores it. */
export function captureTokenFromLocation(
  location: Location = window.location,
  history: History = window.history,
  storage: Storage = window.sessionStorage,
  canChangeSession: (() => boolean) | null = null,
): string | null {
  const hash = location.hash.startsWith('#') ? location.hash.slice(1) : location.hash;
  const params = new URLSearchParams(hash);
  const token = params.get('token');
  if (!token) return null;
  // Stored before it leaves the address bar: if storage fails, the link still holds it.
  // A declined link must still be scrubbed from the address bar.
  const accepted = canChangeSession?.() ?? true;
  if (accepted) storage.setItem(KEY, token.trim());
  params.delete('token');
  const rest = params.toString();
  history.replaceState(
    history.state,
    '',
    location.pathname + location.search + (rest ? `#${rest}` : ''),
  );
  return accepted ? token.trim() : null;
}

export function readToken(storage: Storage = window.sessionStorage): string | null {
  const token = storage.getItem(KEY);
  return token && token.trim() ? token : null;
}

export function storeToken(token: string, storage: Storage = window.sessionStorage): void {
  storage.setItem(KEY, token.trim());
}

export function clearToken(storage: Storage = window.sessionStorage): void {
  storage.removeItem(KEY);
}
