// Whether the early-access form may open.
const names = ['endpoint', 'operator', 'deletionContact', 'keepDays', 'deletionTested', 'priceToAskAbout'];
// The machine of whoever has the page open.
const local = url => /^(127\.[\d.]+|\[::1\]|(.+\.)?localhost\.?)$/.test(url.hostname);

const phrase = value => typeof value === 'string' && value === value.trim() && value.length > 0 && value.length <= 80;

// One plain address, which the page puts after "mailto:".
const mailbox = /^[a-z0-9]+([._+-][a-z0-9]+)*@([a-z0-9]+(-+[a-z0-9]+)*\.)+[a-z]{2,}$/i;

function day(value) {
  if (typeof value !== 'string' || !/^\d{4}-\d\d-\d\d$/.test(value)) return false;
  const time = Date.parse(value);
  // Date.parse reads 2027-02-30 as a day in March. Today starts up to 14 hours before it does in UTC.
  return time <= Date.now() + 14 * 3_600_000 && new Date(time).toISOString().startsWith(value);
}

/** How long a request is kept, in words. */
export const days = ({ keepDays }) => (keepDays === 1 ? '1 day' : `${keepDays} days`);

/** The endpoint as a URL, or undefined when a visitor's answers must not go there. */
function destination(endpoint, page) {
  // A name, a password or a key in the address would be public, and end up in logs.
  if (typeof endpoint !== 'string' || /[?#@\s]/.test(endpoint) || !URL.canParse(endpoint)) return undefined;
  // The browser reads "https:host/path" as a path beside this page.
  if (!/^https?:\/\/[^/\\]/.test(endpoint)) return undefined;
  const url = new URL(endpoint);
  // Only a preview on this machine may use an endpoint on this machine, and only that one may go
  // without encryption. A public page would send visitors to machines of their own.
  if (local(url)) return local(new URL(page)) ? url : undefined;
  return url.protocol === 'https:' ? url : undefined;
}

/** What the settings lack to say who keeps requests, how long, and who deletes them. */
export function unnamed(settings) {
  const wrong = [];
  if (!phrase(settings.operator)) wrong.push('operator does not name anyone');
  if (!phrase(settings.deletionContact) || !mailbox.test(settings.deletionContact)) {
    wrong.push('deletionContact is not an email address');
  }
  if (!Number.isInteger(settings.keepDays) || settings.keepDays < 1 || settings.keepDays > 365) {
    wrong.push('keepDays is not a number of days from 1 to 365');
  }
  return wrong;
}

/** What keeps the form closed, as sentences for the owner. An empty list opens it.
 *  `policy` is the Content-Security-Policy of the page, and `page` its address. */
export function problems(settings, policy, page = 'https://exograph.ai/early-access/') {
  if (settings.endpoint === null) return ['endpoint is null'];
  const wrong = [];
  const extra = Object.keys(settings).filter(name => !names.includes(name));
  if (extra.length) wrong.push(`there is no setting named ${extra.join(' or ')}`);
  const url = destination(settings.endpoint, page);
  if (!url) wrong.push('endpoint is not a public https address without a query, a fragment or a sign-in');
  const allowed = policy.split(';').map(rule => rule.trim()).filter(rule => rule.startsWith('connect-src'));
  if (url && allowed.join() !== `connect-src ${url.origin}`) {
    wrong.push(`the policy in index.html does not say "connect-src ${url.origin}"`);
  }
  wrong.push(...unnamed(settings));
  if (!day(settings.deletionTested)) wrong.push('deletionTested is not a past day such as 2027-01-31');
  if (settings.priceToAskAbout !== null && !phrase(settings.priceToAskAbout)) {
    wrong.push('priceToAskAbout is neither null nor a short text');
  }
  return wrong;
}
