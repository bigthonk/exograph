// @ts-check
// What the two prototypes mean by "a decision", worked out from the lines `read` returns
// at `detailed`. Pure functions, no DOM. SELECTION.md, section 2, is the prose.
//
// `read` takes no `as_of` for a note, so a view always has a note's lines whole and works
// out itself how they stood on a day. "Now" is today's date, passed in like any other.

/**
 * @import { NoteLoc, ObsLine } from '../../../ui/src/api/generated.ts'
 *
 * @typedef {object} Decision
 * @property {string} id       The line id of its first line. A correction never changes it;
 *   being made one with another decision can, and `firsts` still holds the old one.
 * @property {{ note: string, id: string }[]} firsts The ids of every decision it began from: more than one when
 *   a line replaced two decisions and so made them one. `id` is the first of them.
 * @property {string} vault
 * @property {string} note     The note of its first line. A later line can be in another.
 * @property {ObsLine[]} lines What was replaced before what replaced it.
 *
 * @typedef {'current' | 'replaced' | 'ended' | 'later'} Standing
 * @typedef {'stated' | 'unconfirmed' | 'confirmed' | 'untagged'} Support
 */

/** The line's id. A line `read` returns always has one. @param {ObsLine} line */
export const idOf = (line) => line.loc.line_id ?? '';

/**
 * The day a line starts to hold. A line the server gives no range has always held, as in
 * the Atlas (`holdsOn` of ui/src/provenance/model.ts).
 *
 * @param {ObsLine} line
 */
export const startOf = (line) => line.valid?.from ?? '';

/** @param {Pick<NoteLoc, 'vault' | 'note' | 'line_id'>} loc */
const keyOf = (loc) => JSON.stringify([loc.vault, loc.note, loc.line_id]);

/** Whether two answers hold the same line. @param {ObsLine} a @param {ObsLine} b */
export const sameLine = (a, b) => keyOf(a.loc) === keyOf(b.loc);

/** Whether two answers hold the same decision. @param {Decision} a @param {Decision} b */
export const sameDecision = (a, b) => a.vault === b.vault && a.note === b.note && a.id === b.id;

/**
 * The decisions among `lines`, which are whole notes in file order: every set of lines
 * joined by `superseded_by` that began from a line of the category `decision`. What
 * replaced what gives the order, never the dates: a correction may carry an earlier one.
 *
 * @param {readonly ObsLine[]} lines
 * @returns {Decision[]}
 */
export function decisionsOf(lines) {
  const byKey = new Map(lines.map((line) => [keyOf(line.loc), line]));
  /** @type {Map<ObsLine, ObsLine[]>} The loaded lines that replace each line. */
  const next = new Map();
  /** @type {Map<ObsLine, ObsLine[]>} The loaded lines each line replaces. */
  const previous = new Map(lines.map((line) => [line, []]));
  for (const line of lines) {
    const by = (line.superseded_by ?? []).flatMap((loc) => byKey.get(keyOf(loc)) ?? []);
    next.set(line, by);
    for (const other of by) previous.get(other)?.push(line);
  }
  // Only what came of a decision is part of one: a reason replaced along with one is not,
  // and does not join two decisions either.
  const roots = lines.filter((l) => previous.get(l)?.length === 0 && l.category === 'decision');
  const part = new Set(roots);
  for (const member of part) for (const other of next.get(member) ?? []) part.add(other);
  /** @type {Set<ObsLine>} */
  const seen = new Set();
  /** @type {Decision[]} */
  const out = [];
  for (const line of lines) {
    if (seen.has(line) || !part.has(line)) continue;
    const members = new Set([line]);
    for (const member of members) {
      for (const other of [...(next.get(member) ?? []), ...(previous.get(member) ?? [])]) {
        if (part.has(other)) members.add(other);
      }
    }
    for (const member of members) seen.add(member);
    // By note path, then file order, so the order the notes were loaded in does not show.
    const inFile = lines
      .filter((l) => members.has(l))
      .sort((a, b) => (a.loc.note < b.loc.note ? -1 : a.loc.note > b.loc.note ? 1 : 0));
    const firsts = inFile.filter((l) => roots.includes(l));
    const [first] = firsts;
    if (!first) continue;
    // Kahn's order. There is no cycle to meet: a line's id is a hash of its text, which
    // holds the ids of the lines it replaces.
    /** @type {ObsLine[]} */
    const ordered = [];
    while (ordered.length < members.size) {
      const ready = inFile.find(
        (l) =>
          !ordered.includes(l) &&
          (previous.get(l) ?? []).every((p) => !members.has(p) || ordered.includes(p)),
      );
      if (!ready) break;
      ordered.push(ready);
    }
    out.push({
      id: idOf(first),
      firsts: firsts.map((l) => ({ note: l.loc.note, id: idOf(l) })),
      vault: first.loc.vault,
      note: first.loc.note,
      lines: ordered,
    });
  }
  return out;
}

