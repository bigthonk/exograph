// One reading for the morning recap: what the window reader found (../window), with the
// words and the places of the same answers, as the player (../player) takes them.
//
// The window reader gives references only. So the client it reads through keeps the pages
// it was given: the titles, the lines and the map then come from the very answers the
// counts were made from. Detailed notes tell what replaced a line, and which decisions
// the questions of this recap cite.

import { ApiError, type ApiClient } from '../../api/client';
import type { Activity, ActivityWrite, Graph, Session } from '../../api/generated';
import { layoutGroups, noteKey } from '../../atlas/layout';
import { buildScene, buildWorld, onlyVault, type LoadedVault } from '../../atlas/model';
import type { GraphEdge, GraphFolder, GraphNote } from '../../atlas/types';
import type { RecapChange, RecapGraph, RecapPlace } from '../player';
import { loadWindow, type RecapWindow, type Visit, type WriteChange } from '../window';
import { readEvidence } from './evidence';
import { keyOf, questionsIn, type Question, type Ref } from './questions';
import { READS, readReplaced, type Replaced } from './replaced';
import { readReports, reportsIn } from './reports';
import { viewerOf } from './seen';

export interface Reading {
  window: RecapWindow;
  /** The write as Activity gave it: its author, and the words of its lines. */
  rowOf: (write: WriteChange) => ActivityWrite | undefined;
  /** What a note, a source or a repository is called, when the listing names it. */
  titleOf: (end: GraphEdge['to']) => string | undefined;
  /** What became of the lines of the writes: whether a later line replaced one. */
  replaced: Replaced;
  questions: Question[];
  checkedReminders: Set<string>;
  deniedVaults: Set<string>;
  evidence: Awaited<ReturnType<typeof readEvidence>>;
  reports: Awaited<ReturnType<typeof readReports>>;
  /** What the player shows; null when there is no change, or no map to show it on. */
  play: { changes: RecapChange[]; graph: RecapGraph } | null;
}

export interface ReadingRequest {
  session: Session;
  /** What names this memory on this browser: never a token. */
  root: string;
  now: number;
  acknowledged: Visit | null;
  saved?: Ref[];
  /** How many times the usual number of pages to read. */
  further?: number;
  signal?: AbortSignal;
}

/** Whether the server shortened its answer: then it does not say all the viewer may read. */
export const isCut = ({ cut, caller, vaults }: Session) =>
  [cut, caller.cut, vaults.cut].includes(true);

/** Who reads, and what they may read: a reading holds for one such access. */
export const accessOf = (session: Session) =>
  JSON.stringify([viewerOf(session), [...session.vaults.read].sort(), isCut(session)]);

/**
 * The author a write may be shown with, on its card and in the replay alike. None when
 * Activity shortened the write or its author: what is left of a name is not shown as one.
 */
export const namedAuthor = (row: ActivityWrite | undefined) =>
  row === undefined || row.cut || row.author.cut ? undefined : row.author;

const PAGES = { activityPages: 20, graphPages: 30 };

const writeKey = (vault: string, id: string) => JSON.stringify([vault, id]);

/** The key of an edge's end on the map: a repository is no note of any vault. */
function endKey({ vault, note, repo }: GraphEdge['to']): string {
  return note === undefined ? `repo ${repo ?? ''}` : noteKey(vault ?? '', note);
}

const edgeKey = ({ kind, name, from, to }: GraphEdge) =>
  JSON.stringify([kind, name, endKey(from), endKey(to)]);

/** `api`, keeping the pages it answers. */
function recorded(api: Pick<ApiClient, 'get' | 'session'>) {
  const graphs = new Map<string, Graph[]>();
  const deniedVaults = new Set<string>();
  const writes = new Map<string, ActivityWrite>();
  const get: ApiClient['get'] = async (route, query, options) => {
    const vault = (query as { vault?: string } | undefined)?.vault ?? '';
    try {
      const page = await api.get(route, query, options);
      if (route === 'graph') {
        graphs.set(vault, [...(graphs.get(vault) ?? []), page as Graph]);
      } else if (route === 'activity') {
        for (const write of (page as Activity).writes) {
          const key = writeKey(write.vault, write.write_id);
          if (!writes.has(key)) writes.set(key, write);
        }
      }
      return page;
    } catch (error) {
      // Refused halfway: what was read of that vault is no longer this viewer's to see.
      if (
        route === 'graph' &&
        error instanceof ApiError &&
        [401, 403, 404].includes(error.status)
      ) {
        graphs.delete(vault);
        deniedVaults.add(vault);
      }
      throw error;
    }
  };
  return { api: { get, session: api.session.bind(api) }, graphs, writes, deniedVaults };
}

