// Whether a later line replaced one that the recap shows, and which line holds instead.
//
// Activity gives the words of a write and not what became of them, and a replacement that a
// person wrote is not in Activity at all. The note's own record has both: `superseded_by`
// names every line that replaces one, whoever wrote it. So the notes the recap shows are
// read, but for those whose listing says that none of their lines was replaced.
//
// What could not be read is said to be unchecked, never taken for a line that still holds.

import { ApiError, type ApiClient } from '../../api/client';
import type { NoteLoc, ObsLine, ReadArgs, ReadResult } from '../../api/generated';
import { noteKey } from '../../atlas/layout';
import { inTurn } from '../../briefing/load';
import { rawLine, replacedCount } from '../../provenance';
import { replacementStart } from '../../provenance/plain';

/** Calls of `read` for one recap, and how many of them run at once. */
export const READS = 60;
const IN_FLIGHT = 4;

/** Lines of one note that the recap shows. */
export interface Place {
  vault: string;
  note: string;
  lineIds: readonly string[];
}

export interface LineRecord {
  line: ObsLine;
  /** The line as its file has it, when its text was read. */
  raw: string | undefined;
}

/** A line that replaces another: where it is, and its record when it was read. */
export interface Successor {
  loc: NoteLoc;
  record: LineRecord | undefined;
}

export type Fate =
  /** No line replaces it. */
  | { state: 'stands' }
  /** Its record was not read, so a line may have replaced it. */
  | { state: 'unchecked' }
  /**
   * Replaced. `by` holds the lines that stand at the end of its replacements, so a line
   * corrected twice leads to the last correction. `count` is how many replace it directly,
   * and undefined when the server shortened its record.
   */
  | { state: 'replaced'; count: number | undefined; by: Successor[] }
  /** It still holds: its replacements start on a later day, the first of them on `from`. */
  | { state: 'coming'; from: string | undefined; by: Successor[] };

export interface Replaced {
  /** What became of a line by `day` (`YYYY-MM-DD`). */
  of: (vault: string, note: string, lineId: string, day: string) => Fate;
  /** The days the lines read were written on, as their stamps say (`currentDay`). */
  written: (string | undefined)[];
  /** Why something is unchecked: the limit on reads, or an answer that did not give it. */
  gap: 'budget' | 'unavailable' | null;
  /** How often `read` was called. */
  reads: number;
}

const lineKey = (vault: string, note: string, line: string) => JSON.stringify([vault, note, line]);
const keyOf = ({ vault, note, line_id }: NoteLoc) => lineKey(vault, note, line_id ?? '');

interface Target {
  vault: string;
  note: string;
  ids: Set<string>;
  /** Where the lines are, when that is known. */
  lines?: [number, number];
}

/** The lines `locs` names, each note once. */
function targetsOf(locs: readonly NoteLoc[]): Target[] {
  const targets = new Map<string, Target>();
  for (const { vault, note, line_id, lines } of locs) {
    if (line_id === undefined) continue;
    const key = noteKey(vault, note);
    const known = targets.get(key);
    if (!known) {
      targets.set(key, { vault, note, ids: new Set([line_id]), ...(lines ? { lines } : {}) });
      continue;
    }
    known.ids.add(line_id);
    if (known.lines && lines)
      known.lines = [Math.min(known.lines[0], lines[0]), Math.max(known.lines[1], lines[1])];
    else delete known.lines;
  }
  return [...targets.values()];
}

/**
 * Reads the records of the lines in `places` and of those that replace them, to the end of
 * each chain. `supersededIn` gives how many lines of a note the listing says are replaced,
 * or undefined when it does not say. Rejects only when it is stopped or signed out.
 */
