// The days of a history, played on the shared recap clock: the map, its controls, what
// changed on the day shown, and every day in words. Nothing plays until it is asked to, and
// playing asks the server nothing: only opening a note's evidence does.

import {
  memo,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
  type RefObject,
} from 'react';

import { Button } from '../../components/Button';
import { RecapClock, SPEEDS, type Speed } from '../../recap/player';
import { useTheme } from '../../theme/theme-context';
import { compareFrames, type GraphHistory } from '../history';
import type { EvidenceNote } from './evidence';
import { EvidenceView } from './EvidenceView';
import { PlaybackMap } from './PlaybackMap';
import { landedAt, pictureAt, stageOf, stepAt, sureOf, type Stage, type Step } from './stage';
import {
  changedLinks,
  changedNotes,
  changesText,
  count,
  firstNotes,
  gapsOf,
  linkText,
  skippedText,
  stepText,
  totalsText,
  type ListedLink,
  type ListedNote,
} from './words';

/** Changed notes and links listed before the rest are asked for. */
const FEW = 12;
/** Names in one row of the list of every day. */
const NAMES = 3;

const HEADING = 'text-md font-semibold text-fg';

interface Opened {
  note: EvidenceNote;
  day: string;
  /** What the focus goes back to. */
  from: HTMLElement | null;
}

export interface PlayerProps {
  history: GraphHistory;
  /** The days are out of sight for now: nothing plays, and the day stays the one it was. */
  resting: boolean;
  /** Moves the scrubber to a day, and closes the timelapse; null when no day can be shown there. */
  onDay: ((day: string) => void) | null;
  /** The last day the map can be opened on. */
  today: string;
  /** Told of the evidence that is open, so that Escape can close it first. */
  onEvidence: (close: (() => void) | null) => void;
  /** Told of a call for evidence that was refused: the viewer may have lost the vault. */
  onRefused: () => void;
  /** What there is to know of the whole range, under the map. */
  children: ReactNode;
}

export function Player({
  history,
  resting,
  onDay,
  today,
  onEvidence,
  onRefused,
  children,
}: PlayerProps) {
  const stage = useMemo(() => stageOf(history), [history]);
  const [clock] = useState(() => new RecapClock(stage.duration));
  const [opened, setOpened] = useState<Opened | null>(null);
  useEffect(
    () => () => {
      clock.pause();
    },
    [clock],
  );
  // Before the next frame. It does not go on by itself: the reader starts it again.
  useLayoutEffect(() => {
    if (!resting) return;
    clock.pause();
    clock.seek(landedAt(stepAt(stage, clock.getSnapshot().ms)));
  }, [resting, clock, stage]);

  const life = useRef<AbortController | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    life.current = controller;
    return () => {
      controller.abort();
    };
  }, []);

  const close = useCallback(() => {
    setOpened(null);
  }, []);
  // The days come back into view first: what is hidden takes no focus.
  const back = useRef<HTMLElement | null>(null);
  useEffect(() => {
    onEvidence(opened ? close : null);
    if (opened) back.current = opened.from;
    else {
      back.current?.focus();
      back.current = null;
    }
    // What is open goes with the days it was opened from.
    return () => {
      onEvidence(null);
    };
  }, [opened, close, onEvidence]);

  const open = (note: EvidenceNote, day: string, from: HTMLElement) => {
    clock.pause();
    setOpened({ note, day, from });
  };
  return (
    <>
      <div hidden={opened !== null} className={opened ? '' : 'flex flex-col gap-4'}>
        <Days
          stage={stage}
          history={history}
          clock={clock}
          onDay={onDay}
          today={today}
          onEvidence={open}
        >
          {children}
        </Days>
      </div>
      {opened ? (
        <EvidenceView
          note={opened.note}
          day={opened.day}
          life={life}
          onRefused={onRefused}
          onBack={close}
        />
      ) : null}
    </>
  );
}

type OpenEvidence = (note: EvidenceNote, day: string, from: HTMLElement) => void;

