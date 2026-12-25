// Opens the early-access form when settings.js is complete, and sends a request to the owner's
// private endpoint. Nothing here stores, logs or puts into an address what a visitor types.
import { problems, unnamed } from './gate.js';
import { settings } from './settings.js';

const WAIT = 15_000;
const find = id => document.getElementById(id);
const form = find('interest');
const [questions, send, outcome, email, agree] = ['questions', 'send', 'outcome', 'email', 'agree'].map(find);

// The endpoint's answer counts only when its word and its HTTP status agree. A sign-in page or
// a proxy's error is no answer.
const answers = { received: [200, 201], duplicate: [200, 409], invalid: [400, 422], unavailable: [429, 503] };

const keep = settings.keepDays === 1 ? '1 day' : `${settings.keepDays} days`;
const later = `We keep it for ${keep} at most. To have it deleted sooner, write to ${settings.deletionContact}.`;
const said = {
  sending: ['Sending your request…'],
  received: ['We have your request. Thank you.', later, 'This doesn’t reserve a place, and there may never be a pilot.'],
  duplicate: ['We already had this request, so it is saved once. Thank you.', later],
  invalid: ['This try wasn’t saved.', 'The email address or another answer was refused. Check them and send it again.'],
  unavailable: ['We can’t take requests right now.', 'This try wasn’t saved. Your answers are still here, so you can send them again later.'],
  unknown: ['We can’t tell whether your request arrived.', 'Your answers are still here. If you send them again now, without changing them or reloading this page, they are saved only once.'],
};

function say(what) {
  outcome.replaceChildren(...said[what].map((text, i) => {
    const line = document.createElement('p');
    const place = i ? line : line.appendChild(document.createElement('strong'));
    place.textContent = text;
    return line;
  }));
  // The page may have become shorter, or the message longer than the one before it.
  if (document.activeElement === outcome) outcome.scrollIntoView({ block: 'nearest' });
}

function mark(field, note, text) {
  note.textContent = text;
  if (text) field.setAttribute('aria-invalid', 'true');
  else field.removeAttribute('aria-invalid');
}

/** Marks what is missing, and returns the first such field. */
function incomplete() {
  mark(email, find('email-wrong'), email.validity.valid ? '' : 'Enter an email address, such as name@example.com.');
  mark(agree, find('agree-wrong'), agree.checked ? '' : 'Tick this box if you agree. We can’t take your request without it.');
  return [email, agree].find(field => field.hasAttribute('aria-invalid'));
}

const words = element => element.textContent.replace(/\s+/g, ' ').trim();

/** What is sent. A question left alone is left out. */
function request() {
  const workflow = find('workflow').value.trim();
  const wouldPay = form.elements.wouldPay.value;
  return {
    email: email.value.trim(),
    ...(workflow && { workflow }),
    ...(wouldPay && { wouldPay, askedAbout: settings.priceToAskAbout }),
    // The words the visitor agreed to, for the owner's record.
    agreedTo: `${words(find('terms'))} ${words(find('agreement'))}`,
  };
}

async function deliver(body) {
  try {
    const reply = await fetch(settings.endpoint, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body,
      credentials: 'omit',
      referrerPolicy: 'no-referrer',
      redirect: 'error',
      cache: 'no-store',
      signal: AbortSignal.timeout(WAIT),
    });
    const { status } = await reply.json();
    return typeof status === 'string' && Object.hasOwn(answers, status) && answers[status].includes(reply.status) ? status : 'unknown';
  } catch {
    // Offline, refused, too slow or not JSON. The error itself is not shown or logged.
    return 'unknown';
  }
}

const setBusy = busy => { questions.disabled = send.disabled = busy; };

// A request keeps its id for as long as it says the same, so that the endpoint can tell a
// second try from a second request.
let last = { said: '', id: '' };

async function submit(event) {
  event.preventDefault();
  if (questions.disabled) return;
  const field = incomplete();
  if (field) {
    outcome.replaceChildren();
    field.focus();
    return;
  }
  const given = request();
  const text = JSON.stringify(given);
  if (text !== last.said) last = { said: text, id: crypto.randomUUID() };
  const body = JSON.stringify({ id: last.id, ...given });
  say('sending');
  // Before the fields are disabled, or the focus would fall back to the top of the page.
  outcome.focus();
  setBusy(true);
  const what = await deliver(body);
  if (what === 'received' || what === 'duplicate') {
    last = { said: '', id: '' };
    form.reset();
    questions.hidden = send.hidden = true;
  } else {
    setBusy(false);
  }
  say(what);
}

function name() {
  const terms = { operator: settings.operator, keep, contact: settings.deletionContact };
  if (URL.canParse(settings.endpoint)) terms.host = new URL(settings.endpoint).hostname;
  for (const place of document.querySelectorAll('[data-term]')) {
    place.textContent = terms[place.dataset.term];
    if (place.matches('a')) place.href = `mailto:${settings.deletionContact}`;
  }
}

function open() {
  name();
  if (settings.priceToAskAbout) {
    find('price').textContent = `Suppose it cost ${settings.priceToAskAbout}. We picked that amount only to ask the `
      + 'question. It isn’t a price or an offer.';
  }
  form.addEventListener('submit', submit);
  find('terms').hidden = false;
  find('closed').hidden = true;
  setBusy(false);
}

const policy = document.querySelector('meta[http-equiv="Content-Security-Policy"]').content;
if (problems(settings, policy, location.href).length === 0) {
  open();
} else {
  // Some browsers bring back a field's state on a reload.
  setBusy(true);
  if (unnamed(settings).length === 0) {
    name();
    find('before').hidden = true;
    find('sent').hidden = false;
  }
}
