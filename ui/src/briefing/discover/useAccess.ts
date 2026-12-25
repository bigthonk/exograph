// Whether the person may still read the project. What the panel shows comes from a reading of
// the briefing that can be minutes old, so the server is asked again: at the start, when the
// page comes back to the front, and when the project is read again or cannot be.

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';

import { ApiError, type ApiClient } from '../../api/client';
import type { Loaded } from '../load';
import { useReturns } from './useReturns';

/** Whether the server refused, and not merely failed. */
export function isRefused(error: unknown): boolean {
  return error instanceof ApiError && [401, 403, 404].includes(error.status);
}

/** Whether a part of the reading was refused: the access may have ended while it was made. */
const wasRefused = (loaded: Loaded | undefined) =>
  loaded?.gaps.some((gap) => 'error' in gap && isRefused(gap.error)) === true;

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
  /**
   * Resolves at once without a doubt, else when the access is confirmed; never when it is
   * not. What waits for it does nothing behind a panel that nobody sees.
   */
  settled: () => Promise<void>;
}

interface Gate {
  passed: Promise<void>;
  open: () => void;
}

function newGate(): Gate {
  let open: () => void = () => undefined;
  const passed = new Promise<void>((resolve) => {
    open = resolve;
  });
  return { passed, open };
}

type Doubts = ReadonlyMap<string, 'doubted' | 'refused'>;

export function useAccess(
  api: ApiClient,
  viewer: string,
  loaded: Loaded | undefined,
  error: unknown,
): Access {
  const vault = loaded?.scope.vault;
  const turn = useReturns();
  // By person and vault: what is said of one takes nothing back that was said of another.
  const about = JSON.stringify([viewer, vault]);
  const [doubts, setDoubts] = useState<Doubts>(new Map());
  // For whom a reading was confirmed: another person has to be asked about, reading or not.
  const [confirmed, setConfirmed] = useState<{ about: string; loaded: Loaded | undefined }>();
  const gates = useRef(new Map<string, Gate>());
  const asking = useRef<AbortController>(null);
  // The one check that may be under way: of the person, vault and reading on the screen.
  const now = useRef<{ about: string; ask: () => void }>(null);

  const mark = useCallback(
    (as: 'doubted' | 'refused' | undefined) => {
      setDoubts((before) => {
        if (before.get(about) === as) return before;
        // What was refused stays so until it is confirmed.
        if (as === 'doubted' && before.has(about)) return before;
        const next = new Map(before);
        if (as) next.set(about, as);
        else next.delete(about);
        return next;
      });
    },
    [about],
  );
  const shut = useCallback(() => {
    if (!gates.current.has(about)) gates.current.set(about, newGate());
  }, [about]);
  const ask = useCallback(() => {
    asking.current?.abort();
    if (vault === undefined) return;
    const controller = new AbortController();
    asking.current = controller;
    const { signal } = controller;
    const settle = (open: boolean) => {
      if (signal.aborted) return;
      const gate = gates.current.get(about);
      gates.current.delete(about);
      mark(open ? undefined : 'refused');
      if (!open) return;
      setConfirmed({ about, loaded });
      gate?.open();
    };
    api.session({ signal }).then(
      ({ caller, vaults }) => {
        settle(caller.actor === viewer && vaults.read.includes(vault));
      },
      (reason: unknown) => {
        if (isRefused(reason) || gates.current.has(about)) settle(false);
      },
    );
  }, [api, viewer, vault, about, loaded, mark]);

  useLayoutEffect(() => {
    now.current = { about, ask };
  }, [about, ask]);

  // A reading that was refused in part is not seen at all until the access is confirmed for
  // it. No part of the panel goes on either: the gate is there before any of them asks.
  const unsure = wasRefused(loaded) && !(confirmed?.about === about && confirmed.loaded === loaded);
  useLayoutEffect(() => {
    if (unsure) shut();
  }, [unsure, shut]);
  useEffect(() => {
    if (document.visibilityState !== 'hidden') ask();
    return () => {
      asking.current?.abort();
    };
  }, [ask, error, turn]);

  const onRefused = useCallback(() => {
    shut();
    mark('doubted');
    // One that comes late, from a project that is no longer shown, leaves the check of the
    // present one alone. Its own is made when that project is shown again.
    if (now.current?.about === about) now.current.ask();
  }, [about, shut, mark]);
  const settled = useCallback(async () => {
    for (let gate = gates.current.get(about); gate; gate = gates.current.get(about)) {
      await gate.passed;
    }
  }, [about]);
  const standing = doubts.get(about);
  return {
    open: standing !== 'refused',
    doubt: standing === 'doubted' || unsure,
    onRefused,
    settled,
  };
}
