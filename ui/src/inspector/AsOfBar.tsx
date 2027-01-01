// The time-travel bar of the inspector (design spec 4, 8.1, 11): 48px, always under the
// note. Left, the date shown or "Now"; centre, a slider whose ticks are the note's
// distinct line dates, oldest first, with Now at the right end; right, a date field and
// Now. It produces dates only. Left and Right step one tick, Home and End go to the
// oldest tick or Now (the native slider's keys).

import { useId, type ChangeEvent } from 'react';

import { Button } from '../components/Button';
import { tickIndex } from './ticks';

const DATE = /^\d{4}-\d{2}-\d{2}$/;

export function AsOfBar({
  ticks,
  asOf,
  onChange,
}: {
  /** Distinct dates, oldest first. */
  ticks: readonly string[];
  asOf: string | undefined;
  /** A date, or undefined for Now. */
  onChange: (asOf: string | undefined) => void;
}) {
  const dateId = useId();
  const index = tickIndex(ticks, asOf);
  const pick = (event: ChangeEvent<HTMLInputElement>) => {
    const i = Number(event.target.value);
    onChange(i >= ticks.length ? undefined : ticks[i]);
  };
  const typed = (event: ChangeEvent<HTMLInputElement>) => {
    const value = event.target.value;
    if (value === '') onChange(undefined);
    else if (DATE.test(value)) onChange(value);
  };
  return (
    <div
      role="group"
      aria-label="Time travel"
      className="sticky bottom-2 z-10 mt-6 flex min-h-12 flex-wrap items-center gap-4 rounded-lg border border-line bg-surface px-4 py-1 shadow-md"
    >
      <span className="hidden min-w-24 shrink-0 text-md font-medium text-fg tabular-nums sm:inline">
        {asOf ?? 'Now'}
      </span>
      <input
        type="range"
        min={0}
        max={ticks.length}
        step={1}
        value={index}
        onChange={pick}
        disabled={ticks.length === 0}
        aria-label="View the brain as of"
        aria-valuetext={asOf ?? 'Now'}
        className="h-6 min-w-0 flex-1 cursor-pointer accent-(--accent) disabled:cursor-default"
      />
      <label htmlFor={dateId} className="sr-only">
        As of date
      </label>
      <input
        id={dateId}
        type="date"
        value={asOf ? asOf.slice(0, 10) : ''}
        onChange={typed}
        className="min-h-8 shrink-0 rounded-md border border-line-control bg-surface-2 px-2 py-1 text-md text-fg tabular-nums"
      />
      <Button
        variant={asOf ? 'primary' : 'secondary'}
        className="min-h-8 shrink-0"
        aria-pressed={!asOf}
        onClick={() => {
          onChange(undefined);
        }}
      >
        Now
      </Button>
    </div>
  );
}

/** An `as_of` that is not a date: the refusal, its code, and Return to Now (spec 9). */
export function BadAsOf({ value, onNow }: { value: string; onNow: () => void }) {
  return (
    <div
      role="alert"
      className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-danger bg-danger-soft px-4 py-3 text-md"
    >
      <span className="min-w-0 break-words text-fg">
        as_of: “{value}” is not a date. Use a day (YYYY-MM-DD) or an RFC 3339 time.
        <code className="ml-2 rounded-sm bg-surface px-1 text-mono text-fg-muted">
          invalid_argument
        </code>
      </span>
      <Button variant="secondary" className="min-h-8" onClick={onNow}>
        Return to Now
      </Button>
    </div>
  );
}
