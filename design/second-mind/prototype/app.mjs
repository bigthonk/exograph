// @ts-check
// The frame both prototypes share: it loads the story, keeps the selection in the address
// through lib/selection.mjs, draws the surface and the panel, and moves focus. The one
// thing the two pages differ in is the surface: a map, or a list with the decision's graph.

import { currentOf, idOf, standingOf } from '../lib/decisions.mjs';
import { Memory, dayOf, lineId, lineText } from '../lib/memory.mjs';
import {
  focusFor,
  nameIn,
  readSelection,
  sameSelection,
  selectionSearch,
  show,
  step,
} from '../lib/selection.mjs';
import { h, keyed } from './dom.mjs';
import { GraphView, duration } from './graph.mjs';
import { SAID, asWritten, panelContent, problemOf } from './panel.mjs';
import { sceneOf } from './scene.mjs';
import { dateWords, stateOf, whoShort } from './words.mjs';

/**
 * @import { ObsLine } from '../../../ui/src/api/generated.ts'
 * @import { Decision } from '../lib/decisions.mjs'
 * @import { Answers, Correction } from '../lib/memory.mjs'
 * @import { Action, Focus, Selection, Shown } from '../lib/selection.mjs'
 * @import { Draft } from './panel.mjs'
 */

const VIEW = document.body.dataset['view'] === 'list' ? 'list' : 'map';
const STORIES = {
  after: 'After the correction',
  before: 'Before the correction',
  empty: 'Nothing recorded yet',
};
/** The panel lies over the surface below this width (docs/ui/DESIGN.md, section 4). */
const narrow = matchMedia('(max-width: 1099px)');

const params = () => new URLSearchParams(location.search);
const asked = params().get('story') ?? '';
/** With a person taking the test: PROTOCOL.md. */
const testing = params().get('test') === '1';
const story = /** @type {keyof typeof STORIES} */ (asked in STORIES ? asked : 'after');

/** A story from its start. `test=1` stays: it hides the way to the other prototype. @param {string} name */
const open = (name) => location.assign(`?story=${name}${testing ? '&test=1' : ''}`);

// ---- what is remembered in this tab ----

const keptFor = (/** @type {string} */ name) => `second-mind.${name}`;
const KEPT = keptFor(story);
/** @type {Correction[]} */
const corrections = JSON.parse(sessionStorage.getItem(KEPT) ?? '[]');

const file = await fetch('../fixture/story.json');
const { states } = /** @type {{ states: Record<string, Answers> }} */ (await file.json());
const answers = /** @type {Answers} */ (states[story]);

let memory = new Memory(answers, corrections);
await memory.verifyReviews();
/** A date, or an RFC 3339 time (docs/ui/DESIGN.md, section 3). */
const WHEN =
  /^\d{4}-\d{2}-\d{2}(T([01]\d|2[0-3]):[0-5]\d:[0-5]\d(\.\d+)?(Z|[+-]([01]\d|2[0-3]):[0-5]\d))?$/i;

/** The day the address asks for that does not exist, as the server would refuse it. */
let refused = '';
/** @type {Shown} */
let shown = show(addressed(null), memory);
/** @type {Map<string, Draft>} */
const drafts = new Map();
/** The line whose draft is open. @type {string | null} */
let composing = null;
/** The line just written, while the server would still be indexing it. @type {string | null} */
let pending = null;
/** @type {Set<string>} */
const fresh = new Set();
/** Where each item was last used, for the way back. @type {Map<string, Element>} */
const used = new Map();

// ---- the frame ----

const title = h('h1', { tabindex: '-1' }, 'Decisions');
const overview = h(
  'button',
  { type: 'button', onclick: () => act({ type: 'overview' }) },
  'Overview',
);
const dayPicker = h('select', {
  id: 'day',
  onchange: () => act({ type: 'asOf', asOf: dayPicker.value || null }),
});
const notice = h('div', { class: 'notices' });
const panel = h('div', {
  class: 'panel',
  role: 'complementary',
  'aria-labelledby': 'panel-heading',
});
const status = h('p', { role: 'status', class: 'sr-only' });
const graph = new GraphView(
  VIEW === 'map' ? 'Map of decisions' : 'The decision and what it touches',
  (item) => choose(item, graph.el),
  { land: VIEW === 'map', resized: () => keepFocus() },
);
const rows = h('div', { class: 'decision-list' });
const surface =
  VIEW === 'map'
    ? h('div', { class: 'surface map' }, graph.el)
    : h('div', { class: 'surface list' }, rows, graph.el);
