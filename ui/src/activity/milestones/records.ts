// The lines a report is worked out from, once each, with the one date of theirs that says
// when they reached this memory.
//
// A line has several dates and only one of them can carry a milestone. Its observation date
// and its effective range say what it is about: an archive imported today is full of old
// ones. Its stamp says when it was written down, and anyone can type a stamp. Only a line
// with a `write_id` went through the server, which wrote the stamp itself and logged the
// write. So a line is `recorded` on its stamp's day when it has a `write_id`, and otherwise
// has no day here, whatever its dates say.
//
// Stamps are days in the server's own time zone (contract 4.2), and "today" here is a UTC
// day, so the two can differ by one. A stamp of tomorrow is therefore taken, one further
// ahead is not, and nothing depends on the viewer's time zone.

import type { Link, NoteLoc, ObsLine } from '../../api/generated';
import { addDays, daysOf, isDay } from '../../briefing/time';
import { inScope } from '../../briefing/scope';
import { standing } from '../../provenance';
import { neverApplied } from '../../timeline/model';
import { refKey, refOf, type History, type LineRef, type Options } from './types';

export interface Line {
  ref: LineRef;
  key: string;
  record: ObsLine;
  raw: string | undefined;
  /** The day the server wrote it down; undefined when no server record says. */
  day: string | undefined;
}

export type Dated = Line & { day: string };

export interface Index {
  lines: ReadonlyMap<string, Line>;
  /** Every note the viewer reads that was given, by `noteKey`. */
  notes: ReadonlySet<string>;
  /** By a line's key: the lines it objects to, and the paths of the sources it cites. */
  objects: ReadonlyMap<string, readonly LineRef[]>;
  cites: ReadonlyMap<string, readonly string[]>;
  /** The vaults the viewer reads. */
  readable: readonly string[];
  /** The dated lines of each note, oldest first, by `noteKey`. */
  dated: ReadonlyMap<string, readonly Dated[]>;
  /** The UTC day of `now`. */
  today: string;
  /** Every note was read, and no line of the scope lost a part to the server's size cap. */
  complete: boolean;
}

/** The UTC day of an instant, so that every viewer sees the same one. */
export function utcDay(at: Date): string {
  return at.toISOString().slice(0, 10);
}

function recordedDay(line: ObsLine, today: string): string | undefined {
  const { write_id: write, written } = line;
  if (write === undefined || written === undefined || !isDay(written)) return undefined;
  return written <= addDays(today, 1) ? written : undefined;
}

export function isDated(line: Line): line is Dated {
  return line.day !== undefined;
}

export function noteKey(at: { vault: string; note: string }): string {
  return JSON.stringify([at.vault, at.note]);
}

export function indexOf(history: History, { readable, now }: Options): Index {
  const today = utcDay(now);
  const lines = new Map<string, Line>();
  const notes = new Set<string>();
  let whole = true;
  for (const note of history.notes.records) {
    if (!readable.includes(note.vault)) continue;
    notes.add(noteKey({ vault: note.vault, note: note.path }));
    for (const record of note.lines) {
      const ref = refOf({ ...record.loc, vault: note.vault, note: note.path });
      if (!ref) continue;
      if (record.cut && inScope(history.scope, note.vault, note.path)) whole = false;
      const key = refKey(ref);
      const number = record.loc.lines?.[0];
      const line: Line = {
        ref,
        key,
        record,
        raw: number === undefined ? undefined : note.text?.get(number),
        day: recordedDay(record, today),
      };
      // Identical lines of a note share an id (contract 4.4), and the write log may hold
      // only one of them: that one stands for both, whichever comes first.
      const before = lines.get(key);
      if (!before || (before.day === undefined && line.day !== undefined)) lines.set(key, line);
    }
  }
  const dated = new Map<string, Dated[]>();
  for (const line of [...lines.values()].filter(isDated).sort(byDay)) {
    const key = noteKey(line.ref);
    const own = dated.get(key);
    if (own) own.push(line);
    else dated.set(key, [line]);
  }
  const objects = new Map<string, LineRef[]>();
  const cites = new Map<string, string[]>();
  for (const { name, from, to } of history.links?.records ?? []) {
    if (!isNote(from) || !isNote(to)) continue;
    const near = refOf(from);
    const far = refOf(to);
    if (!near || !readable.includes(to.vault)) continue;
    const key = refKey(near);
    if (name === 'contradicts' && far) objects.set(key, [...(objects.get(key) ?? []), far]);
    if (name === 'src') cites.set(key, [...(cites.get(key) ?? []), to.note]);
  }
  const complete = history.notes.complete && whole;
  return { lines, notes, dated, objects, cites, readable, today, complete };
}

export const isNote = (end: Link['to']): end is NoteLoc => 'note' in end;

/** Whether a note of a vault the viewer reads was not given. */
export function isUnread(index: Index, at: { vault: string; note: string }): boolean {
  return !index.notes.has(noteKey(at));
}

