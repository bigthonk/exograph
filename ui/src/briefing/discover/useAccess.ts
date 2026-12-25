// Whether the person may still read the project. What the panel shows comes from a reading of
// the briefing that can be minutes old, so the server is asked again: at the start, when the
// page comes back to the front, and when the project is read again or cannot be.

import { useEffect, useState } from 'react';

import { ApiError, type ApiClient } from '../../api/client';
import type { Loaded } from '../load';
import { useReturns } from './useReturns';

/** Whether the server refused, and not merely failed. */
export function isRefused(error: unknown): boolean {
  return error instanceof ApiError && [401, 403, 404].includes(error.status);
}

/**
 * False from the moment the server says that this person does not read the vault, until it
 * says otherwise. A call that fails for another reason says nothing about access.
 */
export function useAccess(
  api: ApiClient,
  viewer: string,
  loaded: Loaded | undefined,
  error: unknown,
): boolean {
  const vault = loaded?.scope.vault;
  const turn = useReturns();
  const about = JSON.stringify([viewer, vault]);
  const [refused, setRefused] = useState<string>();
  useEffect(() => {
    if (vault === undefined || document.visibilityState === 'hidden') return;
    const controller = new AbortController();
    const { signal } = controller;
    const settle = (open: boolean) => {
      if (!signal.aborted) setRefused(open ? undefined : about);
    };
    api.session({ signal }).then(
      ({ caller, vaults }) => {
        settle(caller.actor === viewer && vaults.read.includes(vault));
      },
      (reason: unknown) => {
        if (isRefused(reason)) settle(false);
      },
    );
    return () => {
      controller.abort();
    };
  }, [api, viewer, vault, about, loaded, error, turn]);
  return refused !== about;
}