/**
 * Where a line stands on `day`: replaced by a line that had started by then, not started yet,
 * past its end, or current.
 *
 * @param {ObsLine} line
 * @param {string} day YYYY-MM-DD, as the server resolved it; today's date for a view of now.
 * @param {readonly ObsLine[]} lines The loaded lines, to date the replacements.
 * @returns {Standing}
 */
export function standingOf(line, day, lines) {
  const end = line.valid?.to;
  const over = end !== undefined && end <= day;
  const replaced = (line.superseded_by ?? []).some((by) => {
    const other = lines.find((l) => keyOf(l.loc) === keyOf(by));
    // One in a note still to be loaded has no date here. The server ends a line where its
    // first replacement starts, unless the line gives its own end, so that end tells.
    return other ? startOf(other) <= day : end === undefined || over;
  });
  // Before its start too: a line replaced by an earlier-dated one will never hold.
  if (replaced) return 'replaced';
  if (startOf(line) > day) return 'later';
  return over ? 'ended' : 'current';
}

/**
 * How far a line can be relied on. Only a person's endorsement confirms an agent's
 * inference, from the day that endorsement holds: another agent repeating it does not.
 *
 * @param {ObsLine} line
 * @param {string} day
 * @param {readonly ObsLine[]} lines
 * @param {readonly {path: string, title: string}[]} notes The vault's notes, for resolving names.
 * @param {(review: ObsLine) => string | undefined} raw The review as written in the note.
 * @returns {Support}
 */
