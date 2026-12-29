// One comparison, never a cache across viewers or revisions. A pointer is a
// title in the writer's vault. Only read can turn that title into a note path.
import type { ApiClient } from '../api/client';
import type { NoteLoc, ObsLine, Pointer, ReadArgs, ReadResult } from '../api/generated';
import { holdsOn, rawLine, type NoteRow } from '../provenance';

export type Observation = Pick<Extract<NoteRow, { kind: 'observation' }>, 'line' | 'raw'>;

export function identity({ line }: Observation) {
  const { vault, note, line_id } = line.loc;
  return JSON.stringify([vault, note, line_id]);
}

const LIMIT = 32;
type Stop = 'cycle' | 'incomplete' | 'limit';

class Stopped extends Error {
  constructor(readonly reason: Stop) {
    super(reason);
  }
}

function reader(api: ApiClient, start: Observation, signal: AbortSignal, other?: Observation) {
  const { vault, note, checksum } = start.line.loc;
  const revisions = new Map([[note, checksum]]);
  if (other) {
    const loc = other.line.loc;
    if (loc.vault !== vault || (loc.note === note && loc.checksum !== checksum)) {
      throw new Stopped('incomplete');
    }
    revisions.set(loc.note, loc.checksum);
  }
  const pages = new Map<string, ReadResult>();
  let edges = 0;
  let requests = 0;

  // Bound both wide forks (including duplicate pointers) and long notes.
  return async (edge: Pointer | NoteLoc): Promise<Observation> => {
    if (++edges > LIMIT) throw new Stopped('limit');
    const exact = 'note' in edge ? edge : undefined;
    const target = 'target' in edge ? edge.target : edge.note;
    const id = edge.line_id;
    if (
      !id ||
      !target ||
      edge.cut ||
      ('resolved' in edge ? !edge.resolved : edge.vault !== vault)
    ) {
      throw new Stopped('incomplete');
    }
    let path = exact?.note;
    let args: ReadArgs = {
      note: target,
      vault,
      verbosity: 'detailed',
      ...(exact?.lines ? { lines: exact.lines } : {}),
    };
    for (;;) {
      signal.throwIfAborted();
      const key = JSON.stringify(args);
      let read = pages.get(key);
      if (!read) {
        if (++requests > LIMIT) throw new Stopped('limit');
        read = await api.call('read', args, { signal });
        pages.set(key, read);
      }
      const loc = read.loc;
      if (
        read.cut ||
        !('note' in loc) ||
        loc.cut ||
        loc.vault !== vault ||
        (read.vaults && !read.vaults.includes(vault)) ||
        (path && loc.note !== path) ||
        (exact && loc.checksum !== exact.checksum) ||
        (args.lines && loc.lines?.[0] !== args.lines[0]) ||
        (revisions.has(loc.note) && revisions.get(loc.note) !== loc.checksum)
      )
        throw new Stopped('incomplete');
      revisions.set(loc.note, loc.checksum);
      path = loc.note;
      const line = read.lines?.find((l) => l.loc.line_id === id);
      if (line) {
        if (
          line.cut ||
          line.loc.cut ||
          line.loc.vault !== vault ||
          line.loc.note !== loc.note ||
          line.loc.checksum !== loc.checksum
        ) {
          throw new Stopped('incomplete');
        }
        return { line, raw: rawLine(read, line) };
      }
      if (!read.truncated || !read.next || read.next[0] <= (args.lines?.[0] ?? 1)) {
        throw new Stopped('incomplete');
      }
      args = { ...args, lines: read.next };
    }
  };
}

export function correction({ line }: Observation) {
  return line.category === 'supersedes' || line.pointers.some((p) => p.type === 'supersedes');
}

export function visibleCorrections(visible: Observation[]) {
  const found = new Map<string, Observation>();
  for (const row of visible) {
    if (correction(row) && row.line.loc.line_id) found.set(identity(row), row);
  }
  return found;
}

// A fork can already have ended on the day shown. Walk both ways for
// discovery only. The trace itself goes exclusively from child to parent.
function* neighbors(line: ObsLine) {
  for (const p of line.pointers) {
    if (p.type === 'supersedes') yield p;
  }
  yield* line.superseded_by ?? [];
}

