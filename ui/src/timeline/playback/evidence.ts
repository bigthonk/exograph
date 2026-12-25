// What a note's reversals and predictions rest on: a `read` of the note, and of the few notes
// that can hold the other half of one (a replacement, an objection, an outcome), for the
// cards of ../reflections. Asked for only when the reader opens it.

import { ApiError, type ApiClient } from '../../api/client';
import type { ReadResult } from '../../api/generated';
import { isSource, noteTitle, textByLine } from '../../provenance';
import type { GraphHistory } from '../history';
import type { Reflections } from '../reflections';

/** The most lines one `read` gives. */
const MAX_LINES = 2000;
/** The most other notes read for one note. */
export const MAX_LINKED = 8;

export interface EvidenceNote {
  vault: string;
  path: string;
  title: string;
}

export interface Evidence {
  /** The note first, then the notes linked with it that could be read. */
  reads: ReadResult[];
  /** The note's own path, as the server names it. */
  path: string;
  /** Linked notes that were not asked for, to keep to `MAX_LINKED`. */
  skipped: number;
  /** Linked notes that could not be read. */
  failed: number;
}

/** The notes that a history's days show linked with `note`, in its vault, by path. */
export function linkedWith({ frames }: GraphHistory, { vault, path }: EvidenceNote): string[] {
  const found = new Set<string>();
  for (const { edges, undatedEdges } of frames) {
    for (const { from, to } of [...edges, ...undatedEdges]) {
      // A pointer at a line resolves only within its vault.
      if (from.vault !== vault || to.note === undefined || (to.vault ?? vault) !== vault) continue;
      if (isSource(to.note)) continue;
      if (from.note === path) found.add(to.note);
      else if (to.note === path) found.add(from.note);
    }
  }
  found.delete(path);
  return [...found].sort();
}

function pathOf(read: ReadResult): string | undefined {
  return 'note' in read.loc ? read.loc.note : undefined;
}

/**
 * Reads `note`, then the notes its own lines name and those of `linked`. Rejects when the
 * note itself cannot be read, when `signal` stops, and when the viewer is signed out. A
 * linked note that cannot be read is counted: it may just have closed.
 */
export async function readEvidence(
  api: Pick<ApiClient, 'call'>,
  note: EvidenceNote,
  linked: readonly string[],
  signal: AbortSignal,
): Promise<Evidence> {
  const { vault } = note;
  const read = (name: string) =>
    api.call(
      'read',
      { vault, note: name, verbosity: 'detailed', max_lines: MAX_LINES },
      { signal },
    );
  const main = await read(note.path);
  signal.throwIfAborted();
  const path = pathOf(main) ?? note.path;
  const own = new Set([
    note.path,
    path,
    path.replace(/\.md$/, ''),
    noteTitle(textByLine(main), path),
  ]);
  const lines = main.lines ?? [];
  // Whatever replaced a line first: without it there is no card at all.
  const by = [
    ...lines.flatMap((line) => line.superseded_by ?? []),
    ...(main.superseded ?? []).flatMap((entry) => entry.by),
  ].flatMap((loc) => (loc.vault === vault ? [loc.note] : []));
  const pointed = lines.flatMap((line) =>
    line.pointers.flatMap((p) => (p.resolved ? [p.target] : [])),
  );
  const names = [...new Set([...by, ...pointed, ...linked])].filter((name) => !own.has(name));
  const answers = await Promise.all(
    names.slice(0, MAX_LINKED).map((name) =>
      read(name).catch((error: unknown) => {
        signal.throwIfAborted();
        if (error instanceof ApiError && error.unauthorized) throw error;
        return null;
      }),
    ),
  );
  signal.throwIfAborted();
  // One note can be named by its path and by its title.
  const reads = new Map([[path, main]]);
  for (const answer of answers) {
    const at = answer ? pathOf(answer) : undefined;
    if (answer && at !== undefined && !reads.has(at)) reads.set(at, answer);
  }
  return {
    reads: [...reads.values()],
    path,
    skipped: Math.max(0, names.length - MAX_LINKED),
    failed: answers.filter((answer) => answer === null).length,
  };
}

/** The cards that show a line of the note: the linked notes have changes of their own. */
export function about(all: Reflections, vault: string, path: string): Reflections {
  type Entry = Reflections['unlinked'][number];
  const of = (...entries: ReadonlyArray<Entry | undefined>) =>
    entries.some((entry) => entry?.line.loc.vault === vault && entry.line.loc.note === path);
  const objects = (disputes: ReadonlyArray<{ entry: Entry }>) => disputes.map((d) => d.entry);
  return {
    ...all,
    changes: all.changes.filter((c) => of(c.before, c.after, ...objects(c.disputes))),
    predictions: all.predictions.filter((c) =>
      of(
        c.prediction,
        ...c.outcomes.map((o) => o.entry),
        ...c.aside.map((a) => a.entry),
        ...objects(c.disputes),
      ),
    ),
    open: all.open.filter((c) =>
      of(c.prediction, ...c.aside.map((a) => a.entry), ...objects(c.disputes)),
    ),
    withheld: all.withheld.filter((c) => of(c.before, c.after, ...objects(c.disputes))),
    unlinked: all.unlinked.filter((entry) => of(entry)),
  };
}

/** Whether there is no card, and no outcome without its prediction, to show. */
export function isEmpty(r: Reflections): boolean {
  const cards = [r.changes, r.predictions, r.open, r.withheld, r.unlinked];
  return cards.every((list) => list.length === 0);
}