/** The pages of one vault as one listing, each note and source once. */
function merged(id: string, pages: readonly Graph[]): LoadedVault {
  const folders = new Map<string, Map<string, GraphNote>>();
  const sources = new Map<string, { path: string; title: string }>();
  const edges: GraphEdge[] = [];
  for (const page of pages) {
    edges.push(...page.edges);
    for (const listing of page.vaults) {
      if (listing.id !== id) continue;
      for (const source of listing.sources ?? []) sources.set(source.path, source);
      for (const { path, notes } of listing.folders ?? []) {
        const folder = folders.get(path) ?? new Map<string, GraphNote>();
        folders.set(path, folder);
        for (const note of notes) if (note.vault === id) folder.set(note.path, note);
      }
    }
  }
  return {
    id,
    folders: [...folders].map(([path, notes]): GraphFolder => ({
      path,
      notes: [...notes.values()],
    })),
    sources: [...sources.values()],
    edges,
  };
}

/** A title can only identify a note if we saw all the titles in its own vault.
 * Another vault's missing pages do not make this one ambiguous. */
function hasAllTitles({ id, folders }: LoadedVault, pages: readonly Graph[]) {
  if (pages.at(-1)?.more !== false) return false;
  const count = folders.reduce((n, folder) => n + folder.notes.length, 0);
  return pages.every(({ cut, resolved, vaults }) => {
    const listing = vaults[0];
    return (
      !cut &&
      !resolved &&
      listing?.id === id &&
      !listing.cut &&
      listing.notes === count &&
      !listing.folders?.some(
        (folder) => folder.cut || folder.notes.some((note) => note.cut || note.vault !== id),
      )
    );
  });
}

interface RecapMap {
  /** Everything with a place: notes, sources and repositories. */
  places: ReadonlyMap<string, RecapPlace>;
  notes: RecapPlace[];
  edges: GraphEdge[];
}

/** The listings on the map the Atlas draws of them: the same layout, so the same places. */
function mapOf(loaded: readonly LoadedVault[], graphs: ReadonlyMap<string, Graph[]>): RecapMap {
  const sizes = loaded.map(({ id, folders }) => ({
    id,
    notes: folders.reduce((n, folder) => n + folder.notes.length, 0),
  }));
  const repos = [
    ...new Set([...graphs.values()].flat().flatMap((page) => page.reefs.map(({ repo }) => repo))),
  ].sort();
  const only = onlyVault(sizes);
  const world =
    only === null
      ? buildWorld(sizes, repos)
      : layoutGroups(
          sizes,
          only,
          (loaded.find(({ id }) => id === only)?.folders ?? []).map((folder) => ({
            path: folder.path,
            notes: folder.notes.length,
          })),
          repos,
        );
  const scene = buildScene(
    world,
    loaded.map((vault) => ({ ...vault, edges: [] })),
  );
  const notes = [...scene.notes].map(([id, { x, y, note }]) => ({ id, x, y, title: note.title }));
  const places = new Map<string, RecapPlace>(notes.map((note) => [note.id, note]));
  for (const { shelf } of scene.vaults.values()) {
    for (const { vault, path, title, x, y, w, h } of shelf) {
      const id = noteKey(vault, path);
      places.set(id, { id, x: x + w / 2, y: y + h / 2, title });
    }
  }
  for (const { repo, x, y } of world.reefs) {
    const id = endKey({ repo });
    places.set(id, { id, x, y, title: repo });
  }
  return { places, notes, edges: loaded.flatMap((vault) => vault.edges) };
}

/**
 * The window's changes as the player takes them. Only a write has a time and an author.
 * A new note or link has neither, and is given none: it follows the first write to its
 * note, so that it plays with it, or comes last when no agent wrote to that note. A write
 * whose card names no author has no contributor here either. The player says in words how
 * many changes have no time and no contributor.
 */