/** What the surface holds, but for the empty states. */
const usual = [...surface.childNodes];
const main = h(
  'main',
  { id: 'main' },
  h(
    'div',
    { class: 'toolbar' },
    title,
    overview,
    h('span', { class: 'day' }, h('label', { for: 'day' }, 'View as of'), dayPicker),
  ),
  notice,
  surface,
);

document.body.append(
  h('a', { class: 'skip', href: '#main' }, 'Skip to content'),
  bar(),
  h('div', { class: 'page' }, main, panel),
  status,
);
document.title = testing
  ? 'Decisions'
  : `${VIEW === 'map' ? 'Map first' : 'List first'} · Second mind prototype`;

/** The prototype's own controls. They are not part of the design. */
function bar() {
  const link = (/** @type {string} */ view, /** @type {string} */ words) =>
    h(
      'a',
      {
        href: `${view}.html`,
        'aria-current': VIEW === view ? 'page' : null,
        'data-view': view,
      },
      words,
    );
  const pick = (/** @type {string} */ label, /** @type {HTMLSelectElement} */ select) =>
    h('label', {}, label, ' ', select);
  const stories = h(
    'select',
    { onchange: () => open(stories.value) },
    ...Object.entries(STORIES).map(([value, words]) => h('option', { value }, words)),
  );
  stories.value = story;
  return h(
    'header',
    { class: 'bar' },
    ...(testing
      ? [h('p', {}, 'Prototype with invented data')]
      : [
          h('p', {}, h('a', { href: 'index.html' }, 'Prototype'), ' with invented data'),
          h(
            'nav',
            { 'aria-label': 'Prototypes' },
            link('map', 'Map first'),
            link('list', 'List first'),
          ),
        ]),
    // The tasks are about one story at a time, which the moderator opens by its address.
    testing ? null : pick('Story', stories),
    pick(
      'Theme',
      preference('theme', ['system', 'light', 'dark'], '(prefers-color-scheme: dark)', [
        'dark',
        'light',
      ]),
    ),
    pick(
      'Motion',
      preference('motion', ['system', 'full', 'reduce'], '(prefers-reduced-motion: reduce)', [
        'reduce',
        'full',
      ]),
    ),
    h(
      'button',
      {
        type: 'button',
        onclick: () => {
          // Every story: the next person must not meet a correction made in another one.
          // Theme and motion go too, back to what the person's own system asks for.
          for (const name of [...Object.keys(STORIES), 'theme', 'motion']) {
            sessionStorage.removeItem(keptFor(name));
          }
          open(story);
        },
      },
      'Start again',
    ),
  );
}

/**
 * Theme and motion as the product resolves them: the person's choice, else the system's,
 * written to <html> for tokens.css.
 *
 * @param {'theme' | 'motion'} name
 * @param {string[]} choices
 * @param {string} query
 * @param {[string, string]} system
 */
function preference(name, choices, query, system) {
  const key = `second-mind.${name}`;
  const media = matchMedia(query);
  const select = h('select', {}, ...choices.map((c) => h('option', { value: c }, c)));
  select.value = sessionStorage.getItem(key) ?? 'system';
  const apply = () => {
    document.documentElement.dataset[name] =
      select.value === 'system' ? system[media.matches ? 0 : 1] : select.value;
  };
  select.addEventListener('change', () => {
    sessionStorage.setItem(key, select.value);
    apply();
  });
  media.addEventListener('change', apply);
  apply();
  return select;
}

// ---- choosing ----