/** Oldest first, then by place, so the order the records came in decides nothing. */
export function byDay(a: { day: string; key: string }, b: { day: string; key: string }): number {
  if (a.day !== b.day) return a.day < b.day ? -1 : 1;
  return a.key < b.key ? -1 : a.key > b.key ? 1 : 0;
}

/** Whether nothing had replaced or ended a line by today. */
export function holds(index: Index, line: Line): boolean {
  const startOf = (loc: NoteLoc) => {
    const ref = refOf(loc);
    return ref && index.lines.get(refKey(ref))?.record.valid?.from;
  };
  const { state } = standing(line.record, index.today, { raw: line.raw, startOf });
  return state === 'current' || state === 'undated';
}

/**
 * Whether a line tells of something 30 days or more before its own stamp: material brought
 * in, not written as it happened.
 */
export function isBackfill(line: Line): boolean {
  const about = line.record.date === undefined ? undefined : daysOf(line.record.date);
  return about !== undefined && line.day !== undefined && about.last <= addDays(line.day, -30);
}

// ---- disputes ----

/** An objection, and what became of it and of one line it objects to. */
export type Dispute = {
  objection: Line;
  /** A line that bears on it was not given, so an earlier end, or any, may be missing. */
  unread: boolean;
} & (
  | { state: 'open' | 'unknown' }
  /** `by` replaced both; `day` is from when, null when no server record says. */
  | { state: 'settled'; claim: Line; by: Line; day: string | null }
);

const later = (a: string | null, b: string | null) =>
  a === null || b === null ? null : a > b ? a : b;

/**
 * The stated lines that replaced `line`, directly or through one another, each with the day
 * from which it had. A guess and a change still to come replace nothing. A line that was
 * itself replaced before it started settled nothing either, but what replaced it can.
 */
function replacements(
  index: Index,
  line: Line,
): { found: Map<string, string | null>; unread: boolean } {
  const found = new Map<string, string | null>();
  const never = new Set<string>();
  let unread = false;
  const startOf = (loc: NoteLoc) => {
    const ref = refOf(loc);
    const at = ref && index.lines.get(refKey(ref));
    return at && (at.record.valid?.from ?? null);
  };
  const queue: Array<{ line: Line; day: string | null }> = [{ line, day: '' }];
  for (let next = queue.shift(); next; next = queue.shift()) {
    for (const loc of next.line.record.superseded_by ?? []) {
      const ref = refOf(loc);
      const by = ref && index.lines.get(refKey(ref));
      if (!by) unread = true;
      if (!by || by.key === line.key || by.record.provenance !== 'stated') continue;
      const from = by.record.valid?.from;
      const passed = neverApplied({ ...by.record, raw: by.raw, startOf });
      if (passed) never.add(by.key);
      else if (from !== undefined && from > index.today) continue;
      const day = passed
        ? next.day
        : later(next.day, by.day === undefined ? null : later(by.day, from ?? ''));
      const known = found.get(by.key);
      // Two ways to the same line: the earlier known day counts.
      if (known !== undefined && (day === null || (known !== null && known <= day))) continue;
      found.set(by.key, day);
      queue.push({ line: by, day });
    }
  }
  for (const key of never) found.delete(key);
  return { found, unread };
}

/**
 * What became of every `[contradiction]` line, once for each line it objects to. As in the
 * context export (examples/context-export), a dispute is settled by one stated line that
 * replaced both sides. A line that replaced only one of them leaves it open.
 */
export function disputes(index: Index): Dispute[] {
  return [...index.lines.values()].flatMap((objection): Dispute[] => {
    const { category, pointers, superseded_by: by = [] } = objection.record;
    if (category !== 'contradiction') return [];
    // Nothing replaced the objection, so nothing replaced both sides.
    if (by.length === 0) return [{ objection, state: 'open', unread: false }];
    const named = pointers.filter((p) => p.type === 'contradicts' && p.resolved);
    const claims = (index.objects.get(objection.key) ?? []).filter(
      (ref) => refKey(ref) !== objection.key,
    );
    const mine = replacements(index, objection);
    const found = claims.map((ref): Dispute => {
      const claim = index.lines.get(refKey(ref));
      if (!claim) return { objection, state: 'unknown', unread: true };
      const theirs = replacements(index, claim);
      // A line not read can have replaced both sides only if both have such a line.
      const unread = mine.unread && theirs.unread;
      const [end] = [...mine.found]
        .flatMap(([key, day]) => {
          const line = index.lines.get(key);
          const other = theirs.found.get(key);
          return line && other !== undefined ? [{ line, key, day: later(day, other) }] : [];
        })
        .sort((a, b) =>
          byDay({ key: a.key, day: a.day ?? '~' }, { key: b.key, day: b.day ?? '~' }),
        );
      if (!end) return { objection, state: unread ? 'unknown' : 'open', unread };
      return { objection, state: 'settled', claim, by: end.line, day: end.day, unread };
    });
    // A pointer with no edge: the links that say which line it means were not given.
    return named.every((p) => claims.some((ref) => ref.line === p.line_id))
      ? found
      : [...found, { objection, state: 'unknown', unread: true }];
  });
}
