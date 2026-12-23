// @ts-check
// The selection contract of SELECTION.md, as code: how the address holds a selection, what
// part of it the loaded data can show, what each action does to it, and where focus goes.
// Pure functions, no DOM. Both prototypes change the selection through this file alone.

import { idOf, sameDecision, sameLine } from './decisions.mjs';

/**
 * @import { ObsLine } from '../../../ui/src/api/generated.ts'
 * @import { Decision } from './decisions.mjs'
 *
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
 * @typedef {object} Loaded What the page has read, to show a selection from.
 * @property {readonly string[]} vaults The vaults the person can read, empty ones too.
 * @property {(vault: string | null, note: string) => { vault: string, note: string }[]} findNotes
 *   The notes at that path, in every vault when none is given.
 * @property {readonly ObsLine[]} lines
 * @property {readonly Decision[]} decisions
 * @property {(vault: string, cited: string) => string | undefined} sourcePath
 *   The path of the source a citation names, by its title or its path.
 *
 * @typedef {object} Shown
 * @property {Selection} selection The part of the address the page can show.
 * @property {Level} level         Its level.
 * @property {boolean} missing     The address names a note, decision or line that is not here.
 * @property {{ vault: string, note: string }[]} [several] The address names no vault and fits
 *   these notes. The page asks which is meant.
 * @property {Decision | null} decision
 * @property {ObsLine | null} line
 *
 * @typedef {{ type: 'decision', vault: string, note: string, decision: string }
 *   | { type: 'note', vault: string, note: string }
 *   | { type: 'line', vault: string, note: string, line: string, decision: string | null }
 *   | { type: 'source', source: string }
 *   | { type: 'up' }
 *   | { type: 'overview' }
 *   | { type: 'asOf', asOf: string | null }
 *   | { type: 'corrected', line: string, decision: string | null }} Action
 *
 * @typedef {{ to: 'stay' }
 *   | { to: 'panel', when: 'covering' | 'always' }
 *   | { to: 'item', level: 'note' | 'decision' | 'line' | 'source', id: string,
 *       vault: string | null, note: string }} Focus
 *   `vault` and `note` tell apart two items with one id. A decision's is the note it began in.
 *
 * @typedef {{ from: Decision | null, to: Decision | null }} Decided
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

/** The Atlas's parameters in the design spec's order, with the two new ones. */
const ORDER = ['vault', 'folder', 'note', 'decision', 'line', 'source', 'as_of', 'live'];

/**
 * The address as written, each field by itself, as the Atlas reads it today. Whether it
 * names something the page can show is a separate question: `show`.
 *
 * @param {URLSearchParams} params
 * @returns {Selection}
 */
export function readSelection(params) {
  /** @param {string} name */
  const get = (name) => params.get(name) || null;
  return {
    vault: get('vault'),
    note: get('note'),
    decision: get('decision'),
    line: get('line'),
    source: get('source'),
    asOf: get('as_of'),
  };
}

/**
 * The address for `selection`, over the one the page has now. `live` and `folder` are the
 * Atlas's and are kept, `folder` only while the vault stays. So is a parameter that
 * neither names, such as a filter.
 *
 * @param {Selection} s
 * @param {URLSearchParams} [current]
 * @param {string | null} [vault] The vault the page shows now. An address may leave it out,
 *   so a page that knows it passes it.
 * @returns {string} '' or '?...'
 */
export function selectionSearch(
  s,
  current = new URLSearchParams(),
  vault = current.get('vault') || null,
) {
  // The vault in the address can be one the page does not show; its folder goes with it.
  const named = current.get('vault');
  /** @type {Record<string, string | null>} */
  const values = {
    vault: s.vault,
    folder: vault === s.vault && (!named || named === vault) ? current.get('folder') : null,
    note: s.note,
    decision: s.decision,
    line: s.line,
    source: s.source,
    as_of: s.asOf,
    live: current.get('live') === '1' ? '1' : null,
  };
  const out = new URLSearchParams();
  for (const name of ORDER) {
    const value = values[name];
    if (value) out.set(name, value);
  }
  for (const [name, value] of current) if (!ORDER.includes(name)) out.append(name, value);
  const text = out.toString();
  return text ? `?${text}` : '';
}

/**
 * The address once the person has said which of `several` vaults is meant: as it was, with
 * that vault. It is not an action of `step`, which starts from what the page shows and so
 * would lose the line and the source that the address names.
 *
 * @param {string} vault
 * @param {URLSearchParams} current
 */
export const searchInVault = (vault, current) =>
  selectionSearch({ ...readSelection(current), vault }, current, vault);

