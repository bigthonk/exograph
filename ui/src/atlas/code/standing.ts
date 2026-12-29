// Whether a note line linked to code has been replaced since, as the note's own record
// says: `read` of the line at `detailed` gives `superseded_by`, the lines that replace it
// among those the caller may read (contract 4.4). The sentence about its dates is the
// Inspector's (`standing`), so both views say the same of one line. Nothing here says
// that code does what a line asks: a link and its drift compare bytes, not behaviour.

import type { ApiClient, ApiError } from '../../api/client';
import type { NoteLoc, ObsLine, ReadArgs, ReadResult } from '../../api/generated';
import { firstReplacementStart, rawLine, standing, type Standing } from '../../provenance';
import { lineKey, type Compared } from './anchors';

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
  if (loc.line_id === undefined) return undefined;
  const same = (read.lines ?? []).filter(
    (l) => l.loc.vault === loc.vault && l.loc.note === loc.note && l.loc.line_id === loc.line_id,
  );
  // Identical lines of one note share an id: the one at the place asked for, if it is there.
  const line = same.find((l) => l.loc.lines?.[0] === loc.lines?.[0]) ?? same[0];
  return line ? { line, raw: rawLine(read, line) } : undefined;
}

/** Whether a line that was not found may be in a part of the note the answer left out. */
export function readInPart(read: ReadResult): boolean {
  return read.truncated || read.cut === true;
}

// ---- what was read for one row ----

/** One `read`, answered or failed. */
export type Answer =
  { data: ReadResult; error?: undefined } | { data?: undefined; error: ApiError };

/** What was read for one linked line: its note, then the first lines that replace it. */
export interface RowReading {
  line: Answer;
  /** `answer` is null for a place that cannot be asked for (`lineRead`). */
  by: Array<{ loc: NoteLoc; answer: Answer | null }>;
}

/**
 * Reads the line at `loc`, then the first `REPLACEMENTS` lines its record says replace it,
 * each as the caller. A failed read is an answer of its own and never a rejection, so that
 * one line that cannot be read hides nothing but itself. `loc` must be a place that can be
 * asked for (`lineRead`): for another, nothing is read and the call throws.
 */
export async function readRow(
  api: Pick<ApiClient, 'call'>,
  loc: NoteLoc,
  signal?: AbortSignal,
): Promise<RowReading> {
  const ask = (args: ReadArgs): Promise<Answer> =>
    api.call('read', args, signal ? { signal } : undefined).then(
      (data) => ({ data }),
      (error: unknown) => ({ error: error as ApiError }),
    );
  const args = lineRead(loc);
  if (args === null) throw new Error('a line that cannot be asked for');
  const line = await ask(args);
  const found = line.data ? lineIn(line.data, loc) : undefined;
  const first = (found?.line.superseded_by ?? []).slice(0, REPLACEMENTS);
  const by = await Promise.all(
    first.map(async (to) => {
      const read = lineRead(to);
      return { loc: to, answer: read === null ? null : await ask(read) };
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

/** Every failure in a reading, the line's first. */
export function failuresOf(reading: RowReading): ApiError[] {
  return [reading.line, ...reading.by.map((b) => b.answer)].flatMap((a) =>
    a?.error ? [a.error] : [],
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
  const start = (loc: NoteLoc) => startOf(loc) ?? lineIn(read, loc)?.line.valid?.from;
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
  // Of the lines read with it: one of them may replace another of them too.
  const startOf = (to: NoteLoc) => {
    const answer = reading.by.find((b) => lineKey(b.loc) === lineKey(to))?.answer;
    return answer?.data ? lineIn(answer.data, to)?.line.valid?.from : undefined;
  };
  const view = standingOf(found.line, found.raw, read, startOf, day);
  const by = reading.by.map(({ loc: to, answer }): ReplacementView => {
    if (answer === null) return { kind: 'unasked' };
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

// ---- what the comparison of the code allows one to say ----

const AS_IT_WAS = {
  symbol: 'The symbol is as it was',
  lines: 'The cited lines are as they were',
  blob: 'The file is as it was',
};
const CHANGED = {
  symbol: 'The symbol has changed',
  lines: 'The cited lines have changed',
  blob: 'The file has changed',
};

/**
 * What the comparison of the cited code with the newest indexed version allows one to
 * say, and what it does not. It names what was compared (`basis`): for a symbol the server
 * could not parse, and for an anchor to a whole file, that is the file, not the symbol.
 * Null when the chip says it all: the symbol or the cited lines are the same, and the line
 * is not replaced.
 */
export function codeText(compared: Compared, replaced: boolean): string | null {
  if (compared === undefined) {
    return 'How this code compares with what the line cited is not known here.';
  }
  if (compared === 'mixed') {
    return 'This line cites this file more than once, and the comparisons differ. Open the line to see each.';
  }
  const what = compared.basis === 'lines' ? 'them' : 'it';
  const cited = `${replaced ? 'the replaced line' : 'this line'} cited ${what}`;
  switch (compared.drift) {
    case 'none':
      if (replaced) {
        return `${AS_IT_WAS[compared.basis]} when ${cited}. Nothing here shows that the code follows the replacement.`;
      }
      return compared.basis === 'blob'
        ? `${AS_IT_WAS.blob} when ${cited}: the whole file was compared, not this symbol alone.`
        : null;
    case 'changed': {
      const whole =
        compared.basis === 'blob'
          ? ' Only the whole file was compared, so this symbol may be as it was.'
          : '';
      return `${CHANGED[compared.basis]} since ${cited}.${whole} Whether the code does what ${
        replaced ? 'the replacement' : 'the line'
      } says is not shown here.`;
    }
    case 'gone':
      return 'The code this line cited is no longer in the newest version the server has indexed.';
    case 'unresolved':
      return 'The version this line cited is not available here, so the code could not be compared.';
  }
}
