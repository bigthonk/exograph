// The comparison's rules, as pure functions: which lines of a note make a before and
// after pair, what each side's dates say, and what follows on the day the scrubber
// shows. A line has three dates (eval/time_axes): the day it was said, the range in
// which it applies, and the day its stamp says it was written. Nothing here fills one
// from another. A stamp is reported as a stamp: it is what the line says, which does not
// prove when the vault first held the line, and nothing reconstructs what a note said on
// an earlier day (docs/decisions/2026-12-23-knowledge-at-time.md).

import type { NoteLoc, ObsLine } from '../api/generated';
import { textParts } from '../provenance';
import { currentText, replacementStart, standing } from '../provenance/plain';

/** A line with the text the file holds for it, where that was read. */
export interface Side {
  line: ObsLine;
  raw: string | undefined;
  /** A cut line's full list of replacements, when its read gives it separately. */
  completeBy?: NoteLoc[] | undefined;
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

/**
 * How many lines are marked as replaced by a line that cannot be named here (no line id,
 * or another vault): replaced, with no pair to show.
 */
export function unnamedChanges(lines: readonly Side[]): number {
  const named = new Set(changesOf(lines).map((change) => change.before));
  return lines.filter((side) => (side.line.superseded_by?.length ?? 0) > 0 && !named.has(side))
    .length;
}

/** What a line's own `supersedes` pointers say it replaces, against the lines read. */
export interface Replaces {
  /** Lines of this note that were read. */
  here: number;
  /** Lines of this note that are not among the lines read. */
  unread: number;
  /** Other notes it replaces a line of, as the pointers name them. */
  elsewhere: string[];
  /** Names the server could not be asked about: this note or another, not known. */
  unsure: string[];
  /** Names the server has not answered for yet. */
  pending: number;
  /** Pointers the server could not resolve. */
  unresolved: number;
}

/**
 * What a line says it replaces. A pointer names its note by title or by path, and only
 * the server says which note a name stands for: `noteOf` gives the path it answered, null
 * when it could not be asked, and undefined while the answer is on its way. Nothing is
 * guessed from a title. A line of this note that was not read is unread, not elsewhere.
 */
export function replaces(
  line: ObsLine,
  lines: readonly Side[],
  self: string,
  noteOf: (name: string) => string | null | undefined,
): Replaces {
  const read = new Set(lines.map((side) => side.line.loc.line_id));
  const out: Replaces = {
    here: 0,
    unread: 0,
    elsewhere: [],
    unsure: [],
    pending: 0,
    unresolved: 0,
  };
  const add = (to: string[], name: string) => {
    if (!to.includes(name)) to.push(name);
  };
  for (const p of line.pointers) {
    if (p.type !== 'supersedes') continue;
    if (!p.resolved) {
      out.unresolved += 1;
      continue;
    }
    const path = noteOf(p.target);
    if (path === undefined) out.pending += 1;
    else if (path === null) add(out.unsure, p.target);
    else if (path !== self) add(out.elsewhere, p.target);
    else out[read.has(p.line_id) ? 'here' : 'unread'] += 1;
  }
  return out;
}

/** The notes a line's resolved `supersedes` pointers name, each once, as written. */
export function replacedNames(line: ObsLine): string[] {
  const names = line.pointers.filter((p) => p.type === 'supersedes' && p.resolved);
  return [...new Set(names.map((p) => p.target))];
}

// ---- the address ----

/** `compare` while the comparison is open and names no pair. */
export const COMPARE_OPEN = 'open';

/** A pair that `compare` names. */
export interface ComparedPair {
  before: string;
  after: string;
  /** The replacement's note, when it is not the note of the line it replaces. */
  note?: string;
}

/** What `compare` in the address asks for: a pair, or one line, the line in view. */
export type Compared = ComparedPair | { only: string };

export function isPair(compared: Compared | null): compared is ComparedPair {
  return compared !== null && 'before' in compared;
}

/**
 * `compare=<before line id>..<after line id>`, with `@<note>` after it when the
 * replacement is in another note: a line id is unique only within its note. A line id
 * alone is the line in view: its change is shown, or the line alone. Null when it names
 * neither (`open`, or nothing that reads as one).
 */
export function readCompare(value: string | null): Compared | null {
  const ids = /^([^.\s@]+)\.\.([^.\s@]+)(?:@(.+))?$/.exec(value ?? '');
  if (ids?.[1] && ids[2]) {
    return { before: ids[1], after: ids[2], ...(ids[3] ? { note: ids[3] } : {}) };
  }
  return value !== null && value !== COMPARE_OPEN && /^[^.\s@]+$/.test(value)
    ? { only: value }
    : null;
}

/** The value of `compare` for a change: both of its sides. */
export function compareValue(change: Change | null): string {
  const before = change?.before.line.loc.line_id;
  const after = change?.after.line_id;
  if (!change || !before || !after) return COMPARE_OPEN;
  const elsewhere = change.after.note !== change.before.line.loc.note;
  return `${before}..${after}${elsewhere ? `@${change.after.note}` : ''}`;
}

/**
 * Which change to show. A pair the address names is that pair or nothing: -1 when it is
 * not among the changes, so that another change is never shown under its name. With no
 * pair named: the first change of the line in view (the line `compare` names alone, else
 * the selected line, else the first line of the decision in view), as the line replaced
 * or as the replacement in the same note; with no line in view, the note's first. -1 when
 * there is none: a line in view that is part of no change is shown alone, and no other
 * change in its place.
 */
export function pickChange(
  changes: readonly Change[],
  compared: Compared | null,
  line: string | null,
): number {
  const before = (change: Change) => change.before.line.loc;
  if (isPair(compared)) {
    return changes.findIndex(
      (c) =>
        before(c).line_id === compared.before &&
        c.after.line_id === compared.after &&
        c.after.note === (compared.note ?? before(c).note),
    );
  }
  const view = compared ? compared.only : line;
  if (view !== null) {
    const replaced = changes.findIndex((c) => before(c).line_id === view);
    if (replaced >= 0) return replaced;
    return changes.findIndex((c) => c.after.line_id === view && c.after.note === before(c).note);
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

/**
 * The first and the last day a date covers. A note writes a date as a day, a month or a
 * year, and a month or a year does not say which of its days is meant. Undefined when
 * `text` is none of the three.
 */
export function span(date: string | undefined): { first: string; last: string } | undefined {
  // Not narrowed by `isDay`: what is not a day is still a string.
  const text: string = date ?? '';
  if (DAY.test(text)) return isDay(text) ? { first: text, last: text } : undefined;
  const m = /^(\d{4})(?:-(\d{2}))?$/.exec(text);
  if (!m?.[1]) return undefined;
  if (m[2] === undefined) return { first: `${m[1]}-01-01`, last: `${m[1]}-12-31` };
  const month = Number(m[2]);
  if (month < 1 || month > 12) return undefined;
  // Counted here, as `Date.UTC` reads a year below 100 as one of the 1900s.
  const year = Number(m[1]);
  const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1] ?? 31;
  return { first: `${m[1]}-${m[2]}-01`, last: `${m[1]}-${m[2]}-${String(days)}` };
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

export type Dates = Pick<ObsLine, 'written' | 'valid' | 'superseded_by' | 'cut'> & {
  /** The text tells an explicit end apart from the start of a replacement. */
  raw?: string | undefined;
  /** A replacement's start, null if undated, undefined if its record was not read. */
  startOf?: (loc: NoteLoc) => string | null | undefined;
};

/**
 * The day a range's start or end stands for. The server gives both as days; a month or a
 * year stands for its first day, as validity dates do everywhere (the first-day
 * convention the decision record keeps). What is no date is held as written.
 */
function boundary(date: string): string {
  return span(date)?.first ?? date;
}

/** A correction can replace a line on its first day, before the day's as_of snapshot. */
function replacedOnStart(line: Dates): boolean {
  const { valid, startOf } = line;
  if (!valid || valid.to !== valid.from) return false;
  if (replacementStart(line, { raw: line.raw })?.day !== valid.from) return false;
  // Even when we have text, it may end before the line's own end date. Check
  // whether the replacement dates we read could account for the equal end.
  if (!startOf) return true;
  const starts = (line.superseded_by ?? []).map(startOf);
  if (starts.some((day) => day && boundary(day) < valid.from)) return false;
  // With no complete list, a cut original can have more replacements than we see.
  if (line.cut) return true;
  // An unread replacement could account for the end. A known undated one cannot.
  return starts.some((day) => day === undefined || (day !== null && boundary(day) === valid.from));
}

/** An empty range without a same-day correction, or one ending before it starts. */
export function neverApplied(line: Dates): boolean {
  const { valid } = line;
  if (valid?.to === undefined) return false;
  return boundary(valid.to) <= boundary(valid.from) && !replacedOnStart(line);
}

/** A line's effective range in words. Null with no range. */
export function rangeText(line: Dates): string | null {
  const { valid } = line;
  if (!valid) return null;
  const { from, to } = valid;
  if (replacedOnStart(line)) return currentText(line, { raw: line.raw });
  if (neverApplied(line))
    return `never: it would start on ${from}, and its range ends on ${to ?? ''}`;
  if (to !== undefined) return `${from} until ${to}`;
  return line.superseded_by?.length
    ? `from ${from}, with no end on record, though a line replaces it`
    : `from ${from}, with no end`;
}

/**
 * A line's stamp against the start of its effective range, which is the day `effectOn`
 * holds a day against. `late` is a backdated line: its stamp is after its start. `days`
 * is there when both are written as days. `unknown` has no stamp, and `stamped` a stamp
 * with no start to hold it against: no range, a range that never applied, or a stamp of a
 * month or a year that the start falls in.
 */
export type Recording =
  | { kind: 'unknown' }
  | { kind: 'stamped'; written: string }
  | { kind: 'same'; written: string }
  | { kind: 'late'; written: string; from: string; days?: number }
  | { kind: 'ahead'; written: string; from: string; days?: number };

export function recording(line: Dates): Recording {
  const { written, valid } = line;
  if (written === undefined) return { kind: 'unknown' };
  const stamp = span(written);
  if (!valid || !stamp || neverApplied(line)) return { kind: 'stamped', written };
  const { from } = valid;
  const start = boundary(from);
  const days = daysBetween(from, written);
  const count = days === undefined ? {} : { days: Math.abs(days) };
  if (stamp.first > start) return { kind: 'late', written, from, ...count };
  if (stamp.last < start) return { kind: 'ahead', written, from, ...count };
  return stamp.first === stamp.last ? { kind: 'same', written } : { kind: 'stamped', written };
}

/**
 * How a line stands on a day by its effective range alone, from inclusive and to
 * exclusive, as the atlas reads `as_of`. `undated` has no range: nothing places it.
 * A line replaced on its first day has already ended in that day's snapshot.
 */
export type Effect = 'applies' | 'not-yet' | 'ended' | 'never' | 'undated';

export function effectOn(line: Dates, day: string): Effect {
  const { valid } = line;
  if (!valid) return 'undated';
  if (neverApplied(line)) return 'never';
  if (day < boundary(valid.from)) return 'not-yet';
  if (valid.to !== undefined && day >= boundary(valid.to)) return 'ended';
  return 'applies';
}

/**
 * Where a line's stamp falls against a day: on or before it, or after it. `unknown` has
 * no stamp; `unclear` a stamp that does not say, as a month does for a day within it.
 * A stamp is what the line says, not proof of when the vault first held the line.
 */
export type Stamped = 'by' | 'after' | 'unclear' | 'unknown';

export function stampedBy(line: Pick<ObsLine, 'written'>, day: string): Stamped {
  if (line.written === undefined) return 'unknown';
  const stamp = span(line.written);
  if (!stamp) return 'unclear';
  if (stamp.last <= day) return 'by';
  return stamp.first > day ? 'after' : 'unclear';
}

// ---- the sentences ----

/** Which side of the pair a sentence is about. */
type Role = 'earlier line' | 'replacement';

/**
 * "The replacement applies from … and is stamped …, 22 days later." The start is given as
 * the start of a range, not as something that has happened: it can be a day to come.
 */
export function recordingText(role: Role, line: Dates): string {
  const the = `The ${role}`;
  const { valid } = line;
  const fact = recording(line);
  const gap = (days: number | undefined, word: string) =>
    days === undefined ? `, which is ${word}` : `, ${dayCount(days)} ${word}`;
  const never = neverApplied(line);
  const start = !valid
    ? null
    : never
      ? `${the} never applied: it would start on ${valid.from}, and its range ends on ${valid.to ?? ''}.`
      : replacedOnStart(line)
        ? `${the} applies on ${valid.from} only`
        : `${the} applies from ${valid.from}`;
  switch (fact.kind) {
    case 'late':
      return `${start} and is stamped ${fact.written}${gap(fact.days, 'later')}.`;
    case 'ahead':
      return `${the} is stamped ${fact.written}${gap(fact.days, 'before')} its range starts, on ${fact.from}.`;
    case 'same':
      return `${the} is stamped ${fact.written}, the day its range starts.`;
    case 'stamped':
      if (start === null) {
        return `${the} is stamped ${fact.written}. It has no effective date, so nothing says from when it applies.`;
      }
      return never
        ? `${start} It is stamped ${fact.written}.`
        : `${start} and is stamped ${fact.written}.`;
    case 'unknown':
      if (start === null) {
        return `${the} has no effective date and no stamp: when it applied and when it was written down are both unknown.`;
      }
      return never
        ? `${start} It has no stamp, so when it was written down is unknown.`
        : `${start}. It has no stamp, so when it was written down is unknown.`;
  }
}

/**
 * What the scrubber's day does not show: a line that applies on it by its dates, though
 * its stamp is later; and where the stamps of the other sides fall, since a stamp is the
 * nearest a line comes to saying when it was written. Null when no side is in that case.
 */
export function hindsight(
  day: string,
  sides: ReadonlyArray<{ role: Role; line: Dates }>,
): string | null {
  const isLate = ({ line }: (typeof sides)[number]) =>
    effectOn(line, day) === 'applies' && stampedBy(line, day) === 'after';
  const late = sides.filter(isLate);
  if (late.length === 0) return null;
  const which = late
    .map(({ role, line }) => {
      const days = daysBetween(day, line.written);
      return `the ${role}, whose stamp is ${line.written ?? ''}${days === undefined ? ', which is later' : `, ${dayCount(days)} later`}`;
    })
    .join(', and ');
  const others = sides
    .filter((side) => !isLate(side))
    .map(({ role, line }) => {
      switch (stampedBy(line, day)) {
        case 'by':
          return ` The ${role} carries a stamp of that day or before, ${line.written ?? ''}.`;
        case 'after':
          return ` The ${role} carries a later stamp too, ${line.written ?? ''}.`;
        case 'unclear':
          return ` The stamp of the ${role}, ${line.written ?? ''}, does not say whether it is before or after that day.`;
        case 'unknown':
          return ` The ${role} has no stamp, so nothing says whether it had been written by then.`;
      }
    });
  return `The view of ${day} shows what is now recorded as applying on that day, not what had been written by then. It shows ${which}.${others.join('')}`;
}

/** A side's standing on the scrubber's day, or now when `day` is null (`today` then). */
export function effectText(line: Dates, day: string | null, today: string) {
  const on = day === null ? 'now' : `on ${day}`;
  switch (effectOn(line, day ?? today)) {
    case 'applies':
      return `Applies ${on}`;
    case 'not-yet':
      return `Not yet in effect ${on}`;
    case 'ended':
      if (replacedOnStart(line)) return standing(line, day ?? today, { raw: line.raw }).text;
      return `No longer in effect ${on}`;
    case 'never':
      return 'Never applied: its range holds no day';
    case 'undated':
      return day === null
        ? 'No effective date: nothing says when it applies'
        : `No effective date: cannot be placed on ${day}`;
  }
}

/** Where a side's stamp falls against the scrubber's day. It says what the stamp says. */
export function stampText(line: Pick<ObsLine, 'written'>, day: string): string {
  switch (stampedBy(line, day)) {
    case 'by':
      return `Stamped on or before ${day}`;
    case 'after':
      return `Stamped after ${day}`;
    case 'unclear':
      return `Its stamp, ${line.written ?? ''}, does not say whether before or after ${day}`;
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

const words = (all: readonly string[]) => all.filter((t) => t.trim() !== '');

/**
 * One longest common run of words of `a` and `b`: the places in each that it keeps. Both
 * sides are marked from the same run, so what is left unmarked is the same words on both.
 */
function align(a: readonly string[], b: readonly string[]): [Set<number>, Set<number>] {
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
  const keptA = new Set<number>();
  const keptB = new Set<number>();
  for (let i = 0, j = 0; i < a.length && j < b.length;) {
    if (a[i] === b[j]) {
      keptA.add(i);
      keptB.add(j);
      i += 1;
      j += 1;
    } else if ((lcs[i + 1]?.[j] ?? 0) >= (lcs[i]?.[j + 1] ?? 0)) i += 1;
    else j += 1;
  }
  return [keptA, keptB];
}

/** `own` in parts, marked where its words are not among the `kept`. */
function mark(own: readonly string[], kept: ReadonlySet<number>): WordPart[] {
  const count = words(own).length;
  const parts: WordPart[] = [];
  let word = 0;
  for (const text of own) {
    const space = text.trim() === '';
    // A space between two changed words is part of the change, so one mark covers them.
    const changed = space
      ? word > 0 && word < count && !kept.has(word - 1) && !kept.has(word)
      : !kept.has(word);
    if (!space) word += 1;
    const last = parts.at(-1);
    if (last && last.changed === changed) last.text += text;
    else parts.push({ text, changed });
  }
  return parts;
}

/** The most words of a line the word comparison runs on; a longer one is shown unmarked. */
export const DIFF_WORDS = 300;
/**
 * The most words and runs of punctuation together: the comparison's work grows with the
 * product of both lines' counts, whatever they are made of.
 */
export const DIFF_TOKENS = 2 * DIFF_WORDS;

/**
 * Both lines' words, each marked where the other line does not have it. `marked` is false
 * when a line was too long to compare: both are then given whole, unmarked.
 */
export function changedWords(
  before: string,
  after: string,
): { before: WordPart[]; after: WordPart[]; marked: boolean } {
  const a = tokens(before);
  const b = tokens(after);
  const [wordsA, wordsB] = [words(a), words(b)];
  // The limit is in words: a mark of punctuation is compared, and not counted as one.
  const count = (all: readonly string[]) => all.filter((t) => /[\p{L}\p{N}]/u.test(t)).length;
  const long = (all: readonly string[]) => count(all) > DIFF_WORDS || all.length > DIFF_TOKENS;
  if (long(wordsA) || long(wordsB)) return unmarked(before, after);
  const [keptA, keptB] = align(wordsA, wordsB);
  return { before: mark(a, keptA), after: mark(b, keptB), marked: true };
}

/** Both lines whole, with nothing marked: there is nothing to compare them by. */
export function unmarked(before: string, after: string | undefined) {
  return {
    before: [{ text: before, changed: false }],
    after: after === undefined ? [] : [{ text: after, changed: false }],
    marked: false,
  };
}
