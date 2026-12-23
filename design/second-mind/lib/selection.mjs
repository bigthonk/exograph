// @ts-check
// The selection contract of SELECTION.md, as code: what is selected, how the address
// holds it, what each action does to it, and where focus goes. Pure functions, no DOM.
// Both prototypes use this file and nothing else to change the selection.

/**
 * @typedef {object} Selection
 * @property {string | null} vault
 * @property {string | null} note
 * @property {string | null} decision The id of the decision's first line.
 * @property {string | null} line     The id of the line whose evidence is open.
 * @property {string | null} source   The path of the source open in the evidence panel.
 * @property {string | null} asOf     A day or an RFC 3339 time; null is now.
 *
 * @typedef {'overview' | 'note' | 'decision' | 'line' | 'source'} Level
 *
 * @typedef {{ type: 'decision', vault: string, note: string, decision: string }
 *   | { type: 'line', vault: string, note: string, line: string, decision: string | null }
 *   | { type: 'source', source: string }
 *   | { type: 'up' }
 *   | { type: 'overview' }
 *   | { type: 'asOf', asOf: string | null }} Action
 *
 * @typedef {{ to: 'none' }
 *   | { to: 'panel' }
 *   | { to: 'item', level: 'decision' | 'line' | 'source' | 'note', id: string }} Focus
 */

/** @type {Readonly<Selection>} */
export const NOTHING = Object.freeze({
  vault: null,
  note: null,
  decision: null,
  line: null,
  source: null,
  asOf: null,
});

/** The parameters of the Atlas address in the design spec's order, with the two new ones. */
const ORDER = ['vault', 'folder', 'note', 'decision', 'line', 'source', 'as_of', 'live'];

/**
 * A level needs the ones above it: a line without its note, or a source without the line
 * that cites it, names nothing and is dropped.
 *
 * @param {Selection} s
 * @returns {Selection}
 */
function whole(s) {
  const note = s.vault === null ? null : s.note;
  const line = note === null ? null : s.line;
  return {
    vault: s.vault,
    note,
    decision: note === null ? null : s.decision,
    line,
    source: line === null ? null : s.source,
    asOf: s.asOf,
  };
}

/** @param {URLSearchParams} params @returns {Selection} */
export function readSelection(params) {
  /** @param {string} name */
  const get = (name) => params.get(name) || null;
  return whole({
    vault: get('vault'),
    note: get('note'),
    decision: get('decision'),
    line: get('line'),
    source: get('source'),
    asOf: get('as_of'),
  });
}

/**
 * The address for `selection`, over the one the page has now. A parameter this contract
 * does not own (`live`, a filter) is kept. `folder` goes when the vault changes.
 *
 * @param {Selection} selection
 * @param {URLSearchParams} [current]
 * @returns {string} '' or '?...'
 */
export function selectionSearch(selection, current = new URLSearchParams()) {
  const s = whole(selection);
  /** @type {Record<string, string | null>} */
  const own = {
    vault: s.vault,
    note: s.note,
    decision: s.decision,
    line: s.line,
    source: s.source,
    as_of: s.asOf,
  };
  const out = new URLSearchParams();
  for (const name of ORDER) {
    const moved = name === 'folder' && (current.get('vault') || null) !== s.vault;
    const value = name in own ? own[name] : moved ? null : current.get(name);
    if (value) out.set(name, value);
  }
  for (const [name, value] of current) if (!ORDER.includes(name)) out.append(name, value);
  const text = out.toString();
  return text ? `?${text}` : '';
}

/** @param {Selection} s @returns {Level} */
export function levelOf(s) {
  if (s.source !== null) return 'source';
  if (s.line !== null) return 'line';
  if (s.decision !== null) return 'decision';
  return s.note !== null ? 'note' : 'overview';
}

const DEPTH = { overview: 0, note: 1, decision: 2, line: 3, source: 4 };

/** @param {Selection} s @returns {Selection} */
function up(s) {
  const level = levelOf(s);
  if (level === 'source') return { ...s, source: null };
  if (level === 'line') return { ...s, line: null };
  // The overview keeps the vault, the folder and the day: they are filters, not selection.
  return { ...s, note: null, decision: null };
}

/**
 * The selection after `action`. The caller writes it to the address with a new history
 * entry, or leaves the address alone when nothing changed.
 *
 * @param {Selection} s
 * @param {Action} action
 * @returns {Selection}
 */
export function step(s, action) {
  switch (action.type) {
    case 'decision':
      return {
        vault: action.vault,
        note: action.note,
        decision: action.decision,
        line: null,
        source: null,
        asOf: s.asOf,
      };
    case 'line': {
      // A line beside the decision, in the same note, keeps the decision to return to.
      const beside = s.vault === action.vault && s.note === action.note ? s.decision : null;
      return {
        vault: action.vault,
        note: action.note,
        decision: action.decision ?? beside,
        line: action.line,
        source: null,
        asOf: s.asOf,
      };
    }
    case 'source':
      return whole({ ...s, source: action.source });
    case 'up':
      return up(s);
    case 'overview':
      return { ...NOTHING, vault: s.vault, asOf: s.asOf };
    case 'asOf':
      return { ...s, asOf: action.asOf };
  }
}

/** @param {Selection} a @param {Selection} b */
export function sameSelection(a, b) {
  return selectionSearch(a) === selectionSearch(b);
}

/**
 * Where focus goes when the selection moves from `from` to `to`, by an action or by the
 * browser's Back. Going up, to the item that opened the level just left. Going down or
 * across, to the panel, which the view obeys only when the panel covers the item the
 * person used; otherwise focus stays on that item.
 *
 * @param {Selection} from
 * @param {Selection} to
 * @returns {Focus}
 */
export function focusFor(from, to) {
  const target = levelOf(to);
  if (DEPTH[target] < DEPTH[levelOf(from)]) {
    if (target === 'line') return { to: 'item', level: 'source', id: from.source ?? '' };
    if (target === 'decision' || (target === 'note' && from.line !== null)) {
      return { to: 'item', level: 'line', id: from.line ?? '' };
    }
    if (from.decision !== null) return { to: 'item', level: 'decision', id: from.decision };
    return { to: 'item', level: 'note', id: from.note ?? '' };
  }
  const moved =
    from.vault !== to.vault ||
    from.note !== to.note ||
    from.decision !== to.decision ||
    from.line !== to.line ||
    from.source !== to.source;
  return moved && target !== 'overview' ? { to: 'panel' } : { to: 'none' };
}
