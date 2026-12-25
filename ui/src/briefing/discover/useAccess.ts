// Whether the person may still read the project. What the panel shows comes from a reading of
// the briefing that can be minutes old, so the server is asked again: at the start, when the
// page comes back to the front, and when the project is read again or cannot be.

import { useCallback, useEffect, useRef, useState } from 'react';

import { ApiError, type ApiClient } from '../../api/client';
import type { Loaded } from '../load';
import { useReturns } from './useReturns';

/** Whether the server refused, and not merely failed. */
export function isRefused(error: unknown): boolean {
  return error instanceof ApiError && [401, 403, 404].includes(error.status);
}

export interface Access {
  /**
   * False from the moment the server says that this person does not read the vault, until it
   * says otherwise. A call that fails for another reason says nothing about access.
   */
  open: boolean;
  /**
   * A call was refused, and the session has not said yet what that means: one note that is
   * gone, or the whole vault. Nothing is to be seen meanwhile, however long it takes.
   */
  doubt: boolean;
  /** Tells that a call was refused. Here an answer that fails counts as a refusal too. */
  onRefused: () => void;
}

export function useAccess(
  api: ApiClient,
  viewer: string,
  loaded: Loaded | undefined,
  error: unknown,
): Access {
  const vault = loaded?.scope.vault;
  const turn = useReturns();
  const about = JSON.stringify([viewer, vault]);
  const [refused, setRefused] = useState<string>();
  const asking = useRef<AbortController>(null);
  // The state is for the page, the ref for an answer that comes before the page is drawn.
  const [doubt, setDoubt] = useState<string>();
  const doubted = useRef<string>(null);
  const ask = useCallback(() => {
    asking.current?.abort();
    if (vault === undefined) return;
    const controller = new AbortController();
    asking.current = controller;
    const { signal } = controller;
    const settle = (open: boolean) => {
      if (signal.aborted) return;
      doubted.current = null;
      setDoubt(undefined);
      setRefused(open ? undefined : about);
    };
    api.session({ signal }).then(
      ({ caller, vaults }) => {
        settle(caller.actor === viewer && vaults.read.includes(vault));
      },
      (reason: unknown) => {
        if (isRefused(reason) || doubted.current === about) settle(false);
      },
    );
  }, [api, viewer, vault, about]);
  useEffect(() => {
    if (document.visibilityState !== 'hidden') ask();
    return () => {
      asking.current?.abort();
    };
  }, [ask, loaded, error, turn]);
  const onRefused = useCallback(() => {
    doubted.current = about;
    setDoubt(about);
    ask();
  }, [ask, about]);
  return { open: refused !== about, doubt: doubt === about, onRefused };
}
