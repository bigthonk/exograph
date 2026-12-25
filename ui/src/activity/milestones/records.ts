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
  /** Whether every link was read. */
  linked: boolean;
  /** The lines of each note, by `noteKey`. */
  within: ReadonlyMap<string, readonly Line[]>;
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
  const within = new Map<string, Line[]>();
  for (const line of lines.values()) {
    const key = noteKey(line.ref);
    const own = within.get(key);
    if (own) own.push(line);
    else within.set(key, [line]);
  }
  const objects = new Map<string, LineRef[]>();
  const cites = new Map<string, string[]>();
  for (const { name, from, to } of history.links?.records ?? []) {
    if (!isNote(from) || !isNote(to)) continue;
    const near = refOf(from);
    const far = refOf(to);
    if (!near) continue;
    const key = refKey(near);
    if (name === 'contradicts' && far) objects.set(key, [...(objects.get(key) ?? []), far]);
    if (name === 'src' && readable.includes(to.vault))
      cites.set(key, [...(cites.get(key) ?? []), to.note]);
  }
  const complete = history.notes.complete && whole;
  const linked = history.links?.complete === true;
  return { lines, notes, within, objects, cites, readable, linked, today, complete };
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

/** A line that replaced both sides of a dispute, and from when: undefined when not recorded. */
export interface Settlement {
  claim: Line;
  by: Line;
  day: string | undefined;
}

/** An objection, and what became of it and of one line it objects to. */
export interface Dispute {
  objection: Line;
  state: 'open' | 'settled' | 'unknown';
  /** Each on its own. What later replaced a settlement settles nothing anew. */
  settlements: Settlement[];
  /** A line that was not given could add a settlement. */
  unread: boolean;
}

/**
 * The stated lines that replaced `line`, directly or through one another. A guess and a change
 * still to come replace nothing. A line that was itself replaced before it started settled
 * nothing either, but what replaced it can. `unread` when a step was not given, or was cut
 * short.
 */
function replacements(index: Index, line: Line): { found: Set<string>; unread: boolean } {
  const found = new Set<string>();
  const never = new Set<string>();
  let unread = false;
  const startOf = (loc: NoteLoc) => {
    const ref = refOf(loc);
    const at = ref && index.lines.get(refKey(ref));
    return at && (at.record.valid?.from ?? null);
  };
  const queue = [line];
  for (let next = queue.shift(); next; next = queue.shift()) {
    if (next.record.cut) unread = true;
    for (const loc of next.record.superseded_by ?? []) {
      const ref = refOf(loc);
      const by = ref && index.lines.get(refKey(ref));
      // One out of reach is not mentioned, and not waited for either.
      if (!by && index.readable.includes(loc.vault)) unread = true;
      if (!by || by.key === line.key || by.record.provenance !== 'stated') continue;
      if (found.has(by.key)) continue;
      if (neverApplied({ ...by.record, raw: by.raw, startOf })) never.add(by.key);
      else if ((by.record.valid?.from ?? '') > index.today) continue;
      found.add(by.key);
      queue.push(by);
    }
  }
  for (const key of never) found.delete(key);
  return { found, unread };
}

/** From when a line replaced others: the day it was written, or took effect if later. */
function dayOf({ day, record }: Line): string | undefined {
  const from = record.valid?.from ?? '';
  return day !== undefined && from > day ? from : day;
}

/**
 * What became of every `[contradiction]` line, once for each line it objects to. As in the
 * context export (examples/context-export), a dispute is settled by one stated line that
 * replaced both sides. A line that replaced only one of them leaves it open.
 */
export function disputes(index: Index): Dispute[] {
  return [...index.lines.values()].flatMap((objection): Dispute[] => {
    const { category, pointers } = objection.record;
    if (category !== 'contradiction') return [];
    const mine = replacements(index, objection);
    // Nothing replaced the objection, so nothing replaced both sides.
    if (mine.found.size === 0 && !mine.unread) {
      return [{ objection, state: 'open', settlements: [], unread: false }];
    }
    const unknown: Dispute = { objection, state: 'unknown', settlements: [], unread: true };

    const named = pointers.filter((p) => p.type === 'contradicts' && p.resolved);
    const claims = new Map(
      (index.objects.get(objection.key) ?? []).map((ref) => [refKey(ref), ref]),
    );
    const refs = [...claims.values()];
    const found = refs
      .filter((ref) => refKey(ref) !== objection.key && index.readable.includes(ref.vault))
      .map((ref): Dispute => {
        const claim = index.lines.get(refKey(ref));
        if (!claim) return unknown;
        const theirs = replacements(index, claim);
        const both = [...mine.found].flatMap((key): Settlement[] => {
          const by = index.lines.get(key);
          return by && theirs.found.has(key) ? [{ claim, by, day: dayOf(by) }] : [];
        });
        const followed = new Set(both.flatMap(({ by }) => [...replacements(index, by).found]));
        // Something not read on one side can lead to what is known, or not, on the other.
        const unread = theirs.unread || (mine.unread && theirs.found.size > 0);
        return {
          objection,
          state: both.length > 0 ? 'settled' : unread ? 'unknown' : 'open',
          settlements: both.filter(({ by }) => !followed.has(by.key)),
          unread,
        };
      });
    // Which line a pointer means is in the links. An id alone can be a line of two notes, so
    // while links are missing each pointer needs a link of its own.
    const covered =
      named.every((p) => refs.some((ref) => ref.line === p.line_id)) &&
      (index.linked || refs.length >= named.length);
    return covered ? found : [...found, unknown];
  });
}
