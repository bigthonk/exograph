// What stands in the timelapse's sheet (#696): the reader chooses a range of days, plays it,
// stops on a change and opens the evidence behind it. Loaded when the sheet first opens.

import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { useSearchParams } from 'react-router';

import { useApi, useReadySession } from '../../app/session-context';
import { asOfDay } from '../../atlas/day';
import { Button } from '../../components/Button';
import { ServerError } from '../../components/RetryLater';
import { LoadingState } from '../../components/states';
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
  /** The scrubber's own way to a day. */
  onDay: (day: string) => void;
  /** Told how to close the evidence that is open; null when none is. */
  onEvidence: (close: (() => void) | null) => void;
  /** Puts the focus on the sheet's heading. */
  onTop: () => void;
}

export function Timelapse(props: TimelapseProps) {
  const session = useReadySession();
  // What was read is for one viewer and one reach: with another, it starts over.
  const viewer = JSON.stringify([session.caller, session.vaults.read]);
  return <Body key={viewer} {...props} />;
}

function Body({ ticks, onDay, onEvidence, onTop }: TimelapseProps) {
  const session = useReadySession();
  const api = useApi();
  const { at } = useComparisonAddress();
  const [params] = useSearchParams();
  const [today] = useState(() => localToday());
  // As it was when the sheet opened: the choices do not change under the reader.
  const [choices] = useState(() => choicesFor(session.vaults.read, at));
  const [asked, setAsked] = useState<{ ask: Ask; choice: Choice } | null>(() => {
    const [choice] = choices;
    if (!choice) return null;
    // The day of the address is the one asked for, also while the map of it is on its way.
    const range = rangeFor(ticks, asOfDay(params.get('as_of') ?? ''), today);
    return { ask: { scope: choice.scope, ...range, time: 'effective' }, choice };
  });
  if (!asked) {
    return (
      <p className="text-md">There is no vault that you can read, so there is nothing to show.</p>
    );
  }
  return (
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
        onTop={onTop}
        onAgain={() => {
          setAsked({ ...asked, ask: { ...asked.ask } });
          onTop();
        }}
      />
    </>
  );
}

const FIELD = 'min-h-8 rounded-md border border-line-control bg-surface px-2 py-1 text-md text-fg';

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
        <Button type="submit" variant="primary" className="min-h-8">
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
  onTop,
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
  onTop: () => void;
  onAgain: () => void;
}) {
  const { history, error, loading, closed, checking, recheck } = useHistory(api, session, ask);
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
      {checking ? <LoadingState label="Asking what you may read" lines={4} /> : null}
      <Kept away={checking} onTop={onTop}>
        <p role="status" className="text-fg-muted">
          {of}, {shownText(history, ask)}
          {wait === undefined ? '' : ` The server asked for time: choose Show again after ${wait}.`}
        </p>
        <Player
          history={history}
          resting={checking}
          onDay={onDay}
          today={today}
          onEvidence={onEvidence}
          onRefused={recheck}
        >
          <div className="flex flex-col gap-1 text-fg-muted">
            <p>{READINGS[history.time].says} All of it is read from the notes as they are today.</p>
            {rangeNotes(history).map((note) => (
              <p key={note}>{note}</p>
            ))}
          </div>
        </Player>
      </Kept>
    </>
  );
}

/**
 * What is `away` is out of sight and out of reach, but not gone: the reader's place is kept.
 * The focus goes back to where it was in it, and to the heading of the sheet when that has
 * gone on the way, or when all of it goes. Focus that is elsewhere stays there.
 */
function Kept({
  away,
  onTop,
  children,
}: {
  away: boolean;
  onTop: () => void;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const last = useRef<Element | null>(null);
  const was = useRef(away);
  // While nothing is hidden: what is hidden has lost the focus by the time an effect runs.
  useEffect(() => {
    const back = was.current && !away;
    was.current = away;
    if (away) return;
    const note = (event: FocusEvent) => {
      last.current = event.target instanceof Element ? event.target : null;
    };
    const kept = last.current;
    if (back && noFocus()) {
      if (kept instanceof HTMLElement && ref.current?.contains(kept)) kept.focus();
      else onTop();
    }
    document.addEventListener('focusin', note);
    return () => {
      document.removeEventListener('focusin', note);
    };
  }, [away, onTop]);
  // The clean-up of a layout effect runs while the element is still in the page.
  useLayoutEffect(() => {
    const box = ref.current;
    return () => {
      const here = box?.contains(document.activeElement) === true;
      const hidden = box?.hidden === true && noFocus() && box.contains(last.current);
      if (here || hidden) onTop();
    };
  }, [onTop]);
  return (
    <div ref={ref} hidden={away} className={away ? '' : 'flex flex-col gap-3'}>
      {children}
    </div>
  );
}

function noFocus(): boolean {
  return document.activeElement === null || document.activeElement === document.body;
}

function shownText({ frames, changes, time }: GraphHistory, { from, to }: Ask): string {
  const range = from === to ? from : `${from} to ${to}`;
  if (frames.every((frame) => frame.state === 'missing')) return `${range}: nothing is known.`;
  const maybe = time === 'effective' ? 'possible ' : '';
  const days = count(changes.days, `${maybe}day of change`, `${maybe}days of change`);
  const quiet = changes.days === 0 && changes.known ? ' Nothing changed in this range.' : '';
  return `${range}: ${days}, ${count(frames.length, 'day')} shown.${quiet}`;
}
