// The trails over the map (issue #676): thin strokes that say what each recorded call did,
// apart by shape as well as by colour and timing. It is decorative to assistive technology
// and takes no pointer; TrailText says the same in words.

import { useEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';

import type { PulseKind } from '../firing';
import { TrailPainter, type Curve, type Mark } from './painter';
import { browserClock, type Linked, type Project, type TrailClock, type TrailStep } from './types';

const TONE: Record<PulseKind, string> = {
  hit: 'text-hit',
  read: 'text-firing',
  traverse: 'text-firing',
  write: 'text-firing',
  evidence: 'text-edge-evidence',
  refused: 'text-danger',
};
/** Hits are dotted and evidence dashed, so neither needs its colour to be told apart. */
const DASH: Partial<Record<PulseKind, string>> = { hit: '1.5 4', evidence: '6 4' };

const NOTHING: readonly Mark[] = [];
const n = (value: number) => value.toFixed(1);
const path = ({ from, bend, to }: Curve) =>
  `M${n(from.x)} ${n(from.y)}Q${n(bend.x)} ${n(bend.y)} ${n(to.x)} ${n(to.y)}`;

/** A ring, clockwise from its top, as far as `sweep`. */
function ring(x: number, y: number, r: number, sweep: number) {
  // An arc whose ends round to one point is not drawn, so a ring all but whole is two halves.
  if (sweep > 0.99) {
    return `M${n(x)} ${n(y - r)}A${n(r)} ${n(r)} 0 0 1 ${n(x)} ${n(y + r)}A${n(r)} ${n(r)} 0 0 1 ${n(x)} ${n(y - r)}`;
  }
  const angle = sweep * Math.PI * 2;
  const end = `${n(x + r * Math.sin(angle))} ${n(y - r * Math.cos(angle))}`;
  return `M${n(x)} ${n(y - r)}A${n(r)} ${n(r)} 0 ${sweep > 0.5 ? 1 : 0} 1 ${end}`;
}

/**
 * The tick of an end that is not drawn. It always points the same way, so that it says
 * nothing about where that end is: up to the right for one the map does not show, up to
 * the left, with a bar across it, for one the viewer may not read.
 */
function stub(x: number, y: number, r: number, why: 'missing' | 'refused') {
  const side = why === 'missing' ? 1 : -1;
  const at = (d: number) => ({ x: x + side * d * Math.SQRT1_2, y: y - d * Math.SQRT1_2 });
  const [a, b] = [at(r + 4), at(r + 16)];
  const line = `M${n(a.x)} ${n(a.y)}L${n(b.x)} ${n(b.y)}`;
  if (why === 'missing') return line;
  return `${line}M${n(b.x - 4)} ${n(b.y + 4)}L${n(b.x + 4)} ${n(b.y - 4)}`;
}

function shapeOf(mark: Mark): string {
  if (mark.shape === 'stroke') return path(mark.curve);
  if (mark.shape === 'stub') return stub(mark.x, mark.y, mark.r, mark.why);
  const whole = ring(mark.x, mark.y, mark.r, mark.sweep);
  if (mark.kind !== 'refused') return whole;
  // A refusal: the ring with a bar through it.
  const d = mark.r * Math.SQRT1_2;
  return `${whole}M${n(mark.x - d)} ${n(mark.y + d)}L${n(mark.x + d)} ${n(mark.y - d)}`;
}

function MarkShape({ mark }: { mark: Mark }) {
  const d = shapeOf(mark);
  const dash =
    mark.shape === 'stub' ? (mark.why === 'missing' ? '2 3' : undefined) : DASH[mark.kind];
  return (
    <g
      className={TONE[mark.kind]}
      opacity={mark.opacity}
      data-kind={mark.kind}
      data-shape={mark.shape}
      {...(mark.shape === 'stub' ? { 'data-why': mark.why } : {})}
    >
      <path d={d} className="stroke-land" strokeWidth={3.5} strokeOpacity={0.8} />
      <path d={d} stroke="currentColor" strokeWidth={1.4} strokeDasharray={dash} />
      {mark.shape === 'stroke' && mark.head && (
        <circle cx={n(mark.head.x)} cy={n(mark.head.y)} r={2.5} fill="currentColor" />
      )}
    </g>
  );
}

export function TrailOverlay({
  steps,
  project,
  linked,
  still,
  clock = browserClock,
}: {
  steps: readonly TrailStep[];
  /** Where a place is now. It is asked again for each frame, so the marks follow the camera. */
  project: Project;
  linked: Linked;
  /** Reduced motion: `useTheme().reducedMotion`. */
  still: boolean;
  clock?: TrailClock;
}) {
  const [marks, setMarks] = useState(NOTHING);
  const painter = useRef<TrailPainter | null>(null);

  useEffect(() => {
    let stopped = false;
    let cancel: () => void = () => undefined;
    const paint = () => {
      painter.current ??= new TrailPainter();
      const frame = painter.current.frame(steps, clock.now(), { project, linked, still });
      // In the frame the map moves in, not one later.
      flushSync(() => {
        setMarks(frame.marks.length > 0 ? frame.marks : NOTHING);
      });
      // flushSync may have run the cleanup below, and the next effect with newer steps.
      if (frame.active && !stopped) cancel = clock.onFrame(paint);
    };
    cancel = clock.onFrame(paint);
    return () => {
      stopped = true;
      cancel();
    };
  }, [steps, project, linked, still, clock]);

  return (
    <svg
      aria-hidden="true"
      focusable="false"
      data-testid="trail-overlay"
      className="pointer-events-none absolute inset-0 h-full w-full overflow-hidden"
      fill="none"
      strokeLinecap="round"
    >
      {marks.map((mark) => (
        <MarkShape key={mark.key} mark={mark} />
      ))}
    </svg>
  );
}
