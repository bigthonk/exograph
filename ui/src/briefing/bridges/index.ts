import type { GraphEdge, Link, NoteLoc, ObsLine } from '../../api/generated';
import { topFolder } from '../scope';
import { isDay } from '../time';

/** One representative passage per readable note. Undated notes can connect dated ones. */
export interface BridgeNote extends Pick<ObsLine, 'loc' | 'written' | 'provenance' | 'cut'> {
  title: string;
  /** Short subject labels for the passage, never words split out of its title. */
  concepts?: readonly string[];
  /** Stable across imports of one item. Defaults to the note's content checksum. */
  origin?: string;
  template?: boolean;
}

export interface BridgeInput {
  focus: Pick<NoteLoc, 'vault' | 'note'>;
  /** The viewer's current allowlist, including readable source notes. */
  visible: readonly BridgeNote[];
  edges: readonly GraphEdge[];
  /** Supplemental note relations, including endorsements and replacements absent from graph. */
  links?: readonly Link[];
}

type Endpoint = Pick<BridgeNote, 'loc' | 'title' | 'provenance'> & { written: string };

interface Path {
  kind: 'shared-citation' | 'chain';
  via: NoteLoc;
  /** Original directions. Both citations point to via, a chain runs in arrow order. */
  edges: [GraphEdge, GraphEdge];
  degree: number;
}

export interface Bridge {
  current: Endpoint;
  older: Endpoint;
  established: Path | null;
  inference: { concepts: string[]; whyNow: string; uncertainty: string };
  score: { evidence: number; path: number; concepts: number; hubPenalty: number; total: number };
}

export interface BridgeResult {
  status: 'ranked' | 'over-budget' | 'no-focus';
  bridges: Bridge[];
}

export const LIMITS = { notes: 2000, edges: 20000, concepts: 16, degree: 3, results: 3 } as const;

const key = (loc: BridgeInput['focus']) => JSON.stringify([loc.vault, loc.note]);

function endpoint({ loc, written, title, provenance }: BridgeNote): Endpoint | undefined {
  if (written && isDay(written)) return { loc, written, title, provenance };
}

interface Vertex {
  note: BridgeNote;
  // Copies share a neighbourhood for scoring and suppression, but a path
  // must be made of edges at the exact note locations.
  origin: string;
  peers: Set<string>;
  neighbours: Set<string>;
  out: Map<string, GraphEdge>;
  labels: Set<string>;
}

function graph({ visible, edges, links = [] }: BridgeInput) {
  const notes = visible.filter((note) => !note.template && !note.cut && !note.loc.cut);
  const imports = new Map<string, string>();
  for (const { loc, origin } of notes) {
    if (!origin) continue;
    const prior = imports.get(loc.checksum);
    if (!prior || origin < prior) imports.set(loc.checksum, origin);
  }
  const groups = new Map<string, Set<string>>();
  const nodes = new Map<string, Vertex>();
  for (const note of notes) {
    const origin = imports.get(note.loc.checksum) ?? note.loc.checksum;
    const peers = groups.get(origin) ?? new Set<string>();
    groups.set(origin, peers);
    const labels = new Set<string>();
    for (const raw of note.concepts ?? []) {
      if (raw.length > 80) continue;
      const label = raw.normalize('NFC').trim().toLowerCase();
      if (label) labels.add(label);
    }
    nodes.set(key(note.loc), {
      note,
      labels,
      origin,
      peers,
      neighbours: new Set(),
      out: new Map(),
    });
  }
  // Supplemental relations count towards degree and suppress direct pairs.
  // Only graph edges can contribute to a returned path.
  for (const { kind, from, to } of links) {
    if (kind !== 'relation' || !('note' in from) || !('note' in to) || from.cut || to.cut) continue;
    const a = nodes.get(key(from));
    const b = nodes.get(key(to));
    if (!a || !b || a.origin === b.origin) continue;
    a.peers.add(b.origin);
    b.peers.add(a.origin);
  }
  for (const edge of edges) {
    const { vault, note } = edge.to;
    if (edge.from.cut || edge.to.cut || edge.kind === 'anchor' || !vault || !note) continue;
    const a = key(edge.from);
    const b = key({ vault, note });
    const from = nodes.get(a);
    const to = nodes.get(b);
    if (!from || !to || from.origin === to.origin) continue;
    from.peers.add(to.origin);
    to.peers.add(from.origin);
    // Intact endpoints still rule out a novel connection on a cut edge.
    if (edge.cut) continue;
    from.neighbours.add(b);
    to.neighbours.add(a);
    // Parallel records add no weight. Prefer a citation, then a stable relation name.
    const old = from.out.get(b);
    if (
      !old ||
      (edge.kind === 'citation' && old.kind !== 'citation') ||
      (edge.kind === old.kind && (edge.name ?? '') < (old.name ?? ''))
    ) {
      from.out.set(b, edge);
    }
  }
  return nodes;
}

function points(path: Path): number {
  return (path.kind === 'shared-citation' ? 6 : 4) - (path.degree - 2);
}

