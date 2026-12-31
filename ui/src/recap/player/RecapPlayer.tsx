// The recap: the map as it was, the night's changes burst by burst, and the map as it is
// now, with the same in words below. It has only what its caller hands it: it calls no
// tool, opens no stream and publishes nothing (RecapPlayer.test.tsx holds it to that).

import {
  memo,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type KeyboardEvent,
} from 'react';

import { Button } from '../../components/Button';
import { useTheme } from '../../theme/theme-context';
import { RecapClock, SPEEDS, type Speed } from './clock';
import { drawFrame, overview, readInk } from './draw';
import { frameAt } from './frame';
import { burstAt, nextStop, planRecap, previousStop, stopAt, type RecapPlan } from './plan';
import { summarize, type RecapSummary } from './summary';
import type { RecapChange, RecapGraph } from './types';

export interface RecapPlayerProps {
  /** What was added, in the order it should play. */
  changes: readonly RecapChange[];
  /** The map around it. Without one, only the changes and the notes they name are drawn. */
  graph?: RecapGraph;
  title?: string;
  /** The time zone of the times shown; the viewer's own when absent. */
  timeZone?: string;
}

export function RecapPlayer({
  changes,
  graph,
  title = 'What changed',
  timeZone,
}: RecapPlayerProps) {
  const plan = useMemo(() => planRecap(changes, graph), [changes, graph]);
  const summary = useMemo(() => summarize(plan, timeZone), [plan, timeZone]);
  const heading = useId();
  // Other changes are another recap, played from its own beginning. The same ones in a
  // new array are not: a parent that renders again does not interrupt.
  const night = JSON.stringify([
    plan.duration,
    plan.changes.map(({ kind, id, at }) => [kind, id, at]),
  ]);
  return (
    <section
      aria-labelledby={heading}
      className="overflow-hidden rounded-lg border border-line bg-surface text-fg"
    >
      <div className="p-4">
        <h2 id={heading} className="text-lg">
          {title}
        </h2>
        <p className="text-md text-fg-muted">{summary.headline}</p>
      </div>
      <Playback key={night} plan={plan} summary={summary} />
      <Words summary={summary} />
    </section>
  );
}

function Playback({ plan, summary }: { plan: RecapPlan; summary: RecapSummary }) {
  const { reducedMotion: still } = useTheme();
  const { duration } = plan;
  // With motion reduced it opens on the outcome, and moves only when asked to.
  const [clock] = useState(() => new RecapClock(duration, still ? duration : 0));
  const { ms, playing, speed } = useSyncExternalStore(clock.subscribe, clock.getSnapshot);
  useEffect(
    () => () => {
      clock.pause();
    },
    [clock],
  );

  const burst = burstAt(plan, ms);
  const before = ms < (plan.bursts[0]?.start ?? 0);
  // Reduced motion goes from burst to burst, and so does the slider.
  const shown = still ? stopAt(plan, ms) : Math.round(ms);
  // The outcome is up as soon as the last burst is over: there is nothing left to wait for.
  const over = still && shown === duration;
  useEffect(() => {
    if (over) clock.seek(duration);
  }, [over, clock, duration]);
  const words = burst === null ? undefined : summary.bursts[burst];
  const caption = words
    ? `Burst ${(burst ?? 0) + 1} of ${plan.bursts.length}: ${words.when}, ${words.counts}`
    : before
      ? 'Before the changes'
      : 'After the changes';
  const seconds = (at: number) => (at / 1000).toFixed(1);

  const scrub = (to: number) => {
    clock.pause();
    clock.seek(still ? stopAt(plan, to) : to);
  };
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    const back = previousStop(plan, shown);
    const on = nextStop(plan, shown);
    const to = {
      ArrowLeft: still ? back : shown - 500,
      ArrowDown: still ? back : shown - 500,
      ArrowRight: still ? on : shown + 500,
      ArrowUp: still ? on : shown + 500,
      PageDown: back,
      PageUp: on,
      Home: 0,
      End: duration,
    }[event.key];
    if (to === undefined) return;
    event.preventDefault();
    scrub(to);
  };

  // The margin is for a page that scrolls to it before it plays: on a narrow screen the
  // caption goes from one line to two or three once it names a burst.
  return (
    <div data-recap-playback className="scroll-mb-10">
      <RecapMap
        plan={plan}
        ms={still ? shown : ms}
        still={still}
        label={`Map of the recap. ${summary.headline}`}
      />
      {duration > 0 && (
        <div className="flex flex-col gap-2 border-t border-line p-4">
          <div className="flex justify-between gap-4 text-sm text-fg-muted">
            <p>{caption}</p>
            <p className="shrink-0 tabular-nums">
              {seconds(shown)} / {seconds(duration)} s
            </p>
          </div>
          <input
            type="range"
            min={0}
            max={duration}
            step={1}
            value={shown}
            aria-label="Position in the recap"
            aria-valuetext={`${seconds(shown)} of ${seconds(duration)} seconds. ${caption}`}
            onChange={(event) => {
              scrub(Number(event.target.value));
            }}
            onKeyDown={onKeyDown}
            className="h-6 w-full cursor-pointer accent-fg"
          />
          {/* None is ever disabled: a button that is loses the keyboard's focus. */}
          <div className="flex flex-wrap items-center gap-2">
            <Button
              className="w-20"
              onClick={() => {
                if (playing) clock.pause();
                else clock.play();
              }}
            >
              {playing ? 'Pause' : 'Play'}
            </Button>
            <Button
              onClick={() => {
                clock.restart();
              }}
            >
              Restart
            </Button>
            <Button
              onClick={() => {
                clock.seek(nextStop(plan, ms));
              }}
            >
              Next burst
            </Button>
            <Button
              onClick={() => {
                clock.seek(duration);
              }}
            >
              Skip to end
            </Button>
            <label className="ml-auto flex items-center gap-2 text-sm text-fg-muted">
              Speed
              <select
                value={speed}
                onChange={(event) => {
                  clock.setSpeed(Number(event.target.value) as Speed);
                }}
                className="min-h-9 rounded-md border border-line-control bg-surface-2 px-2 py-1 text-md text-fg"
              >
                {SPEEDS.map((choice) => (
                  <option key={choice} value={choice}>
                    {choice}×
                  </option>
                ))}
              </select>
            </label>
          </div>
        </div>
      )}
    </div>
  );
}

