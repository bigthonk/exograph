// The evidence trails of a write (design spec 8.6, the Tool/Atlas table): when a
// `note_append` lands, the new line grows in its note, and trails run back to its
// evidence nodes, from `links` `kind: ["evidence"]` called as the viewer, so they are
// cut to the viewer's reach like any other answer. A replay redraws what was fetched
// for the live call and calls no tool (spec 8.6: "Replay does not call the tools").

import { ApiError, type ApiClient } from '../../api/client';
import type { Link, LinkEnd, NoteLoc } from '../../api/generated';
import type { LiveEvent } from '../../live/types';
import type { AtlasPulse, FiringPlace } from '../firing';
import { isOwnCall } from '../../live/own';

/** At most this many of a write's new lines are traced, one `links` call each. */
export const EVIDENCE_LINES = 3;
/** Each line's evidence is asked for at most this many edges. */
const EVIDENCE_LIMIT = 50;
/**
 * A write is indexed a moment after it lands (0.8 to 4.5s seen), and `links` cannot find
 * the new line until then: it is asked again after each of these waits, about 15s in
 * all, as long as the Inspector waits for the index after a write (spec 8.4), then given
 * up.
 */
export const INDEX_WAITS_MS = [250, 500, 1000, 2000, 4000, 7000] as const;
/**
 * What `links` answers before a new line is indexed: `not_indexed` while its note is not
 * in the index at all (a new note), `not_found` while the note is but the line is not
 * yet (an append to a note already there).
 */
const INDEXING: ReadonlySet<string> = new Set(['not_indexed', 'not_found']);
/** Answers kept for replays, per viewer, least recently used first out. */
const CACHE_SIZE = 200;
/** Lookups in flight at once, across every write; more wait their turn. */
export const MAX_IN_FLIGHT = 2;
/** Lookups waiting for a turn; past this a trail is dropped, as it would come too late. */
export const MAX_WAITING = 6;

type Caller = Pick<ApiClient, 'call'>;

/**
 * One viewer's answers and lookups, for one API client. The client outlives a change of
 * credential (it reads the token on each call), so the store also names the viewer it
 * holds answers for, and starts empty for another: no viewer's replay draws trails
 * another viewer's `links` call found.
 */
interface Store {
  viewer: string;
  answers: Map<string, readonly Link[]>;
  pending: Map<string, Promise<readonly Link[]>>;
}

let stores = new WeakMap<Caller, Store>();
let active = 0;
let waiting: Array<() => void> = [];
/** Bumped by forgetEvidence, so a turn taken before it does not count after it. */
let generation = 0;

function storeOf(api: Caller, viewer: string): Store {
  let store = stores.get(api);
  if (store?.viewer !== viewer) {
    store = { viewer, answers: new Map(), pending: new Map() };
    stores.set(api, store);
  }
  return store;
}

/** Forgets every answer, lookup and turn (tests). */
export function forgetEvidence() {
  stores = new WeakMap();
  active = 0;
  waiting = [];
  generation += 1;
}

function lineKey(vault: string, note: string, line: string) {
  return `${vault}\u0000${note}\u0000${line}`;
}

/** A kept answer, made the most recently used. */
function recall(store: Store, key: string): readonly Link[] | undefined {
  const known = store.answers.get(key);
  if (known) {
    store.answers.delete(key);
    store.answers.set(key, known);
  }
  return known;
}

function keep(store: Store, key: string, links: readonly Link[]) {
  store.answers.delete(key);
  store.answers.set(key, links);
  while (store.answers.size > CACHE_SIZE) {
    const oldest = store.answers.keys().next().value;
    if (oldest === undefined) break;
    store.answers.delete(oldest);
  }
}

/**
 * A turn to call `links`: resolves to its release, or to null when too many wait already
 * or `signal` aborts first.
 */
function turn(signal: AbortSignal): Promise<(() => void) | null> {
  const taken = generation;
  const release = () => {
    if (taken !== generation) return;
    active -= 1;
    waiting.shift()?.();
  };
  if (signal.aborted) return Promise.resolve(null);
  if (active < MAX_IN_FLIGHT) {
    active += 1;
    return Promise.resolve(release);
  }
  if (waiting.length >= MAX_WAITING) return Promise.resolve(null);
  return new Promise((resolve) => {
    const go = () => {
      signal.removeEventListener('abort', stop);
      active += 1;
      resolve(release);
    };
    const stop = () => {
      waiting = waiting.filter((next) => next !== go);
      resolve(null);
    };
    waiting.push(go);
    signal.addEventListener('abort', stop, { once: true });
  });
}

/**
 * Whether a live event is one of the inspector's own line-evidence lookups: a `links`
 * call of the viewer's own (`via: "ui"` with the viewer's chain, `viewer`) on one
 * observation line, as the atlas makes for a
 * write's trails (and the page for a selected line's evidence). Known by its shape, not
 * by memory, so lookups loaded from history after a reload are known too. The trace
 * may list them under "Show my own calls", but they neither take the drawer's session
 * nor paint, live or replayed.
 */