/** The deepest thing chosen, in a selection `show` has checked. @param {Selection} s @returns {Level} */
export function levelOf(s) {
  if (s.source !== null) return 'source';
  if (s.line !== null) return 'line';
  if (s.decision !== null) return 'decision';
  return s.note !== null ? 'note' : 'overview';
}

/**
 * The decisions with a line in a note: a correction can be in another than the first line.
 *
 * @param {{ vault: string, note: string }} at
 * @param {readonly Decision[]} decisions
 */
const decisionsIn = (at, decisions) =>
  decisions.filter((d) => d.lines.some((l) => l.loc.vault === at.vault && l.loc.note === at.note));

/**
 * What an id means in a note: the decision with that first line there, else those in the
 * note that began elsewhere from a line with that id.
 *
 * @param {string} id @param {string} note @param {readonly Decision[]} inNote
 */
function namedBy(id, note, inNote) {
  const here = inNote.filter((d) => d.firsts.some((f) => f.id === id && f.note === note));
  return here.length ? here : inNote.filter((d) => d.firsts.some((f) => f.id === id));
}

/**
 * The id that names `decision` in an address whose note is `at`, beside a line there. It is
 * the decision's own id, unless that leads to another decision from this note. A view that
 * offers a line beside a decision passes this id with the choice.
 *
 * @param {Decision} decision
 * @param {{ vault: string, note: string }} at
 * @param {readonly Decision[]} decisions
 * @returns {string}
 */
export function nameIn(decision, at, decisions) {
  const inNote = decisionsIn(at, decisions);
  const ids = [decision.id, ...decision.firsts.map((f) => f.id)];
  const only = ids.find((id) => {
    const [first, second] = namedBy(id, at.note, inNote);
    return first !== undefined && !second && sameDecision(first, decision);
  });
  return only ?? decision.id;
}

/**
 * The part of an address the loaded data can show. The page draws this, and every action
 * starts from it. The address itself is left as it is until the next action.
 *
 * @param {Selection} s
 * @param {Loaded} data
 * @returns {Shown}
 */
export function show(s, data) {
  const top = { ...NOTHING, vault: s.vault, asOf: s.asOf };
  if (s.vault !== null && !data.vaults.includes(s.vault)) {
    const every = { ...top, vault: null };
    return { selection: every, level: 'overview', missing: true, decision: null, line: null };
  }
  if (s.note === null) {
    const missing = s.line !== null || s.decision !== null;
    return { selection: top, level: 'overview', missing, decision: null, line: null };
  }
  const found = data.findNotes(s.vault, s.note).filter((n) => data.vaults.includes(n.vault));
  const [at] = found;
  if (!at) return { selection: top, level: 'overview', missing: true, decision: null, line: null };
  if (found.length > 1) {
    return {
      selection: top,
      level: 'overview',
      missing: false,
      several: found,
      decision: null,
      line: null,
    };
  }

  const inNote = decisionsIn(at, data.decisions);
  const naming = s.decision === null ? [] : namedBy(s.decision, at.note, inNote);
  // An id that means two decisions here means neither: the note lists both.
  const named = naming.length === 1 ? naming[0] : undefined;
  const line =
    data.lines.find(
      (l) => l.loc.vault === at.vault && l.loc.note === at.note && idOf(l) === s.line,
    ) ?? null;
  // A line's own decision; else the one named, for a line beside it; else the only one the
  // note holds, so an address with just `note` opens on it.
  const own = data.decisions.find((d) => line && d.lines.some((l) => sameLine(l, line)));
  const decision = own ?? named ?? (inNote.length === 1 ? (inNote[0] ?? null) : null);
  if (s.decision !== null && naming.length === 0 && !line) {
    return { selection: top, level: 'overview', missing: true, decision: null, line: null };
  }
  const cited = line?.sources.some(
    (c) => c.resolved && data.sourcePath(at.vault, c.target) === s.source,
  );
  const id = line && decision ? nameIn(decision, at, data.decisions) : (decision?.id ?? null);
  /** @type {Selection} */
  const selection = {
    vault: at.vault,
    // Its id is that of a line in the note it began in, so the two go together.
    note: line || !decision ? at.note : decision.note,
    decision: id,
    line: line ? s.line : null,
    source: cited ? s.source : null,
    asOf: s.asOf,
  };
  const missing = (s.line !== null && !line) || (s.decision !== null && naming.length === 0);
  return { selection, level: levelOf(selection), missing, decision, line };
}