/** @param {string} item @param {Element} where */
function choose(item, where) {
  used.set(item, where);
  const at = item.indexOf(':');
  const [kind, id] = [item.slice(0, at), item.slice(at + 1)];
  const s = shown.selection;
  if (kind === 'decision') {
    const d = memory.decisions.find((x) => x.id === id);
    if (d) act({ type: 'decision', vault: d.vault, note: d.note, decision: d.id });
  } else if (kind === 'note') {
    act({ type: 'note', vault: memory.vault, note: id });
  } else if (kind === 'line') {
    const line = memory.lines.find((l) => idOf(l) === id);
    if (line) act(toLine(line));
  } else if (kind === 'source') {
    // A source is open for a line that cites it: the open one, else the one that holds now.
    const cites = (/** @type {ObsLine} */ l) =>
      l.sources.some((c) => memory.sourcePath(memory.vault, c.target) === id);
    // The graph draws the day shown. The panel can hold a line that is still to start.
    const starts = (/** @type {ObsLine} */ l) => standingOf(l, day(), memory.lines) !== 'later';
    const own = shown.decision?.lines ?? [];
    const line =
      shown.line && cites(shown.line) && (where === panel || starts(shown.line))
        ? shown.line
        : (shown.decision && currentOf(shown.decision, day(), memory.lines).find(cites)) ||
          own.filter((l) => cites(l) && starts(l)).pop();
    if (!line) return;
    const at = s.line === idOf(line) ? s : step(s, toLine(line));
    move(step(at, { type: 'source', source: id }), 'source');
  }
}

/** @param {ObsLine} line @returns {Action} */
function toLine(line) {
  const decision = memory.decisionOf(line) ?? shown.decision;
  return {
    type: 'line',
    vault: line.loc.vault,
    note: line.loc.note,
    line: idOf(line),
    decision: decision && nameIn(decision, line.loc, memory.decisions),
  };
}

/** @param {Action} action */
function act(action) {
  move(step(shown.selection, action, shown.decision), action.type);
}

/** @param {Selection} next @param {Action['type']} type */
function move(next, type) {
  if (sameSelection(next, shown.selection)) {
    place(focusFor(shown.selection, next, type));
    return;
  }
  history.pushState(
    null,
    '',
    selectionSearch(next, params(), shown.selection.vault) || location.pathname,
  );
  update(type);
}

addEventListener('popstate', () => update());
// The browser can bring a page back as it was left, with corrections since forgotten.
addEventListener('pageshow', (event) => {
  if (event.persisted) location.reload();
});
// The panel becomes a drawer, or stops being one, as it is: a draft, its selection, what is
// unfolded and what has focus all stay.
narrow.addEventListener('change', () => {
  const had = document.activeElement;
  drawer();
  // What the page has to say has moved, and dropped focus from its button.
  if (had instanceof HTMLElement && notice.contains(had)) had.focus();
  if (covered() && !panel.contains(document.activeElement)) readPanel();
});

/**
 * What the address asks for. A day that does not exist leaves the last good one in place.
 *
 * @param {string | null} last
 */
function addressed(last) {
  const s = readSelection(params());
  const date = s.asOf?.slice(0, 10) ?? '';
  const at = new Date(`${date}T00:00:00Z`);
  const real =
    WHEN.test(s.asOf ?? '') &&
    !Number.isNaN(Date.parse(s.asOf ?? '')) &&
    !Number.isNaN(at.getTime()) &&
    at.toISOString().slice(0, 10) === date;
  refused = s.asOf !== null && !real ? s.asOf : '';
  if (!refused) return s;
  // In this entry of the history too, so that Back and a reload show the same day.
  const kept = { ...s, asOf: last };
  history.replaceState(null, '', selectionSearch(kept, params()) || location.pathname);
  return kept;
}

/** Draws what the address says now. @param {Action['type']} [type] */
function update(type) {
  const from = shown.selection;
  const left = shown.decision;
  shown = show(addressed(from.asOf), memory);
  composing = null;
  const focus = focusFor(from, shown.selection, type, { from: left, to: shown.decision });
  const had = document.activeElement;
  const wasInPanel = panel.contains(had);
  draw(true);
  // Something else is open: read it from its top.
  const [was, is] = [from, shown.selection];
  if (
    was.decision !== is.decision ||
    was.line !== is.line ||
    was.source !== is.source ||
    was.note !== is.note
  ) {
    panel.scrollTop = 0;
  }
  // A card put in another place among the cards loses focus, and is still the one used.
  if (had instanceof HTMLElement && had !== document.activeElement && had.checkVisibility()) {
    had.focus({ preventScroll: true });
  }
  place(focus);
  // A narrow page shows the decision in place of what was there: start at its top.
  if (narrow.matches && shown.level === 'decision' && from.line === null) scrollTo(0, 0);
  // The control used is gone, as a panel button is: the panel's heading stands for it.
  // A browser takes focus from a hidden element only at its next frame.
  const now = document.activeElement;
  if (had !== document.body && (now === document.body || !now?.checkVisibility())) {
    standIn(wasInPanel || covered());
  }
  // Wherever focus came to be, it is in sight, unless an open panel was just put at its top.
  const end = document.activeElement;
  if (end && end !== document.body && end !== panelHeading() && end !== title) {
    end.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }
  announce();
}

