// The comparison's rules, as pure functions: which lines of a note make a before and
// after pair, what each side's dates say, and what follows on the day the scrubber
// shows. A line has three dates (eval/time_axes): the day it was said, the range in
// which it applies, and the day its stamp says it was written. Nothing here fills one
// from another, and nothing reconstructs what a note said on an earlier day
// (docs/decisions/2026-12-23-knowledge-at-time.md).

import type { NoteLoc, ObsLine } from '../api/generated';
import { textParts } from '../provenance';

/** A line with the text the file holds for it, where that was read. */
export interface Side {
  line: ObsLine;
  raw: string | undefined;
}

/** One change of a note: a line, and one of the lines that replaced it. */
export interface Change {
  before: Side;
  after: NoteLoc;
}

/**
 * The changes a note's lines record, in file order: each line with each line that
 * replaced it. A pointer resolves only within its vault (contract 7.8), and a
 * replacement the server gives no line id cannot be named, so neither is listed.
 */
export function changesOf(lines: readonly Side[]): Change[] {
  return lines.flatMap((before) =>
    before.line.loc.line_id === undefined
      ? []
      : (before.line.superseded_by ?? [])
          .filter((by) => by.vault === before.line.loc.vault && by.line_id !== undefined)
          .map((after) => ({ before, after })),
  );
}

// ---- the address ----

/** `compare` while the comparison is open and names no pair. */
export const COMPARE_OPEN = 'open';

/** What `compare` in the address asks for. */
export interface Compared {
  before: string;
  after: string;
}

/** `compare=<before line id>..<after line id>`: both sides, or null when it names none. */
export function readCompare(value: string | null): Compared | null {
  const ids = /^([^.\s]+)\.\.([^.\s]+)$/.exec(value ?? '');
  return ids?.[1] && ids[2] ? { before: ids[1], after: ids[2] } : null;
}

/** The value of `compare` for a change: both of its sides. */
export function compareValue(change: Change | null): string {
  const before = change?.before.line.loc.line_id;
  const after = change?.after.line_id;
  return before && after ? `${before}..${after}` : COMPARE_OPEN;
}

/**
 * Which change to show: the pair the address names; else the first change of the
 * selected line, as the line replaced or as the replacement; with no line selected, the
 * note's first. -1 when there is none: the note records no change, or none of the
 * selected line.
 */
export function pickChange(
  changes: readonly Change[],
  compared: Compared | null,
  line: string | null,
): number {
  const before = (change: Change) => change.before.line.loc.line_id;
  if (compared) {
    const exact = changes.findIndex(
      (c) => before(c) === compared.before && c.after.line_id === compared.after,
    );
    if (exact >= 0) return exact;
  }
  if (line !== null) {
    const replaced = changes.findIndex((c) => before(c) === line);
    if (replaced >= 0) return replaced;
    return changes.findIndex((c) => c.after.line_id === line);
  }
  return changes.length > 0 ? 0 : -1;
}

// ---- days ----

const DAY = /^\d{4}-\d{2}-\d{2}$/;

/** Whether `text` is a calendar day as a note writes one. */
export function isDay(text: string | undefined): text is string {
  if (text === undefined || !DAY.test(text)) return false;
  const at = new Date(`${text}T00:00:00Z`);
  return !Number.isNaN(at.getTime()) && at.toISOString().slice(0, 10) === text;
}

/** Whole days from `from` to `to`; undefined unless both are days. */
export function daysBetween(from: string | undefined, to: string | undefined): number | undefined {
  if (!isDay(from) || !isDay(to)) return undefined;
  return Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / 86_400_000);
}

/** "1 day", "22 days". */
export function dayCount(days: number): string {
  return `${String(days)} day${days === 1 ? '' : 's'}`;
}

// ---- what a line's dates say ----

/**
 * When a line was written down, against when it took effect. `late` is a backdated
 * line: its stamp is after its effective start. `unknown` has no stamp, and `stamped`
 * a stamp but no effective start to hold it against (or a date that is not a day).
 */