// Walk only from the focus, through small neighbourhoods. Keep the strongest
// witness for each candidate, never adding points for copies or extra routes.
function pathsFrom(nodes: Map<string, Vertex>, id: string, focus: Vertex) {
  const paths = new Map<string, Path>();
  for (const middle of [...focus.neighbours].sort()) {
    const via = nodes.get(middle);
    if (!via || via.peers.size > LIMITS.degree) continue;
    const first = focus.out.get(middle);
    const last = via.out.get(id);
    for (const other of via.neighbours) {
      const candidate = nodes.get(other);
      if (!candidate || candidate.origin === focus.origin) continue;
      const back = candidate.out.get(middle);
      const next = via.out.get(other);
      const info = { via: via.note.loc, degree: via.peers.size };
      let path: Path;
      if (first?.kind === 'citation' && back?.kind === 'citation') {
        path = { ...info, kind: 'shared-citation', edges: [first, back] };
      } else if (first && next) {
        path = { ...info, kind: 'chain', edges: [first, next] };
      } else if (back && last) {
        path = { ...info, kind: 'chain', edges: [back, last] };
      } else continue;
      const old = paths.get(other);
      if (!old || points(path) > points(old)) paths.set(other, path);
    }
  }
  return paths;
}

// Document frequency among independent visible originals. Count only concepts
// that could contribute to this query.
function rareLabels(nodes: Map<string, Vertex>, focus: Vertex) {
  const sources = new Set<string>();
  const seen = new Map<string, Set<string>>();
  for (const label of focus.labels) seen.set(label, new Set());
  for (const { origin, labels } of nodes.values()) {
    sources.add(origin);
    for (const label of labels) seen.get(label)?.add(origin);
  }
  const ceiling = Math.max(2, Math.min(8, Math.floor(sources.size / 5)));
  return [...seen]
    .filter(([, ids]) => ids.size <= ceiling)
    .map(([label]) => label)
    .sort();
}

const day = 86_400_000;

export function rankBridges(input: BridgeInput): BridgeResult {
  if (
    input.visible.length > LIMITS.notes ||
    input.edges.length + (input.links?.length ?? 0) > LIMITS.edges ||
    input.visible.some((note) => (note.concepts?.length ?? 0) > LIMITS.concepts)
  ) {
    return { status: 'over-budget', bridges: [] };
  }
  const nodes = graph(input);
  const id = key(input.focus);
  const focus = nodes.get(id);
  const current = focus && endpoint(focus.note);
  if (!focus || !current) return { status: 'no-focus', bridges: [] };

  const paths = pathsFrom(nodes, id, focus);
  const rare = rareLabels(nodes, focus);
  const known = new Set([focus.origin, ...focus.peers]);

  const matches: Array<{ id: string; source: string; bridge: Bridge }> = [];
  for (const [other, node] of nodes) {
    if (known.has(node.origin)) continue;
    const older = endpoint(node.note);
    if (!older || older.written >= current.written) continue;
    const days = (Date.parse(current.written) - Date.parse(older.written)) / day;
    const across =
      older.loc.vault !== current.loc.vault ||
      topFolder(older.loc.note) !== topFolder(current.loc.note);
    if (!across && days < 90) continue;

    const established = paths.get(other) ?? null;
    const shared = rare.filter((label) => node.labels.has(label)).slice(0, 3);
    if (!established && shared.length < 2) continue;

    const evidence = established?.kind === 'shared-citation' ? points(established) : 0;
    const path = established?.kind === 'chain' ? points(established) : 0;
    const concepts = shared.length;
    const hubPenalty = node.peers.size > LIMITS.degree ? 2 : 0;
    const total = evidence + path + concepts - hubPenalty;
    if (total <= 0) continue;
    const gap = days === 1 ? 'one day' : `${days} days`;
    const reasons = [
      `The passage in “${current.title}” was recorded on ${current.written}, ${gap} after the one in “${older.title}”${across ? ' in another folder or vault' : ''}.`,
    ];
    if (established) {
      reasons.push(
        established.kind === 'shared-citation'
          ? `Both notes cite ${established.via.note}.`
          : `The notes connect through ${established.via.note}.`,
      );
    }
    if (shared.length)
      reasons.push(
        `The passages share ${shared.length === 1 ? 'the label' : 'these labels'} “${shared.join('”, “')}”.`,
      );
    matches.push({
      id: other,
      source: node.origin,
      bridge: {
        current,
        older,
        established,
        score: { evidence, path, concepts, hubPenalty, total },
        inference: {
          concepts: shared,
          whyNow: reasons.join(' '),
          uncertainty: established
            ? 'The links connect notes. Whether this older passage applies here is uncertain.'
            : 'The shared labels may mean different things in these passages.',
        },
      },
    });
  }

  const compare = (a: string, b: string) => (a === b ? 0 : a < b ? -1 : 1);
  matches.sort(
    (a, b) =>
      b.bridge.score.total - a.bridge.score.total ||
      compare(a.bridge.older.written, b.bridge.older.written) ||
      compare(a.id, b.id),
  );
  const bridges: Bridge[] = [];
  for (const { source, bridge } of matches) {
    if (known.has(source)) continue;
    known.add(source);
    bridges.push(bridge);
    if (bridges.length === LIMITS.results) break;
  }
  return { status: 'ranked', bridges };
}
