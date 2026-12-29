// Whether a note line linked to code has been replaced since, as the note's own record
// says: `read` of the line at `detailed` gives `superseded_by`, the lines that replace it
// among those the caller may read (contract 4.4). The sentence about its dates is the
// Inspector's (`standing`), so both views say the same of one line. Nothing here says
// that code does what a line asks: a link and its drift compare bytes, not behaviour.

import { ApiError, type ApiClient } from '../../api/client';
import type { NoteLoc, ObsLine, ReadArgs, ReadResult } from '../../api/generated';
import { firstReplacementStart, rawLine, standing, type Standing } from '../../provenance';

/** Lines that replace one line, read with it. */
export const REPLACEMENTS = 3;

/**
 * The `read` that gives one note line with its record. Null when the place cannot be
 * asked for: a line without an id, or a place the byte cap shortened.
 */
export function lineRead(loc: NoteLoc): ReadArgs | null {
  if (loc.line_id === undefined || loc.cut) return null;
  return {
    note: loc.note,
    vault: loc.vault,
    ...(loc.lines ? { lines: loc.lines } : {}),
    verbosity: 'detailed',
  };
}

/**
 * The line at `loc` in what was read of its note, with its text when that came too. Only
 * a line of the same vault, note and id is it: another line never stands in.
 */
export function lineIn(
  read: ReadResult,
  loc: NoteLoc,
): { line: ObsLine; raw: string | undefined } | undefined {
  const line = lineAmong(read.lines ?? [], loc);
  return line ? { line, raw: rawLine(read, line) } : undefined;
}

/** The line at `loc` among `lines`: of the same vault, note and id, and no other. */
function lineAmong(lines: readonly ObsLine[], loc: NoteLoc): ObsLine | undefined {
  if (loc.line_id === undefined) return undefined;
  const same = lines.filter(
    (l) => l.loc.vault === loc.vault && l.loc.note === loc.note && l.loc.line_id === loc.line_id,
  );
  // Identical lines of one note share an id: the one at the place asked for, if it is there.
  return same.find((l) => l.loc.lines?.[0] === loc.lines?.[0]) ?? same[0];
}

/**
 * Whether what was read for `asked` holds the line at `to` as a read of `to` would give it:
 * a line of that vault, note and id, at the place `to` names. Where `to` names no place,
 * only a read of the whole note tells. Identical lines of one note share an id, so one
 * elsewhere in the note, the replaced line too, is not it.
 */
function holds(read: ReadResult, asked: ReadArgs, to: NoteLoc): boolean {
  return (read.lines ?? []).some(
    ({ loc }) =>
      loc.vault === to.vault &&
      loc.note === to.note &&
      loc.line_id === to.line_id &&
      (to.lines ? loc.lines?.[0] === to.lines[0] : asked.lines === undefined),
  );
}

/** Whether a line that was not found may be in a part of the note the answer left out. */
export function readInPart(read: ReadResult): boolean {
  return read.truncated || read.cut === true;
}

// ---- what was read for one row ----

/** One `read`, answered or failed. */
export type Answer =
  { data: ReadResult; error?: undefined } | { data?: undefined; error: ApiError };

/**
 * A read that was not made: the server had asked for time, and that time is over at `until`
 * (as `Date.now()` counts). It says nothing of the answer that asked for the time.
 */
export interface Held {
  until: number;
  data?: undefined;
  error?: undefined;
}

/** What was read for one linked line: its note, then the first lines that replace it. */
export interface RowReading {
  line: Answer;
  /** `answer` is null for a place that cannot be asked for (`lineRead`). */
  by: Array<{ loc: NoteLoc; answer: Answer | Held | null }>;
}

/** The longest wait kept from one refusal, as the views' schedule keeps it (changes.ts). */
const LONGEST_WAIT_MS = 3_600_000;

