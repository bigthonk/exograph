// Requests that need no browser: is an address there, does it redirect where it should,
// and is another site's refusal a broken link or only a login or a rate limit?
import { setTimeout as sleep } from 'node:timers/promises';

export const production = 'https://exograph.ai/';
// The address the site had before its own domain. Links to it are still out there.
const former = 'https://bigthonk.github.io/exograph/';

/** Whether a host can only be the reader's own machine or network, by its name. */
export function isPrivate(url) {
  const hostname = new URL(url).hostname.replace(/\.$/, '');
  // An address written in numbers is not one the public site has a reason to name.
  if (/^[\d.]+$/.test(hostname) || hostname.startsWith('[')) return true;
  return !hostname.includes('.') || /\.(localhost|local|internal|lan)$/.test(hostname);
}

/** Follows redirects by hand, so that none can lead to a server on this machine. */
async function request(first, method, timeout) {
  const signal = AbortSignal.timeout(timeout);
  let url = first;
  for (let hops = 0; hops < 10; hops += 1) {
    const response = await fetch(url, { method, signal, redirect: 'manual' });
    const next = response.headers.get('location');
    if (response.status < 300 || response.status >= 400 || !next) return response;
    await response.body?.cancel();
    url = new URL(next, url).href;
    if (new URL(url).origin !== new URL(first).origin && isPrivate(url)) {
      throw new Error('a redirect', { cause: { code: `it redirects to ${url}` } });
    }
  }
  throw new Error('redirects', { cause: { code: 'it redirects without end' } });
}

/** One read. A dropped connection or a busy server gets two more tries. */
export async function read(url, { method = 'GET', pause = 1000, timeout = 15_000 } = {}) {
  for (let attempt = 1; ; attempt += 1) {
    try {
      const response = await request(url, method, timeout);
      if (attempt === 3 || (response.status !== 429 && response.status < 500)) return response;
      await response.body?.cancel();
    } catch (error) {
      if (attempt === 3) throw error;
    }
    await sleep(pause * attempt);
  }
}

const reasonOf = (error) => error.cause?.code ?? error.cause?.message ?? error.name;

/** What a read came to: `{ status, url, type, body }`, or `{ problem }` if it never answered. */
export async function look(url, options) {
  try {
    const response = await read(url, options);
    const type = response.headers.get('content-type') ?? '';
    return { status: response.status, url: response.url, type, body: await response.text() };
  } catch (error) {
    return { problem: `no answer (${reasonOf(error)})` };
  }
}

// Only these say that the destination itself is wrong. A timeout or a reset says nothing.
const gone = /^(it redirects to .*|ENOTFOUND|ECONNREFUSED|ERR_TLS_.*|.*CERT.*|.*SIGNATURE.*)$/;
const refused = new Set([401, 403, 407, 429, 451, 999]);
const login = /\/(login|log-in|signin|sign-in|sign_in|sessions\/new)(\/|$)/i;

/** Judges a link to another site: `ok`, `broken`, or `unverified` with the reason. */
export async function judge(link, options) {
  const { hash, pathname, hostname } = new URL(link);
  if (isPrivate(link) && !options?.privateHosts) {
    return { state: 'unverified', reason: 'not read: an address on the reader’s own network' };
  }
  const address = link.slice(0, link.length - hash.length);
  let response;
  try {
    // A HEAD first, so that nothing is downloaded. Some servers only answer a GET.
    response = hash ? undefined : await read(address, { ...options, method: 'HEAD' });
    if (!response || (response.status >= 400 && response.status !== 429)) {
      response = await read(address, options);
    }
  } catch (error) {
    const reason = reasonOf(error);
    return { state: gone.test(reason) ? 'broken' : 'unverified', reason: `no answer (${reason})` };
  }
  const { status } = response;
  const asksForLogin = login.test(new URL(response.url).pathname) && !login.test(pathname);
  let state = 'ok';
  let reason = `HTTP ${status}`;
  if (refused.has(status) || status >= 500) state = 'unverified';
  else if (status >= 400) state = 'broken';
  else if (asksForLogin) [state, reason] = ['unverified', 'asks for a login'];
  if (state !== 'ok' || !hash || /^#L\d+/.test(hash)) {
    await response.body?.cancel();
    return { state, reason };
  }
  // GitHub prefixes the headings of a rendered file. Other sites may add theirs by script.
  let name = hash.slice(1);
  try {
    name = decodeURIComponent(name);
  } catch {
    // Look for the malformed name as it stands.
  }
  const ids = [name, `user-content-${name}`].flatMap((id) => [`id="${id}"`, `id=\\"${id}\\"`]);
  const body = await response.text();
  if (ids.some((id) => body.includes(id))) return { state, reason };
  const rendered = hostname === 'github.com' && /\/blob\/.*\.md$/.test(pathname);
  return { state: rendered ? 'broken' : 'unverified', reason: `found no section ${hash}` };
}

/** The redirects the site at `base` owes its visitors, as `[from, to]` pairs. */
export function redirectsOf(base) {
  const owed = [[`${base}scenarios`, `${base}scenarios/`]];
  if (!base.startsWith('https:')) return owed;
  const others = [base.replace(/^https:/, 'http:')];
  if (base === production) {
    others.push('https://www.exograph.ai/', 'http://www.exograph.ai/', former);
  }
  for (const other of others) {
    for (const route of ['', 'scenarios/']) owed.push([other + route, base + route]);
  }
  return owed;
}

export async function checkRedirects(site, owed = redirectsOf(site.base)) {
  for (const [from, to] of owed) {
    const { problem, status, url } = await look(from, site.options);
    if (problem || status !== 200 || url !== to) {
      const observed = problem ?? `HTTP ${status} at ${url}`;
      site.report.fail('redirect', from, `a redirect to ${to}`, observed);
    }
  }
  site.report.count('redirects', owed.length);
}
