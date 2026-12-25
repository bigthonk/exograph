import { ApiError, type ApiClient, type PlainCallOptions } from '../../api/client';
import type { ActivityWrite, Graph, GraphEdge } from '../../api/generated';

export type Coverage = 'complete' | 'budget' | 'cursor' | 'unavailable' | 'denied' | 'incomplete';

type Page = { more: boolean; cursor?: string; cut?: true };
type Cursor = { cursor?: string };
type Reader = Pick<ApiClient, 'get'>;

// Keep every query parameter fixed except for the opaque cursor. A page can
// be shorter than the requested limit even when more writes share its second.
async function walk<P extends Page>(
  remaining: number,
  options: PlainCallOptions,
  read: (position: Cursor) => Promise<P>,
  collect: (page: P) => boolean,
): Promise<Coverage> {
  const seen = new Set<string>();
  let position: Cursor = {};
  let complete = true;
  while (remaining-- > 0) {
    options.signal?.throwIfAborted();
    let page: P;
    try {
      page = await read(position);
    } catch (error) {
      options.signal?.throwIfAborted();
      if (error instanceof ApiError) {
        if (error.unauthorized) throw error;
        if (error.status === 403 || error.status === 404) return 'denied';
      }
      return 'unavailable';
    }
    if (!collect(page) || page.cut) complete = false;
    if (!page.more) return complete ? 'complete' : 'incomplete';
    if (!page.cursor || seen.has(page.cursor)) return 'cursor';
    seen.add(page.cursor);
    position = { cursor: page.cursor };
  }
  return 'budget';
}

export async function activity(
  api: Reader,
  readable: Set<string>,
  since: number,
  now: number,
  options: PlainCallOptions,
) {
  const writes = new Map<string, ActivityWrite>();
  const query = {
    since: new Date(since).toISOString(),
    until: new Date(now).toISOString(),
    limit: 100,
  };
  const coverage = await walk(
    20,
    options,
    (position) => api.get('activity', { ...query, ...position }, options),
    (page) => {
      let complete = true;
      for (const write of page.writes) {
        const at = Date.parse(write.t);
        if (!readable.has(write.vault) || !Number.isFinite(at)) {
          complete = false;
          continue;
        }
        if (at < since || at > now) continue;
        if (write.cut || write.author.cut || write.lines.some((line) => line.cut)) complete = false;
        const id = JSON.stringify(['write', write.vault, write.write_id]);
        if (!writes.has(id)) writes.set(id, write);
      }
      return complete;
    },
  );
  if (coverage === 'denied') writes.clear();
  return { writes, coverage };
}

export function noteId(vault: string, path: string) {
  return JSON.stringify(['note', vault, path]);
}

function linkId({ kind, name, from, to }: GraphEdge) {
  return JSON.stringify(['link', from.vault, from.note, kind, name, to.vault, to.note, to.repo]);
}

export async function structure(api: Reader, readable: Set<string>, options: PlainCallOptions) {
  const notes = new Map<string, { vault: string; note: string }>();
  const links = new Map<string, GraphEdge>();
  const denied = new Set<string>();
  let coverage: Coverage = 'complete';
  let remaining = 30;
  // Only full vault queries, never a folder or an Atlas viewport.
  for (const vault of readable) {
    const before = notes.size;
    let total: number | undefined;
    const result = await walk(
      remaining,
      options,
      (position) => {
        remaining--;
        return api.get('graph', { vault, ...position }, options);
      },
      (page: Graph) => {
        const listing = page.vaults[0];
        if (!listing || listing.id !== vault || listing.cut || page.resolved) return false;
        total ??= listing.notes;
        if (listing.notes !== total) return false;
        for (const folder of listing.folders ?? []) {
          if (folder.cut) return false;
          for (const note of folder.notes) {
            if (note.cut || note.vault !== vault) return false;
            notes.set(noteId(vault, note.path), { vault, note: note.path });
          }
        }
        for (const edge of page.edges) {
          const { from, to } = edge;
          if (
            edge.cut ||
            from.cut ||
            to.cut ||
            from.vault !== vault ||
            !notes.has(noteId(vault, from.note))
          )
            return false;
          if (edge.kind === 'anchor' ? !to.repo : !to.vault || !readable.has(to.vault) || !to.note)
            return false;
          links.set(linkId(edge), edge);
        }
        return true;
      },
    );
    if (result === 'denied') denied.add(vault);
    if (result !== 'complete') coverage = result;
    else if (notes.size - before !== total) coverage = 'incomplete';
    if (result === 'budget') break;
  }
  return { notes, links, coverage, denied };
}
