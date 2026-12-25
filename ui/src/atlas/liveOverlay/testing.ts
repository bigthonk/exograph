// A small made-up map and memory for the tests: two gardens, a claim about a pump, and the
// agents who write and read there. No view imports it, and nothing here is anyone's.

import type { ApiClient } from '../../api/client';
import { ApiError } from '../../api/client';
import type { Link, LinksArgs, ReadArgs } from '../../api/generated';
import { finishedCall } from '../../live/fixture';
import type { LiveEvent } from '../../live/types';
import { buildScene, buildWorld, NO_FILTERS, type Scene } from '../model';
import {
  answers,
  CLAIM,
  COPIED,
  REINFORCED,
  VAULT,
  VISIT,
  type Memory,
} from '../resonance/testing';
import type { GraphEdge, GraphNote } from '../types';
import { sceneProject } from '../trails';

export { CLAIM, COPIED, NO_FILTERS, REINFORCED, VAULT, VISIT };

export const SHED = 'team/shed';
export const REPO = 'example.test/garden';

const noteOf = (path: string): GraphNote => ({
  vault: VAULT,
  path,
  title: path.replace('.md', ''),
  lines: 1,
  valid_lines: 1,
  cites: false,
  anchored: false,
  prov: { stated: 1, inferred: 0, hunch: 0, none: 0 },
  kinds: { human: 1, ai: 0 },
  categories: ['fact'],
  drifted: 0,
  superseded: 0,
});

/** An edge of the map between notes of the first garden. */
export function edge(from: string, to: string, name = 'relates_to'): GraphEdge {
  return {
    kind: 'relation',
    name,
    from: { vault: VAULT, note: from },
    to: { vault: VAULT, note: to },
  };
}

const NOTES = ['pump.md', 'digest.md', 'scout.md', 'beds.md'];
const SOURCES = ['sources/pump-log.md', 'sources/night-visit.md'];

/** The map with these notes; the shed is counted in the overview and not loaded. */
export function mapOf(
  notes: readonly string[] = NOTES,
  edges: readonly GraphEdge[] = [edge('digest.md', 'pump.md')],
  vaults: readonly string[] = [VAULT, SHED],
  repos: readonly string[] = [REPO],
): Scene {
  const world = buildWorld(
    vaults.map((id) => ({ id, notes: id === VAULT ? notes.length : 3 })),
    [...repos],
  );
  const loaded = {
    id: VAULT,
    folders: [{ path: '', notes: notes.map(noteOf) }],
    sources: SOURCES.map((path) => ({ path, title: path })),
    edges: [...edges],
  };
  return buildScene(world, vaults.includes(VAULT) ? [loaded] : []);
}

/** The map as it lies: one point of it is one pixel. */
export const CAMERA = {
  zoom: 1,
  project: ({ x, y }: { x: number; y: number }) => ({ x, y }),
};

export function projectOf(scene: Scene) {
  return sceneProject(scene, CAMERA, NO_FILTERS, null);
}

/** Two agents that write and one that reads, each in a session of its own. */
export const WRITER = { session: 's-ada', chain: ['person:ada', 'agent:ada-helper'] };
export const OTHER = { session: 's-ben', chain: ['person:ben', 'agent:ben-helper'] };
export const READER = { session: 's-kim', chain: ['person:kim', 'agent:kim-helper'] };

let seq = 100;

/** A call that has just finished. */
export function call(who: typeof WRITER, tool: string, event: Partial<LiveEvent> = {}): LiveEvent {
  seq += 1;
  return finishedCall({
    seq,
    t: new Date(Date.now()).toISOString(),
    ...who,
    tool,
    ...event,
  });
}

export function write(who: typeof WRITER, note: string, line_id = 'a00000000001'): LiveEvent {
  return call(who, 'note_append', { write: { vault: VAULT, note, line_ids: [line_id] } });
}

export function read(who: typeof WRITER, note: string, vault = VAULT): LiveEvent {
  const subject = { kind: 'note' as const, vault, note };
  return call(who, 'read', { subject, touched: [subject] });
}

export interface Asked {
  tool: string;
  args: ReadArgs & LinksArgs;
  signal: AbortSignal | undefined;
}

/**
 * A client that answers `read` and `links` from a memory, as the server would for this
 * viewer. `memory` may be changed between calls; a line not in it is still being indexed.
 */
export function memoryApi(memory: Memory, hidden: readonly string[] = []) {
  const state = { memory, hidden, links: [] as Link[] };
  const asked: Asked[] = [];
  const answer = (tool: string, args: Asked['args']): unknown => {
    const { reads, links } = answers(state.memory, state.hidden);
    if (tool === 'read') {
      const found = reads.find(
        ({ loc }) => 'note' in loc && loc.note === args.note && loc.vault === args.vault,
      );
      if (!found) throw new ApiError(404, 'not_found', 'No such note.');
      return found;
    }
    if (tool !== 'links') throw new Error(`no answer for ${tool}`);
    if (!reads.some(({ lines }) => lines?.some(({ loc }) => loc.line_id === args.line_id))) {
      throw new ApiError(409, 'not_indexed', 'The index cannot answer yet.');
    }
    const at = (end: Link['to']) =>
      'note' in end && end.line_id === args.line_id && end.note === args.note;
    const edges = [...links, ...state.links].filter(
      (link) =>
        args.kind?.includes(link.kind) &&
        (at(link.from) || (args.direction === 'both' && at(link.to))),
    );
    return { more: false, edges };
  };
  const api = {
    call: (tool: string, args: Asked['args'], options?: { signal?: AbortSignal }) => {
      asked.push({ tool, args, signal: options?.signal });
      return Promise.resolve().then(() => answer(tool, args));
    },
  } as unknown as Pick<ApiClient, 'call'>;
  return { api, asked, state };
}
