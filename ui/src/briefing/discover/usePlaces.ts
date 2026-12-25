// The titles and paths of the vault, for the exclusions that turn on where a citation leads.

import { useEffect, useState } from 'react';

import type { ApiClient } from '../../api/client';
import type { Loaded } from '../load';
import { listWeb } from './connection';
import { isRefused } from './useAccess';

type Places = ReadonlyMap<string, string>;
const UNKNOWN: Places = new Map();

/**
 * Undefined until the server has answered; asked again when the project is read again. When it cannot say, or not all, the list is
 * empty, so that every line with a citation counts as left out. Not asked for unless `needed`.
 */
export function usePlaces(
  api: ApiClient,
  loaded: Loaded,
  day: string,
  needed: boolean,
  onRefused: () => void,
): Places | undefined {
  const { vault } = loaded.scope;
  const about = JSON.stringify([vault, day]);
  const [listed, setListed] = useState<{ about: string; places: Places }>();
  useEffect(() => {
    if (!needed) return;
    const controller = new AbortController();
    const { signal } = controller;
    const settle = (places: Places) => {
      if (!signal.aborted) setListed({ about, places });
    };
    listWeb(api, vault, { day, signal }).then(
      (web) => {
        settle(web?.titles ?? UNKNOWN);
      },
      (error: unknown) => {
        settle(UNKNOWN);
        if (!signal.aborted && isRefused(error)) onRefused();
      },
    );
    return () => {
      controller.abort();
    };
  }, [api, loaded, vault, day, about, needed, onRefused]);
  return listed?.about === about ? listed.places : undefined;
}