export function supportOf(line, day, lines, notes, raw) {
  if (line.provenance === null) return 'untagged';
  if (line.provenance === 'stated') return 'stated';
  // A path takes precedence over a title, even when both notes contain the same line.
  /** @param {string} target */
  function pointsHere(target) {
    const name = target.trim().replace(/^\.\//, '').replace(/^\//, '');
    const path = notes.find((n) => n.path === name) ?? notes.find((n) => n.path === name + '.md');
    if (path) return path.path === line.loc.note;
    const titled = notes.filter((n) => n.title === name);
    return titled.length === 1 && titled[0]?.path === line.loc.note;
  }
  const endorsed = lines.some(
    (other) =>
      other.category === 'endorsed' &&
      other.author.kind === 'human' &&
      other.provenance === 'stated' &&
      !other.cut &&
      !other.loc.cut &&
      !other.valid?.cut &&
      !other.author.cut &&
      standingOf(other, day, lines) === 'current' &&
      other.loc.vault === line.loc.vault &&
      other.pointers.some(
        (p) =>
          p.type === 'endorses' &&
          p.resolved &&
          !p.cut &&
          p.line_id === idOf(line) &&
          pointsHere(p.target),
      ) &&
      isEndorsement(raw(other), other.pointers),
  );
  return endorsed ? 'confirmed' : 'unconfirmed';
}

/** @param {RegExpExecArray} match */
function realDates(match) {
  return match.slice(1).every((date) => {
    if (!date) return true;
    const day = (date + '-01-01').slice(0, 10);
    const time = Date.parse(day);
    return Number.isFinite(time) && new Date(time).toISOString().startsWith(day);
  });
}

/** Review also writes a dismissal as [endorsed]. As in parseLine and endorsement.py,
 * find the tokens on a mask and remove them only after all boundaries are known.
 * @param {string | undefined} raw @param {ObsLine['pointers']} pointers */
function isEndorsement(raw, pointers) {
  if (!raw || raw.includes('\uFFFD') || !/^\s*- \[endorsed\] /.test(raw)) return false;
  const text = raw.replace(/^\s*- \[endorsed\] /, '');
  // String offsets in matchAll refer to UTF-16 code units.
  const mask = text.split('');
  const words = text.split('');
  /** @type {{ start: number, end: number, title: string, line: string }[]} */
  const targets = [];
  for (const m of text.matchAll(/(?<![\p{L}\p{N}])code:\/\/(\S+)@[0-9a-f]{7,64}(?![0-9a-f])/gu)) {
    if (m[1].split('#')[0].split('/').every(Boolean)) mask.fill(' ', m.index, m.index + m[0].length);
  }
  for (const m of text.matchAll(/\[\[([^\[\]]+)\]\]/g)) {
    let start = m.index;
    let end = start + m[0].length;
    const target = m[1].split('|')[0].trim();
    if (!target || mask.slice(start, end).join('') !== m[0]) continue;
    if (/(?<![\p{L}\p{N}_])src:$/u.test(text.slice(0, start))) {
      start -= 4;
      const at = /^ (?:@m\d+\b|@(\d{4}(?:-\d{2}){0,2})\b|p\.\d+\b)/.exec(text.slice(end));
      if (at && realDates(at)) end += at[0].length;
      words.fill('', start, end);
    } else {
      const hash = target.lastIndexOf('#^');
      if (hash >= 0 && /^[0-9a-f]{12}$/.test(target.slice(hash + 2))) {
        targets.push({ start, end, title: target.slice(0, hash).trim(), line: target.slice(hash + 2) });
      }
    }
    mask.fill(' ', start, end);
  }

  const masked = mask.join('');
  for (const pattern of [
    /@effective(?::(\d{4}(?:-\d{2}){0,2})\b|\[(\d{4}(?:-\d{2}){0,2}),[ \t]*(\d{4}(?:-\d{2}){0,2})?\))/g,
    /\(by:[a-z0-9][A-Za-z0-9-]*(?:@[0-9a-f]{8})? (\d{4}(?:-\d{2}){0,2})\)/g,
    /(?<!\S)#(?:stated|inferred|hunch)(?![\p{L}\p{N}_-])/gu,
    /\(unsourced - owner fiat, (?=[^)]*[^\s)])[^)]*\)/g,
    /\((\d{4}(?:-\d{2}){0,2})\)(?=\s*$)/g,
  ]) {
    for (const m of masked.matchAll(pattern)) {
      if (realDates(m)) words.fill('', m.index, m.index + m[0].length);
    }
  }
  if (words.join('').trimStart().startsWith('Dismissed')) return false;
  const links = targets.filter(({ start, end }) => !words.slice(start, end).includes(''));
  return pointers.every((p) => p.type !== 'endorses' ||
    links.some(({ title, line }) => title === p.target && line === p.line_id));
}

/**
 * The lines of a decision that hold on `day`: one as a rule, two when two lines replaced
 * the same one and neither replaced the other, none before it was made.
 *
 * @param {Decision} decision
 * @param {string} day
 * @param {readonly ObsLine[]} lines
 */
export function currentOf(decision, day, lines) {
  return decision.lines.filter((line) => standingOf(line, day, lines) === 'current');
}
