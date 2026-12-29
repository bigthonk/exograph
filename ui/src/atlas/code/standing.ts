// Whether a note line linked to code has been replaced since, as the note's own record
// says: `read` of the line at `detailed` gives `superseded_by`, the lines that replace it
// among those the caller may read (contract 4.4). The sentence about its dates is the
// Inspector's (`standing`), so both views say the same of one line. Nothing here says
// that code does what a line asks: a link and its drift compare bytes, not behaviour.

import type { NoteLoc, ObsLine, ReadArgs, ReadResult } from '../../api/generated';
import { currentDay, rawLine, standing, type DriftState, type Standing } from '../../provenance';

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

/** What a note's record says of one line on the reader's day. */
export interface LineStanding {
  state: Standing['state'];
  /** The sentence the Inspector says of the line on the same day. */
  text: string;
  /** Whether a newer line has taken its place by that day. */
  replaced: boolean;
  /** The lines that replace it, those dated later too, as far as the server listed them. */
  by: NoteLoc[];
  /** The byte cap shortened the record: a line that replaces it may be missing from it. */
  shortened: boolean;
}

export function standingOf(
  line: ObsLine,
  raw: string | undefined,
  read: ReadResult,
  now = new Date(),
): LineStanding {
  const lines = read.lines ?? [];
  // A line that replaces it in the same span says itself when it starts.
  const startOf = (loc: NoteLoc) => lineIn(read, loc)?.line.valid?.from;
  const day = currentDay(
    lines.map((l) => l.written),
    now,
  );
  const { state, text } = standing(line, day, { raw, startOf });
  const by = [...(line.superseded_by ?? [])];
  return {
    state,
    text,
    replaced: state === 'replaced',
    by,
    shortened: line.cut === true,
  };
}

/**
 * What the comparison of the cited code with the newest indexed version allows one to
 * say, and what it does not. `drift` is that of the anchor into the repository shown,
 * undefined when `links` did not give the anchor. Null when the chip says it all: the
 * bytes are the same and the line stands.
 */
export function codeText(drift: DriftState | undefined, replaced: boolean): string | null {
  switch (drift) {
    case undefined:
      return 'How this code compares with what the line cited was not listed.';
    case 'none':
      return replaced
        ? 'The code is as it was when the replaced line cited it. Nothing here shows that it follows the replacement.'
        : null;
    case 'changed':
      return replaced
        ? 'The code has changed since the replaced line cited it. Whether it follows the replacement is not shown here.'
        : 'The code has changed since this line cited it. Whether it still does what the line says is not shown here.';
    case 'gone':
      return 'The code this line cited is no longer in the newest version the server has indexed.';
    case 'unresolved':
      return 'The version this line cited is not available here, so the code could not be compared.';
  }
}
