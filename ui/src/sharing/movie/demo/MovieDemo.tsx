// The demo: a preview drawn by the same code as the file, an export with its progress and a
// cancel, and the result to play or save. The preview stands still until somebody moves its
// slider, and the video plays only when somebody starts it.

import { useEffect, useMemo, useRef, useState } from 'react';

import { Button } from '../../../components/Button';
import {
  drawMovie,
  exportMovie,
  MovieError,
  planMovie,
  type MovieInput,
  type MovieLook,
  type MovieResult,
  type StillReason,
} from '../index';

const REASONS: Record<StillReason, string> = {
  'asked-for': 'You asked for the closing picture.',
  'no-encoder': 'This browser cannot make a video, so this is the closing picture.',
  'low-memory': 'This device has little memory, so this is the closing picture.',
  'encoder-failed': 'The browser stopped making the video, so this is the closing picture.',
  'too-large': 'The video would be too large, so this is the closing picture.',
};

type State =
  | { step: 'idle'; note: string }
  | { step: 'running'; done: number; total: number }
  | { step: 'ready'; result: MovieResult; url: string };

/** The choice made in the app, else the system's. */
function reducedMotion(): boolean {
  const chosen = document.documentElement.dataset['motion'];
  if (chosen === 'reduce' || chosen === 'full') return chosen === 'reduce';
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

export function MovieDemo({ input }: { input: MovieInput }) {
  const [gentle, setGentle] = useState(reducedMotion);
  const [dark, setDark] = useState(false);
  const [percent, setPercent] = useState(100);
  const [state, setState] = useState<State>({ step: 'idle', note: '' });
  const canvas = useRef<HTMLCanvasElement>(null);
  const running = useRef<AbortController | null>(null);
  const make = useRef<HTMLButtonElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const save = useRef<HTMLAnchorElement>(null);

  const look = useMemo<MovieLook>(
    () => ({ theme: dark ? 'dark' : 'light', motion: gentle ? 'reduced' : 'full' }),
    [dark, gentle],
  );
  const plan = useMemo(() => planMovie(input, look), [input, look]);

  useEffect(() => {
    const ctx = canvas.current?.getContext('2d');
    if (ctx) drawMovie(ctx, plan, (plan.durationMs * percent) / 100);
  }, [plan, percent]);

  // Leaving the page stops the export and lets the file go.
  useEffect(() => () => running.current?.abort(), []);
  const url = state.step === 'ready' ? state.url : null;
  useEffect(
    () => () => {
      if (url !== null) URL.revokeObjectURL(url);
    },
    [url],
  );

  // The button that was pressed goes away: the focus moves to what took its place.
  const { step } = state;
  const before = useRef(step);
  useEffect(() => {
    // Not when the page opens: nothing was pressed then.
    if (before.current === step) return;
    before.current = step;
    if (step === 'running') cancel.current?.focus();
    else if (step === 'ready') save.current?.focus();
    else make.current?.focus();
  }, [step]);

  async function start(format: 'video' | 'still') {
    // One export at a time: a second press before the buttons are gone replaces the first.
    running.current?.abort();
    const controller = new AbortController();
    running.current = controller;
    setState({ step: 'running', done: 0, total: plan.pictures });
    const { signal } = controller;
    let next: State;
    try {
      const result = await exportMovie(input, {
        ...look,
        format,
        signal,
        onProgress({ done, total }) {
          // About one update for each percent: a screen reader and React need no more.
          if (done % Math.ceil(total / 100) === 0) setState({ step: 'running', done, total });
        },
      });
      signal.throwIfAborted();
      next = { step: 'ready', result, url: URL.createObjectURL(result.blob) };
    } catch (error) {
      const why = error instanceof MovieError ? error.message : 'The export stopped.';
      next = { step: 'idle', note: signal.aborted ? 'Cancelled. Nothing was kept.' : why };
    }
    // One that was replaced was cancelled first: it has no file, and the page is not its own.
    if (running.current === controller) setState(next);
  }

  return (
    <main className="mx-auto flex max-w-4xl flex-col gap-4 p-6 text-fg">
      <h1 className="text-xl font-semibold">Graph timelapse</h1>
      <p className="text-fg-muted">
        An invented project. The movie is made in this tab, has no sound and is sent nowhere.
      </p>
      <canvas
        ref={canvas}
        width={plan.width}
        height={plan.height}
        role="img"
        aria-label={`Preview of the movie at ${percent} percent`}
        className="w-full rounded-md border border-line"
      />
      <label className="flex items-center gap-3">
        Preview
        <input
          type="range"
          min={0}
          max={100}
          value={percent}
          onChange={(e) => setPercent(Number(e.target.value))}
          aria-valuetext={`${percent} percent of the movie`}
          className="grow"
        />
      </label>
      {step !== 'running' && (
        <div className="flex flex-wrap items-center gap-4">
          <Button ref={make} variant="primary" onClick={() => void start('video')}>
            Make the video
          </Button>
          <Button onClick={() => void start('still')}>Make a picture</Button>
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={gentle} onChange={(e) => setGentle(e.target.checked)} />
            Fade only, no movement
          </label>
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={dark} onChange={(e) => setDark(e.target.checked)} />
            Dark
          </label>
        </div>
      )}
      {state.step === 'running' && (
        <div className="flex items-center gap-4">
          <progress
            aria-label="Making the file"
            max={state.total}
            value={state.done}
            className="grow"
          />
          <Button ref={cancel} onClick={() => running.current?.abort()}>
            Cancel
          </Button>
        </div>
      )}
      <p role="status" className="text-fg-muted">
        {state.step === 'running' && 'Making the file in this tab.'}
        {state.step === 'idle' && state.note}
        {state.step === 'ready' &&
          (state.result.kind === 'video' ? 'The video is ready.' : REASONS[state.result.reason])}
      </p>
      {state.step === 'ready' && (
        <section aria-label="The file" className="flex flex-col gap-3">
          {state.result.kind === 'video' ? (
            <video
              controls
              muted
              playsInline
              src={state.url}
              aria-label={state.result.description}
            />
          ) : (
            <img src={state.url} alt={state.result.description} />
          )}
          <p>{state.result.description}</p>
          <a ref={save} href={state.url} download={state.result.fileName} className="underline">
            Save {state.result.fileName}
          </a>
        </section>
      )}
    </main>
  );
}
