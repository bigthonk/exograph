// The time-travel scrubber and the as-of banner (design spec 8.1, 13.1, 13.13). The
// scrubber produces dates only: its ticks are the observation dates of the loaded
// notes, oldest on the left, and "Now" at the right end.

import { useEffect, useId, useRef, useState, type HTMLAttributes } from 'react';

import type { ApiError } from '../api/client';
import { Button } from '../components/Button';
import { AlertIcon } from '../components/icons';
import { CompareToggle, ComparisonPanel } from '../timeline';
import { TimelapseSheet, TimelapseToggle, useTimelapse } from '../timeline/playback';
import { tickIndex } from './scrub';

export interface ScrubberProps {
  ticks: readonly string[];
  /** The date of the map shown; null is Now. */
  asOf: string | null;
  /** What the server resolved it to. */
  resolved: string | null;
  /** A date on its way. */
  pending: boolean;
  /** Why the server refused the last date asked for. */
  error: ApiError | null;
  onChange: (asOf: string | null) => void;
  onDismissError: () => void;
  /**
   * For the bar's own box, as when the page puts it away. No box goes around it: the sheets
   * over the map find the map right above it.
   */
  bar?: Pick<HTMLAttributes<HTMLDivElement>, 'hidden' | 'onFocus'>;
}

/** How long the slider waits after the last step before asking for the date. */
const SETTLE_MS = 180;

/** The slider's keys, handled here so every browser steps one date at a time. */
const STEPS: Partial<Record<string, number | 'first' | 'last'>> = {
  ArrowLeft: -1,
  ArrowDown: -1,
  ArrowRight: 1,
  ArrowUp: 1,
  PageDown: -5,
  PageUp: 5,
  Home: 'first',
  End: 'last',
};

