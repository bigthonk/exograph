// The reading behind an export: the notes of the recap's projects at both ends of the
// period, listed again each time with the access the viewer has at that moment. It only
// asks for lists (`GET /api/session`, `GET /api/graph`), and any answer that is not whole
// makes the listing incomplete, from which nothing is made.

import type { ApiClient } from '../../api/client';
import type { GraphNote } from '../../api/generated';
import { inScope, type Scope } from '../../briefing/scope';
import { accessKey, type Listing, type ShareReading } from './selection';

/** The two days a reading is for, `YYYY-MM-DD`. */
export interface Ends {
  before: string;
  after: string;
}

export type ReadShare = (ends: Ends, signal: AbortSignal) => Promise<ShareReading>;

/** Pages of 200 notes for one project on one day. */
const PAGES = 50;

type Reader = Pick<ApiClient, 'get' | 'session'>;

export function shareReader(api: Reader, scopes: readonly Scope[], pages = PAGES): ReadShare {
  return async (ends, signal) => {
    const session = await api.session({ signal });
    // A project out of reach is not asked for, and not mentioned.
    const mine = scopes.filter((scope) => session.vaults.read.includes(scope.vault));
    const before = await list(api, mine, ends.before, pages, signal);
    const after = await list(api, mine, ends.after, pages, signal);
    const now = await api.session({ signal });
    signal.throwIfAborted();
    // The lists belong to one viewer and one reach, or to nobody.
    const steady = accessKey(now) === accessKey(session);
    return {
      session: now,
      before: { ...before, complete: before.complete && steady },
      after: { ...after, complete: after.complete && steady },
    };
  };
}

async function list(
  api: Reader,
  scopes: readonly Scope[],
  day: string,
  pages: number,
  signal: AbortSignal,
): Promise<Listing> {
  // Two projects can share notes: a vault, and a folder of it.
  const notes = new Map<string, GraphNote>();
  let complete = true;
  for (const scope of scopes) {
    const { vault, folder } = scope;
    const own = new Set<string>();
    const cursors = new Set<string>();
    let total: number | undefined;
    let cursor: string | undefined;
    for (let page = 0; ; page += 1) {
      if (page === pages) {
        complete = false;
        break;
      }
      const graph = await api.get(
        'graph',
        {
          vault,
          as_of: day,
          ...(folder === null ? {} : { folder }),
          ...(cursor === undefined ? {} : { cursor }),
        },
        { signal },
      );
      const listing = graph.vaults[0];
      if (graph.cut || graph.resolved?.date !== day || listing?.id !== vault || listing.cut) {
        complete = false;
        break;
      }
      total ??= listing.notes;
      if (listing.notes !== total) complete = false;
      for (const group of listing.folders ?? []) {
        if (group.cut) complete = false;
        for (const note of group.notes) {
          if (!inScope(scope, note.vault, note.path)) {
            complete = false;
            continue;
          }
          own.add(note.path);
          notes.set(JSON.stringify([vault, note.path]), note);
        }
      }
      if (!graph.more) break;
      if (graph.cursor === undefined || cursors.has(graph.cursor)) {
        complete = false;
        break;
      }
      cursors.add(graph.cursor);
      cursor = graph.cursor;
    }
    if (own.size !== total) complete = false;
  }
  return { day, notes: [...notes.values()], complete };
}