export type Recording =
  | { kind: 'unknown' }
  | { kind: 'stamped'; written: string }
  | { kind: 'same'; written: string }
  | { kind: 'late'; written: string; from: string; days: number }
  | { kind: 'ahead'; written: string; from: string; days: number };

export function recording(line: Pick<ObsLine, 'written' | 'valid'>): Recording {
  const { written } = line;
  if (written === undefined) return { kind: 'unknown' };
  const from = line.valid?.from;
  const days = daysBetween(from, written);
  if (from === undefined || days === undefined) return { kind: 'stamped', written };
  if (days === 0) return { kind: 'same', written };
  return days > 0
    ? { kind: 'late', written, from, days }
    : { kind: 'ahead', written, from, days: -days };
}

/**
 * How a line stands on a day by its effective range alone, from inclusive and to
 * exclusive, as the atlas reads `as_of`. `undated` has no range: nothing places it.
 */
export type Effect = 'applies' | 'not-yet' | 'ended' | 'undated';

export function effectOn(line: Pick<ObsLine, 'valid'>, day: string): Effect {
  if (!line.valid) return 'undated';
  if (day < line.valid.from) return 'not-yet';
  if (line.valid.to !== undefined && day >= line.valid.to) return 'ended';
  return 'applies';
}

/** Whether a line's stamp says it had been written by a day; `unknown` with no stamp. */
export type Written = 'by' | 'after' | 'unknown';

export function writtenBy(line: Pick<ObsLine, 'written'>, day: string): Written {
  if (!isDay(line.written)) return 'unknown';
  return line.written <= day ? 'by' : 'after';
}

// ---- the sentences ----

/** Which side of the pair a sentence is about. */
type Role = 'earlier line' | 'replacement';

/** "The replacement took effect on … and was written down on …, 22 days later." */
export function recordingText(role: Role, line: Pick<ObsLine, 'written' | 'valid'>): string {
  const the = `The ${role}`;
  const from = line.valid?.from;
  const fact = recording(line);
  switch (fact.kind) {
    case 'late':
      return `${the} took effect on ${fact.from} and was written down on ${fact.written}, ${dayCount(fact.days)} later.`;
    case 'ahead':
      return `${the} was written down on ${fact.written}, ${dayCount(fact.days)} before it took effect on ${fact.from}.`;
    case 'same':
      return `${the} was written down on ${fact.written}, the day it took effect.`;
    case 'stamped':
      return from === undefined
        ? `${the} was written down on ${fact.written}. It has no effective date, so nothing says from when it applies.`
        : `${the} took effect on ${from} and was written down on ${fact.written}.`;
    case 'unknown':
      return from === undefined
        ? `${the} has no effective date and no stamp: when it applied and when it was written down are both unknown.`
        : `${the} took effect on ${from}. It has no stamp, so when it was written down is unknown.`;
  }
}

/**
 * What the scrubber's day does not show: a line that applies on it by its dates,
 * though its stamp says it was written later; and what the stamps of the other sides
 * say for that day, since that is the nearest the lines come to what was on record.
 * Null when no side is in that case.
 */
export function hindsight(
  day: string,
  sides: ReadonlyArray<{ role: Role; line: Pick<ObsLine, 'written' | 'valid'> }>,
): string | null {
  const isLate = ({ line }: (typeof sides)[number]) =>
    effectOn(line, day) === 'applies' && writtenBy(line, day) === 'after';
  const late = sides.filter(isLate);
  if (late.length === 0) return null;
  const which = late
    .map(({ role, line }) => {
      const days = daysBetween(day, line.written);
      return `the ${role}, whose stamp is ${line.written ?? ''}${days === undefined ? '' : `, ${dayCount(days)} later`}`;
    })
    .join(', and ');
  const others = sides
    .filter((side) => !isLate(side))
    .map(({ role, line }) => {
      switch (writtenBy(line, day)) {
        case 'by':
          return ` The ${role} carries a stamp of that day or before, ${line.written ?? ''}.`;
        case 'after':
          return ` The ${role} was written down later too, on ${line.written ?? ''}.`;
        case 'unknown':
          return ` The ${role} has no stamp, so nothing says whether it had been written by then.`;
      }
    });
  return `The view of ${day} shows what is now recorded as applying on that day, not what had been written by then. It shows ${which}.${others.join('')}`;
}