function Days({
  stage,
  history,
  clock,
  onDay,
  today,
  onEvidence,
  children,
}: {
  children: ReactNode;
  stage: Stage;
  history: GraphHistory;
  clock: RecapClock;
  onDay: PlayerProps['onDay'];
  today: string;
  onEvidence: OpenEvidence;
}) {
  // Not the moment itself: only the map follows that, many times a second.
  const index = useSyncExternalStore(clock.subscribe, () => stepAt(stage, clock.getSnapshot().ms));
  const playing = useSyncExternalStore(clock.subscribe, () => clock.getSnapshot().playing);
  const speed = useSyncExternalStore(clock.subscribe, () => clock.getSnapshot().speed);
  const [since, setSince] = useState<Since>('before');
  const { steps } = stage;
  const step = steps[index];
  const first = steps[0];
  const compared = useMemo<Compared>(() => {
    if (since === 'first' && first && step && index > 1) {
      return {
        changes: compareFrames(first.frame, step.frame),
        sure: sureOf(first.frame, step.frame, history.time),
      };
    }
    return step ?? { changes: null, sure: 'missing' };
  }, [since, first, step, index, history.time]);
  const details = useRef<HTMLHeadingElement>(null);
  /** Counts the days chosen from the list below, each of which the focus follows. */
  const [chosen, setChosen] = useState(0);
  useEffect(() => {
    if (chosen > 0) details.current?.focus();
  }, [chosen]);
  const go = useCallback(
    (to: number) => {
      clock.pause();
      // With its changes landed: stopping halfway would show a link that leads nowhere.
      clock.seek(landedAt(Math.max(0, Math.min(steps.length - 1, to))));
    },
    [clock, steps.length],
  );
  const choose = useCallback(
    (to: number) => {
      go(to);
      setChosen((n) => n + 1);
    },
    [go],
  );
  if (!step) return null;
  const { frame } = step;
  const last = steps.length - 1;
  const several = last > 0;
  // As the list of changes has it: against the day the reader chose.
  const against = since === 'first' && index > 1 ? first?.frame.day : undefined;
  const words = stepText({ frame, ...compared }, against);
  return (
    <>
      <div className="grid items-start gap-4 lg:grid-cols-[3fr_2fr]">
        {/* The map and its controls stay in view beside a long list. */}
        <div className="flex min-w-0 flex-col overflow-hidden rounded-lg border border-line bg-surface lg:sticky lg:top-0">
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 px-3 py-2">
            <p className="text-xl font-semibold text-fg tabular-nums" data-testid="timelapse-day">
              {frame.day}
            </p>
            <p className="text-md text-fg-muted">{totalsText(frame)}</p>
            {several ? (
              <p className="ml-auto text-sm text-fg-muted tabular-nums">
                Day {index + 1} of {steps.length}
              </p>
            ) : null}
          </div>
          <div className="relative border-t border-line">
            <Moment
              stage={stage}
              clock={clock}
              label={`Map of ${frame.day}: ${totalsText(frame)}`}
            />
            {frame.state === 'missing' ? (
              <p className="absolute inset-x-0 top-1/2 -translate-y-1/2 px-4 text-center text-md text-fg-muted">
                What the map held on this day is not known.
              </p>
            ) : null}
          </div>
          {several ? (
            // None is ever disabled: a button that is loses the keyboard's focus.
            <div className="flex flex-wrap items-center gap-2 border-t border-line p-2">
              <input
                type="range"
                min={0}
                max={last}
                step={1}
                value={index}
                aria-label="Day of the timelapse"
                aria-valuetext={`${frame.day}, ${totalsText(frame)}`}
                onChange={(event) => {
                  go(Number(event.target.value));
                }}
                className="h-6 w-full cursor-pointer accent-fg"
              />
              <Button
                className="min-h-8 min-w-20"
                onClick={() => {
                  if (playing) go(index);
                  else clock.play();
                }}
              >
                {playing ? 'Pause' : 'Play'}
              </Button>
              <Button
                className="min-h-8"
                onClick={() => {
                  go(index - 1);
                }}
              >
                Previous day
              </Button>
              <Button
                className="min-h-8"
                onClick={() => {
                  go(index + 1);
                }}
              >
                Next day
              </Button>
              <label className="ml-auto flex items-center gap-2 text-sm text-fg-muted">
                Speed
                <select
                  value={speed}
                  onChange={(event) => {
                    clock.setSpeed(Number(event.target.value) as Speed);
                  }}
                  className="min-h-8 rounded-md border border-line-control bg-surface-2 px-2 py-1 text-md text-fg"
                >
                  {SPEEDS.map((choice) => (
                    <option key={choice} value={choice}>
                      {choice}×
                    </option>
                  ))}
                </select>
              </label>
            </div>
          ) : null}
        </div>
        <Changed
          // A longer list was asked for on one day, not on the next.
          key={index}
          stage={stage}
          index={index}
          history={history}
          since={since}
          compared={compared}
          top={details}
          onSince={setSince}
          onReach={() => {
            if (playing) go(index);
          }}
          onEvidence={onEvidence}
          onDay={onDay !== null && frame.day <= today ? onDay : null}
        />
      </div>
      {/* Said when the reader stops on a day or steps to one, and not while it plays. */}
      <p role="status" className="sr-only">
        {playing ? '' : words}
      </p>
      {children}
      <EveryDay stage={stage} history={history} onGo={choose} />
    </>
  );
}

