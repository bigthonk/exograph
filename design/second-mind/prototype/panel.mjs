// @ts-check
// The evidence panel, the same in both prototypes: what is chosen, in plain words first
// and with its technical details last. SPEC.md, section 2, is the prose.

import { currentOf, idOf, standingOf, startOf } from '../lib/decisions.mjs';
import { dayOf, pointerTo } from '../lib/memory.mjs';
import { h } from './dom.mjs';
import { dateWords, madeBy, nameOf, stateOf, whoShort } from './words.mjs';

/**
 * @import { ObsLine } from '../../../ui/src/api/generated.ts'
 * @import { Decision } from '../lib/decisions.mjs'
 * @import { Memory } from '../lib/memory.mjs'
 * @import { Shown } from '../lib/selection.mjs'
 *
 * @typedef {{ text: string, source: string, error: string | null }} Draft `source` is a
 *   title, SAID for the person's own word, or '' until they choose.
 *
 * @typedef {object} PanelContext
 * @property {Memory} memory
 * @property {Shown} shown
 * @property {string} day
 * @property {boolean} past     The page shows an earlier day, so nothing is written.
 * @property {Draft | null} draft The open draft for the line.
 * @property {boolean} pending  The line was just written.
 * @property {(item: string) => void} choose
 * @property {() => void} up
 * @property {(line: ObsLine) => void} correct
 * @property {() => void} append
 * @property {() => void} cancel
 */

/** The longest line the server takes (docs/ui/DESIGN.md, section 8.4). */
const LONGEST = 2000;

/**
 * How far a draft is over the limit, in characters rather than UTF-16 units. The limit
 * counts the pointer at the line it replaces.
 *
 * @param {Memory} memory @param {ObsLine} old @param {string} words
 */
export const excess = (memory, old, words) =>
  [...words, ...pointerTo(memory.title(old.loc.note), idOf(old))].length - LONGEST;

/** The words as the line will hold them. @param {Draft} draft */
export const asWritten = (draft) => draft.text.trim().replace(/\s+/g, ' ');

/** The `source` of a draft the person states on their own word. */
export const SAID = '\u0000said';

/** @param {PanelContext} c @returns {HTMLElement[]} */
export function panelContent(c) {
  const { level, decision, line, selection } = c.shown;
  if (level === 'source' && line && selection.source) return sourceView(c, selection.source);
  if (line) return lineView(c, line);
  if (decision) return decisionView(c, decision);
  if (selection.note) return noteView(c, selection.note);
  return [
    heading('Nothing chosen'),
    h('p', {}, 'Choose a decision to see who made it, what it cites and how it changed.'),
  ];
}

/** @param {string} text @param {string} [eyebrow] */
const heading = (text, eyebrow) =>
  h(
    'h2',
    { tabindex: '-1', id: 'panel-heading' },
    eyebrow ? h('span', { class: 'sr-only' }, `${eyebrow}: `) : null,
    text,
  );

/** @param {PanelContext} c @param {string} words */
const back = (c, words) =>
  h(
    'button',
    { type: 'button', class: 'back', onclick: c.up },
    h('span', { 'aria-hidden': 'true' }, '←'),
    ` ${words}`,
  );

/** @param {string} title @param {...(Node | string | null | false)} children */
const section = (title, ...children) => h('section', {}, h('h3', {}, title), ...children);

/** A line as a button that opens its evidence. @param {PanelContext} c @param {ObsLine} line */
function lineButton(c, line) {
  const { state, word } = stateOf(line, c.day, c.memory);
  return h(
    'button',
    {
      type: 'button',
      class: 'row',
      'data-item': `line:${idOf(line)}`,
      onclick: () => c.choose(`line:${idOf(line)}`),
    },
    h('span', { class: `badge ${state}` }, word),
    h('span', { class: 'text' }, c.memory.words(line)),
    h('span', { class: 'meta' }, `${whoShort(line.author)}, ${dateWords(dayOf(line))}`),
  );
}

/** @param {readonly HTMLElement[]} items @param {'ul' | 'ol'} [tag] */
const list = (items, tag = 'ul') =>
  h(tag, { class: 'rows', role: 'list' }, ...items.map((i) => h('li', {}, i)));