/** A side's standing on the scrubber's day, or now when `day` is null (`today` then). */
export function effectText(line: Pick<ObsLine, 'valid'>, day: string | null, today: string) {
  const on = day === null ? 'now' : `on ${day}`;
  switch (effectOn(line, day ?? today)) {
    case 'applies':
      return `Applies ${on}`;
    case 'not-yet':
      return `Not yet in effect ${on}`;
    case 'ended':
      return `No longer in effect ${on}`;
    case 'undated':
      return day === null
        ? 'No effective date: nothing says when it applies'
        : `No effective date: cannot be placed on ${day}`;
  }
}

/** Whether a side had been written by the scrubber's day, as far as its stamp says. */
export function writtenText(line: Pick<ObsLine, 'written'>, day: string): string {
  switch (writtenBy(line, day)) {
    case 'by':
      return `Written by ${day}`;
    case 'after':
      return `Not yet written on ${day}`;
    case 'unknown':
      return `No stamp: unknown whether written by ${day}`;
  }
}

// ---- changed words ----

export interface WordPart {
  text: string;
  /** Not in the other line. */
  changed: boolean;
}

/** A line's words, with a wiki link or a code anchor as one word, and the spaces between. */
function tokens(text: string): string[] {
  return textParts(text).flatMap((part) =>
    part.kind === 'text'
      ? (part.text.match(/\s+|[\p{L}\p{N}]+|[^\s\p{L}\p{N}]+/gu) ?? [])
      : [part.text],
  );
}

/** Marks the words of `own` that the longest common run of words with `other` leaves out. */
function mark(own: readonly string[], other: readonly string[]): WordPart[] {
  const a = own.filter((t) => t.trim() !== '');
  const b = other.filter((t) => t.trim() !== '');
  // lcs[i][j]: the longest common subsequence of a[i..] and b[j..].
  const lcs = Array.from({ length: a.length + 1 }, () => new Array<number>(b.length + 1).fill(0));
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      const row = lcs[i] ?? [];
      row[j] =
        a[i] === b[j]
          ? 1 + (lcs[i + 1]?.[j + 1] ?? 0)
          : Math.max(lcs[i + 1]?.[j] ?? 0, row[j + 1] ?? 0);
    }
  }
  const kept = new Set<number>();
  for (let i = 0, j = 0; i < a.length && j < b.length;) {
    if (a[i] === b[j]) {
      kept.add(i);
      i += 1;
      j += 1;
    } else if ((lcs[i + 1]?.[j] ?? 0) >= (lcs[i]?.[j + 1] ?? 0)) i += 1;
    else j += 1;
  }
  const parts: WordPart[] = [];
  let word = 0;
  for (const text of own) {
    const space = text.trim() === '';
    // A space between two changed words is part of the change, so one mark covers them.
    const changed = space
      ? word > 0 && word < a.length && !kept.has(word - 1) && !kept.has(word)
      : !kept.has(word);
    if (!space) word += 1;
    const last = parts.at(-1);
    if (last && last.changed === changed) last.text += text;
    else parts.push({ text, changed });
  }
  return parts;
}

/** The longest line the word comparison runs on; a longer one is shown unmarked. */
const DIFF_WORDS = 600;

/** Both lines' words, each marked where the other line does not have it. */
export function changedWords(
  before: string,
  after: string,
): { before: WordPart[]; after: WordPart[] } {
  const a = tokens(before);
  const b = tokens(after);
  if (a.length > DIFF_WORDS || b.length > DIFF_WORDS) {
    return {
      before: [{ text: before, changed: false }],
      after: [{ text: after, changed: false }],
    };
  }
  return { before: mark(a, b), after: mark(b, a) };
}

// ---- sources ----

/** A citation's target or a note's path, as either is compared: no `./`, no `.md`. */
export function barePath(target: string): string {
  return target
    .trim()
    .replace(/^\.?\//, '')
    .replace(/\.md$/i, '');
}
