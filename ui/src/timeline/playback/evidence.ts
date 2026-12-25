// What a note's reversals and predictions rest on: a `read` of the note, its `links`, and a
// `read` of the few notes that can hold the other half of one (a replacement, an objection, an
// outcome), for the cards of ../reflections. Asked for only when the reader opens it.

import { ApiError, type ApiClient } from '../../api/client';
import type { Link, ReadResult } from '../../api/generated';
import { isSource } from '../../provenance';
import type { Reflections } from '../reflections';

/** The most lines one `read` gives. */
const MAX_LINES = 2000;
/** What the server answers for a vault or a note that the viewer cannot read. */
const REFUSED: ReadonlySet<number> = new Set([403, 404]);
/** The most links asked for. */
const MAX_LINKS = 200;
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
  /** Not every note linked with it is known. */
  unsure: boolean;
}

function pathOf(read: ReadResult): string | undefined {
  return 'note' in read.loc ? read.loc.note : undefined;
}

/**
 * Reads `note`, then the notes that replace a line of it, and those linked with it either way
 * as the vault is now: an outcome points at its prediction, and not the other way round.
 * Rejects when the note itself cannot be read, when `signal` stops, and when the viewer is
 * signed out. Another call that fails is counted. `onRefused` hears of each refusal at once,
 * also when nobody waits for the rest: it may be the first sign that the vault closed.
 */
export async function readEvidence(
  api: Pick<ApiClient, 'call'>,
  note: EvidenceNote,
  signal: AbortSignal,
  onRefused: () => void,
): Promise<Evidence> {
  const { vault } = note;
  const heard = (error: unknown) => {
    // Also when the reader has left: a call that was only called off gives no such answer.
    if (error instanceof ApiError && REFUSED.has(error.status)) onRefused();
    throw error;
  };
  /** Null for a call the evidence can do without. */
  const spare = (error: unknown) => {
    signal.throwIfAborted();
    if (error instanceof ApiError && error.unauthorized) throw error;
    return null;
  };
  const read = (path: string) =>
    api
      .call('read', { vault, note: path, verbosity: 'detailed', max_lines: MAX_LINES }, { signal })
      .catch(heard);
  const [main, links] = await Promise.all([
    read(note.path),
    api
      .call(
        'links',
        { vault, note: note.path, direction: 'both', kind: ['relation'], limit: MAX_LINKS },
        { signal },
      )
      .catch(heard)
      .catch(spare),
  ]);
  signal.throwIfAborted();
  const path = pathOf(main) ?? note.path;
  const here = (end: Link['from']) => ('note' in end && end.vault === vault ? end.note : null);
  // Whatever replaced a line first: without it there is no card at all. Then what points at
  // the note, such as an outcome, and last what the note points at. Paths, never titles.
  const by = [
    ...(main.lines ?? []).flatMap((line) => line.superseded_by ?? []),
    ...(main.superseded ?? []).flatMap((entry) => entry.by),
  ].map(here);
  const edges = links?.edges ?? [];
  const inward = edges.filter(({ to }) => here(to) === path).map(({ from }) => here(from));
  const outward = edges.filter(({ from }) => here(from) === path).map(({ to }) => here(to));
  const others = [...new Set([...by, ...inward, ...outward])].flatMap((other) =>
    other === null || other === path || isSource(other) ? [] : [other],
  );
  const answers = await Promise.all(
    others.slice(0, MAX_LINKED).map((other) => read(other).catch(spare)),
  );
  signal.throwIfAborted();
  return {
    reads: [main, ...answers.flatMap((answer) => answer ?? [])],
    path,
    skipped: Math.max(0, others.length - MAX_LINKED),
    failed: answers.filter((answer) => answer === null).length,
    unsure: links === null || links.more || links.cut === true,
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