function playOf(
  { changes }: RecapWindow,
  { places, notes, edges }: RecapMap,
  rowOf: Reading['rowOf'],
): Reading['play'] {
  if (changes.length === 0 || places.size === 0) return null;
  const at = '';
  const placeAt = (key: string) => places.get(key) ?? null;
  const waiting = new Map<string, RecapChange[]>();
  const changed = new Set<string>();
  for (const change of changes) {
    if (change.kind === 'write') continue;
    const key = noteKey(change.vault, change.note);
    const list = waiting.get(key) ?? [];
    waiting.set(key, list);
    if (change.kind === 'note') {
      list.push({ kind: 'note', id: key, at, place: placeAt(key) });
      continue;
    }
    const id = edgeKey(change.edge);
    changed.add(id);
    list.push({ kind: 'edge', id, at, from: placeAt(key), to: placeAt(endKey(change.edge.to)) });
  }
  const played: RecapChange[] = [];
  for (const change of changes) {
    if (change.kind !== 'write') continue;
    const key = noteKey(change.vault, change.note);
    const contributor = namedAuthor(rowOf(change))?.actor;
    for (const line of change.lineIds) {
      played.push({
        kind: 'observation',
        id: `${change.id} ${line}`,
        at: new Date(change.at).toISOString(),
        ...(contributor === undefined ? {} : { contributor }),
        place: placeAt(key),
      });
    }
    if (change.lineIds.length === 0) continue;
    played.push(...(waiting.get(key) ?? []));
    waiting.delete(key);
  }
  played.push(...[...waiting.values()].flat());
  if (played.length === 0) return null;
  // Around the changes, the relations between notes: every citation and anchor of the
  // memory would hide what the night added.
  const around = new Map<string, RecapGraph['edges'][number]>();
  for (const edge of edges) {
    const id = edgeKey(edge);
    if (edge.kind !== 'relation' || changed.has(id)) continue;
    around.set(id, { id, from: endKey(edge.from), to: endKey(edge.to) });
  }
  return { changes: played, graph: { notes, edges: [...around.values()] } };
}

/** Reads what changed since `acknowledged`. It writes nothing and moves no cutoff. */
export async function readMorning(
  api: Pick<ApiClient, 'get' | 'session' | 'call'>,
  { session, root, now, acknowledged, saved = [], further = 1, signal }: ReadingRequest,
): Promise<Reading> {
  const pages = recorded(api);
  const window = await loadWindow(pages.api, {
    session,
    root,
    now,
    acknowledged,
    activityPages: PAGES.activityPages * further,
    graphPages: PAGES.graphPages * further,
    ...(signal ? { signal } : {}),
  });
  const loaded = [...pages.graphs].map(([id, answers]) => merged(id, answers));
  const complete = new Set(
    loaded
      .filter((vault) => hasAllTitles(vault, pages.graphs.get(vault.id) ?? []))
      .map(({ id }) => id),
  );
  const map = mapOf(loaded, pages.graphs);
  // The notes in the order of the page, so that a limit leaves out what is shown last.
  const listed = new Map(
    loaded.flatMap(({ id, folders }) =>
      folders.flatMap(({ notes }) => notes.map((note) => [noteKey(id, note.path), note] as const)),
    ),
  );
  const writes = [...window.changes, ...window.late].filter((change) => change.kind === 'write');
  const rowOf: Reading['rowOf'] = ({ vault, writeId }) =>
    pages.writes.get(writeKey(vault, writeId));
  const { questions, citationsOf, detailed, carried } = questionsIn(
    writes,
    rowOf,
    [...listed.values()].filter(({ vault }) => complete.has(vault)),
    window.since,
    // An incomplete graph can omit an accessible note. Ask read for the saved
    // path directly, still matching the returned vault, path and line exactly.
    saved.filter(
      ({ vault, note }) =>
        session.vaults.read.includes(vault) &&
        !pages.deniedVaults.has(vault) &&
        (!complete.has(vault) || listed.has(noteKey(vault, note))),
    ),
  );
  const entries = reportsIn(writes, rowOf);
  for (const { write, cut } of entries) if (!cut) detailed.add(noteKey(write.vault, write.note));
  const replaced = await readReplaced(
    api,
    [...writes, ...carried.map(({ vault, note, line }) => ({ vault, note, lineIds: [line] }))],
    (vault, path) => {
      const key = noteKey(vault, path);
      if (detailed.has(key)) return undefined;
      const note = listed.get(key);
      return note?.cut ? undefined : note?.superseded;
    },
    { citations: citationsOf, budget: READS * further, ...(signal ? { signal } : {}) },
  );
  const items = [...questions.values()];
  const evidence = await readEvidence(api, items, replaced, READS * further, signal);
  const reports = await readReports(api, entries, replaced, READS * further, signal);
  // The window reader made sure of the access before these reads. They took time as well.
  if (
    (replaced.reads > 0 || entries.length > 0) &&
    accessOf(await api.session(signal ? { signal } : {})) !== accessOf(session)
  )
    throw new Error('Recap viewer changed during the reading.');
  signal?.throwIfAborted();
  return {
    window,
    rowOf,
    questions: items,
    checkedReminders: new Set(saved.map(keyOf)),
    deniedVaults: pages.deniedVaults,
    evidence,
    reports,
    titleOf: (end) => map.places.get(endKey(end))?.title,
    replaced,
    play: playOf(window, map, rowOf),
  };
}