export async function choices(
  api: ApiClient,
  selected: Observation,
  visible: Observation[],
  asOf: string | undefined,
  signal: AbortSignal,
) {
  const load = reader(api, selected, signal);
  const found = visibleCorrections(visible);
  const queue = new Map([[identity(selected), selected]]);
  let stopped: Stop | undefined;
  for (const { line } of queue.values()) {
    for (const edge of neighbors(line)) {
      try {
        const next = await load(edge);
        if ('note' in edge && !correction(next)) throw new Stopped('incomplete');
        const key = identity(next);
        if (queue.has(key)) continue;
        queue.set(key, next);
        if (correction(next) && (!asOf || holdsOn(next.line, asOf))) found.set(key, next);
      } catch (error) {
        if (signal.aborted) return { found, stopped: 'incomplete' as const };
        if (error instanceof Stopped && error.reason === 'limit') {
          return { found, stopped: 'limit' as const };
        }
        stopped = 'incomplete';
      }
    }
  }
  return { found, stopped };
}

export type Comparison =
  | { stopped: Stop }
  | {
      shared: Observation[];
      roots: number;
      sameChain: boolean;
      left: Observation[];
      right: Observation[];
    };

export async function compare(
  api: ApiClient,
  first: Observation,
  second: Observation,
  signal: AbortSignal,
): Promise<Comparison> {
  let load: ReturnType<typeof reader>;
  const nodes = new Map<string, Observation>();
  const parents = new Map<string, Set<string>>();
  const visiting = new Set<string>();

  // Only a return to the active path is a cycle. Two paths may meet and
  // separate again. Recursion is bounded by the edge budget in load.
  async function visit(row: Observation): Promise<string> {
    if (row.line.cut || row.line.loc.cut || !row.line.loc.line_id) throw new Stopped('incomplete');
    const key = identity(row);
    if (visiting.has(key)) throw new Stopped('cycle');
    if (parents.has(key)) return key;
    visiting.add(key);
    nodes.set(key, row);
    const above = new Set<string>();
    for (const p of row.line.pointers) {
      if (p.cut) throw new Stopped('incomplete');
      if (p.type !== 'supersedes') continue;
      const parent = await load(p);
      above.add(await visit(parent));
    }
    if (!above.size && correction(row)) throw new Stopped('incomplete');
    visiting.delete(key);
    parents.set(key, above);
    return key;
  }

  function ancestry(tip: string) {
    const seen = new Set([tip]);
    for (const key of seen) {
      for (const parent of parents.get(key) ?? []) seen.add(parent);
    }
    return seen;
  }

  try {
    load = reader(api, first, signal, second);
    const a = ancestry(await visit(first));
    const b = ancestry(await visit(second));
    // Every parent of a shared line is shared too, but cannot be last.
    // Keep every incomparable maximum. Distance and dates cannot break ties.
    const older = new Set<string>();
    let roots = 0;
    for (const [key, above] of parents) {
      if (!above.size) roots++;
      if (a.has(key) && b.has(key)) for (const parent of above) older.add(parent);
    }
    const shared = [...nodes]
      .filter(([key]) => a.has(key) && b.has(key) && !older.has(key))
      .map(([, row]) => row);
    const sameChain = a.has(identity(second)) || b.has(identity(first));
    // Only show intermediate observations that lead back to a shared one.
    // parents is in postorder, so a parent is known before each child.
    const below = new Set(shared.map(identity));
    const left: Observation[] = [];
    const right: Observation[] = [];
    if (!sameChain) {
      for (const [key, above] of parents) {
        if (![...above].some((parent) => below.has(parent))) continue;
        below.add(key);
        const row = nodes.get(key);
        if (row && row !== first && row !== second) (a.has(key) ? left : right).push(row);
      }
    }
    return { shared, roots, sameChain, left, right };
  } catch (error) {
    return { stopped: error instanceof Stopped ? error.reason : 'incomplete' };
  }
}
