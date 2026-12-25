// The guided reveal: a small map that goes from the whole project to the line's note, a
// step at a time and only when asked. The words say everything the picture does. With
// motion reduced the map jumps from step to step (the tokens' durations are 0 then).

import { useId, useMemo, useState } from 'react';
import { Link } from 'react-router';

import { Button } from '../../components/Button';
import { LINK } from '../../provenance';
import { atlasHref } from '../links';
import type { Loaded } from '../load';
import type { PickedLine } from './check';
import type { Rules } from './exclusions';
import { VIEW, revealMap, type MapStep } from './map';

export function MapReveal({
  loaded,
  pick,
  rules,
  onStep,
  onLeave,
}: {
  loaded: Loaded;
  pick: PickedLine;
  rules: Rules;
  /** A step was taken: an app with the real map open can show `step.location` there. */
  onStep?: ((step: MapStep) => void) | undefined;
  /** The link to the Atlas was followed. */
  onLeave?: (() => void) | undefined;
}) {
  const map = useMemo(() => revealMap(loaded, pick, rules), [loaded, pick, rules]);
  const [at, setAt] = useState(0);
  const textId = useId();
  if (!map) return null;
  const { steps, target, from } = map;
  const index = Math.min(at, steps.length - 1);
  const step = steps[index];
  if (!step) return null;
  const go = (to: number) => {
    const next = steps[to];
    if (!next) return;
    setAt(to);
    onStep?.(next);
  };
  const near = step.kind !== 'project';
  const { camera } = step;
  return (
    <div
      role="group"
      aria-label="Map of the project"
      className="flex flex-col gap-3 rounded-md border border-line bg-surface-2 p-3"
    >
      <svg
        role="img"
        aria-labelledby={textId}
        viewBox={`0 0 ${String(VIEW.width)} ${String(VIEW.height)}`}
        className="h-auto w-full rounded-md bg-sea"
        data-step={step.kind}
      >
        <g
          className="ease-in-out motion-safe:transition-transform motion-safe:duration-(--duration-slow)"
          style={{
            transform: `translate(${String(VIEW.width / 2)}px, ${String(VIEW.height / 2)}px) scale(${String(camera.zoom)}) translate(${String(-camera.x)}px, ${String(-camera.y)}px)`,
          }}
        >
          <polygon
            points={map.island.coast.map(([x, y]) => `${String(x)},${String(y)}`).join(' ')}
            className="fill-land stroke-coast"
            vectorEffect="non-scaling-stroke"
          />
          {from && target ? (
            <line
              x1={from.x}
              y1={from.y}
              x2={target.x}
              y2={target.y}
              className={step.kind === 'note' ? 'stroke-edge-relation' : 'stroke-none'}
              strokeWidth={2}
              vectorEffect="non-scaling-stroke"
              data-trail
            />
          ) : null}
          {map.notes.map((note) => (
            <circle
              key={note.key}
              cx={note.x}
              cy={note.y}
              r={note.r}
              className={
                note === target && near
                  ? 'fill-accent'
                  : note === from && step.kind === 'note'
                    ? 'fill-edge-relation'
                    : 'fill-line-control'
              }
              {...(note === target ? { 'data-target': true } : {})}
            />
          ))}
        </g>
      </svg>
      <p id={textId} aria-live="polite" className="min-w-0 text-md break-words text-fg">
        {step.text}
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <Button
          aria-disabled={index === 0}
          className="aria-disabled:text-fg-subtle"
          onClick={() => {
            go(index - 1);
          }}
        >
          Back
        </Button>
        <Button
          aria-disabled={index === steps.length - 1}
          className="aria-disabled:text-fg-subtle"
          onClick={() => {
            go(index + 1);
          }}
        >
          Next
        </Button>
        <span className="text-sm text-fg-muted tabular-nums">
          Step {String(index + 1)} of {String(steps.length)}
        </span>
        <Link to={atlasHref(pick)} className={`${LINK} ml-auto text-md`} onClick={onLeave}>
          Open on the Atlas
        </Link>
      </div>
    </div>
  );
}
