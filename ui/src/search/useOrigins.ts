// Looks up the recorded origins of the hits shown, while they are grouped by them.

import { useCallback, useEffect, useMemo, useState } from 'react';

import type { ApiError } from '../api/client';
import type { Hit } from '../api/generated';
import { useApi } from '../app/session-context';
import { lineKey } from '../atlas/resonance/classify';
import {
  groupHits,
  held,
  hitLine,
  knownOrigin,
  traceHits,
  type HitGroup,
  type HitOrigin,
} from './origins';

interface Settled {
  hits: readonly Hit[];
  attempt: number;
  /** The day it was looked up: a line on the way may hold until midnight only. */
  day: string;
  origins: ReadonlyMap<Hit, HitOrigin>;
  error: ApiError | undefined;
}

const NONE: Settled = { hits: [], attempt: 0, day: '', origins: new Map(), error: undefined };

export interface Origins {
  /** The hits by origin; null while the view is not grouped. */
  groups: readonly HitGroup[] | null;
  /** These hits have not all been looked up, or are being looked up again. */
  checking: boolean;
  error: ApiError | undefined;
  retry: () => void;
}

export function useOrigins(hits: readonly Hit[], on: boolean, day: string): Origins {
  const api = useApi();
  const [attempt, setAttempt] = useState(0);
  const [settled, setSettled] = useState(NONE);
  const current = settled.hits === hits && settled.attempt === attempt && settled.day === day;
  const checking = on && hits.length > 0 && !current;

  useEffect(() => {
    if (!checking) return;
    const controller = new AbortController();
    // More adds to the hits there are, and those keep what was found. A search that is run
    // again gives new ones: what they cite may have changed or be closed since.
    const kept = new Map(
      hits.flatMap((hit) => {
        const origin = settled.day === day ? settled.origins.get(hit) : undefined;
        return origin && origin.state !== 'failed' ? [[hit, origin] as const] : [];
      }),
    );
    void traceHits(
      api,
      hits.filter((hit) => !kept.has(hit)),
      controller.signal,
    ).then(
      ({ origins, error }) => {
        if (controller.signal.aborted) return;
        setSettled({ hits, attempt, day, origins: new Map([...kept, ...origins]), error });
      },
      () => undefined, // Only when it was aborted.
    );
    return () => {
      controller.abort();
    };
  }, [api, attempt, checking, day, hits, settled]);

  const groups = useMemo(() => {
    if (!on) return null;
    const before = new Map(
      [...settled.origins].flatMap(([hit, origin]) => {
        const line = hitLine(hit);
        return line ? [[lineKey(line), held(origin)] as const] : [];
      }),
    );
    return groupHits(hits, (hit) => {
      const line = hitLine(hit);
      return (
        (settled.day === day ? settled.origins.get(hit) : undefined) ??
        knownOrigin(hit) ??
        (line ? (before.get(lineKey(line)) ?? null) : null)
      );
    });
  }, [day, hits, on, settled]);

  const retry = useCallback(() => {
    setAttempt((n) => n + 1);
  }, []);

  return { groups, checking, error: on && current ? settled.error : undefined, retry };
}
