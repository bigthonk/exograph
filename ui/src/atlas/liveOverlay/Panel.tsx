// Live in words, for everyone: who was seen, which claims were reinforced and why, and what
// each call did. Closed it is one button. Nothing on the map is said only there.

import { useId, useRef, useState } from 'react';

import type { StreamStatus } from '../../live/types';
import { PresenceList, type FollowAgent, type PresenceRow } from '../presence';
import { headline, ResonanceExplanation, ResonanceMark } from '../resonance';
import { NEWS } from '../resonance/words';
import { TrailText, type Linked, type Project, type TrailStep } from '../trails';
import type { Reinforced } from './useReinforcement';

const AWAY: Partial<Record<StreamStatus, string>> = {
  connecting: 'connecting',
  lost: 'connection lost',
  denied: 'unavailable',
  idle: 'off',
};

function summary(status: StreamStatus, rows: readonly PresenceRow[]): string {
  const away = AWAY[status];
  if (away) return away;
  const agents = new Set(rows.map(({ actor }) => actor)).size;
  if (agents === 0) return 'no recent agent';
  return `${agents} recent ${agents === 1 ? 'agent' : 'agents'}`;
}

function Claim({ claim }: { claim: Reinforced }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const { resonance, read } = claim;
  return (
    <li className="flex flex-col gap-2">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        className="flex min-h-9 items-center gap-2 rounded-md px-2 text-left text-md text-fg hover:bg-surface-2"
        onClick={() => {
          setOpen(!open);
        }}
      >
        {/* Still here: the ink runs on the map, once. */}
        <ResonanceMark resonance={resonance} decorative />
        <span className="min-w-0 wrap-anywhere">
          {headline(resonance)}
          <span className="block text-sm text-fg-muted">
            {resonance.claim.note} in {resonance.claim.vault}
          </span>
        </span>
      </button>
      {open ? (
        <>
          <ResonanceExplanation id={id} resonance={resonance} />
          <p className="text-sm text-fg-muted">As read at {read.toLocaleTimeString()}.</p>
        </>
      ) : null}
    </li>
  );
}

export function Panel({
  status,
  replay,
  rows,
  onFollow,
  claims,
  news,
  steps,
  project,
  linked,
  onClear,
}: {
  status: StreamStatus;
  /** The trails on the map are a replay's. */
  replay: boolean;
  rows: readonly PresenceRow[];
  onFollow: FollowAgent;
  claims: readonly Reinforced[];
  /** The number of the claim that is news, to be announced once. */
  news: number | undefined;
  steps: readonly TrailStep[];
  project: Project;
  linked: Linked;
  onClear: () => void;
}) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const button = useRef<HTMLButtonElement>(null);
  return (
    <section
      aria-label="Live activity"
      className="pointer-events-none absolute top-13 right-3 z-10 flex max-h-[calc(100%-7rem)] w-80 max-w-[calc(100%-1.5rem)] flex-col items-end gap-2 @xl:top-3 @xl:max-h-[calc(100%-4.5rem)]"
      onKeyDown={(event) => {
        // The page takes the next Escape.
        if (event.key !== 'Escape' || event.defaultPrevented || !open) return;
        event.preventDefault();
        setOpen(false);
        button.current?.focus();
      }}
    >
      <div className="pointer-events-auto flex flex-wrap items-center justify-end gap-2 text-sm">
        {replay ? (
          <p className="rounded-full bg-map-ink px-3 py-1 text-map">Replay of recorded calls</p>
        ) : null}
        <button
          ref={button}
          type="button"
          aria-expanded={open}
          aria-controls={open ? id : undefined}
          className="min-h-8 rounded-full border border-map-line bg-map px-3 text-map-ink"
          onClick={() => {
            setOpen(!open);
          }}
        >
          Live: {summary(status, rows)}
        </button>
      </div>
      {/* Always in the page, so that what comes into it is announced. */}
      <p role="status" className="sr-only">
        {news === undefined ? null : <span key={news}>{NEWS}</span>}
      </p>
      {open ? (
        <div
          id={id}
          className="pointer-events-auto flex min-h-0 w-full flex-col gap-4 overflow-y-auto rounded-lg border border-line bg-surface p-3 shadow-md"
        >
          <PresenceList status={status} rows={rows} onFollow={onFollow} />
          {claims.length > 0 ? (
            <section aria-label="Reinforced claims">
              <h2 className="text-md font-medium text-fg">Reinforced claims</h2>
              <ul className="flex flex-col gap-2">
                {claims.map((claim) => (
                  <Claim
                    key={JSON.stringify([
                      claim.resonance.claim.vault,
                      claim.resonance.claim.note,
                      claim.resonance.claim.line_id,
                    ])}
                    claim={claim}
                  />
                ))}
              </ul>
            </section>
          ) : null}
          <TrailText steps={steps} project={project} linked={linked} onClear={onClear} />
        </div>
      ) : null}
    </section>
  );
}