/** @param {PanelContext} c @param {Decision} d */
function decisionView(c, d) {
  const { memory, day } = c;
  const current = currentOf(d, day, memory.lines);
  const [line] = current.slice(-1);
  const started = d.lines.filter((l) => dayOf(l) <= day);
  const beside = memory.beside(d).filter((l) => dayOf(l) <= day);
  const dependents = memory.dependents(d.note);
  if (!line) {
    return [
      heading('Nothing decided on this day'),
      h(
        'p',
        {},
        `The first line of this decision holds from ${dateWords(dayOf(/** @type {ObsLine} */ (d.lines[0])))}.`,
      ),
    ];
  }
  const replaced = started.filter((l) => standingOf(l, day, memory.lines) === 'replaced');
  const was = replaced[replaced.length - 1];
  return [
    badges(c, line),
    heading(memory.words(line), 'Decision'),
    h('p', { class: 'lead' }, madeBy(line, dayOf(line))),
    was
      ? h(
          'p',
          {},
          `It replaced “${memory.words(was)}”, from ${nameOf(was.author.actor)} on ${dateWords(dayOf(was))}.`,
        )
      : null,
    current.length > 1
      ? h('p', {}, `${current.length} lines hold at once: neither replaced the other.`)
      : null,
    section(
      started.length > 1 ? 'How it changed' : 'Its evidence',
      list(
        started.map((l) => lineButton(c, l)),
        'ol',
      ),
    ),
    beside.length > 0
      ? section(
          'Also in this note',
          list(beside.map((l) => lineButton(c, l))),
          h('p', { class: 'hint' }, 'Nothing here says that these lines explain the decision.'),
        )
      : null,
    dependents.length > 0
      ? section(
          'Depends on this',
          list(
            dependents.map((note) => {
              const own = memory.decisions.find((x) => x.note === note);
              const item = own ? `decision:${own.id}` : `note:${note}`;
              return h(
                'button',
                { type: 'button', class: 'row', 'data-item': item, onclick: () => c.choose(item) },
                h('span', { class: 'text' }, memory.title(note)),
              );
            }),
          ),
        )
      : null,
  ].filter((el) => el !== null);
}

/** @param {PanelContext} c @param {ObsLine} line */
function badges(c, line) {
  const { state, word } = stateOf(line, c.day, c.memory);
  return h(
    'p',
    { class: 'badges' },
    h('span', { class: `badge ${state}` }, word),
    c.pending ? h('span', { class: 'badge pending' }, 'Added, indexing…') : null,
  );
}

/** @param {PanelContext} c @param {string} note */
function noteView(c, note) {
  const { memory, day } = c;
  const lines = memory.lines.filter((l) => l.loc.note === note && dayOf(l) <= day);
  return [
    heading(memory.title(note), 'Note'),
    h('p', {}, 'No line of this note is recorded as a decision.'),
    section('Lines', list(lines.map((l) => lineButton(c, l)))),
  ];
}

/** @param {PanelContext} c @param {ObsLine} line */
function lineView(c, line) {
  const { memory, day, shown } = c;
  const standing = standingOf(line, day, memory.lines);
  const by = (line.superseded_by ?? [])
    .map((loc) => memory.line(loc.note, loc.line_id ?? ''))
    .filter((l) => l !== undefined)
    .filter((l) => dayOf(l) <= day);
  const replaces = line.pointers
    .filter((p) => p.type === 'supersedes')
    .map((p) => memory.line(line.loc.note, p.line_id))
    .filter((l) => l !== undefined);
  const served = memory.shownBefore(line);
  const { state } = stateOf(line, day, memory);
  const action = line.provenance === 'stated' || line.provenance === null ? 'Correct' : 'Supersede';
  const blocked = c.past
    ? 'Writes are off while the page shows a past day. Return to now to write.'
    : standing === 'replaced'
      ? 'This line is already replaced. Open the line that replaced it to correct it.'
      : null;
  const parts = [
    back(c, shown.decision ? 'Back to the decision' : 'Back to the note'),
    badges(c, line),
    heading(memory.words(line), 'Line'),
    h('p', { class: 'lead' }, madeBy(line, dayOf(line))),
    state === 'unconfirmed' ? h('p', {}, 'No person has confirmed it.') : null,
    notYet(line, standing),
    by.length > 0 ? section('Replaced by', list(by.map((l) => lineButton(c, l)))) : null,
    replaces.length > 0 ? section('Replaces', list(replaces.map((l) => lineButton(c, l)))) : null,
    section('What it cites', ...cites(c, line)),
    section(
      'Shown to the writer before',
      served.length > 0
        ? h('ul', { class: 'plain' }, ...served.map((path) => h('li', {}, memory.title(path))))
        : h('p', {}, 'Nothing you can read is recorded.'),
      served.length > 0
        ? h('p', { class: 'hint' }, 'Being shown something is not citing it.')
        : null,
    ),
  ];
  if (c.draft) parts.push(composer(c, c.draft, action));
  else {
    parts.push(
      h(
        'div',
        { class: 'actions' },
        h(
          'button',
          {
            type: 'button',
            class: 'primary',
            id: 'correct',
            'aria-disabled': blocked ? 'true' : null,
            'aria-describedby': blocked ? 'blocked' : null,
            onclick: () => {
              if (!blocked) c.correct(line);
            },
          },
          action,
        ),
        blocked ? h('p', { class: 'hint', id: 'blocked' }, blocked) : null,
      ),
    );
  }
  parts.push(details(line));
  return parts.filter((el) => el !== null);
}

