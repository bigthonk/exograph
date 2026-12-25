// The titles and paths of the vault, for the exclusions that turn on where a citation leads.

import { useEffect, useState } from 'react';

import type { ApiClient } from '../../api/client';
import type { Loaded } from '../load';
import { listWeb } from './connection';
import { useReturns } from './useReturns';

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
): Places | undefined {
  const { vault } = loaded.scope;
  const turn = useReturns();
  const [listed, setListed] = useState<{ loaded: Loaded; day: string; places: Places }>();
  useEffect(() => {
    if (!needed || document.visibilityState === 'hidden') return;
    const controller = new AbortController();
    const { signal } = controller;
    const settle = (places: Places) => {
      if (!signal.aborted) setListed({ loaded, day, places });
    };
    listWeb(api, vault, { day, signal }).then(
      (web) => {
        settle(web?.titles ?? UNKNOWN);
      },
      () => {
        settle(UNKNOWN);
      },
    );
    return () => {
      controller.abort();
    };
  }, [api, loaded, vault, day, needed, turn]);
  // The list of an earlier reading can have a source where it is no more.
  return listed?.loaded === loaded && listed.day === day ? listed.places : undefined;
}
