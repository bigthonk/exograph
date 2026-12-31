import { useCallback, useRef } from 'react';

import { Button } from '../../components/Button';
import type { StreamStatus } from '../../live/types';
import { useRepositoryNames } from '../code/names';
import type { FiringPlace } from '../firing';
import type { AgentTarget, PresenceRow } from './presence';

export type FollowAgent = (agent: AgentTarget) => void;
export type ProjectTarget = (target: FiringPlace) => { x: number; y: number } | null;

function Badge({ number }: { number: number }) {
  return (
    <span className="inline-flex min-h-6 min-w-6 shrink-0 items-center justify-center rounded-full border border-surface bg-fg px-1 font-mono text-xs text-surface">
      {number}
    </span>
  );
}

/** Screen coordinates relative to the map. Targets at the same point share a row. */
export function PresenceOverlay({
  rows,
  project,
}: {
  rows: readonly PresenceRow[];
  project: ProjectTarget;
}) {
  const groups = new Map<string, { x: number; y: number; badges: number[] }>();
  for (const row of rows) {
    const point = project(row.target);
    if (!point || !Number.isFinite(point.x) || !Number.isFinite(point.y)) continue;
    const key = `${point.x},${point.y}`;
    const group = groups.get(key) ?? { ...point, badges: [] };
    group.badges.push(row.badge);
    groups.set(key, group);
  }

  return (
    <div aria-hidden="true" className="pointer-events-none absolute inset-0 overflow-hidden">
      {[...groups.values()].map(({ x, y, badges }) => (
        <div
          key={badges[0]}
          style={{ left: x, top: y }}
          className="absolute flex -translate-x-1/2 -translate-y-full gap-1 pb-1"
        >
          {badges.map((badge) => (
            <span key={badge} data-presence-marker="">
              <Badge number={badge} />
            </span>
          ))}
        </div>
      ))}
    </div>
  );
}

function location({ vault, note, repo }: FiringPlace, repoName: (id: string) => string) {
  return note && vault ? `${vault} / ${note}` : repo === undefined ? vault : repoName(repo);
}

const empty: Record<StreamStatus, string> = {
  idle: 'Live activity is off.',
  connecting: 'Connecting to live activity…',
  live: 'No recent agent activity.',
  lost: 'Live connection lost.',
  denied: 'Live activity unavailable.',
};

export function PresenceList({
  status,
  rows,
  onFollow,
}: {
  status: StreamStatus;
  rows: readonly PresenceRow[];
  onFollow?: FollowAgent;
}) {
  const { of } = useRepositoryNames();
  const region = useRef<HTMLElement>(null);
  // A focused Follow button may disappear even while someone is using the list.
  const keepFocus = useCallback((button: HTMLButtonElement | null) => {
    if (!button) return;
    return () => {
      if (document.activeElement === button) region.current?.focus({ preventScroll: true });
    };
  }, []);
  return (
    <section aria-label="Agent activity" ref={region} tabIndex={-1}>
      {status !== 'live' || !rows.length ? (
        <p className="text-sm text-fg-muted">{empty[status]}</p>
      ) : (
        <ul
          aria-label="Recent agent activity"
          aria-live="off"
          className="divide-y divide-line text-sm text-fg"
        >
          {rows.map(({ badge, actor, session, chain, owner, target, calls }) => (
            <li
              key={JSON.stringify([actor, session, badge])}
              className="flex flex-wrap items-center gap-2 py-2"
            >
              <span className="sr-only">Session </span>
              <Badge number={badge} />
              <div className="min-w-0 flex-1 wrap-anywhere">
                <strong>{actor}</strong> · {calls} {calls === 1 ? 'call' : 'calls'}
                <p>{location(target, of)}</p>
                {chain.length > 1 && (
                  <p className="text-fg-muted">
                    For {chain[0]}
                    {chain.length > 2 && ` via ${chain.slice(1, -1).join(' → ')}`}
                  </p>
                )}
                {owner && <p className="text-fg-muted">Owned by {owner}</p>}
              </div>
              {onFollow && (
                <Button
                  ref={keepFocus}
                  aria-label={`Follow ${actor}, session ${badge}`}
                  onClick={() => onFollow({ actor, session, target })}
                >
                  Follow
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