/**
 * For each client, when the time its server last asked for with a failure (`Retry-After`)
 * is over. Until then no line that replaces another is asked for of that server. The
 * schedule keeps new readings away for that long, but a row whose reading was on its way
 * when the refusal came would go on to ask, also for the very line that was refused.
 *
 * Only that time is kept, and nothing of the failure. The client is the tab's and outlasts
 * a sign-in, and the failure answered one caller about one note: its message, code and
 * body are not for the row of another line to show, nor for whoever signs in next.
 */
const waits = new WeakMap<object, number>();

function refused(api: object, error: unknown) {
  if (!(error instanceof ApiError) || error.retryAfter === undefined || !(error.retryAfter > 0)) {
    return;
  }
  const until = Date.now() + Math.min(error.retryAfter * 1000, LONGEST_WAIT_MS);
  if ((waits.get(api) ?? 0) < until) waits.set(api, until);
}

/** When the wait that is still running for `api` is over. */
function waiting(api: object): number | undefined {
  const until = waits.get(api);
  if (until === undefined) return undefined;
  if (until <= Date.now()) {
    waits.delete(api);
    return undefined;
  }
  return until;
}

/**
 * Reads the line at `loc`, then the first `REPLACEMENTS` lines its record says replace it,
 * each as the caller. A failed read is an answer of its own and never a rejection, so that
 * one line that cannot be read hides nothing but itself. `failed` hears of each failure
 * when it happens, before the reading is whole: a wait the server asks for with it must not
 * depend on how long the other reads take. While such a wait runs, a line that replaces
 * another is not asked for, and `failed` hears nothing of it. Its answer is the read of the
 * line itself where that holds it already, as the read of a whole note holds a line that
 * replaces another in the same note. Else it is the time the wait is over (`Held`). `loc`
 * must be a place that can be asked for (`lineRead`): for another, nothing is read and the
 * call throws.
 */
export async function readRow(
  api: Pick<ApiClient, 'call'>,
  loc: NoteLoc,
  signal?: AbortSignal,
  failed?: (error: ApiError, of: 'line' | 'replacement') => void,
): Promise<RowReading> {
  const ask = (args: ReadArgs, of: 'line' | 'replacement'): Promise<Answer> =>
    api.call('read', args, signal ? { signal } : undefined).then(
      (data) => ({ data }),
      (error: unknown) => {
        refused(api, error);
        failed?.(error as ApiError, of);
        return { error: error as ApiError };
      },
    );
  const args = lineRead(loc);
  if (args === null) throw new Error('a line that cannot be asked for');
  const line = await ask(args, 'line');
  const found = line.data ? lineIn(line.data, loc) : undefined;
  const first = (found?.line.superseded_by ?? []).slice(0, REPLACEMENTS);
  const by = await Promise.all(
    first.map(async (to) => {
      const read = lineRead(to);
      if (read === null) return { loc: to, answer: null };
      const until = waiting(api);
      if (until === undefined) return { loc: to, answer: await ask(read, 'replacement') };
      // Not asked for. What the caller was just given of it is shown all the same.
      const inHand = line.data !== undefined && holds(line.data, args, to);
      return { loc: to, answer: inHand ? line : { until } };
    }),
  );
  return { line, by };
}

/**
 * The days the server dated the lines of a reading with. They tell its day where that is
 * ahead of the reader's (`currentDay`): one day for the whole row, and for the rows beside it.
 */
export function writtenIn(reading: RowReading): string[] {
  return [reading.line, ...reading.by.map((b) => b.answer)].flatMap((a) =>
    (a?.data?.lines ?? []).flatMap((l) => l.written ?? []),
  );
}

// ---- what a record says ----

/** What a note's record says of one line on the reader's day. */
export interface LineStanding {
  /**
   * As the Inspector's `standing`. `unknown` when the byte cap shortened the record and
   * what is left of it shows no replacement that has started: one may be missing.
   */
  state: Standing['state'] | 'unknown';
  /** The sentence the Inspector says of the line on the same day; null when unknown. */
  text: string | null;
  /** Whether a newer line has taken its place by that day. */
  replaced: boolean;
  /** The lines that replace it, those dated later too, as far as the server listed them. */
  by: NoteLoc[];
  /** The byte cap shortened the record: a line that replaces it may be missing from it. */
  shortened: boolean;
}

