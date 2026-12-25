import type { FocusEdge, FocusNode } from '../../atlas/focus/reader';

/** Caller must supply invented or already cleared topology, including the keys. */
export interface PortraitSnapshot {
  readonly source: 'fictional' | 'sanitized';
  readonly nodes: readonly Pick<FocusNode, 'key'>[];
  readonly edges: readonly Pick<FocusEdge, 'from' | 'to'>[];
}

export type PortraitInput =
  { snapshot: PortraitSnapshot } | { before: PortraitSnapshot; after: PortraitSnapshot };

interface Point {
  x: number;
  y: number;
}

export interface Panel {
  name: 'Snapshot' | 'Before' | 'After';
  dots: (Point & { radius: number })[];
  curves: string[];
}

// An undirected simple graph. A missing endpoint must not add a node
// or affect the placement of the other frame.
function connections(graph: PortraitSnapshot) {
  if (!['fictional', 'sanitized'].includes(graph.source)) {
    throw new Error('Expected fictional or sanitized portrait data.');
  }
  if (graph.nodes.length > 2048 || graph.edges.length > 16384) {
    throw new RangeError('Portrait input exceeds the print limit.');
  }
  const keys = new Map<string, Set<string>>();
  for (const { key } of graph.nodes) {
    if (typeof key !== 'string' || !key || keys.has(key)) {
      throw new Error('Expected distinct, nonempty portrait keys.');
    }
    keys.set(key, new Set());
  }
  for (const { from, to } of graph.edges) {
    const a = keys.get(from);
    const b = keys.get(to);
    if (a && b && from !== to) {
      a.add(to);
      b.add(from);
    }
  }
  return keys;
}

function fixed(n: number) {
  return Math.round(n * 100) / 100;
}

// One shared disc. Put well-connected nodes near its centre and give each
// successive point equal area, turning by the golden angle between points.
function place(rank: number, total: number): Point {
  const small = total <= 4;
  // Start halfway through the first equal-area band. A point at radius
  // zero would sit too close to the second hub on large plates.
  const r = small ? (total === 1 ? 0 : 182) : 298 * Math.sqrt((rank + 0.5) / total);
  const angle = small ? (rank * 2 * Math.PI) / total - 0.38 : rank * Math.PI * (3 - Math.sqrt(5));
  return { x: fixed(400 + r * Math.cos(angle)), y: fixed(466 + r * Math.sin(angle)) };
}

function arc(a: Point, b: Point): string {
  // Bend across the chord. Even a diameter displaces the midpoint by
  // less than 100 units and the control point stays on the paper.
  const x = fixed((a.x + b.x) / 2 + (a.y - b.y) * 0.33);
  const y = fixed((a.y + b.y) / 2 + (b.x - a.x) * 0.33);
  return `M${a.x} ${a.y}Q${x} ${y} ${b.x} ${b.y}`;
}

export function layout(input: PortraitInput) {
  const frames = 'snapshot' in input ? [input.snapshot] : [input.before, input.after];
  const graphs = frames.map(connections);
  // Start in code unit order to break ties independently of locale and input order.
  const keys = [...new Set(graphs.flatMap((graph) => [...graph.keys()]))].sort();
  const order = keys
    .map((key) => {
      const neighbors = new Set(graphs.flatMap((graph) => [...(graph.get(key) ?? [])]));
      return { key, degree: neighbors.size };
    })
    .sort((a, b) => b.degree - a.degree);
  const positions = new Map(order.map(({ key }, rank) => [key, place(rank, keys.length)]));
  const panels = graphs.map((graph, frame): Panel => {
    const dots: Panel['dots'] = [];
    const curves: string[] = [];
    for (const [key, point] of positions) {
      const adjacent = graph.get(key);
      if (!adjacent) continue;
      const radius = Math.min(
        10,
        2.4 + 1.6 * Math.sqrt(adjacent.size),
        165 / Math.sqrt(keys.length),
      );
      dots.push({ ...point, radius: fixed(radius) });
      for (const other of [...adjacent].sort()) {
        const end = positions.get(other);
        if (end && key < other) curves.push(arc(point, end));
      }
    }
    return {
      name: frames.length === 1 ? 'Snapshot' : frame === 0 ? 'Before' : 'After',
      dots,
      curves,
    };
  });
  const common = panels.reduce((n, panel) => n + panel.dots.length, 0) - keys.length;
  return { panels, common };
}