const day = () => shown.selection.asOf?.slice(0, 10) ?? memory.today;
/** Focus for what stands in place of a control that is gone. @param {boolean} inPanel */
function standIn(inPanel) {
  // With the list gone from a narrow page, so is the row used: the card that stands for
  // the same decision, so that the next Enter does what it does beside the list.
  const card = /** @type {HTMLElement | null} */ (graph.el.querySelector('[aria-pressed="true"]'));
  if (inPanel && shown.level !== 'overview') readPanel();
  else if (shown.level === 'decision' && card) card.focus();
  else title.focus();
}
// A phone that is turned can hide the row in use, without the panel changing its place.
// The browser may have dropped focus from it by then, so the last to have it is remembered.
/** @type {Element | null} */
let holder = null;
addEventListener('focusin', (event) => {
  holder = /** @type {Element} */ (event.target);
});
const keepFocus = () => {
  const now = document.activeElement;
  const lost = now === null || now === document.body || !now.checkVisibility();
  if (lost && holder?.isConnected && !holder.checkVisibility()) standIn(false);
  const end = document.activeElement;
  if (end && end !== document.body) {
    end.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }
};
addEventListener('resize', keepFocus);

// Under a drawer the page is out of reach, and so is what is outside it: Tab goes round.
document.addEventListener('keydown', (event) => {
  if (event.key !== 'Tab' || !covered()) return;
  const all = [
    .../** @type {NodeListOf<HTMLElement>} */ (
      panel.querySelectorAll('button, a[href], select, textarea, summary')
    ),
  ].filter((el) => el.checkVisibility());
  // The first and last that Tab would reach from here: the heading can hold focus too.
  // After a press on plain text nothing in it has focus: Tab starts from its edge then.
  const at = document.activeElement;
  const here = at && panel.contains(at) ? at : null;
  const [back, on] = [Node.DOCUMENT_POSITION_PRECEDING, Node.DOCUMENT_POSITION_FOLLOWING];
  const more = all.some(
    (el) => here && here.compareDocumentPosition(el) & (event.shiftKey ? back : on),
  );
  const to = more ? undefined : event.shiftKey ? all.at(-1) : all[0];
  if (!to) return;
  event.preventDefault();
  to.focus();
});

const covered = () => narrow.matches && (shown.level === 'line' || shown.level === 'source');
const panelHeading = () => /** @type {HTMLElement | null} */ (panel.querySelector('h2'));
/** Focus on the panel's heading, with what stands above it, such as its state, in sight. */
function readPanel() {
  const own = covered() || !narrow.matches;
  if (own) panel.scrollTop = 0;
  panelHeading()?.focus({ preventScroll: own });
}

/** @param {Focus} focus */
function place(focus) {
  if (focus.to === 'panel') {
    if (focus.when === 'always' || covered()) readPanel();
  } else if (focus.to === 'item') {
    const item = `${focus.level}:${focus.id}`;
    const found = [...document.querySelectorAll(`[data-item="${CSS.escape(item)}"]`)].filter(
      (el) => el.checkVisibility() && !el.closest('[inert]'),
    );
    const last = used.get(item);
    const el = found.find((e) => last?.contains(e)) ?? found[0] ?? title;
    // It scrolls only as far as it takes to see the item, and not at all when it is in sight.
    /** @type {HTMLElement} */ (el).focus({ preventScroll: true });
    el.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }
}

/** What an earlier day changes on the page (docs/ui/DESIGN.md, section 8.1). */
const aboutDay = () =>
  `Viewing lines valid on ${dateWords(day())}. Edges are current. Writes are off.`;

function announce() {
  // The day comes first: it changes what everything after it means.
  const about = [
    refused ? `“${refused}” is not a date.` : '',
    shown.selection.asOf ? aboutDay() : '',
  ].filter(Boolean);
  status.textContent = [...about, opened()].join(' ');
}

/** What is open, in a sentence. */
function opened() {
  const { level, line, decision, selection } = shown;
  const at = line ?? (decision && currentOf(decision, day(), memory.lines).pop());
  if (shown.missing) return 'That is not in a vault you can read.';
  if (level === 'source' && selection.source) {
    return `Source open: ${memory.title(selection.source)}.`;
  }
  if (at) {
    return `${memory.words(at)} ${stateOf(at, day(), memory).word}. ${whoShort(at.author)}, ${dateWords(dayOf(at))}. Evidence shown.`;
  }
  if (selection.note) return `${memory.title(selection.note)}. Its lines are shown.`;
  return 'Overview.';
}

