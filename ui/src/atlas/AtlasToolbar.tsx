// The atlas toolbar (design spec 8.1, 11): pan, zoom and fit as ordinary tab stops, so
// no action depends on dragging. Shift+arrows pan while it has focus, as in the tree.

import type { KeyboardEvent, ReactNode } from 'react';

import { PAN_STEP } from './camera';
import { ArrowIcon, FilterIcon, FitIcon, FocusIcon, LiveIcon, MinusIcon, PlusIcon } from './icons';

export interface AtlasToolbarProps {
  presentation?: ReactNode;
  zoom: number;
  filtersOpen: boolean;
  filterCount: number;
  neighbourhood: boolean;
  canFocus: boolean;
  onToggleFilters: () => void;
  onPan: (dx: number, dy: number) => void;
  onZoom: (factor: number) => void;
  onFit: () => void;
  onNeighbourhood: () => void;
  /** Live firing (spec 8.6): off by default, `l`. Absent until M4's routes are served. */
  live?: boolean;
  onToggleLive?: () => void;
}

function ToolButton({
  label,
  keys,
  children,
  pressed,
  disabled,
  expanded,
  controls,
  onClick,
}: {
  label: string;
  keys?: string;
  children: ReactNode;
  pressed?: boolean;
  disabled?: boolean;
  expanded?: boolean;
  controls?: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      title={keys ? `${label} (${keys})` : label}
      aria-pressed={pressed}
      aria-expanded={expanded}
      aria-controls={controls}
      aria-keyshortcuts={keys}
      disabled={disabled}
      onClick={onClick}
      className={`relative grid size-8 place-items-center rounded-md transition-colors duration-(--duration-fast) disabled:text-fg-subtle ${
        pressed || expanded
          ? 'bg-accent-soft text-accent-soft-fg'
          : 'text-fg-muted hover:bg-surface-2 hover:text-fg'
      }`}
    >
      {children}
      <span className="sr-only">{label}</span>
    </button>
  );
}

const SHIFT_PAN: Record<string, [number, number]> = {
  ArrowLeft: [1, 0],
  ArrowRight: [-1, 0],
  ArrowUp: [0, 1],
  ArrowDown: [0, -1],
};

type MapMoves = Pick<AtlasToolbarProps, 'zoom' | 'onPan' | 'onZoom' | 'onFit'>;

const divider = <span aria-hidden="true" className="mx-1 h-5 w-px bg-line" />;

function panKeys(onPan: MapMoves['onPan']) {
  return (event: KeyboardEvent<HTMLDivElement>) => {
    if (!event.currentTarget.contains(event.target as Node)) return;
    const pan = SHIFT_PAN[event.key];
    if (event.shiftKey && pan && !event.altKey && !event.ctrlKey && !event.metaKey) {
      event.preventDefault();
      onPan(pan[0] * PAN_STEP, pan[1] * PAN_STEP);
    }
  };
}

function MapControls(props: MapMoves) {
  return (
    <>
      <ToolButton label="Pan left" keys="Shift+ArrowLeft" onClick={() => props.onPan(PAN_STEP, 0)}>
        <ArrowIcon direction="left" />
      </ToolButton>
      <ToolButton label="Pan up" keys="Shift+ArrowUp" onClick={() => props.onPan(0, PAN_STEP)}>
        <ArrowIcon direction="up" />
      </ToolButton>
      <ToolButton label="Pan down" keys="Shift+ArrowDown" onClick={() => props.onPan(0, -PAN_STEP)}>
        <ArrowIcon direction="down" />
      </ToolButton>
      <ToolButton
        label="Pan right"
        keys="Shift+ArrowRight"
        onClick={() => props.onPan(-PAN_STEP, 0)}
      >
        <ArrowIcon direction="right" />
      </ToolButton>
      {divider}
      <ToolButton label="Zoom out" keys="-" onClick={() => props.onZoom(1 / 1.25)}>
        <MinusIcon />
      </ToolButton>
      <span className="w-12 text-center text-sm text-fg-muted tabular-nums" aria-hidden="true">
        {Math.round(props.zoom * 100)}%
      </span>
      <ToolButton label="Zoom in" keys="+" onClick={() => props.onZoom(1.25)}>
        <PlusIcon />
      </ToolButton>
      <ToolButton label="Fit the atlas" keys="0" onClick={props.onFit}>
        <FitIcon />
      </ToolButton>
    </>
  );
}

/** The controls of a map that shows a search's results: it only pans, zooms and fits. */
export function ResultsToolbar(props: MapMoves) {
  return (
    <div
      role="group"
      aria-label="Map controls"
      data-atlas-keys=""
      onKeyDown={panKeys(props.onPan)}
      className="flex items-center gap-1"
    >
      <MapControls {...props} />
    </div>
  );
}

export function AtlasToolbar(props: AtlasToolbarProps) {
  return (
    <div
      role="group"
      aria-label="Atlas controls"
      data-atlas-keys=""
      onKeyDown={panKeys(props.onPan)}
      className="flex flex-wrap items-center gap-1"
    >
      <ToolButton
        label="Atlas filters"
        expanded={props.filtersOpen}
        controls="atlas-side-panel"
        onClick={props.onToggleFilters}
      >
        <FilterIcon />
        {props.filterCount > 0 ? (
          <span
            aria-hidden="true"
            className="absolute -top-1 -right-1 grid h-4 min-w-4 place-items-center rounded-full bg-accent px-1 text-xs text-accent-fg tabular-nums"
          >
            {props.filterCount}
          </span>
        ) : null}
      </ToolButton>
      {divider}
      <MapControls {...props} />
      {divider}
      <ToolButton
        label="Focus the selected note's neighbourhood"
        keys="f"
        pressed={props.neighbourhood}
        disabled={!props.canFocus && !props.neighbourhood}
        onClick={props.onNeighbourhood}
      >
        <FocusIcon />
      </ToolButton>
      {props.onToggleLive ? (
        <>
          {divider}
          <ToolButton
            label="Live firing"
            keys="l"
            pressed={props.live ?? false}
            onClick={props.onToggleLive}
          >
            <LiveIcon />
          </ToolButton>
        </>
      ) : null}
      {props.presentation}
    </div>
  );
}
