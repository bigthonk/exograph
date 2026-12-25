// The timelapse (#696): a sheet over the Atlas and its scrubber, in which the reader chooses
// a range of days, plays it, stops on a change and opens the evidence behind it. Nothing
// under the sheet moves while it is open: the map keeps its place, its selection and its day.

import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';

import { useApi, useReadySession } from '../../app/session-context';
import { Button } from '../../components/Button';
import { ServerError } from '../../components/RetryLater';
import { LoadingState } from '../../components/states';
import { useOverlay } from '../../keyboard/useOverlay';
import { today as localToday } from '../../provenance';
import { useComparisonAddress } from '../address';
import type { GraphHistory, TimeMeaning } from '../history';
import { Player } from './Player';
import { choicesFor, rangeFor, rangeProblem, type Ask, type Choice } from './range';
import { useHistory } from './useHistory';
import { READINGS, count, rangeNotes } from './words';

export interface TimelapseProps {
  /** The dates of the map, oldest first. */
  ticks: readonly string[];
  /** The day the scrubber shows; null is Now. */
  day: string | null;
  /** The scrubber's own way to a day. */
  onDay: (day: string) => void;
  onClose: () => void;
}

export function Timelapse(props: TimelapseProps) {
  const session = useReadySession();
  // What was read is for one viewer and one reach: with another, it starts over.
  const viewer = JSON.stringify([session.caller, session.vaults.read]);
  return <Sheet key={viewer} {...props} />;
}

/**
 * The sheet covers what stands above the scrubber, and the scrubber's own row, which is made
 * inert where it is drawn. The rest of the page rests too: its zoom and pan would move the
 * map under the sheet. The height is null until measured.
 */
function useCover() {
  const ref = useRef<HTMLElement>(null);
  const [height, setHeight] = useState<number | null>(null);
  useLayoutEffect(() => {
    const bar = ref.current?.parentElement;
    const above = bar?.previousElementSibling;
    if (!bar || !(above instanceof HTMLElement)) return;
    const rested = around(bar);
    for (const element of rested) element.setAttribute('inert', '');
    const measure = () => {
      setHeight(above.clientHeight + bar.clientHeight || null);
    };
    measure();
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure);
    observer?.observe(above);
    observer?.observe(bar);
    return () => {
      observer?.disconnect();
      for (const element of rested) element.removeAttribute('inert');
    };
  }, []);
  return { ref, height };
}

/** Everything of the page (its `main`) that `element` is not in, but for the page's title. */
function around(element: HTMLElement): Element[] {
  const found: Element[] = [];
  const add = (other: Element) => {
    if (other.tagName === 'H1' || other.hasAttribute('inert')) return;
    if (other.querySelector('h1')) [...other.children].forEach(add);
    else found.push(other);
  };
  let at = element;
  while (at.parentElement && at.tagName !== 'MAIN' && at.parentElement !== document.body) {
    for (const other of at.parentElement.children) if (other !== at) add(other);
    at = at.parentElement;
  }
  return found;
}

function Sheet({ ticks, day, onDay, onClose }: TimelapseProps) {
  const session = useReadySession();
  const api = useApi();
  const { at } = useComparisonAddress();
  const [today] = useState(() => localToday());
  // As it was when the sheet opened: the choices do not change under the reader.
  const [choices] = useState(() => choicesFor(session.vaults.read, at));
  const [asked, setAsked] = useState<{ ask: Ask; choice: Choice } | null>(() => {
    const [choice] = choices;
    if (!choice) return null;
    return {
      ask: { scope: choice.scope, ...rangeFor(ticks, day, today), time: 'effective' },
      choice,
    };
  });
  const heading = useId();
  const top = useRef<HTMLHeadingElement>(null);
  const { ref, height } = useCover();
  useEffect(() => {
    top.current?.focus();
  }, []);

  // The map's own keys rest: a zoom or a pan under the sheet would lose the reader's place.
  useOverlay(true);
  const evidence = useRef<(() => void) | null>(null);
  const onEvidence = useCallback((close: (() => void) | null) => {
    evidence.current = close;
  }, []);
  useEffect(() => {
    // A dialog over the sheet, such as the palette, has marked the key as its own by now.
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      event.preventDefault();
      if (evidence.current) evidence.current();
      else onClose();
    };
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
    };
  }, [onClose]);

  return (
    <section
      ref={ref}
      aria-labelledby={heading}
      style={height === null ? undefined : { height }}
      // A size container, so that the map can take the height there is.
      className="absolute inset-x-0 bottom-0 z-30 flex h-[60vh] flex-col gap-3 overflow-y-auto border-t border-line bg-surface-2 p-4 text-sm wrap-anywhere text-fg [container-type:size]"
    >
      <div className="flex items-center gap-4">
        <h2 id={heading} ref={top} tabIndex={-1} className="text-lg font-semibold text-fg">
          Timelapse
        </h2>
        <Button className="ml-auto h-8 text-sm" aria-label="Close the timelapse" onClick={onClose}>
          Close
        </Button>
      </div>
      {asked ? (
        <>
          <Range asked={asked} choices={choices} onAsk={setAsked} />
          <Shown
            ask={asked.ask}
            of={asked.choice.label}
            api={api}
            session={session}
            today={today}
            onDay={asked.ask.time === 'effective' ? onDay : null}
            onEvidence={onEvidence}
            onAgain={() => {
              setAsked({ ...asked, ask: { ...asked.ask } });
              top.current?.focus();
            }}
          />
        </>
      ) : (
        <p className="text-md">There is no vault that you can read, so there is nothing to show.</p>
      )}
    </section>
  );
}

