import { useEffect, useLayoutEffect, useReducer } from 'react';

import { subscribeLiveEvents, type LiveEventMeta } from '../../live/bus';
import type { LiveEvent, StreamStatus } from '../../live/types';
import type { FiringPlace } from '../firing';
import { eventPlaces } from '../live/pulse';

export const PRESENCE_MS = 8_000;

/** One immutable snapshot per viewer, permission set and trace filter. */
export interface PresenceScope {
  allows: (chain: readonly string[], session: string) => boolean;
  visible: (place: FiringPlace) => boolean;
  /** Only from an authorized record for this call. The principal need not own the agent. */
  ownerOf?: (event: LiveEvent) => string | undefined;
}

export interface AgentTarget {
  actor: string;
  session: string;
  target: FiringPlace;
}

export interface PresenceCall extends AgentTarget {
  chain: readonly string[];
  owner: string | undefined;
  seq: number;
  epoch: string | undefined;
  finished: number;
  expires: number;
}

export interface PresenceRow extends PresenceCall {
  badge: number;
  calls: number;
}

const AGENT = /^agent:[a-z0-9][a-zA-Z0-9-]*$/;
const PERSON = /^person:[a-z0-9][a-zA-Z0-9-]*$/;
const EMPTY: readonly PresenceRow[] = [];

/** Adapt one viewer-filtered bus call. Never retain the payload or infer a caller from client. */
export function presenceCall(
  event: LiveEvent,
  meta: LiveEventMeta,
  scope: PresenceScope,
  now: number,
): PresenceCall | null {
  if (meta.replayed || !event.ok || !event.session.trim()) return null;
  const finished = Date.parse(event.t);
  // Catch-up on reconnect can deliver old calls. Clock skew must not extend a marker's life.
  const expires = Math.min(finished, now) + PRESENCE_MS;
  if (!Number.isFinite(finished) || expires <= now || finished > now + PRESENCE_MS) return null;

  const chain = event.chain;
  const actor = chain?.at(-1);
  if (!chain || !actor || !AGENT.test(actor)) return null;
  if (!chain.every((id, i) => AGENT.test(id) || (i === 0 && PERSON.test(id)))) return null;
  if (!scope.allows(chain, event.session)) return null;
  const target = eventPlaces(event).find(scope.visible);
  if (!target) return null;
  return {
    actor,
    session: event.session,
    target,
    chain: [...chain],
    owner: scope.ownerOf?.(event),
    seq: event.seq,
    epoch: event.cursor?.split('-')[0],
    finished,
    expires,
  };
}

interface Snapshot {
  scope: PresenceScope;
  rows: readonly PresenceRow[];
  nextBadge: number;
}

type Action =
  | { type: 'clear' }
  | { type: 'expire'; now: number }
  | { type: 'call'; scope: PresenceScope; call: PresenceCall; now: number };

function update(
  state: Snapshot | null,
  action: Action,
  status: StreamStatus,
  scope: PresenceScope,
): Snapshot | null {
  if (action.type === 'clear') return null;
  if (status !== 'live') return state;
  if (action.type === 'call' && action.scope !== scope) return state;
  // A new event file restarts seq. The first live call after reset belongs to it.
  const reset = action.type === 'call' && action.call.epoch !== state?.rows[0]?.epoch;
  // A deadline more than one lifetime ahead means the local clock moved back.
  const rows =
    !reset && state?.scope === scope
      ? state.rows.filter(
          (row) => row.expires > action.now && row.expires <= action.now + PRESENCE_MS,
        )
      : [];
  if (action.type === 'expire') return state && rows.length ? { ...state, rows } : null;

  const { call } = action;
  const index = rows.findIndex((row) => row.actor === call.actor && row.session === call.session);
  const previous = rows[index];
  if (!previous || !state) {
    const badge = state && rows.length ? state.nextBadge : 1;
    rows.push({ ...call, badge, calls: 1 });
    return { scope, rows, nextBadge: badge + 1 };
  }
  if (call.seq <= previous.seq) return state;
  // File order counts calls. Completion time determines the most recent target.
  const latest = call.finished < previous.finished ? previous : call;
  rows[index] = {
    ...latest,
    seq: call.seq,
    expires: Math.max(previous.expires, call.expires),
    badge: previous.badge,
    calls: previous.calls + 1,
  };
  return { ...state, rows };
}

/** Share the returned rows between the overlay and the list. Keep scope stable until it changes. */
export function useAgentPresence(status: StreamStatus, scope: PresenceScope) {
  const [state, dispatch] = useReducer(
    (current: Snapshot | null, action: Action) => update(current, action, status, scope),
    null,
  );
  // The stream may open (or reconnect) and deliver a call before React commits
  // the new status. Listen early, but accept calls only in a live render.
  const listening = status !== 'idle' && status !== 'denied';
  useLayoutEffect(() => {
    if (!listening) return;
    return subscribeLiveEvents((event, meta) => {
      const now = Date.now();
      const call = presenceCall(event, meta, scope, now);
      if (call) dispatch({ type: 'call', scope, call, now });
    });
  }, [listening, scope]);

  useEffect(() => {
    if (!state) return;
    const next = state.rows.reduce((time, row) => Math.min(time, row.expires), Infinity);
    const timer = window.setTimeout(
      () => dispatch({ type: 'expire', now: Date.now() }),
      Math.max(0, next - Date.now()),
    );
    return () => {
      window.clearTimeout(timer);
    };
  }, [state]);

  // Clear before either view can paint an old viewer's activity.
  if (state && (status !== 'live' || scope !== state.scope)) {
    dispatch({ type: 'clear' });
    return EMPTY;
  }
  return state?.rows ?? EMPTY;
}