/** Said in place of a day, when a shortened record may have lost the first replacement. */
const REPLACED_SOME_DAY =
  'A newer line replaces this one. The day it was first replaced is not known here.';

/**
 * What the record of `line` says on `day`. `startOf` gives the day a replacing line starts,
 * where its own record was read. Without it, the end of `line` tells, unless that end is
 * its own (`standing`).
 */
export function standingOf(
  line: ObsLine,
  raw: string | undefined,
  read: ReadResult,
  startOf: (loc: NoteLoc) => string | undefined,
  day: string,
): LineStanding {
  // A line that replaces it in the same span says itself when it starts.
  const start = (loc: NoteLoc) => startOf(loc) ?? lineAmong(read.lines ?? [], loc)?.valid?.from;
  const { state, text } = standing(line, day, { raw, startOf: start });
  const by = [...(line.superseded_by ?? [])];
  const shortened = line.cut === true;
  if (shortened && state !== 'replaced') {
    return { state: 'unknown', text: null, replaced: false, by, shortened };
  }
  // The day comes from the server (the end it set on the line), or from the replacements
  // listed. Of a shortened list the earliest may be missing, so that day is not said.
  const dated = !shortened || firstReplacementStart(line, raw) !== undefined;
  return {
    state,
    text: dated ? text : REPLACED_SOME_DAY,
    replaced: state === 'replaced',
    by,
    shortened,
  };
}

/** A line that replaces the row's line, as far as it could be read. */
export type ReplacementView =
  /** Its place was shortened, so it was not asked for. */
  | { kind: 'unasked' }
  | { kind: 'failed'; error: ApiError }
  /** Not asked for until `until` (`Date.now()`): the server asked for time (`Held`). */
  | { kind: 'held'; until: number }
  /** Not in the answer: `inPart` when the answer left a part of the note out. */
  | { kind: 'absent'; inPart: boolean }
  | { kind: 'line'; loc: NoteLoc; raw: string | undefined; standing: LineStanding };

/** What a row says of its line. */
export type RowView =
  | { kind: 'failed'; error: ApiError }
  | { kind: 'absent'; inPart: boolean }
  | {
      kind: 'line';
      standing: LineStanding;
      /** The first replacements, in the server's order. */
      by: ReplacementView[];
      /** How many more replace it than were read. */
      more: number;
    };

/**
 * What a reading shows of the line at `loc` on `day`, one day for the line and the lines
 * that replace it. The day a replacement starts is taken from its own record where that was
 * read, so no line is called replaced before the line that replaces it has started.
 */
export function rowView(reading: RowReading, loc: NoteLoc, day: string): RowView {
  if (reading.line.error) return { kind: 'failed', error: reading.line.error };
  const read = reading.line.data;
  const found = lineIn(read, loc);
  if (!found) return { kind: 'absent', inPart: readInPart(read) };
  // Every line the reading holds, asked for or not: one of them may replace another.
  const held = [reading.line, ...reading.by.map((b) => b.answer)].flatMap(
    (a) => a?.data?.lines ?? [],
  );
  const startOf = (to: NoteLoc) => lineAmong(held, to)?.valid?.from;
  const view = standingOf(found.line, found.raw, read, startOf, day);
  const by = reading.by.map(({ loc: to, answer }): ReplacementView => {
    if (answer === null) return { kind: 'unasked' };
    if ('until' in answer) return { kind: 'held', until: answer.until };
    if (answer.error) return { kind: 'failed', error: answer.error };
    const line = lineIn(answer.data, to);
    if (!line) return { kind: 'absent', inPart: readInPart(answer.data) };
    return {
      kind: 'line',
      loc: to,
      raw: line.raw,
      standing: standingOf(line.line, line.raw, answer.data, startOf, day),
    };
  });
  return { kind: 'line', standing: view, by, more: Math.max(0, view.by.length - by.length) };
}
