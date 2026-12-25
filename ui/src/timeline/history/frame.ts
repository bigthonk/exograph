// A frame from what each vault says of a day, with every link held to one rule: a link to
// a note of the scope is there only when that note is in the frame.

import type { GraphEdge } from '../../api/generated';
import { noteKey } from '../../atlas/layout';
import { isSource } from '../../provenance';
import { span } from '../model';
import type { Listing, Part } from './listing';
import type {
  Absence,
  Gap,
  HistoryEdge,
  HistoryFrame,
  HistoryNode,
  TimeMeaning,
  VaultCoverage,
} from './types';

/** A link of a day, before its far end is looked up. */
export interface Link {
  edge: GraphEdge;
  /** A line that counts on the day carries it. */
  dated: boolean;
  since?: string;
}

/** One vault on one day. */
export interface PartFrame {
  coverage: VaultCoverage;
  nodes: HistoryNode[];
  links: Link[];
  sourceDates: readonly string[];
  absent: ReadonlyMap<string, Absence>;
  linksUnread: ReadonlyMap<string, Gap>;
  /** What `HistoryFrame.listedLinks` is made of. */
  listedLinks: ReadonlyMap<string, readonly GraphEdge[]>;
}

/** What the reader worked out about one vault for the whole range. */
export interface PartHistory {
  /** Days on which something of it changed, or by date of effect may have, of any time. */
  changes: readonly string[];
  /** Whether `changes` holds all of them. */
  changesKnown: boolean;
  /** Nothing of the vault may be shown, its notes' places included. */
  closed?: true;
  /** It was found as it was listed at the start, so what was read may be used again. */
  steady: boolean;
  frame(day: string): PartFrame;
}

/** A vault this frame says nothing of. */
export function noneOf(part: Part, gap: Gap, total: number | null, time: TimeMeaning): PartFrame {
  return {
    coverage: {
      vault: part.vault,
      folder: part.folder,
      state: 'none',
      gaps: [gap],
      total,
      listed: 0,
      answered: 0,
      unplacedLines: time === 'knowledge' ? 0 : null,
    },
    nodes: [],
    links: [],
    sourceDates: [],
    absent: new Map(),
    linksUnread: new Map(),
    listedLinks: new Map(),
  };
}

/** The links of each listed note, by the note's id; null when the listing lacks some. */
export function linksListed(now: Listing): Map<string, readonly GraphEdge[]> | null {
  if (now.gaps.includes('cut')) return null;
  const links = new Map(
    now.notes.map((n): [string, GraphEdge[]] => [noteKey(n.vault, n.path), []]),
  );
  for (const edge of now.edges) links.get(noteKey(edge.from.vault, edge.from.note))?.push(edge);
  return links;
}

/** `answered` of the `listed` notes have an answer. */
export function stateOf(gaps: readonly Gap[], answered: number, listed: number) {
  if (gaps.length === 0) return 'whole';
  return answered === 0 && listed > 0 ? 'none' : 'part';
}

/** The far end of a link: its note's id, or the repository. */
export function farEnd({ from, to }: GraphEdge): string {
  return to.note === undefined ? (to.repo ?? '') : noteKey(to.vault ?? from.vault, to.note);
}

/** A link's id: its kind, its name and both ends. */
export function edgeId(edge: GraphEdge): string {
  const from = noteKey(edge.from.vault, edge.from.note);
  return JSON.stringify([edge.kind, edge.name ?? '', from, farEnd(edge)]);
}

/** A line about another line of its own note: no link between notes. */
export function isOwn(edge: GraphEdge): boolean {
  return farEnd(edge) === noteKey(edge.from.vault, edge.from.note);
}

/** Whether a note is one of the scope's. */
export function covers(part: Part, vault: string, path: string): boolean {
  return part.vault === vault && (part.folder === null || path.startsWith(`${part.folder}/`));
}

export function buildFrame(
  day: string,
  skipped: number,
  time: TimeMeaning,
  scope: readonly Part[],
  parts: readonly PartFrame[],
  readable: ReadonlySet<string>,
): HistoryFrame {
  const nodes = parts.flatMap((p) => p.nodes).sort(byId);
  const shown = new Set(nodes.map((n) => n.id));
  // A link names its far end. The server gives none into a vault that the viewer may not
  // read, but one can close on the way.
  const silent = new Set(
    parts.flatMap(({ coverage: { vault, state } }) => (state === 'none' ? [vault] : [])),
  );
  const told = ({ from, to }: GraphEdge) => {
    const vault = to.vault ?? from.vault;
    return to.note === undefined || (!silent.has(vault) && readable.has(vault));
  };
  const edges = new Map<string, HistoryEdge>();
  const undated = new Map<string, HistoryEdge>();
  for (const { edge, dated, since } of parts.flatMap((p) => p.links)) {
    const { note } = edge.to;
    const vault = edge.to.vault ?? edge.from.vault;
    const far = farEnd(edge);
    if (!told(edge)) continue;
    if (!shown.has(noteKey(edge.from.vault, edge.from.note))) continue;
    if (isOwn(edge)) continue;
    const toNote = note !== undefined && !isSource(note);
    const outside = toNote && !scope.some((part) => covers(part, vault, note));
    if (toNote && !outside && !shown.has(far)) continue;
    const id = edgeId(edge);
    const whole: HistoryEdge = {
      ...edge,
      id,
      ...(outside ? { outside } : {}),
      ...(since === undefined ? {} : { since }),
    };
    // Nothing read says when a note outside the scope was written down.
    const into = dated && !(outside && time === 'knowledge') ? edges : undated;
    const had = into.get(id);
    if (!had || byStamp(since ?? '', had.since ?? '') < 0) into.set(id, whole);
  }
  for (const id of edges.keys()) undated.delete(id);
  const coverage = parts.map((p) => p.coverage);
  // A vault that the frame says nothing of gives it no dates, and no evidence of its links.
  const telling = parts.filter((p) => p.coverage.state !== 'none');
  return {
    day,
    state: coverage.every((c) => c.state === 'whole')
      ? 'whole'
      : coverage.every((c) => c.state === 'none')
        ? 'missing'
        : 'part',
    nodes,
    edges: [...edges.values()].sort(byId),
    undatedEdges: [...undated.values()].sort(byId),
    coverage,
    sourceDates: [...new Set(telling.flatMap((p) => p.sourceDates))].sort(byStamp),
    skipped,
    absent: new Map(parts.flatMap((p) => [...p.absent])),
    linksUnread: new Map(parts.flatMap((p) => [...p.linksUnread])),
    listedLinks: new Map(
      telling.flatMap((p) =>
        [...p.listedLinks].map(([id, links]) => [id, new Set(links.filter(told).map(edgeId))]),
      ),
    ),
  };
}

/** Oldest first; a month or a year goes by its last day, from when it counts. */
export function byStamp(a: string, b: string): number {
  const [x, y] = [span(a)?.last ?? a, span(b)?.last ?? b];
  return x < y ? -1 : x > y ? 1 : 0;
}

function byId(a: { id: string }, b: { id: string }): number {
  return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
}
