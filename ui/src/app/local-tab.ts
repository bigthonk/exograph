// Let the browser open the link without an opener. Copying a tab's session
// storage would also copy credentials from other origins it visited. Instead
// the two pages meet once on a same-origin channel named by a random fragment.
import { readToken, storeToken } from '../api/token';

const LIFETIME = 10_000;

/** Only the signed-in local shell listens for these gestures. */
export function offerLocalToken(event: MouseEvent) {
  if (event.defaultPrevented || event.altKey || event.shiftKey) return;
  if (event.button !== 1 && !(event.button === 0 && (event.ctrlKey || event.metaKey))) return;
  if (!(event.target instanceof Element) || typeof BroadcastChannel === 'undefined') return;
  const link = event.target.closest('a[href]');
  if (!(link instanceof HTMLAnchorElement) || link.hasAttribute('download')) return;
  if (link.origin !== location.origin || link.protocol !== location.protocol) return;
  const href = link.getAttribute('href');
  const token = readToken();
  if (!href || !token?.startsWith('exgui_') || typeof crypto.randomUUID !== 'function') return;

  const id = crypto.randomUUID();
  const channel = new BroadcastChannel(`exograph.tab.${id}`);
  const expires = Date.now() + LIFETIME;
  channel.onmessage = ({ data }) => {
    if (data === 'ready' && Date.now() < expires && token === readToken()) {
      channel.postMessage(token);
    }
    channel.close();
  };
  window.setTimeout(() => channel.close(), LIFETIME);

  // The browser follows the anchor after dispatch. Restore it on the next task.
  const destination = `${href}${href.includes('#') ? '&' : '#'}exograph-tab=${id}`;
  link.setAttribute('href', destination);
  window.setTimeout(() => {
    if (link.getAttribute('href') === destination) link.setAttribute('href', href);
  }, 0);
}

/** Before the router starts, remove only the temporary fragment and ask once. */
export async function receiveLocalToken() {
  const match = /[#&]exograph-tab=([a-f0-9-]{36})$/.exec(location.hash);
  if (!match?.[1]) return;
  history.replaceState(history.state, '', location.href.slice(0, -match[0].length));
  if (readToken() || typeof BroadcastChannel === 'undefined') return;
  const channel = new BroadcastChannel(`exograph.tab.${match[1]}`);
  const token = await new Promise<string | null>((resolve) => {
    const timeout = window.setTimeout(() => resolve(null), 1500);
    channel.onmessage = ({ data }: MessageEvent<unknown>) => {
      if (typeof data !== 'string' || !/^exgui_[a-f0-9]{64}$/.test(data)) return;
      window.clearTimeout(timeout);
      resolve(data);
    };
    channel.postMessage('ready');
  });
  channel.close();
  if (token && !readToken()) storeToken(token);
}
