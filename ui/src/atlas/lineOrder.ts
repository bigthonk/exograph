// The order in which the panel of a note lists its lines: what holds comes first.

import type { NoteLoc } from '../api/generated';
import { replacedCount } from '../provenance';
import type { ShownLine } from './NoteLines';

/**
 * `lines` with those that hold on `day` first, then those that start later, then those
 * replaced or ended by then; in the order of the file within each. A line replaced only
 * after `day` still holds, though the list marks it as superseded when it shows now.
 * `startOf` tells when a line of the note starts to hold.
 */
export function currentFirst(
  lines: readonly ShownLine[],
  day: string,
  startOf: (loc: NoteLoc) => string | undefined,
): ShownLine[] {
  const rank = ({ line, raw }: ShownLine) => {
    if (replacedCount(line, day, { raw, startOf }) > 0) return 2;
    if (line.valid?.to !== undefined && line.valid.to <= day) return 2;
    return line.valid !== undefined && line.valid.from > day ? 1 : 0;
  };
  const ranked = lines.map((shown) => ({ shown, rank: rank(shown) }));
  return ranked.sort((a, b) => a.rank - b.rank).map(({ shown }) => shown);
}
