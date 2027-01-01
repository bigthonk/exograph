import { hashString, seeded } from '../hash';
import { edgeValidOn, passes, type Scene, type SceneEdge, type Filters } from '../model';
import type { GraphNote } from '../types';

export interface Star {
  key: string;
  title: string;
  path: string;
  vault: string;
  kind: 'Note' | 'Source' | 'Repository';
  note?: GraphNote;
  x: number;
  y: number;
  z: number;
  radius: number;
  phase: number;
  links: Map<Star, Set<string>>;
}

export function network(
  scene: Scene,
  filters: Filters,
  vault: string | null,
  day: string | null,
  extra: readonly SceneEdge[],
) {
  const stars = new Map<string, Star>();
  const edges: { a: Star; b: Star }[] = [];
  const notes: Star[] = [];
  function add(
    key: string,
    title: string,
    path: string,
    owner: string,
    kind: Star['kind'],
    group: string,
  ) {
    const old = stars.get(key);
    if (old) return old;
    const random = seeded(hashString(key));
    const centre = seeded(hashString(group));
    const theta = centre() * Math.PI * 2;
    const offset = 0.12 + centre() * 0.17;
    const r = Math.sqrt(random()),
      a = random() * Math.PI * 2;
    const angle = a + 0.17 * Math.sin(5 * a) + r * 0.56;
    const star: Star = {
      key,
      title: title || path,
      path,
      vault: owner,
      kind,
      x: Math.cos(theta) * offset + 0.24 * Math.cos(angle) * r,
      y: Math.sin(theta) * offset + 0.2 * Math.sin(angle) * r,
      z: random() * 2 - 1,
      radius: 0.85 + random() ** 4 * 2.25,
      phase: random() * Math.PI * 2,
      links: new Map(),
    };
    stars.set(key, star);
    return star;
  }
  for (const p of scene.notes.values()) {
    const n = p.note;
    if (!passes(filters, p, vault) || (day !== null && !n.valid_lines)) continue;
    const s = add(p.key, n.title, n.path, n.vault, 'Note', n.vault + '/' + p.folder);
    s.note = n;
    notes.push(s);
  }
  function connect(a: Star, b: Star, label: string) {
    let kinds = a.links.get(b);
    if (!kinds) {
      kinds = new Set();
      a.links.set(b, kinds);
    }
    kinds.add(label);
  }
  for (const e of [...scene.edges, ...extra]) {
    const a = stars.get(e.from.key);
    if (!a || !edgeValidOn(e, day)) continue;
    let b = e.toNote ? stars.get(e.toNote.key) : undefined;
    const s = e.toShelf;
    if (s && !filters.hiddenVaults.has(s.vault))
      b = add(
        JSON.stringify(['source', s.vault, s.path]),
        s.title,
        s.path,
        s.vault,
        'Source',
        s.vault + '/sources',
      );
    if (e.toReef)
      b = add(
        JSON.stringify(['repo', e.toReef.repo]),
        e.toReef.repo,
        e.toReef.repo,
        '',
        'Repository',
        'code',
      );
    if (!b || a === b) continue;
    if (!a.links.has(b)) edges.push({ a, b });
    const label = (e.name || e.kind).replaceAll('_', ' ');
    connect(a, b, '→ ' + label);
    connect(b, a, '← ' + label);
  }
  const points = [...stars.values()];
  // Spread a single folder over the available space as well as a whole memory.
  let x0 = 1,
    x1 = -1,
    y0 = 1,
    y1 = -1;
  for (const p of points) {
    x0 = Math.min(x0, p.x);
    x1 = Math.max(x1, p.x);
    y0 = Math.min(y0, p.y);
    y1 = Math.max(y1, p.y);
  }
  const scale = 0.84 / Math.max(0.42, x1 - x0, y1 - y0);
  for (const p of points) {
    p.x = (p.x - (x0 + x1) / 2) * scale;
    p.y = (p.y - (y0 + y1) / 2) * scale;
    p.radius += Math.min(3, Math.log2(1 + p.links.size) * 0.48);
  }
  notes.sort((a, b) => b.links.size - a.links.size || (b.note?.lines ?? 0) - (a.note?.lines ?? 0));
  return { stars, points, edges, notes };
}
export type Network = ReturnType<typeof network>;

// Walk existing links outward from the selection. This is a traversal of the
// loaded graph. Observation dates are controlled separately by the scrubber.
export function traversal(graph: Network, start?: Star) {
  const seen = new Set<Star>();
  const result: Star[] = [];
  for (const root of [start, ...graph.notes, ...graph.points]) {
    if (!root || seen.has(root)) continue;
    seen.add(root);
    const queue = [root];
    for (const s of queue) {
      result.push(s);
      for (const neighbour of s.links.keys()) {
        if (seen.has(neighbour)) continue;
        seen.add(neighbour);
        queue.push(neighbour);
      }
    }
  }
  return result;
}
