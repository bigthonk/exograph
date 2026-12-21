// The evidence trails of a write (design spec 8.6, the Tool/Atlas table): when a
// `note_append` lands, the new line grows in its note, and trails run back to its
// evidence nodes, from `links` `kind: ["evidence"]` called as the viewer, so they are
// cut to the viewer's reach like any other answer. A replay redraws what was fetched
// for the live call and calls no tool (spec 8.6: "Replay does not call the tools").

import { ApiError, type ApiClient } from '../../api/client';
import type { Link, LinkEnd, NoteLoc } from '../../api/generated';
import type { LiveEvent } from '../../live/types';
import type { AtlasPulse, FiringPlace } from '../firing';

/** At most this many of a write's new lines are traced, one `links` call each. */
export const EVIDENCE_LINES = 3;
/** Each line's evidence is asked for at most this many edges. */
const EVIDENCE_LIMIT = 50;
/**
 * A write is indexed a moment after it lands, and `links` answers `not_indexed` until
 * then: it is asked again after each of these waits (about 8s in all), then given up.
 */
export const INDEX_WAITS_MS = [250, 500, 1000, 2000, 4000] as const;
/** Answers kept for replays, newest last. */
const CACHE_SIZE = 200;

const cache = new Map<string, readonly Link[]>();

/** Forgets the answers kept for replays (tests). */
export function forgetEvidence() {
  cache.clear();
}

function keep(key: string, links: readonly Link[]) {
  cache.delete(key);
  cache.set(key, links);
  while (cache.size > CACHE_SIZE) {
    const oldest = cache.keys().next().value;
    if (oldest === undefined) break;
    cache.delete(oldest);
  }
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

/**
 * The evidence trails of a successful write, asking `links` for each new line (at most
 * EVIDENCE_LINES) unless an answer is kept, again while the new line is being indexed.
 * A replayed step only uses kept answers. A failed or aborted call adds no trail.
 */
export async function evidenceFor(
  event: LiveEvent,
  api: Pick<ApiClient, 'call'> | null,
  options: { replayed: boolean; signal: AbortSignal },
): Promise<AtlasPulse | null> {
  const write = event.ok ? event.write : undefined;
  if (!write || write.line_ids.length === 0) return null;
  const answers = await Promise.all(
    write.line_ids.slice(0, EVIDENCE_LINES).map(async (line): Promise<readonly Link[]> => {
      const key = `${write.vault}\u0000${write.note}\u0000${line}`;
      const known = cache.get(key);
      if (known) return known;
      if (options.replayed || !api) return [];
      const ask = () =>
        api.call(
          'links',
          {
            vault: write.vault,
            note: write.note,
            line_id: line,
            kind: ['evidence'],
            direction: 'out',
            limit: EVIDENCE_LIMIT,
          },
          { signal: options.signal },
        );
      for (let attempt = 0; ; attempt += 1) {
        try {
          const result = await ask();
          const edges = result.edges ?? [];
          keep(key, edges);
          return edges;
        } catch (error) {
          const wait = INDEX_WAITS_MS[attempt];
          const indexing = error instanceof ApiError && error.code === 'not_indexed';
          if (!indexing || wait === undefined || !(await pause(wait, options.signal))) return [];
        }
      }
    }),
  );
  return evidenceTrail(event, answers.flat());
}
