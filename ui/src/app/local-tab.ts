// Let the browser open the link without an opener. Copying a tab's session
// storage would also copy credentials from other origins it visited. Instead
// the two pages meet once on a same-origin channel named by a random fragment.
import { readToken } from '../api/token';

const LIFETIME = 10_000;
const FRAGMENT = /[#&]exograph-tab=([a-f0-9-]{36})$/;

function openChannel(name: string) {
  try {
    return new BroadcastChannel(name);
  } catch {
    // The browser can expose the API but refuse access to it.
    return null;
  }
}

/** Only the signed-in local shell listens for these gestures. */
export function offerLocalToken(event: MouseEvent) {
  if (event.defaultPrevented || event.altKey || event.shiftKey) return;
  if (event.button !== 1 && !(event.button === 0 && (event.ctrlKey || event.metaKey))) return;
  if (!(event.target instanceof Element)) return;
  const link = event.target.closest('a[href]');
  if (!(link instanceof HTMLAnchorElement) || link.hasAttribute('download')) return;
  if (link.origin !== location.origin || link.protocol !== location.protocol) return;
  const current = link.getAttribute('href');
  const token = readToken();
  if (!current || !token?.startsWith('exgui_') || typeof crypto.randomUUID !== 'function') return;

  const id = crypto.randomUUID();
  const channel = openChannel(`exograph.tab.${id}`);
  if (!channel) return;
  const expires = Date.now() + LIFETIME;
  channel.onmessage = ({ data }: MessageEvent<unknown>) => {
    // Only the first requester gets a reply, even if two tabs opened the
    // same temporary address before either of them received the token.
    channel.close();
    if (typeof data !== 'string' || !/^[a-f0-9-]{36}$/.test(data)) return;
    if (Date.now() >= expires || token !== readToken()) return;
    const reply = openChannel(`exograph.reply.${data}`);
    reply?.postMessage(token);
    reply?.close();
  };
  window.setTimeout(() => channel.close(), LIFETIME);

  // The browser follows the anchor after dispatch. Restore it on the next task.
  // A second gesture can precede that task. Never stack temporary fragments.
  const href = current.includes('#') ? current.replace(FRAGMENT, '') : current;
  const destination = `${href}${href.includes('#') ? '&' : '#'}exograph-tab=${id}`;
  link.setAttribute('href', destination);
  window.setTimeout(() => {
    if (link.getAttribute('href') === destination) link.setAttribute('href', href);
  }, 0);
}

/** Before the router starts, remove only the temporary fragment and ask once. */
export async function receiveLocalToken() {
  const match = FRAGMENT.exec(location.hash);
  if (!match?.[1]) return null;
  history.replaceState(history.state, '', location.href.slice(0, -match[0].length));
  if (readToken() || typeof crypto.randomUUID !== 'function') return null;
  const channel = openChannel(`exograph.tab.${match[1]}`);
  if (!channel) return null;
  const id = crypto.randomUUID();
  const reply = openChannel(`exograph.reply.${id}`);
  if (reply) channel.postMessage(id);
  channel.close();
  if (!reply) return null;
  const token = await new Promise<string | null>((resolve) => {
    const timeout = window.setTimeout(() => resolve(null), 1500);
    reply.onmessage = ({ data }: MessageEvent<unknown>) => {
      if (typeof data !== 'string' || !/^exgui_[a-f0-9]{64}$/.test(data)) return;
      window.clearTimeout(timeout);
      resolve(data);
    };
  });
  reply.close();
  return token;
}
