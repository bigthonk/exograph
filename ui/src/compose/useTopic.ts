// The note a topic names: the one with that title (or path) in the vault, else a new one
// at a path made from it. A browse read, outside the write session: the composer reads
// the note it settles on in its own session, for the checksum it writes with.

import { useEffect, useEffectEvent, useState } from 'react';

import { ApiError, type ApiClient } from '../api/client';
import { useSession } from '../app/session-context';
import { canRestore } from './access';
import type { CaptureDraft } from './capture-request';
import type { Lines } from '../api/generated';
import { noteTitle } from '../provenance';
import { titleIn } from './note-change';
import { topicPath, topicProblem } from './plain';
import { wholeNote } from './useComposer';

export const TOPIC_DEBOUNCE_MS = 250;

export type Topic =
  /** Nothing to look up yet: empty, or not a title a note can have. */
  | { state: 'none' }
  | { state: 'looking' }
  /** `titled`: found by the topic as a title, or made from it; else it is a path typed. */
  | { state: 'found'; note: string; titled: boolean }
  /** The title names several notes: the person picks one. */
  | { state: 'several'; notes: string[] }
  | { state: 'failed'; message: string };

/** How many topics may share the start of a path before the person is asked for another. */
const MAX_NAMESAKES = 9;

/** Titles as the server matches them: whole, in any case. */
export const sameTitle = (a: string, b: string) =>
  a.trim().toLowerCase() === b.trim().toLowerCase();

async function lookUp(
  api: ApiClient,
  vault: string,
  name: string,
  signal: AbortSignal,
): Promise<Topic> {
  const read = (note: string, more: { max_lines?: number; lines?: Lines }) =>
    api.call('read', { vault, note, verbosity: 'concise', ...more }, { signal });
  /** What a read finds; undefined when there is no such note. */
  const find = async <T>(look: () => Promise<T>): Promise<T | undefined> => {
    try {
      return await look();
    } catch (error) {
      if (error instanceof ApiError && error.code === 'not_found') return undefined;
      throw error;
    }
  };
  try {
    const named = await find(() => read(name, { max_lines: 1 }));
    if (named) {
      if (!('note' in named.loc)) throw new Error('The server answered with something else.');
      const { note } = named.loc;
      return { state: 'found', note, titled: note !== name };
    }
    if (name.endsWith('.md')) return { state: 'found', note: name, titled: false };
    // No note has this title, as far as the index knows. The path made from it may be
    // taken: by this topic, written a moment ago, or by another that makes the same path.
    for (let nth = 1; nth <= MAX_NAMESAKES; nth += 1) {
      const path = topicPath(name, nth) ?? '';
      const there = await find(() => wholeNote((lines) => read(path, lines ? { lines } : {})));
      if (!there) return { state: 'found', note: path, titled: true };
      // Whose it is, its title says, and that may be a heading anywhere in it.
      if (sameTitle(titleIn(there.text) ?? noteTitle(new Map(), path), name)) {
        return { state: 'found', note: path, titled: true };
      }
    }
    return { state: 'failed', message: 'Too many topics have a name like this: choose another.' };
  } catch (error) {
    const several =
      error instanceof ApiError && error.code === 'ambiguous'
        ? (error.body?.error.candidates ?? []).flatMap((l) => ('note' in l ? [l.note] : []))
        : [];
    return several.length > 0
      ? { state: 'several', notes: several }
      : { state: 'failed', message: error instanceof Error ? error.message : String(error) };
  }
}

export function useTopic(
  vault: string,
  topic: string,
  enabled: boolean,
  restored?: CaptureDraft,
): Topic & { retry: () => void } {
  const { api, signOut } = useSession();
  const discard = useEffectEvent(() => signOut());
  const [tries, setTries] = useState(0);
  const [settled, setSettled] = useState<{ key: string; topic: Topic } | null>(null);
  const name = topic.trim();
  const wanted = enabled && vault !== '' && topicProblem(name) === undefined;
  const key = JSON.stringify([vault, name, tries]);

  useEffect(() => {
    if (!wanted) return;
    const controller = new AbortController();
    const { signal } = controller;
    const lookup = async () => {
      // The server may have changed during the debounce. Never send the
      // recovered topic to find out whether the token still works there.
      if (restored) {
        const fresh = await api.session({ signal }).catch(() => null);
        if (signal.aborted) return;
        if (!fresh) {
          setSettled({
            key,
            topic: { state: 'failed', message: 'Could not verify access to this memory.' },
          });
          return;
        }
        if (!canRestore(fresh, restored)) {
          discard();
          return;
        }
      }
      const found = await lookUp(api, vault, name, signal);
      if (!signal.aborted) setSettled({ key, topic: found });
    };
    const timer = window.setTimeout(() => void lookup(), TOPIC_DEBOUNCE_MS);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
      // Left, and perhaps come back to: what it named may have changed by then.
      setSettled(null);
    };
  }, [api, vault, name, key, wanted, restored]);

  const retry = () => {
    setTries((n) => n + 1);
  };
  if (!wanted) return { state: 'none', retry };
  return { ...(settled?.key === key ? settled.topic : { state: 'looking' as const }), retry };
}