/** @param {PanelContext} c @param {ObsLine} line @returns {HTMLElement[]} */
function cites(c, line) {
  const out = line.sources.map((cite) => {
    const path = cite.resolved ? c.memory.sourcePath(c.memory.vault, cite.target) : undefined;
    if (!path) {
      return h(
        'p',
        { class: 'gone' },
        h('span', { class: 'text' }, cite.target),
        h('span', { class: 'meta' }, 'This source is not available'),
      );
    }
    return h(
      'button',
      {
        type: 'button',
        class: 'row source',
        'data-item': `source:${path}`,
        onclick: () => c.choose(`source:${path}`),
      },
      h('span', { class: 'text' }, cite.target),
      h('span', { class: 'meta' }, 'Open the source'),
    );
  });
  if (line.unsourced !== undefined) {
    out.push(h('p', {}, `No source: ${nameOf(line.author.actor)} stated it on their own word.`));
  }
  return out.length > 0 ? out : [h('p', {}, 'Nothing.')];
}

/** @param {ObsLine} line @param {string} standing */
function notYet(line, standing) {
  if (standing !== 'later') return null;
  return h(
    'p',
    { class: 'notice' },
    `The line starts on ${dateWords(startOf(line))}, after the day shown.`,
  );
}

/** @param {PanelContext} c @param {string} path */
function sourceView(c, path) {
  const text = c.memory.answers.sources[path]?.text ?? '';
  const body = text.replace(/^---\n[\s\S]*?\n---\n/, '').replace(/^# .*\n+/, '');
  const line = /** @type {ObsLine} */ (c.shown.line);
  return [
    back(c, 'Back to the line'),
    heading(c.memory.title(path), 'Source'),
    h('p', { class: 'meta' }, `Cited by “${c.memory.words(line)}”`),
    ...[notYet(line, standingOf(line, c.day, c.memory.lines)) ?? []].flat(),
    h(
      'blockquote',
      {},
      ...body
        .trim()
        .split(/\n\n+/)
        .map((p) => h('p', {}, p)),
    ),
    h('p', { class: 'hint' }, 'The source as it is stored, word for word.'),
  ];
}

/** @param {PanelContext} c @param {Draft} draft @param {string} action */
function composer(c, draft, action) {
  const form = h('form', { class: 'composer', novalidate: true });
  const error = draft.error;
  const over = c.shown.line ? excess(c.memory, c.shown.line, asWritten(draft)) : 0;
  const text = h(
    'textarea',
    {
      id: 'draft-text',
      rows: '2',
      'aria-invalid': error === 'text' ? 'true' : null,
      'aria-describedby': error === 'text' ? 'draft-error' : null,
      oninput: () => {
        draft.text = text.value;
      },
    },
    draft.text,
  );
  const source = h(
    'select',
    {
      id: 'draft-source',
      'aria-invalid': error === 'source' ? 'true' : null,
      'aria-describedby': error === 'source' ? 'draft-error' : null,
      onchange: () => {
        draft.source = source.value;
      },
    },
    h('option', { value: '' }, 'Choose…'),
    ...c.memory.sources.map((s) => h('option', { value: s.title }, s.title)),
    h('option', { value: SAID }, 'I am stating it myself'),
  );
  source.value = draft.source;
  form.append(
    h('h3', {}, action === 'Correct' ? 'Correct this line' : 'Supersede this line'),
    h('label', { for: 'draft-text' }, 'What holds now'),
    text,
    h('label', { for: 'draft-source' }, 'What it rests on'),
    source,
    error
      ? h(
          'p',
          { class: 'error', role: 'alert', id: 'draft-error' },
          error === 'text' && over > 0
            ? `Shorten it by ${over.toLocaleString('en')} ${over === 1 ? 'character' : 'characters'}.`
            : error === 'text'
              ? 'Write what holds now. It has to differ from this line.'
              : 'Choose a source, or say that you state it yourself.',
        )
      : '',
    h('p', { class: 'hint' }, 'The old line stays in the note and is marked as replaced.'),
    h(
      'div',
      { class: 'actions' },
      h('button', { type: 'submit', class: 'primary' }, 'Append'),
      h('button', { type: 'button', onclick: c.cancel }, 'Cancel'),
    ),
  );
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    c.append();
  });
  form.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      c.append();
    }
  });
  return form;
}

/** @param {ObsLine} line */
function details(line) {
  /** @type {[string, string][]} */
  const rows = [
    ['Line', idOf(line)],
    ['Note', `${line.loc.vault}/${line.loc.note}`],
    ['Provenance', line.provenance ?? 'no tag'],
    ['Holds from', dayOf(line)],
    ['Recorded', line.written ?? 'not recorded'],
    ['Written by', line.author.chain.join(' → ')],
    ['Author id', line.author.id],
    ['Write', line.write_id ?? 'not recorded'],
  ];
  return h(
    'details',
    {},
    h('summary', {}, 'Technical details'),
    h('dl', {}, ...rows.flatMap(([k, v]) => [h('dt', {}, k), h('dd', {}, v)])),
  );
}