/** The map as the clock has it. */
function Moment({ stage, clock, label }: { stage: Stage; clock: RecapClock; label: string }) {
  const { reducedMotion: still } = useTheme();
  const { ms } = useSyncExternalStore(clock.subscribe, clock.getSnapshot);
  // Without motion a day is one picture from its start to its end.
  const at = still ? landedAt(stepAt(stage, ms)) : ms;
  const picture = useMemo(() => pictureAt(stage, at, still), [stage, at, still]);
  return <PlaybackMap picture={picture} bounds={stage.bounds} label={label} />;
}

type Since = 'before' | 'first';
/** What lies between the day shown and the one it is compared with. */
type Compared = Pick<Step, 'changes' | 'sure'>;

/** What changed on the day shown, with a way to the evidence of each note. */
function Changed({
  stage: { steps },
  index,
  history,
  since,
  compared,
  top,
  onSince,
  onReach,
  onEvidence,
  onDay,
}: {
  stage: Stage;
  index: number;
  history: GraphHistory;
  since: Since;
  compared: Compared;
  /** Its heading, for the focus. */
  top: RefObject<HTMLHeadingElement | null>;
  onSince: (since: Since) => void;
  /** The reader reached for something in here: the next day would take it from them. */
  onReach: () => void;
  onEvidence: OpenEvidence;
  onDay: ((day: string) => void) | null;
}) {
  const heading = useId();
  const [first, step] = [steps[0], steps[index]];
  const { changes, sure } = compared;
  const [notes, links] = useMemo((): [ListedNote[], ListedLink[]] => {
    if (!step) return [[], []];
    const { frame } = step;
    return changes
      ? [changedNotes(changes, frame), changedLinks(changes, frame)]
      : [firstNotes(frame), frame.edges.map((edge) => ({ edge, says: '' }))];
  }, [changes, step]);
  if (!step) return null;
  const { frame, names } = step;
  const skipped = since === 'first' && index > 1 ? null : skippedText(frame, history.time);
  return (
    <section
      aria-labelledby={heading}
      onFocus={onReach}
      onPointerDown={onReach}
      className="flex min-w-0 flex-col gap-3 rounded-lg border border-line bg-surface p-3"
    >
      <h2 id={heading} ref={top} tabIndex={-1} className={HEADING}>
        {changes ? `Changed by ${frame.day}` : `On ${frame.day}`}
      </h2>
      {index > 1 ? (
        <label className="flex flex-wrap items-center gap-2 text-fg-muted">
          Compared with
          <select
            value={since}
            onChange={(event) => {
              onSince(event.target.value as Since);
            }}
            className="min-h-8 rounded-md border border-line-control bg-surface-2 px-2 py-1 text-md text-fg"
          >
            <option value="before">the day before it here, {steps[index - 1]?.frame.day}</option>
            <option value="first">the first day, {first?.frame.day}</option>
          </select>
        </label>
      ) : null}
      <p className="text-md text-fg">
        {changes
          ? `${changesText(changes, sure)}.`
          : frame.state === 'missing'
            ? 'The timelapse starts here, with a day that is not known.'
            : frame.nodes.length === 0 && frame.state === 'whole'
              ? 'The timelapse starts here, with no note yet.'
              : `The timelapse starts here, with ${totalsText(frame)}.`}
        {skipped ? ` ${skipped}` : ''}
      </p>
      {gapsOf(frame, step.unplaced).map((gap) => (
        <p key={gap} className="text-fg-muted">
          {gap}
        </p>
      ))}
      <Some
        items={notes}
        label={changes ? 'Notes that changed' : 'Notes of the first day'}
        more={(n) => `Show ${count(n, 'more note')}`}
        keyOf={({ node }) => node.id}
      >
        {({ node, says, tags }) => (
          <div className="flex items-start gap-2">
            <div className="min-w-0 flex-1">
              <p className="text-md font-medium text-fg">
                {names.get(node.id)}
                {tags.map((tag) => (
                  <span
                    key={tag}
                    className="ml-2 rounded-sm border border-line px-1 text-xs font-normal text-fg-muted"
                  >
                    {tag}
                  </span>
                ))}
              </p>
              <p className="text-fg-muted">{says}.</p>
            </div>
            <Button
              className="min-h-7 shrink-0 text-sm"
              aria-label={`Evidence: ${names.get(node.id) ?? ''}`}
              onClick={(event) => {
                const { vault, path, id } = node;
                const title = names.get(id) ?? node.title;
                onEvidence({ vault, path, title }, frame.day, event.currentTarget);
              }}
            >
              Evidence
            </Button>
          </div>
        )}
      </Some>
      <Some
        items={links}
        label={changes ? 'Links that changed' : 'Links of the first day'}
        more={(n) => `Show ${count(n, 'more link')}`}
        keyOf={({ edge }) => edge.id}
      >
        {({ edge, says }) => (
          <p className="text-fg-muted">
            {linkText(edge, names)}
            {says ? `, ${says}` : ''}
          </p>
        )}
      </Some>
      <Some
        items={frame.undatedEdges}
        label="Links with no date"
        more={(n) => `Show ${count(n, 'more link')} with no date`}
        keyOf={({ id }) => id}
      >
        {(edge) => <p className="text-fg-muted">{linkText(edge, names)}, no date</p>}
      </Some>
      {onDay && frame.state !== 'missing' ? (
        <p>
          <Button
            className="min-h-8 text-sm"
            onClick={() => {
              onDay(frame.day);
            }}
          >
            Open the map on this day
          </Button>
        </p>
      ) : null}
    </section>
  );
}