// ---- drawing ----

/** @param {boolean} travel */
function draw(travel) {
  // The same story and selection in the other view: that is the point of the shared state.
  for (const el of document.querySelectorAll('.bar a[data-view]')) {
    const link = /** @type {HTMLAnchorElement} */ (el);
    link.href = `${link.dataset['view']}.html${location.search}`;
  }
  const none = memory.lines.length === 0;
  // A day before anything was written shows as empty too, with the way to today above it.
  const early = !none && shown.level === 'overview' && memory.lines.every((l) => dayOf(l) > day());
  const empty = none || early;
  document.body.dataset['level'] = empty ? 'empty' : shown.level;
  const past = shown.selection.asOf !== null;

  if (shown.level === 'overview') overview.setAttribute('aria-disabled', 'true');
  else overview.removeAttribute('aria-disabled');
  const ticks = memory.ticks.filter((t) => t < memory.today);
  const value = shown.selection.asOf ?? '';
  dayPicker.replaceChildren(
    h('option', { value: '' }, 'Now'),
    ...[...new Set(value ? [...ticks, value] : ticks)]
      .sort()
      .reverse()
      .map((t) => h('option', { value: t }, dateWords(t))),
  );
  dayPicker.value = value;
  dayPicker.disabled = empty;

  const now = () =>
    h(
      'button',
      { type: 'button', onclick: () => act({ type: 'asOf', asOf: null }) },
      'Return to now',
    );
  notice.replaceChildren(
    ...(refused ? [h('p', { class: 'notice' }, `“${refused}” is not a date.`)] : []),
    ...(shown.missing ? [h('p', { class: 'notice' }, 'That is not in a vault you can read.')] : []),
    ...(past ? [h('p', { class: 'notice' }, `${aboutDay()} `, now())] : []),
  );

  if (empty) {
    surface.replaceChildren(
      h(
        'div',
        { class: 'empty' },
        h('h2', {}, early ? `No decisions by ${dateWords(day())}` : 'No decisions yet'),
        h(
          'p',
          {},
          early
            ? 'The first one was written later.'
            : 'When you or an assistant records one, it shows here with who decided it and what it rests on.',
        ),
        early
          ? now()
          : h(
              'button',
              { type: 'button', class: 'primary', onclick: () => open('after') },
              'See an example',
            ),
      ),
    );
    panel.hidden = true;
    drawer();
    return;
  }
  if (!usual.every((el) => surface.contains(el))) surface.replaceChildren(...usual);
  panel.hidden = false;

  if (VIEW === 'list') drawRows();
  // Beside the list the graph is of one decision; a note without one has nothing to draw.
  const drawn = VIEW === 'map' || shown.decision !== null;
  graph.el.hidden = !drawn;
  if (drawn) graph.draw(scene(), travel);

  panel.replaceChildren(
    ...panelContent({
      memory,
      shown,
      day: day(),
      past,
      draft: composing === null ? null : (drafts.get(composing) ?? null),
      pending: pending !== null && pending === shown.selection.line,
      choose: (item) => choose(item, panel),
      up: () => act({ type: 'up' }),
      correct: startDraft,
      append: () => void append(),
      cancel: closeDraft,
    }),
  );
  drawer();
}

/** On a narrow page an open line lies over the rest, which is out of reach then. */
function drawer() {
  const over = covered();
  for (const el of [main, ...document.querySelectorAll('.bar, .skip')]) {
    /** @type {HTMLElement} */ (el).inert = over;
  }
  // What the page has to say goes where it can be read.
  if (over) panel.prepend(notice);
  else main.insertBefore(notice, surface);
  if (over) {
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-modal', 'true');
  } else {
    panel.setAttribute('role', 'complementary');
    panel.removeAttribute('aria-modal');
  }
}

const scene = () => sceneOf(memory, shown, { others: VIEW === 'map', fresh });

