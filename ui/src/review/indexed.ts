// Whether the index has caught up with a write made from the inbox (design spec 8.4):
// the new line ids read back from the note, and for a replacement the original line's
// `superseded_by` names one of them. Until then the item keeps its pending mark.

import type { ApiClient } from '../api/client';
import type { AppendResult, ObsLine } from '../api/generated';

/** Poll the queue and the comparison on the same schedule (spec 8.4). */
export const INDEX_WAIT_MS = 15_000;
export const INDEX_POLL_MS = 1_000;

export interface IndexCheck {
  /** Where the lines were written, and their numbers and ids. */
  written: Pick<AppendResult, 'vault' | 'note' | 'written'>;
  /** The line a replacement supersedes; absent for an endorsement. */
  replaces?: ObsLine | undefined;
  /** A replacement whose original line has not been read back yet. */
  replacesRequired?: boolean;
}

async function linesAt(
  api: ApiClient,
  vault: string,
  note: string,
  from: number,
  to: number,
  signal: AbortSignal,
): Promise<ObsLine[]> {
  const read = await api.call(
    'read',
    { vault, note, lines: [from, to], verbosity: 'detailed' },
    { signal },
  );
  return read.lines ?? [];
}

/** True once the index shows the write; false while it does not, or cannot be read. */
export async function isIndexed(
  api: ApiClient,
  check: IndexCheck,
  signal: AbortSignal,
): Promise<boolean> {
  const { vault, note, written } = check.written;
  if (written.length === 0) return true;
  const numbers = written.map((w) => w.line);
  const ids = new Set(written.map((w) => w.line_id));
  try {
    const lines = await linesAt(
      api,
      vault,
      note,
      Math.min(...numbers),
      Math.max(...numbers),
      signal,
    );
    const shown = new Set(lines.map((l) => l.loc.line_id));
    if (![...ids].every((id) => shown.has(id))) return false;
    const original = check.replaces;
    if (!original) return !check.replacesRequired;
    const at = original.loc.lines?.[0];
    if (at === undefined) return false;
    const now = await linesAt(api, original.loc.vault, original.loc.note, at, at, signal);
    const line = now.find((l) => l.loc.line_id === original.loc.line_id);
    return (line?.superseded_by ?? []).some(
      (by) => by.line_id !== undefined && ids.has(by.line_id),
    );
  } catch {
    return false;
  }
}