function RecapMap({
  plan,
  ms,
  still,
  label,
}: {
  plan: RecapPlan;
  ms: number;
  still: boolean;
  label: string;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [size, setSize] = useState({ width: 0, height: 0 });
  // Counts changes of theme: the canvas reads its two colours from the page.
  const [theme, setTheme] = useState(0);

  useLayoutEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const measure = () => {
      setSize({ width: canvas.clientWidth, height: canvas.clientHeight });
    };
    measure();
    // jsdom, where the app's tests run, has none.
    const resized = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure);
    resized?.observe(canvas);
    const themed = new MutationObserver(() => {
      setTheme((n) => n + 1);
    });
    themed.observe(document.documentElement, { attributeFilter: ['data-theme'] });
    return () => {
      resized?.disconnect();
      themed.disconnect();
    };
  }, []);

  useLayoutEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext('2d');
    if (!canvas || !ctx || size.width === 0 || size.height === 0) return;
    const dpr = window.devicePixelRatio || 1;
    const width = Math.round(size.width * dpr);
    const height = Math.round(size.height * dpr);
    // Setting a size, even the same one, throws the drawing away.
    if (canvas.width !== width) canvas.width = width;
    if (canvas.height !== height) canvas.height = height;
    drawFrame(ctx, frameAt(plan, ms, still), overview(plan, size), size, dpr, readInk(canvas));
  }, [plan, ms, still, size, theme]);

  return (
    <canvas
      ref={canvasRef}
      role="img"
      aria-label={label}
      className="block h-80 w-full border-t border-line"
    />
  );
}

/** The recap for reading. It stays as it is while the map plays. */
const Words = memo(function Words({ summary }: { summary: RecapSummary }) {
  if (summary.bursts.length === 0) return null;
  return (
    <div className="flex flex-col gap-3 border-t border-line p-4 text-sm">
      <h3 className="text-md font-semibold">In words</h3>
      <ol className="flex flex-col gap-3">
        {summary.bursts.map((burst, i) => (
          <li key={i}>
            <p>
              <span className="font-semibold tabular-nums">{burst.when}</span>: {burst.counts}
              {burst.who ? `, by ${burst.who}` : ''}
            </p>
            {burst.what ? <p className="text-fg-muted">{burst.what}</p> : null}
          </li>
        ))}
      </ol>
      {summary.limits.map((limit) => (
        <p key={limit} className="text-fg-muted">
          {limit}
        </p>
      ))}
    </div>
  );
});