export function Scrubber(props: ScrubberProps) {
  const { ticks, asOf, resolved } = props;
  const committed = tickIndex(ticks, asOf);
  const [preview, setPreview] = useState<number | null>(null);
  const timer = useRef(0);
  const timelapse = useTimelapse();
  const position = preview ?? committed;
  const previewDate = position >= ticks.length ? null : (ticks[position] ?? null);
  const label =
    preview !== null ? (previewDate ?? 'Now') : asOf === null ? 'Now' : (resolved ?? asOf);
  useEffect(
    () => () => {
      clearTimeout(timer.current);
    },
    [],
  );

  const commit = (index: number) => {
    clearTimeout(timer.current);
    const date = index >= ticks.length ? null : (ticks[index] ?? null);
    setPreview(null);
    if (date !== asOf) props.onChange(date);
  };

  // A day chosen in the comparison is a settled choice: a step of the slider that is
  // still settling gives way to it.
  const jump = (date: string | null) => {
    clearTimeout(timer.current);
    setPreview(null);
    props.onChange(date);
  };

  // A step still settling is not a day yet: the timelapse opens on the one shown, and the
  // map under it does not move once it is open.
  const play = () => {
    clearTimeout(timer.current);
    setPreview(null);
    timelapse.start();
  };

  return (
    <div {...props.bar} className="relative shrink-0 border-t border-line bg-surface">
      {props.error ? (
        <div
          inert={timelapse.open}
          role="alert"
          className="flex items-center gap-3 border-b border-danger bg-danger-soft px-4 py-2 text-sm"
        >
          <AlertIcon size={16} className="shrink-0 text-danger" />
          <p className="min-w-0 flex-1 text-fg">
            {props.error.message}{' '}
            <span className="text-fg-muted">
              The map stays at {asOf === null ? 'Now' : (resolved ?? asOf)}.
            </span>
          </p>
          <Button variant="ghost" className="h-7 shrink-0" onClick={props.onDismissError}>
            Dismiss
          </Button>
        </div>
      ) : null}
      {/* The before and after of one change, on the day shown: a sheet above this bar. */}
      <ComparisonPanel asOf={asOf} resolved={resolved} onChange={jump} resting={timelapse.open} />
      {/* 48px tall; below 1024px the controls take a second row, so none is cut off. */}
      <div
        inert={timelapse.open}
        className="flex min-h-12 items-center gap-x-4 gap-y-2 px-4 max-lg:flex-wrap max-lg:py-2 lg:h-12"
      >
        <p className="flex w-44 shrink-0 items-baseline gap-2 whitespace-nowrap">
          <span className="text-xs text-fg-subtle uppercase">As of</span>
          <span
            className={`text-md font-semibold tabular-nums ${asOf === null && preview === null ? 'text-fg' : 'text-accent'}`}
            data-testid="atlas-as-of"
          >
            {label}
          </span>
        </p>
        <div className="relative flex min-w-0 flex-1 items-center max-lg:min-w-24">
          <input
            type="range"
            min={0}
            max={ticks.length}
            step={1}
            value={position}
            aria-label="View the brain as of"
            aria-valuetext={label}
            disabled={ticks.length === 0}
            onChange={(event) => {
              const next = Number(event.target.value);
              setPreview(next);
              clearTimeout(timer.current);
              timer.current = window.setTimeout(() => {
                commit(next);
              }, SETTLE_MS);
            }}
            onPointerUp={(event) => {
              commit(Number(event.currentTarget.value));
            }}
            onKeyDown={(event) => {
              const step = STEPS[event.key];
              if (step === undefined || event.altKey || event.ctrlKey || event.metaKey) return;
              event.preventDefault();
              const next =
                step === 'first'
                  ? 0
                  : step === 'last'
                    ? ticks.length
                    : Math.min(ticks.length, Math.max(0, position + step));
              if (next === position) return;
              setPreview(next);
              clearTimeout(timer.current);
              timer.current = window.setTimeout(() => {
                commit(next);
              }, SETTLE_MS);
            }}
            className="h-6 w-full cursor-pointer accent-accent disabled:cursor-not-allowed"
          />
          {props.pending ? (
            <span className="sr-only" role="status">
              Loading the map for {label}
            </span>
          ) : null}
        </div>
        <div className="flex shrink-0 items-center gap-2 max-lg:w-full max-lg:flex-wrap max-lg:justify-end">
          <CompareToggle />
          <TimelapseToggle timelapse={{ ...timelapse, start: play }} />
          <DateField key={asOf ?? 'now'} asOf={asOf} onChange={props.onChange} />
          <Button
            variant={asOf === null ? 'secondary' : 'primary'}
            className="h-8"
            aria-pressed={asOf === null}
            onClick={() => {
              setPreview(null);
              props.onChange(null);
            }}
          >
            Now
          </Button>
        </div>
      </div>
      {/* Over the map and this bar. It is no part of the address, and changes neither. */}
      {timelapse.open ? (
        <TimelapseSheet
          ticks={ticks}
          onDay={(day) => {
            timelapse.stop();
            jump(day);
          }}
          onClose={timelapse.stop}
        />
      ) : null}
    </div>
  );
}

/** Today in the person's own calendar, as YYYY-MM-DD. */
function localDay(now: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${String(now.getFullYear())}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

/** A date to go to; it starts from the date shown, and asks for its own on Enter or blur. */
function DateField({ asOf, onChange }: { asOf: string | null; onChange: (asOf: string) => void }) {
  const id = useId();
  const [draft, setDraft] = useState(asOf?.slice(0, 10) ?? '');
  const go = () => {
    if (draft && draft !== asOf?.slice(0, 10)) onChange(draft);
  };
  return (
    <form
      className="flex items-center"
      onSubmit={(event) => {
        event.preventDefault();
        go();
      }}
    >
      <label htmlFor={id} className="sr-only">
        Date to view
      </label>
      <input
        id={id}
        type="date"
        value={draft}
        max={localDay(new Date())}
        onChange={(event) => {
          setDraft(event.target.value);
        }}
        onBlur={go}
        className="h-8 rounded-md border border-line-control bg-surface-2 px-2 text-sm text-fg tabular-nums"
      />
    </form>
  );
}

/** "Viewing lines valid on <resolved>. Edges are current. Writes are off." (spec 13.13) */
export function AsOfBanner({ asOf, resolved }: { asOf: string | null; resolved: string | null }) {
  return (
    <div role="status" className={asOf === null ? 'sr-only' : ''}>
      {asOf === null ? null : (
        <p className="flex items-center gap-2 border-b border-warning bg-warning-soft px-4 py-2 text-sm text-fg">
          <span aria-hidden="true" className="size-2 shrink-0 rounded-full bg-warning" />
          Viewing lines valid on {resolved ?? asOf}. Edges are current. Writes are off.
        </p>
      )}
    </div>
  );
}
