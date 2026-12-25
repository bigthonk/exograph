// The order in which the panel of a note lists its lines: what holds comes first.

import type { NoteLoc } from '../api/generated';
import { currentDay, replacedCount } from '../provenance';
import type { ShownLine } from './NoteLines';

/**
 * `lines` with those that hold first, then those that start on a later day, then those
 * replaced or ended; in the order of the file within each. Replaced is what the list marks
 * as superseded. `day` is the past day shown, or null for now, and `startOf` tells when a
 * line of the note starts to hold.
 */
export function currentFirst(
  lines: readonly ShownLine[],
  day: string | null,
  startOf: (loc: NoteLoc) => string | undefined,
  now = new Date(),
): ShownLine[] {
  const on =
    day ??
    currentDay(
      lines.map(({ line }) => line.written),
      now,
    );
  const rank = ({ line, raw }: ShownLine) => {
    if (replacedCount(line, day ?? undefined, { raw, startOf }) > 0) return 2;
    if (line.valid?.to !== undefined && line.valid.to <= on) return 2;
    return line.valid !== undefined && line.valid.from > on ? 1 : 0;
  };
  const ranked = lines.map((shown) => ({ shown, rank: rank(shown) }));
  return ranked.sort((a, b) => a.rank - b.rank).map(({ shown }) => shown);
}