export async function readReplaced(
  api: Pick<ApiClient, 'call'>,
  places: readonly Place[],
  supersededIn: (vault: string, note: string) => number | undefined,
  { budget = READS, signal }: { budget?: number; signal?: AbortSignal } = {},
): Promise<Replaced> {
  const records = new Map<string, LineRecord>();
  /** Notes whose listing says that no line of them was replaced. */
  const untouched = new Set<string>();
  let gap: Replaced['gap'] = null;
  let reads = 0;

  /** Reads a note from the start, or from where its lines are, until it has them all. */
  const readNote = async ({ vault, note, ids, lines }: Target) => {
    const missing = () => [...ids].some((id) => !records.has(lineKey(vault, note, id)));
    let span = lines;
    while (missing()) {
      if (reads >= budget) {
        gap = 'budget';
        return;
      }
      reads += 1;
      const args: ReadArgs = {
        vault,
        note,
        verbosity: 'detailed',
        ...(span ? { lines: span } : {}),
      };
      let read: ReadResult;
      try {
        read = await api.call('read', args, signal ? { signal } : {});
      } catch (error) {
        signal?.throwIfAborted();
        if (error instanceof ApiError && error.unauthorized) throw error;
        break;
      }
      for (const line of read.lines ?? []) {
        // Identical lines of one note share an id (contract 4.4): the first stands for them.
        const key = keyOf(line.loc);
        if (!records.has(key)) records.set(key, { line, raw: rawLine(read, line) });
      }
      // A next span that does not move on would be read for ever.
      if (!read.truncated || !read.next || (span && read.next[0] <= span[0])) break;
      span = read.next;
    }
    if (missing()) gap ??= 'unavailable';
  };
  /** A shortened record that names no replacement does not say that there is none. */
  const says = ({ line }: LineRecord) => !line.cut || (line.superseded_by ?? []).length > 0;

  const shown = new Map<string, Target>();
  for (const { vault, note, lineIds } of places) {
    const key = noteKey(vault, note);
    if (lineIds.length === 0) continue;
    if (supersededIn(vault, note) === 0) {
      untouched.add(key);
      continue;
    }
    const target = shown.get(key) ?? { vault, note, ids: new Set() };
    for (const id of lineIds) target.ids.add(id);
    shown.set(key, target);
  }
  const chase = async (targets: readonly Target[]) => {
    await inTurn(
      targets.map((target) => () => readNote(target)),
      IN_FLIGHT,
    );
  };
  await chase([...shown.values()]);

  if ([...records.values()].some((record) => !says(record))) gap ??= 'unavailable';

  // What replaces them, and what replaces that. Each line is looked for once.
  const met = new Set<string>();
  let frontier = [...shown.values()].flatMap(({ vault, note, ids }) =>
    [...ids].map((id) => lineKey(vault, note, id)),
  );
  while (frontier.length > 0) {
    for (const key of frontier) met.add(key);
    const next = new Map<string, NoteLoc>();
    for (const key of frontier)
      for (const loc of records.get(key)?.line.superseded_by ?? [])
        if (!met.has(keyOf(loc))) next.set(keyOf(loc), loc);
    await chase(targetsOf([...next.values()].filter((loc) => !records.has(keyOf(loc)))));
    frontier = [...next.keys()];
  }

  const startOf = (loc: NoteLoc) => records.get(keyOf(loc))?.line.valid?.from;
  /** The lines that had replaced `record` by `day`, by the rule every view goes by. */
  const started = ({ line, raw }: LineRecord, day: string) =>
    (line.superseded_by ?? []).filter(
      (loc) => replacedCount({ ...line, superseded_by: [loc] }, day, { raw, startOf }) > 0,
    );
  const successor = (loc: NoteLoc): Successor => ({ loc, record: records.get(keyOf(loc)) });

  /** Where the replacements in `direct` lead by `day`. */
  const ends = (direct: readonly NoteLoc[], from: string, day: string): Successor[] => {
    const seen = new Set([from]);
    const last: Successor[] = [];
    const queue = [...direct];
    for (let loc = queue.shift(); loc; loc = queue.shift()) {
      if (seen.has(keyOf(loc))) continue;
      seen.add(keyOf(loc));
      const found = successor(loc);
      const later = found.record ? started(found.record, day) : [];
      if (later.length === 0) last.push(found);
      else queue.push(...later);
    }
    // Lines that replace each other in a circle have no last one.
    return last.length > 0 ? last : direct.map(successor);
  };

  return {
    of: (vault, note, lineId, day) => {
      if (untouched.has(noteKey(vault, note))) return { state: 'stands' };
      const key = lineKey(vault, note, lineId);
      const record = records.get(key);
      if (!record || !says(record)) return { state: 'unchecked' };
      const { line, raw } = record;
      const all = line.superseded_by ?? [];
      if (all.length === 0) return { state: 'stands' };
      const direct = started(record, day);
      if (direct.length > 0) {
        return {
          state: 'replaced',
          count: line.cut ? undefined : direct.length,
          by: ends(direct, key, day),
        };
      }
      return {
        state: 'coming',
        from: replacementStart(line, { raw, startOf })?.day,
        by: all.map(successor),
      };
    },
    written: [...records.values()].map(({ line }) => line.written),
    gap,
    reads,
  };
}