const FIELD = 'h-8 rounded-md border border-line-control bg-surface px-2 text-md text-fg';

/** The range, how to read time, and the notes: asked for together, by Show. */
function Range({
  asked: { ask, choice },
  choices,
  onAsk,
}: {
  asked: { ask: Ask; choice: Choice };
  choices: readonly Choice[];
  onAsk: (next: { ask: Ask; choice: Choice }) => void;
}) {
  const [from, setFrom] = useState(ask.from);
  const [to, setTo] = useState(ask.to);
  const [time, setTime] = useState<TimeMeaning>(ask.time);
  const [picked, setPicked] = useState(choices.indexOf(choice));
  const [problem, setProblem] = useState<string | null>(null);
  const why = useId();
  const described = problem === null ? {} : { 'aria-invalid': true, 'aria-describedby': why };
  return (
    <form
      noValidate
      className="flex flex-col gap-2"
      onSubmit={(event) => {
        event.preventDefault();
        const wrong = rangeProblem(from, to);
        setProblem(wrong);
        const next = choices[picked];
        if (wrong === null && next)
          onAsk({ ask: { scope: next.scope, from, to, time }, choice: next });
      }}
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <Field label="From">
          <input
            type="date"
            value={from}
            className={`${FIELD} tabular-nums`}
            {...described}
            onChange={(event) => {
              setFrom(event.target.value);
            }}
          />
        </Field>
        <Field label="To">
          <input
            type="date"
            value={to}
            className={`${FIELD} tabular-nums`}
            {...described}
            onChange={(event) => {
              setTo(event.target.value);
            }}
          />
        </Field>
        <Field label="Read time by">
          <select
            value={time}
            className={FIELD}
            onChange={(event) => {
              setTime(event.target.value as TimeMeaning);
            }}
          >
            {(['effective', 'knowledge'] as const).map((meaning) => (
              <option key={meaning} value={meaning}>
                {READINGS[meaning].label}
              </option>
            ))}
          </select>
        </Field>
        <Field label="In">
          <select
            value={picked}
            className={`${FIELD} max-w-64`}
            onChange={(event) => {
              setPicked(Number(event.target.value));
            }}
          >
            {choices.map(({ label }, i) => (
              <option key={label} value={i}>
                {label}
              </option>
            ))}
          </select>
        </Field>
        <Button type="submit" variant="primary" className="h-8">
          Show
        </Button>
      </div>
      <p id={why} role="alert" className="text-md text-danger empty:hidden">
        {problem}
      </p>
    </form>
  );
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="flex items-center gap-2 text-fg-muted">
      {label}
      {children}
    </label>
  );
}

function Shown({
  ask,
  of,
  api,
  session,
  today,
  onDay,
  onEvidence,
  onAgain,
}: {
  ask: Ask;
  /** The name of its scope. */
  of: string;
  api: ReturnType<typeof useApi>;
  session: ReturnType<typeof useReadySession>;
  today: string;
  onDay: ((day: string) => void) | null;
  onEvidence: (close: (() => void) | null) => void;
  onAgain: () => void;
}) {
  const { history, error, loading, closed, recheck } = useHistory(api, session, ask);
  // What was open went with the days it was opened from.
  useEffect(() => {
    if (!history) onEvidence(null);
  }, [history, onEvidence]);
  if (closed.length > 0) {
    return (
      <p role="alert" className="text-md">
        You can no longer read {closed.join(', ')}, so its days are not shown any more. Choose Show
        for what you can still read.
      </p>
    );
  }
  if (error) return <ServerError error={error} onRetry={onAgain} />;
  if (loading || !history) return <LoadingState label="Reading the days" lines={4} />;
  const { retryAfter = 0 } = history;
  const wait = retryAfter > 0 ? count(Math.ceil(retryAfter), 'second') : undefined;
  return (
    <>
      <p role="status" className="text-fg-muted">
        {of}, {shownText(history, ask)}
        {wait === undefined ? '' : ` The server asked for time: choose Show again after ${wait}.`}
      </p>
      <Player
        history={history}
        onDay={onDay}
        today={today}
        onEvidence={onEvidence}
        onFailed={recheck}
      >
        <div className="flex flex-col gap-1 text-fg-muted">
          <p>{READINGS[history.time].says} All of it is read from the notes as they are today.</p>
          {rangeNotes(history).map((note) => (
            <p key={note}>{note}</p>
          ))}
        </div>
      </Player>
    </>
  );
}

function shownText({ frames, changes, time }: GraphHistory, { from, to }: Ask): string {
  const range = from === to ? from : `${from} to ${to}`;
  if (frames.every((frame) => frame.state === 'missing')) return `${range}: nothing is known.`;
  const maybe = time === 'effective' ? 'possible ' : '';
  const days = count(changes.days, `${maybe}day of change`, `${maybe}days of change`);
  const quiet = changes.days === 0 && changes.known ? ' Nothing changed in this range.' : '';
  return `${range}: ${days}, ${count(frames.length, 'day')} shown.${quiet}`;
}