/** A list that begins with a few of its items. */
function Some<T>({
  items,
  label,
  more,
  keyOf,
  children,
}: {
  items: readonly T[];
  label: string;
  more: (rest: number) => string;
  keyOf: (item: T) => string;
  children: (item: T) => ReactNode;
}) {
  const [shown, setShown] = useState(FEW);
  const list = useRef<HTMLUListElement>(null);
  /** The item to go to once it is there: the button may have gone with the last of them. */
  const next = useRef<number | null>(null);
  useEffect(() => {
    if (next.current === null) return;
    const item = list.current?.children[next.current];
    next.current = null;
    if (item instanceof HTMLElement) item.focus();
  }, [shown]);
  if (items.length === 0) return null;
  const rest = items.length - shown;
  return (
    <>
      <ul ref={list} aria-label={label} className="flex flex-col gap-2">
        {items.slice(0, shown).map((item) => (
          <li key={keyOf(item)} tabIndex={-1}>
            {children(item)}
          </li>
        ))}
      </ul>
      {rest > 0 ? (
        <p>
          <Button
            className="min-h-7 text-sm"
            onClick={() => {
              next.current = shown;
              setShown(shown + Math.min(rest, FEW * 4));
            }}
          >
            {more(Math.min(rest, FEW * 4))}
          </Button>
          {rest > FEW * 4 ? (
            <span className="ml-2 text-fg-muted">{count(rest, 'is', 'are')} not shown</span>
          ) : null}
        </p>
      ) : null}
    </>
  );
}

/** The whole timelapse for reading: it stays as it is while the map plays. */
const EveryDay = memo(function EveryDay({
  stage: { steps },
  history,
  onGo,
}: {
  stage: Stage;
  history: GraphHistory;
  onGo: (index: number) => void;
}) {
  const heading = useId();
  return (
    <section
      aria-labelledby={heading}
      className="flex flex-col gap-3 rounded-lg border border-line bg-surface p-3"
    >
      <h2 id={heading} className={HEADING}>
        Every day in words
      </h2>
      <ol className="flex flex-col gap-3">
        {steps.map(({ frame, changes, sure, names: called }, i) => {
          const names = changes
            ? changedNotes(changes, frame).map(({ node }) => called.get(node.id))
            : [];
          const rest = names.length - NAMES;
          return (
            <li key={frame.day} className="flex items-start gap-3">
              <Button
                className="min-h-7 shrink-0 text-sm tabular-nums"
                aria-label={`Show ${frame.day}`}
                onClick={() => {
                  onGo(i);
                }}
              >
                {frame.day}
              </Button>
              <div className="min-w-0 flex-1">
                <p className="text-fg">
                  {totalsText(frame)}.{changes ? ` ${changesText(changes, sure)}.` : ''}
                </p>
                {names.length > 0 ? (
                  <p className="text-fg-muted">
                    {names.slice(0, NAMES).join(', ')}
                    {rest > 0 ? ` and ${count(rest, 'more', 'more')}` : ''}
                  </p>
                ) : null}
                {[skippedText(frame, history.time), ...gapsOf(frame, 0)].map((text) =>
                  text === null ? null : (
                    <p key={text} className="text-fg-muted">
                      {text}
                    </p>
                  ),
                )}
              </div>
            </li>
          );
        })}
      </ol>
    </section>
  );
});
