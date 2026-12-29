import { MEMORY_CAP, type AtlasSnapshot, type VaultState } from '../data';
import { noteKey } from '../layout';
import { passes, type Filters, type Scene, type SceneEdge } from '../model';

export const MAX_HOPS = 6;
export const MAX_EDGES = 12_000;
// Atlas already caps notes. Sources on the first page have a separate budget.
export const MAX_SOURCES = MEMORY_CAP;

interface RecordRef {
  vault: string;
  path: string;
  title: string;
}

interface Step {
  key: string;
  reverse: boolean;
  kind: 'relation' | 'citation' | 'served';
  name: string;
}

export interface PathGraph {
  records: Map<string, RecordRef>;
  neighbours: Map<string, Step[]>;
  incomplete: boolean;
  unlisted: number;
  limited: boolean;
}

// Keep the map's access check (only placed records), and check the listing's
// date too. Atlas keeps old placements while the new listing is in flight.
export function pathGraph(
  scene: Scene,
  snapshot: AtlasSnapshot,
  filters: Filters,
  focusedVault: string | null,
  evidence: readonly SceneEdge[] = [],
): PathGraph {
  const records = new Map<string, RecordRef>();
  const neighbours = new Map<string, Step[]>();
  const { overview, asOf } = snapshot;
  let incomplete =
    !overview || overview.cut || !!snapshot.error || snapshot.pendingAsOf !== undefined;
  let limited = false;
  let unlisted = 0;
  let sources = 0;
  const current = new Map<string, VaultState>();
  const filtered = new Set<string>();
  // Spend both the shelf and edge budgets on the starting vault first.
  const vaults = overview?.vaults ?? [];
  const first = vaults.find((v) => v.id === focusedVault);
  const ordered = first ? [first, ...vaults.filter((v) => v !== first)] : vaults;
  for (const { id, notes } of ordered) {
    if (filters.hiddenVaults.has(id)) continue;
    const vault = snapshot.vaults.get(id);
    const layout = scene.vaults.get(id);
    if (!vault || vault.status !== 'ready' || vault.refreshing || vault.asOf !== asOf) {
      unlisted++;
      incomplete = true;
      continue;
    }
    if (vault.cut || vault.partial || vault.folder !== null || vault.loaded !== notes)
      incomplete = true;
    // drawnOf omits listings with zero derived notes. Only a complete,
    // empty listing rules out missing sources, which the overview never counts.
    if (!layout) {
      if (notes || vault.loaded || vault.total || vault.sources.length || vault.edges.length)
        incomplete = true;
      continue;
    }
    current.set(id, vault);
    for (const placed of layout.notes) {
      const { note, key } = placed;
      if (note.cut || note.vault !== id) {
        incomplete = true;
        continue;
      }
      if (!passes(filters, placed, focusedVault) || (asOf !== null && !note.valid_lines)) {
        filtered.add(key);
        continue;
      }
      records.set(key, note);
    }
    for (const source of layout.shelf) {
      if (sources === MAX_SOURCES) {
        limited = true;
        break;
      }
      sources++;
      records.set(noteKey(id, source.path), source);
    }
  }

  function connect(a: string, b: string, kind: Step['kind'], name: string) {
    if (a === b || filtered.has(a) || filtered.has(b)) return;
    if (!records.has(a) || !records.has(b)) {
      incomplete = true;
      return;
    }
    const add = (start: string, key: string, reverse: boolean) => {
      const list = neighbours.get(start) ?? [];
      list.push({ key, kind, name, reverse });
      neighbours.set(start, list);
    };
    add(a, b, false);
    add(b, a, true);
  }

  // Only the selected line has a read set on the map. It can span vaults.
  // The links tool does not take as_of, so never mix it into a past view.
  let scanned = 0;
  if (asOf === null) {
    for (const edge of evidence.slice(0, MAX_EDGES)) {
      scanned++;
      if (edge.kind !== 'evidence') continue;
      const to = edge.toNote?.note ?? edge.toShelf;
      if (to && !filters.hiddenVaults.has(to.vault))
        connect(edge.from.key, noteKey(to.vault, to.path), 'served', 'evidence');
    }
    if (evidence.length > scanned) limited = true;
  }
  // Count even discarded edges against the limit. Use the page edges so a
  // missing endpoint can be distinguished from one excluded by the filters.
  for (const [id, vault] of current) {
    const take = Math.min(vault.edges.length, MAX_EDGES - scanned);
    if (take < vault.edges.length) limited = true;
    scanned += take;
    for (const edge of vault.edges.slice(0, take)) {
      const { kind, from, to } = edge;
      if (kind === 'anchor' || filters.hiddenVaults.has(to.vault ?? id)) continue;
      if (from.vault !== id || !to.note || edge.cut || from.cut || to.cut) {
        incomplete = true;
        continue;
      }
      const a = noteKey(id, from.note);
      const b = noteKey(to.vault ?? id, to.note);
      const name = kind === 'citation' ? 'src' : (edge.name ?? 'relates_to');
      connect(a, b, kind, name);
    }
  }
  // Stable ties regardless of page or vault arrival order. Prefer a direct
  // citation over a parallel reference between the same two records.
  for (const list of neighbours.values())
    list.sort(
      (a, b) =>
        compare(a.key, b.key) ||
        compare(a.kind, b.kind) ||
        Number(a.reverse) - Number(b.reverse) ||
        compare(a.name, b.name),
    );
  return { records, neighbours, incomplete, limited, unlisted };
}

function compare(a: string, b: string) {
  return a < b ? -1 : a > b ? 1 : 0;
}

// Breadth first, in either direction. Mark on discovery so each record
// enters the queue once, even in a cycle or a dense set of equal routes.
export function findPath(graph: PathGraph, start: string, end: string) {
  const seen = new Set([start]);
  const queue: { key: string; steps: Step[] }[] = [{ key: start, steps: [] }];
  let truncated = false;
  for (const { key, steps } of queue) {
    for (const next of graph.neighbours.get(key) ?? []) {
      if (seen.has(next.key)) continue;
      if (steps.length === MAX_HOPS) {
        truncated = true;
        break;
      }
      const route = [...steps, next];
      if (next.key === end) return { steps: route, truncated: false };
      seen.add(next.key);
      queue.push({ key: next.key, steps: route });
    }
  }
  return { steps: null, truncated };
}
