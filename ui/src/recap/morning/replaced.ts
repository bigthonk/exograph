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
import { rawLine, replacementsOn } from '../../provenance';
import { replacementStart } from '../../provenance/plain';

/** Calls of `read` for one recap, and how many of them run at once. */
export const READS = 60;
const IN_FLIGHT = 4;
/** Lines of a note that one answer of `read` holds. */
const SPAN = 400;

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
   * and undefined when the server shortened its record. A direct replacement we read
   * confirms the change even if a later correction was unavailable.
   */
  | { state: 'replaced'; count: number | undefined; by: Successor[]; confirmed: boolean }
  /** Not replaced yet: each line of `by` replaces it on a later day, `from` when that is known. */
  | { state: 'coming'; by: (Successor & { from: string | undefined })[] };

export interface Replaced {
  /** The detailed record, when this reading needed it and could read it. */
  recordOf: (vault: string, note: string, lineId: string) => LineRecord | undefined;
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
  /** A citation may name a line that no longer exists in an otherwise complete note. */
  optional?: Set<string>;
  /** Where the lines are, when that is known. */
  lines?: [number, number];
}

/** The lines `locs` names, those of a note together where one answer can hold them. */
function targetsOf(locs: readonly NoteLoc[]): Target[] {
  const targets: Target[] = [];
  const first = ({ lines }: NoteLoc) => lines?.[0] ?? 0;
  for (const { vault, note, line_id, lines } of [...locs].sort((a, b) => first(a) - first(b))) {
    if (line_id === undefined) continue;
    const near = targets.find(
      (target) =>
        target.vault === vault &&
        target.note === note &&
        (target.lines && lines ? lines[1] - target.lines[0] < SPAN : !target.lines && !lines),
    );
    if (!near) {
      targets.push({ vault, note, ids: new Set([line_id]), ...(lines ? { lines } : {}) });
      continue;
    }
    near.ids.add(line_id);
    if (near.lines && lines) near.lines = [near.lines[0], Math.max(near.lines[1], lines[1])];
  }
  return targets;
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
  {
    budget = READS,
    signal,
    citations,
  }: {
    budget?: number;
    signal?: AbortSignal;
    citations?: (
      recordOf: Replaced['recordOf'],
    ) => readonly { vault: string; note: string; line: string }[];
  } = {},
): Promise<Replaced> {
  const records = new Map<string, LineRecord>();
  /** Notes whose listing says that no line of them was replaced. */
  const untouched = new Set<string>();
  let gap: Replaced['gap'] = null;
  let reads = 0;

  /** Reads a note from the start, or from where its lines are, until it has them all. */
  const readNote = async ({ vault, note, ids, lines, optional }: Target) => {
    const missing = (except?: Set<string>) =>
      [...ids].some((id) => !except?.has(id) && !records.has(lineKey(vault, note, id)));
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
      const short = read.cut || read.loc.cut || (read.truncated && !read.next);
      if (short) gap ??= 'unavailable';
      for (const line of read.lines ?? []) {
        // Identical lines of one note share an id (contract 4.4): the first stands for them.
        const key = keyOf(line.loc);
        if (!records.has(key))
          records.set(key, {
            line: short ? { ...line, cut: true } : line,
            raw: rawLine(read, line),
          });
      }
      if (!read.truncated && !read.cut && !missing(optional)) return;
      // A next span that does not move on would be read for ever.
      if (!read.truncated || !read.next || (span && read.next[0] <= span[0])) break;
      span = read.next;
    }
    if (missing()) gap ??= 'unavailable';
  };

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

  /** The lines looked for: those of the recap, and every line that replaces one of them. */
  const wanted = new Set<string>();
  /** Reads the lines of a note, then what replaces them, and what replaces that. */
  const follow = async (target: Target) => {
    const met = new Set<string>();
    let targets = [target];
    while (targets.length > 0) {
      const next = new Map<string, NoteLoc>();
      for (const at of targets) {
        await readNote(at);
        for (const id of at.ids) {
          const key = lineKey(at.vault, at.note, id);
          wanted.add(key);
          met.add(key);
          for (const loc of records.get(key)?.line.superseded_by ?? []) next.set(keyOf(loc), loc);
        }
      }
      targets = targetsOf([...next].flatMap(([key, loc]) => (met.has(key) ? [] : loc)));
    }
  };
  // Each note with its replacements before the next one: what a limit leaves out is last on
  // the page.
  await inTurn(
    [...shown.values()].map((target) => () => follow(target)),
    IN_FLIGHT,
  );
  // A saved question can predate Activity. Its citations are known only after reading it.
  const recordOf: Replaced['recordOf'] = (vault, note, id) => records.get(lineKey(vault, note, id));
  const cited = new Map<string, Target>();
  for (const { vault, note, line } of citations?.(recordOf) ?? []) {
    const key = noteKey(vault, note);
    if (shown.get(key)?.ids.has(line)) continue;
    const target: Target = cited.get(key) ?? { vault, note, ids: new Set() };
    target.ids.add(line);
    target.optional = target.ids;
    cited.set(key, target);
  }
  await inTurn(
    [...cited.values()].map((target) => () => follow(target)),
    IN_FLIGHT,
  );
  // A shortened record may leave out the line that replaces it.
  if ([...wanted].some((key) => records.get(key)?.line.cut)) gap ??= 'unavailable';

  const startOf = (loc: NoteLoc) => records.get(keyOf(loc))?.line.valid?.from;
  /** The lines that had replaced `record` by `day`, by the rule every view goes by. */
  const started = ({ line, raw }: LineRecord, day: string) =>
    replacementsOn(line, day, { raw, startOf }).flatMap((by) => (by.started ? by.loc : []));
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
    recordOf,
    of: (vault, note, lineId, day) => {
      const key = lineKey(vault, note, lineId);
      const record = records.get(key);
      if (!record && untouched.has(noteKey(vault, note))) return { state: 'stands' };
      if (!record) return { state: 'unchecked' };
      const { line, raw } = record;
      const all = line.superseded_by ?? [];
      const direct = started(record, day);
      if (direct.length > 0) {
        return {
          state: 'replaced',
          confirmed: direct.some((loc) => {
            const by = records.get(keyOf(loc));
            return by && !by.line.cut;
          }),
          count: line.cut ? undefined : direct.length,
          by: ends(direct, key, day),
        };
      }
      if (line.cut) return { state: 'unchecked' };
      if (all.length === 0) return { state: 'stands' };
      // Its own end tells when its replacement starts only when it has just the one.
      const known = all.length === 1 ? replacementStart(line, { raw, startOf })?.day : undefined;
      return {
        state: 'coming',
        by: all.map((loc) => ({ ...successor(loc), from: startOf(loc) ?? known })),
      };
    },
    written: [...records.values()].map(({ line }) => line.written),
    gap,
    reads,
  };
}
