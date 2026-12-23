// @ts-check
// What the two prototypes mean by "a decision", worked out from the lines `read` returns
// at `detailed`. Pure functions, no DOM. SELECTION.md, section 2, is the prose.

/**
 * @import { NoteLoc, ObsLine } from '../../../ui/src/api/generated.ts'
 *
 * @typedef {object} Decision
 * @property {string} id       The line id of its first line. A correction never changes it.
 * @property {string} vault
 * @property {string} note
 * @property {ObsLine[]} lines Oldest first: the first line, then what replaced it.
 *
 * @typedef {'current' | 'replaced' | 'ended' | 'later'} Standing
 * @typedef {'stated' | 'unconfirmed' | 'confirmed' | 'untagged'} Support
 */

/** The line's id. A line `read` returns always has one. @param {ObsLine} line */
export const idOf = (line) => line.loc.line_id ?? '';

/** @param {ObsLine} line */
const startOf = (line) => line.valid?.from ?? line.date ?? line.written ?? '';

/** @param {Pick<NoteLoc, 'vault' | 'note' | 'line_id'>} loc */
const keyOf = (loc) => JSON.stringify([loc.vault, loc.note, loc.line_id]);

/**
 * The decisions among `lines`: every set of lines joined by `superseded_by`, when the
 * first of them has the category `decision`. A replacement outside `lines` is not
 * followed: the server names only lines the reader may read, and the view loads those.
 *
 * @param {readonly ObsLine[]} lines
 * @returns {Decision[]}
 */
export function decisionsOf(lines) {
  const byKey = new Map(lines.map((line) => [keyOf(line.loc), line]));
  /** @type {Map<ObsLine, ObsLine[]>} */
  const joined = new Map(lines.map((line) => [line, []]));
  for (const line of lines) {
    for (const by of line.superseded_by ?? []) {
      const next = byKey.get(keyOf(by));
      if (!next || next === line) continue;
      joined.get(line)?.push(next);
      joined.get(next)?.push(line);
    }
  }
  /** @type {Set<ObsLine>} */
  const seen = new Set();
  /** @type {Decision[]} */
  const out = [];
  for (const line of lines) {
    if (seen.has(line)) continue;
    const group = [line];
    seen.add(line);
    for (const member of group) {
      for (const next of joined.get(member) ?? []) {
        if (!seen.has(next)) {
          seen.add(next);
          group.push(next);
        }
      }
    }
    // By start day; a stable sort keeps the note's own order, which is append order.
    group.sort((a, b) => lines.indexOf(a) - lines.indexOf(b));
    group.sort((a, b) => (startOf(a) < startOf(b) ? -1 : startOf(a) > startOf(b) ? 1 : 0));
    const first = /** @type {ObsLine} */ (group[0]);
    if (first.category !== 'decision') continue;
    out.push({ id: idOf(first), vault: first.loc.vault, note: first.loc.note, lines: group });
  }
  return out;
}

/**
 * Where a line stands on `day` (now, when null): not started yet, replaced by a line that
 * had started by then, past its own end, or current.
 *
 * @param {ObsLine} line
 * @param {string | null} day
 * @param {readonly ObsLine[]} lines The loaded lines, to date the replacements.
 * @returns {Standing}
 */
export function standingOf(line, day, lines) {
  if (day !== null && startOf(line) > day) return 'later';
  const replaced = (line.superseded_by ?? []).some((by) => {
    const next = lines.find((other) => keyOf(other.loc) === keyOf(by));
    // One that is not loaded cannot be dated here; the server says it replaces this line.
    return day === null || !next || startOf(next) <= day;
  });
  if (replaced) return 'replaced';
  const end = line.valid?.to;
  return day !== null && end !== undefined && end <= day ? 'ended' : 'current';
}

/**
 * How far a line can be relied on. Only a person's endorsement confirms an agent's
 * inference: another agent repeating it does not.
 *
 * @param {ObsLine} line
 * @param {readonly ObsLine[]} lines
 * @returns {Support}
 */
export function supportOf(line, lines) {
  if (line.provenance === null) return 'untagged';
  if (line.provenance === 'stated') return 'stated';
  const endorsed = lines.some(
    (other) =>
      other.author.kind === 'human' &&
      other.loc.vault === line.loc.vault &&
      other.pointers.some((p) => p.type === 'endorses' && p.resolved && p.line_id === idOf(line)),
  );
  return endorsed ? 'confirmed' : 'unconfirmed';
}

/**
 * The lines of a decision that hold on `day`: one as a rule, two when two people replaced
 * the same line and neither replaced the other, none before it was made.
 *
 * @param {Decision} decision
 * @param {string | null} day
 * @param {readonly ObsLine[]} lines
 */
export function currentOf(decision, day, lines) {
  return decision.lines.filter((line) => standingOf(line, day, lines) === 'current');
}
