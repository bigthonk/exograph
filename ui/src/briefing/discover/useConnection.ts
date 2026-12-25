// The connection of the day for one viewer and project, with the rules the daily memory has
// (`../rediscovery`) and in the same store: one older line a day, the same after a refresh
// and in every tab, not again for 30 days, and never one that was dismissed, is snoozed or
// left out. So a day has a connection or a memory, whichever its line was found to be.

import { useEffect, useRef, useState } from 'react';

import type { ApiClient } from '../../api/client';
import type { Loaded } from '../load';
import { sameRef, type LineRef } from '../memory';
import {
  choicesOf,
  dueSince,
  isResting,
  isSnoozed,
  rememberShown,
  shownOn,
  type RediscoveryHandle,
  type RediscoveryState,
} from '../rediscovery/state';
import { scopeKey, type Scope } from '../scope';
import { findConnection, type Connection } from './connection';
import type { LeftOut } from './leave-out';
import { useReturns } from './useReturns';

export interface ConnectionInput {
  api: ApiClient;
  viewer: string;
  loaded: Loaded;
  /** Why the project could not be read again: the connection is then looked at by itself. */
  error: unknown;
  /** The day looked from. */
  day: string;
  /** The reader's own day. `day` is before it in a view of an earlier day. */
  today: string;
  leftOut: LeftOut;
  memory: Pick<RediscoveryHandle, 'state' | 'update'>;
}

export type ConnectionAnswer = (
  { status: 'looking' } | { status: 'none' } | { status: 'found'; connection: Connection }
) & {
  /** Lines found to be disputed since the project was read. */
  disputed: readonly LineRef[];
};

const NONE: readonly LineRef[] = [];

/** Whether the person's choices, and what was offered lately, let a line be offered. */
function offerable(
  state: RediscoveryState,
  scope: Scope,
  { day, today }: Pick<ConnectionInput, 'day' | 'today'>,
): (ref: LineRef) => boolean {
  const project = scopeKey(scope);
  const { dismissed } = choicesOf(state, scope.vault);
  const stored = shownOn(state, project, today);
  return (ref) => {
    if (dismissed.some((other) => sameRef(other, ref))) return false;
    if (isSnoozed(state, scope.vault, today, ref)) return false;
    // A view of an earlier day has no line of the day, and takes none from today.
    if (day !== today) return true;
    if (stored) return sameRef(stored, ref);
    return (
      !isResting(state, project, today, ref) ||
      dueSince(state, scope.vault, project, today, ref) !== undefined
    );
  };
}

export function useConnection(input: ConnectionInput): ConnectionAnswer {
  const { api, viewer, loaded, error, day, today, leftOut, memory } = input;
  const { state, update } = memory;
  const { scope } = loaded;
  const project = scopeKey(scope);
  const present = day === today;
  const turn = useReturns();
  const offers = offerable(state, scope, input);

  // What an answer belongs to. One of another round is never shown.
  const round = JSON.stringify([viewer, project, day, today, leftOut.rules.key, leftOut.topics]);
  const [answer, setAnswer] = useState<{
    round: string;
    /** What was asked about: a later reading, or a return to the page, asks anew. */
    of: unknown[];
    connection: Connection | undefined;
  }>();
  // Kept while the panel is on this project and day, also when a later look fails.
  const [disputed, setDisputed] = useState(NONE);
  // Turned off, an answer is over: turned on again, it is looked for anew.
  const { off } = state;
  if (off && answer) setAnswer(undefined);
  const held = answer?.round === round ? answer.connection : undefined;
  const settled =
    answer?.round === round && [loaded, error, turn].every((one, i) => answer.of[i] === one);
  const older: LineRef | undefined = held ? held.older : undefined;
  // Another tab gave the day its line first: that one is looked for, and this one goes.
  const stored = present ? shownOn(state, project, today) : undefined;
  const other = stored && older && !sameRef(stored, older) ? `${stored.note}\n${stored.line}` : '';

  const latest = useRef({ offers, leftOut });
  useEffect(() => {
    latest.current = { offers, leftOut };
  });
  useEffect(() => {
    // A page nobody sees spends no line: the look waits until it is shown (`turn`).
    if (off || document.visibilityState === 'hidden') return;
    const controller = new AbortController();
    const { signal } = controller;
    const settle = (connection: Connection | undefined) => {
      if (signal.aborted || document.visibilityState === 'hidden') return;
      setAnswer({ round, of: [loaded, error, turn], connection });
      if (connection) {
        setDisputed((before) => before.filter((ref) => !sameRef(ref, connection.older)));
      }
    };
    const onDisputed = (ref: LineRef) => {
      setDisputed((before) => (before.some((r) => sameRef(r, ref)) ? before : [...before, ref]));
    };
    findConnection(api, loaded, {
      day,
      past: !present,
      ...latest.current,
      signal,
      onDisputed,
    }).then(
      settle,
      // Refused or unreachable: nothing says that it may still be shown.
      () => {
        settle(undefined);
      },
    );
    return () => {
      controller.abort();
    };
  }, [api, loaded, error, day, present, round, turn, other, off]);

  const shown = !off && held && offers(held.older) ? held : undefined;
  const { note, line } = shown?.older ?? {};
  const toStore = present && !stored && note !== undefined && line !== undefined;
  useEffect(() => {
    if (toStore) update((before) => rememberShown(before, scope, today, { note, line }));
  }, [toStore, note, line, scope, today, update]);

  if (shown) return { status: 'found', connection: shown, disputed };
  // While another round looks, the daily memory goes on if the day has its line already.
  // Without a line it could take one too early.
  const stays = stored !== undefined && answer !== undefined && !answer.connection;
  return { status: off || settled || stays ? 'none' : 'looking', disputed };
}
