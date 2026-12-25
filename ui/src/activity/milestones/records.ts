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

import type { NoteLoc, ObsLine } from '../../api/generated';
import { addDays, daysOf, isDay } from '../../briefing/time';
import { standing } from '../../provenance';
import { refKey, refOf, type History, type LineRef, type Options } from './types';

export interface Line {
  ref: LineRef;
  key: string;
  title: string;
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
  /** The dated lines of each note, oldest first, by `noteKey`. */
  dated: ReadonlyMap<string, readonly Dated[]>;
  /** The UTC day of `now`. */
  today: string;
  /** Every note was read, and no line lost a part to the server's size cap. */
  complete: boolean;
}

/** What a link may call a note: its path, with or without `.md`, its title or file name. */
export function namesOf({ path, title }: { path: string; title: string }): string[] {
  const bare = path.replace(/\.md$/, '');
  return [path, bare, title, bare.split('/').pop() ?? bare];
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
      if (record.cut) whole = false;
      const key = refKey(ref);
      const number = record.loc.lines?.[0];
      const line: Line = {
        ref,
        key,
        title: note.title,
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
    dated.set(key, [...(dated.get(key) ?? []), line]);
  }
  return { lines, notes, dated, today, complete: history.notes.complete && whole };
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
 * Whether a line tells of something at least a month older than its own stamp: material
 * brought in, not written as it happened.
 */
export function isBackfill(line: Line): boolean {
  const about = line.record.date === undefined ? undefined : daysOf(line.record.date);
  return about !== undefined && line.day !== undefined && about.last <= addDays(line.day, -30);
}

// ---- disputes ----

export interface Dispute {
  claim: Line;
  objection: Line;
  /** The line that replaced both, and from when; `day` is null when no server record says. */
  settled?: { by: Line; day: string | null };
}

const later = (a: string | null, b: string | null) =>
  a === null || b === null ? null : a > b ? a : b;

/**
 * The stated lines in effect that replaced `line`, directly or through one another, each
 * with the day from which it had. A guess, and a change still to come, replace nothing.
 */
function replacements(index: Index, line: Line): Map<string, string | null> {
  const found = new Map<string, string | null>();
  const queue: Array<{ line: Line; day: string | null }> = [{ line, day: '' }];
  for (let next = queue.shift(); next; next = queue.shift()) {
    for (const loc of next.line.record.superseded_by ?? []) {
      const ref = refOf(loc);
      const by = ref && index.lines.get(refKey(ref));
      if (!by || by.key === line.key || by.record.provenance !== 'stated') continue;
      const from = by.record.valid?.from;
      if (from !== undefined && from > index.today) continue;
      const day = later(next.day, by.day === undefined ? null : later(by.day, from ?? ''));
      const known = found.get(by.key);
      // Two ways to the same line: the earlier known day counts.
      if (known !== undefined && (day === null || (known !== null && known <= day))) continue;
      found.set(by.key, day);
      queue.push({ line: by, day });
    }
  }
  return found;
}

/**
 * Every `[contradiction]` line and the line it objects to. As in the context export
 * (examples/context-export), a dispute is settled by one stated line that replaced both
 * sides. A line that replaced only one of them leaves it open.
 */
export function disputes(index: Index): Dispute[] {
  const all = [...index.lines.values()];
  return all.flatMap((objection) => {
    if (objection.record.category !== 'contradiction') return [];
    return objection.record.pointers.flatMap((pointer): Dispute[] => {
      if (pointer.type !== 'contradicts' || !pointer.resolved) return [];
      // The server found the line; the pointer gives its note only by name. Two notes that
      // answer to it cannot be told apart, so then nothing is claimed.
      const named = all.filter(
        (l) =>
          l.ref.vault === objection.ref.vault &&
          l.ref.line === pointer.line_id &&
          l.key !== objection.key &&
          namesOf({ path: l.ref.note, title: l.title }).includes(pointer.target),
      );
      const [claim] = named;
      if (!claim || named.length > 1) return [];
      const ofClaim = replacements(index, claim);
      const settled = [...replacements(index, objection)]
        .flatMap(([key, day]) => {
          const by = index.lines.get(key);
          const other = ofClaim.get(key);
          return by && other !== undefined ? [{ by, key, day: later(day, other) }] : [];
        })
        .sort((a, b) => byDay({ key: a.key, day: a.day ?? '~' }, { key: b.key, day: b.day ?? '~' }))
        .at(0);
      return [
        settled
          ? { claim, objection, settled: { by: settled.by, day: settled.day } }
          : { claim, objection },
      ];
    });
  });
}