/** The list: what changed first, then what nobody has confirmed, then the rest. */
function drawRows() {
  /** @param {Decision} d @returns {string | null} */
  const groupOf = (d) => {
    const [line] = currentOf(d, day(), memory.lines).slice(-1);
    if (!line) return null;
    if (d.lines.some((l) => standingOf(l, day(), memory.lines) === 'replaced')) return 'Changed';
    return stateOf(line, day(), memory).state === 'unconfirmed' ? 'Not confirmed' : 'Unchanged';
  };
  const groups = Map.groupBy(memory.decisions, groupOf);
  keyed(
    rows,
    ['Changed', 'Not confirmed', 'Unchanged'].filter((g) => groups.has(g)),
    (g) => g,
    (g) => h('section', {}, h('h2', {}, g), h('ul', { role: 'list', 'aria-label': g })),
    (el, g) =>
      keyed(
        /** @type {HTMLElement} */ (el.lastElementChild),
        groups.get(g) ?? [],
        (d) => d.id,
        () => h('li', {}, h('button', { type: 'button', class: 'decision-row' })),
        (li, d) => fillRow(/** @type {HTMLButtonElement} */ (li.firstElementChild), d),
      ),
  );
}

/** @param {HTMLButtonElement} button @param {Decision} d */
function fillRow(button, d) {
  const line = /** @type {ObsLine} */ (currentOf(d, day(), memory.lines).pop());
  const was = d.lines.filter((l) => standingOf(l, day(), memory.lines) === 'replaced').pop();
  const { state, word } = stateOf(line, day(), memory);
  button.dataset['item'] = `decision:${d.id}`;
  button.setAttribute('aria-pressed', String(shown.selection.decision === d.id));
  button.onclick = () => choose(`decision:${d.id}`, rows);
  button.replaceChildren(
    h('span', { class: `badge ${state}` }, word),
    h('span', { class: 'text' }, memory.words(line)),
    ...(was ? [h('span', { class: 'was' }, 'Was: ', h('s', {}, memory.words(was)))] : []),
    h('span', { class: 'meta' }, `${whoShort(line.author)}, ${dateWords(dayOf(line))}`),
  );
}

// ---- correcting ----

/** @param {ObsLine} line */
function startDraft(line) {
  const id = idOf(line);
  composing = id;
  if (!drafts.has(id)) drafts.set(id, { text: memory.words(line), source: '', error: null });
  draw(false);
  const field = /** @type {HTMLTextAreaElement} */ (panel.querySelector('#draft-text'));
  field.focus();
  field.select();
}

function closeDraft() {
  composing = null;
  draw(false);
  /** @type {HTMLElement | null} */ (panel.querySelector('#correct'))?.focus();
}

async function append() {
  const old = shown.line;
  const draft = composing === null ? undefined : drafts.get(composing);
  if (!old || !draft) return;
  const text = asWritten(draft);
  draft.error = problemOf(memory, old, draft);
  if (draft.error) {
    draw(false);
    /** @type {HTMLElement} */ (panel.querySelector(`#draft-${draft.error.field}`)).focus();
    return;
  }
  const c = {
    note: old.loc.note,
    replaces: idOf(old),
    text,
    source: draft.source === SAID ? null : draft.source,
    day: memory.today,
  };
  const id = await lineId(lineText(c, memory.title(c.note), memory.stamp));
  corrections.push({ ...c, id });
  sessionStorage.setItem(KEPT, JSON.stringify(corrections));
  drafts.delete(idOf(old));
  const updated = new Memory(answers, corrections);
  await updated.verifyReviews();
  memory = updated;
  fresh.clear();
  fresh.add(id);
  pending = id;
  const line = /** @type {ObsLine} */ (memory.line(c.note, id));
  act({ type: 'corrected', line: id, decision: memory.decisionOf(line)?.id ?? null });
  status.textContent = `Appended 1 line to ${memory.title(c.note)}.`;
  // The real page waits here for the index (docs/ui/DESIGN.md, section 8.4).
  setTimeout(() => {
    if (pending !== id) return;
    pending = null;
    fresh.clear();
    panel.querySelector('.badge.pending')?.remove();
    if (!graph.el.hidden) graph.draw(scene(), false);
  }, 1500);
}

addEventListener('keydown', (event) => {
  if (event.key !== 'Escape' || event.defaultPrevented) return;
  if (composing !== null) closeDraft();
  else if (shown.level !== 'overview') act({ type: 'up' });
});

draw(false);
// Opened by its address, a drawer takes focus as one that was opened here.
if (covered()) readPanel();
document.documentElement.dataset['ready'] = String(duration('--duration-slow'));