/**
 * The selection after `action`, from what the page shows. The caller gives it a new
 * history entry, unless nothing changed.
 *
 * @param {Selection} s
 * @param {Action} action
 * @param {Decision | null} [decision] The decision shown. Going up to it uses the note it
 *   began in, which is not the line's own when a correction was written in another.
 * @returns {Selection}
 */
export function step(s, action, decision = null) {
  const top = { ...NOTHING, vault: s.vault, asOf: s.asOf };
  switch (action.type) {
    case 'note':
      return { ...top, vault: action.vault, note: action.note };
    case 'decision':
      return { ...top, vault: action.vault, note: action.note, decision: action.decision };
    case 'line': {
      // A line beside the decision, in the same note, keeps the decision to return to.
      const beside = s.vault === action.vault && s.note === action.note ? s.decision : null;
      return {
        ...top,
        vault: action.vault,
        note: action.note,
        decision: action.decision ?? beside,
        line: action.line,
      };
    }
    case 'source':
      return s.line === null ? s : { ...s, source: action.source };
    case 'corrected':
      return { ...s, decision: action.decision, line: action.line, source: null };
    case 'up':
      if (s.source !== null) return { ...s, source: null };
      if (s.line !== null) {
        return {
          ...s,
          note: decision?.note ?? s.note,
          decision: decision?.id ?? s.decision,
          line: null,
        };
      }
      return top;
    case 'overview':
      // The vault, the folder and the day are filters, not selection: they stay.
      return top;
    case 'asOf':
      return { ...s, asOf: action.asOf };
  }
}

/** @param {Selection} a @param {Selection} b */
export function sameSelection(a, b) {
  return selectionSearch(a) === selectionSearch(b);
}

/**
 * Whether `to` is on the way up from `from`. A decision is the same one from either note, and
 * two that share an id are told apart by the note each began in.
 *
 * @param {Selection} from
 * @param {Selection} to
 * @param {Decided} decided
 */
function isAbove(from, to, decided) {
  if (levelOf(from) === 'overview') return false;
  switch (levelOf(to)) {
    case 'overview':
      // An overview of one vault is not above what was open in another.
      return to.vault === null || from.vault === to.vault;
    case 'note':
      // A line of a decision, or beside one, has that decision above it.
      return (
        from.line !== null &&
        from.decision === null &&
        from.vault === to.vault &&
        from.note === to.note
      );
    case 'decision':
      if (from.line === null || from.vault !== to.vault) return false;
      return decided.from && decided.to
        ? sameDecision(decided.from, decided.to)
        : from.note === to.note && from.decision === to.decision;
    case 'line':
      return sameSelection({ ...from, source: null, asOf: to.asOf }, to) && from.source !== null;
    case 'source':
      return false;
  }
}

/**
 * Where focus goes when what the page shows moves from `from` to `to`, by an action or by
 * the browser's Back. Up: to the item that opened the level just left. Down or across: to
 * the panel's heading, but only when the panel covers the item the person used; beside
 * it, focus stays on the item. Choosing what is already chosen is the way into the panel.
 * After a correction the controls used are gone, so the panel's heading takes focus too.
 *
 * @param {Selection} from
 * @param {Selection} to
 * @param {Action['type']} [action] Absent for the browser's Back and Forward.
 * @param {Decided} [decided] The decisions shown at each, as `show` gives them. Without them
 *   a decision opened from another note is not known to be the same.
 * @returns {Focus}
 */
export function focusFor(from, to, action, decided = { from: null, to: null }) {
  if (action === 'corrected') return { to: 'panel', when: 'always' };
  // Choosing something is never the way back, even when it closes what was open below it.
  const chose = action && ['note', 'decision', 'line', 'source'].includes(action);
  if (!chose && isAbove(from, to, decided)) {
    const level = levelOf(to);
    const { vault } = from;
    const note = from.note ?? '';
    if (level === 'line') {
      return { to: 'item', level: 'source', id: from.source ?? '', vault, note };
    }
    if (level !== 'overview') {
      return { to: 'item', level: 'line', id: from.line ?? '', vault, note };
    }
    if (from.decision === null) return { to: 'item', level: 'note', id: note, vault, note };
    const at = decided.from ?? { id: from.decision, note };
    return { to: 'item', level: 'decision', id: at.id, vault, note: at.note };
  }
  if (sameSelection(from, { ...to, asOf: from.asOf })) {
    return chose ? { to: 'panel', when: 'always' } : { to: 'stay' };
  }
  return levelOf(to) === 'overview' ? { to: 'stay' } : { to: 'panel', when: 'covering' };
}