export function isEvidenceLookup(event: LiveEvent, viewer?: readonly string[]): boolean {
  const subject = event.subject;
  return (
    event.tool === 'links' &&
    isOwnCall(event, viewer) &&
    subject?.line_id !== undefined &&
    subject.vault !== undefined &&
    subject.note !== undefined
  );
}

/** Waits `ms`; false when `signal` aborts first. */
function pause(ms: number, signal: AbortSignal): Promise<boolean> {
  if (signal.aborted) return Promise.resolve(false);
  return new Promise((resolve) => {
    const timer = window.setTimeout(() => {
      signal.removeEventListener('abort', stop);
      resolve(true);
    }, ms);
    const stop = () => {
      window.clearTimeout(timer);
      resolve(false);
    };
    signal.addEventListener('abort', stop, { once: true });
  });
}

function isNote(end: LinkEnd): end is NoteLoc {
  return 'note' in end;
}

/**
 * The trails of a write: from its note to each evidence note and each repository whose
 * code was read, once each. Its own note is not a trail. Null when there is none.
 */
export function evidenceTrail(event: LiveEvent, links: readonly Link[]): AtlasPulse | null {
  const write = event.write;
  if (!write) return null;
  const places: FiringPlace[] = [];
  const seen = new Set<string>();
  for (const link of links) {
    if (link.kind !== 'evidence') continue;
    const to = link.to;
    let place: FiringPlace;
    let id: string;
    if (isNote(to)) {
      if (to.vault === write.vault && to.note === write.note) continue;
      place = { vault: to.vault, note: to.note };
      id = `n:${to.vault}\u0000${to.note}`;
    } else if ('repo' in to) {
      place = { repo: to.repo };
      id = `r:${to.repo}`;
    } else {
      continue;
    }
    if (seen.has(id)) continue;
    seen.add(id);
    places.push(place);
  }
  if (places.length === 0) return null;
  return { kind: 'evidence', places, from: { vault: write.vault, note: write.note } };
}

interface Asking {
  replayed: boolean;
  signal: AbortSignal;
  viewer: string;
}

/**
 * What `links` gives as the evidence of a successful write's new lines (at most
 * EVIDENCE_LINES), unless an answer is kept, asked again while a line is being indexed. Two
 * that ask about one line at once share the call. A replayed step only uses kept answers.
 * A failed or aborted call gives nothing.
 */
export async function evidenceLinks(
  event: LiveEvent,
  api: Caller | null,
  options: Asking,
): Promise<readonly Link[]> {
  const write = event.ok ? event.write : undefined;
  if (!write || write.line_ids.length === 0 || !api) return [];
  const store = storeOf(api, options.viewer);
  const answers = await Promise.all(
    write.line_ids.slice(0, EVIDENCE_LINES).map((line): Promise<readonly Link[]> => {
      const key = lineKey(write.vault, write.note, line);
      const known = recall(store, key);
      if (known) return Promise.resolve(known);
      if (options.replayed) return Promise.resolve([]);
      // The same line asked about twice at once (a stream that started over) is asked once.
      const running = store.pending.get(key);
      if (running) return running;
      const lookup = lookUp(api, store, key, write.vault, write.note, line, options.signal);
      store.pending.set(key, lookup);
      void lookup.finally(() => {
        if (store.pending.get(key) === lookup) store.pending.delete(key);
      });
      return lookup;
    }),
  );
  return answers.flat();
}

/** The evidence trails of a successful write (`evidenceLinks`); null when there is none. */
export async function evidenceFor(
  event: LiveEvent,
  api: Caller | null,
  options: Asking,
): Promise<AtlasPulse | null> {
  return evidenceTrail(event, await evidenceLinks(event, api, options));
}

/** Asks `links` for one line's evidence, again while it is being indexed. */
async function lookUp(
  api: Caller,
  store: Store,
  key: string,
  vault: string,
  note: string,
  line: string,
  signal: AbortSignal,
): Promise<readonly Link[]> {
  for (let attempt = 0; ; attempt += 1) {
    const release = await turn(signal);
    if (!release) return [];
    const answer = await api
      .call(
        'links',
        { vault, note, line_id: line, kind: ['evidence'], direction: 'out', limit: EVIDENCE_LIMIT },
        { signal },
      )
      .then(
        (result): readonly Link[] => result.edges ?? [],
        (error: unknown) =>
          error instanceof ApiError && INDEXING.has(error.code) ? 'indexing' : 'failed',
      )
      .finally(release);
    if (typeof answer !== 'string') {
      keep(store, key, answer);
      return answer;
    }
    const wait = INDEX_WAITS_MS[attempt];
    if (answer === 'failed' || wait === undefined || !(await pause(wait, signal))) return [];
  }
}
