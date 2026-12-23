// The note a topic names: the one with that title (or path) in the vault, else a new one
// at a path made from it. A browse read, outside the write session: the composer reads
// the note it settles on in its own session, for the checksum it writes with.

import { useEffect, useState } from 'react';

import { ApiError } from '../api/client';
import { useApi } from '../app/session-context';
import { topicPath, topicProblem } from './plain';

export const TOPIC_DEBOUNCE_MS = 250;

export type Topic =
  /** Nothing to look up yet: empty, or not a title a note can have. */
  | { state: 'none' }
  | { state: 'looking' }
  | { state: 'found'; note: string }
  /** The title names several notes: the person picks one. */
  | { state: 'several'; notes: string[] }
  | { state: 'failed'; message: string };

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
    const settle = (found: Topic) => {
      if (!controller.signal.aborted) setSettled({ key, topic: found });
    };
    const timer = window.setTimeout(() => {
      api
        .call(
          'read',
          { vault, note: name, verbosity: 'concise', max_lines: 1 },
          { signal: controller.signal },
        )
        .then(
          (read) => {
            settle(
              'note' in read.loc
                ? { state: 'found', note: read.loc.note }
                : { state: 'failed', message: 'The server answered with something else.' },
            );
          },
          (error: unknown) => {
            const code = error instanceof ApiError ? error.code : undefined;
            if (code === 'not_found') {
              settle({ state: 'found', note: topicPath(name) ?? '' });
              return;
            }
            const several =
              error instanceof ApiError && code === 'ambiguous'
                ? (error.body?.error.candidates ?? []).flatMap((l) => ('note' in l ? [l.note] : []))
                : [];
            settle(
              several.length > 0
                ? { state: 'several', notes: several }
                : {
                    state: 'failed',
                    message: error instanceof Error ? error.message : String(error),
                  },
            );
          },
        );
    }, TOPIC_DEBOUNCE_MS);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [api, vault, name, key, wanted]);

  const retry = () => {
    setTries((n) => n + 1);
  };
  if (!wanted) return { state: 'none', retry };
  return { ...(settled?.key === key ? settled.topic : { state: 'looking' as const }), retry };
}
