import type { ApiClient } from '../api/client';
import type { Lines, NoteLoc, ReadResult } from '../api/generated';
import { rawLine } from '../provenance';

export const DISPLAY_LIMIT = 3;

export interface DecisionRevision {
  loc: NoteLoc;
  raw: string;
  replacements: NoteLoc[];
}

export interface DecisionUpdate {
  previous: DecisionRevision;
  // Only a complete read of the selected note can establish that the line is gone.
  current: DecisionRevision | undefined;
  corrections: string[];
  removed: NoteLoc[];
}

function requireData(ok: unknown): asserts ok {
  if (!ok) throw new Error('Incomplete decision comparison');
}

// Search can miss a changed decision. Read the exact note by path and find the
// line by ID, even if it moved. A title match or a partial answer proves nothing.
async function findLine(api: ApiClient, target: NoteLoc, signal: AbortSignal) {
  const { vault, note, line_id } = target;
  let lines: Lines | undefined;
  let checksum: string | undefined;
  for (;;) {
    signal.throwIfAborted();
    const read: ReadResult = await api.call(
      'read',
      { vault, note, ...(lines ? { lines } : {}), verbosity: 'detailed' },
      { signal },
    );
    const { loc, next, truncated } = read;
    requireData(
      !read.cut &&
        !loc.cut &&
        'note' in loc &&
        loc.vault === vault &&
        loc.note === note &&
        loc.checksum &&
        (!checksum || checksum === loc.checksum) &&
        (!read.vaults || read.vaults.includes(vault)) &&
        Array.isArray(read.lines) &&
        typeof read.text === 'string' &&
        typeof truncated === 'boolean' &&
        truncated === Boolean(next) &&
        (lines || truncated ? loc.lines?.[0] === (lines?.[0] ?? 1) : !loc.lines),
    );
    checksum = loc.checksum;
    requireData(
      read.lines.every(
        (item) =>
          !item.cut &&
          !item.loc.cut &&
          item.loc.line_id &&
          item.loc.note === note &&
          item.loc.vault === vault &&
          item.loc.checksum === checksum,
      ),
    );
    const line = read.lines.find((item) => item.loc.line_id === line_id);
    if (line) {
      const raw = rawLine(read, line);
      requireData(raw);
      const by = read.superseded?.find((entry) => entry.line === line.loc.lines?.[0]);
      requireData(!by?.cut);
      // As on a search hit, either copy can have been shortened independently.
      const onLine = line.superseded_by ?? [];
      const onNote = by?.by ?? [];
      const replacements = onNote.length >= onLine.length ? onNote : onLine;
      requireData(
        replacements.every((r) => !r.cut && r.vault === vault && r.note && r.line_id && r.checksum),
      );
      return { loc: line.loc, raw, replacements };
    }
    if (!next) {
      // Missing detail at an unchanged revision is not a withdrawal.
      requireData(checksum !== target.checksum && (!lines || loc.lines?.[1] === lines[1]));
      return undefined;
    }
    requireData(
      loc.lines &&
        next[0] === loc.lines[1] + 1 &&
        next[0] > loc.lines[0] &&
        next[1] >= next[0] &&
        (!lines || next[1] === lines[1]),
    );
    lines = next;
  }
}

// A line ID changes with an edit. A correction leaves it intact and can
// live in another note, so even the same note checksum needs a fresh read.
function replacementId(loc: NoteLoc) {
  return JSON.stringify([loc.note, loc.line_id]);
}

export async function decisionUpdate(
  api: ApiClient,
  previous: DecisionRevision,
  signal: AbortSignal,
): Promise<DecisionUpdate | undefined> {
  const current = await findLine(api, previous.loc, signal);
  if (!current) return { previous, current, removed: [], corrections: [] };
  const before = new Set(previous.replacements.map(replacementId));
  const now = new Set(current.replacements.map(replacementId));
  const removed = previous.replacements.filter((r) => !now.has(replacementId(r)));
  const added = (r: NoteLoc) => !before.has(replacementId(r));
  if (previous.raw === current.raw && !removed.length && !current.replacements.some(added))
    return undefined;
  // New corrections come first even if they were beyond the preview's display limit.
  current.replacements = [...current.replacements].sort(
    (a, b) => Number(added(b)) - Number(added(a)),
  );
  const corrections = [];
  for (const loc of current.replacements.slice(0, DISPLAY_LIMIT)) {
    const correction = await findLine(api, loc, signal);
    requireData(correction && correction.loc.checksum === loc.checksum);
    corrections.push(correction.raw);
  }
  return { previous, current, removed, corrections };
}
