// The note a topic names: the one with that title (or path) in the vault, else a new one
// at a path made from it. A browse read, outside the write session: the composer reads
// the note it settles on in its own session, for the checksum it writes with.

import { useEffect, useState } from 'react';

import { ApiError, type ApiClient } from '../api/client';
import { useApi } from '../app/session-context';
import type { Lines } from '../api/generated';
import { noteTitle } from '../provenance';
import { titleIn } from './note-change';
import { topicPath, topicProblem } from './plain';
import { wholeText } from './useComposer';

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
  /** The note at a path or with a title; undefined when there is none. */
  const find = async (note: string, more: { max_lines?: number } = {}) => {
    try {
      const found = await read(note, more);
      if (!('note' in found.loc)) throw new Error('The server answered with something else.');
      return { note: found.loc.note, first: found };
    } catch (error) {
      if (error instanceof ApiError && error.code === 'not_found') return undefined;
      throw error;
    }
  };
  try {
    const named = await find(name, { max_lines: 1 });
    if (named) return { state: 'found', note: named.note, titled: named.note !== name };
    if (name.endsWith('.md')) return { state: 'found', note: name, titled: false };
    // No note has this title, as far as the index knows. The path made from it may be
    // taken: by this topic, written a moment ago, or by another that makes the same path.
    for (let nth = 1; nth <= MAX_NAMESAKES; nth += 1) {
      const path = topicPath(name, nth) ?? '';
      const there = await find(path);
      if (!there) return { state: 'found', note: path, titled: true };
      // Whose it is, its title says, and that may be a heading anywhere in it.
      const whole = await wholeText(there.first, (lines) => read(path, { lines }));
      const title = titleIn(whole.text);
      if (title === undefined && !whole.complete) {
        throw new Error('The note with this name could not be read whole.');
      }
      if (sameTitle(title ?? noteTitle(new Map(), path), name)) {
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
): Topic & { retry: () => void } {
  const api = useApi();
  const [tries, setTries] = useState(0);
  const [settled, setSettled] = useState<{ key: string; topic: Topic } | null>(null);
  const name = topic.trim();
  const wanted = enabled && vault !== '' && topicProblem(name) === undefined;
  const key = JSON.stringify([vault, name, tries]);

  useEffect(() => {
    if (!wanted) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      void lookUp(api, vault, name, controller.signal).then((found) => {
        if (!controller.signal.aborted) setSettled({ key, topic: found });
      });
    }, TOPIC_DEBOUNCE_MS);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
      // Left, and perhaps come back to: what it named may have changed by then.
      setSettled(null);
    };
  }, [api, vault, name, key, wanted]);

  const retry = () => {
    setTries((n) => n + 1);
  };
  if (!wanted) return { state: 'none', retry };
  return { ...(settled?.key === key ? settled.topic : { state: 'looking' as const }), retry };
}
