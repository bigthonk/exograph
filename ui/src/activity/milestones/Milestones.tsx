// The milestones of one scope, for the signed-in viewer: at most one card a visit, each
// milestone once, and the whole list behind a disclosure with the viewer's two choices.
// It asks for nothing to be written, names no target, and reads nothing itself.

import { useEffect, useId, useMemo, useRef, useState, useSyncExternalStore } from 'react';

import type { Session } from '../../api/generated';
import { scopeKey } from '../../briefing/scope';
import { Button } from '../../components/Button';
import { topicDepth } from './depth';
import { EvidenceList } from './EvidenceList';
import { isNew, updateMemory, useMilestoneMemory, viewerKey, withShown } from './memory';
import { milestonesOf, SIZES } from './compute';
import { TopicDepthList } from './TopicDepthList';
import { KINDS, type ConflictStatus, type History, type Milestone, type Topic } from './types';

export interface MilestonesProps {
  session: Pick<Session, 'mode' | 'caller' | 'vaults'>;
  /** What was read. Keep the object while nothing changed: the report is made from it. */
  history: History;
  topics?: readonly Topic[];
  /** When the history was read. Later than anything in it: what lies ahead is left out. */
  now: Date;
}

/** What this visit to one scope shows. */
interface Visit {
  key: string;
  /** The card's milestone and the lines behind it when it was opened. */
  card: { id: string; evidence: string } | null;
  /** The visit had its one card that nobody asked for. */
  greeted: boolean;
  /** How many times the viewer asked for a card; 0 while they have not. */
  asked: number;
  notice: string;
}

const visitTo = (key: string): Visit => ({
  key,
  card: null,
  greeted: false,
  asked: 0,
  notice: '',
});

const cardOf = ({ id, evidence }: Milestone) => ({ id, evidence: JSON.stringify(evidence) });

const uncertain = 'The records are incomplete or the order of changes is unclear.';

function statusText({ state, asOf }: ConflictStatus) {
  const label = { open: 'Open again', settled: 'Settled', unknown: 'Status uncertain' }[state];
  return `${label} as of ${asOf}`;
}

const NO_TOPICS: readonly Topic[] = [];

function onVisibility(listener: () => void) {
  document.addEventListener('visibilitychange', listener);
  return () => {
    document.removeEventListener('visibilitychange', listener);
  };
}

/** The first milestone the viewer was never shown; not one that more reading may change. */
function dueOf(milestones: readonly Milestone[], fresh: (m: Milestone) => boolean) {
  return (
    milestones
      .filter((m) => m.complete && fresh(m))
      // The highest level of a kind stands for those below it.
      .sort((a, b) => KINDS.indexOf(a.kind) - KINDS.indexOf(b.kind) || b.level - a.level)
      .at(0)
  );
}

export function Milestones({ session, history, topics = NO_TOPICS, now }: MilestonesProps) {
  const viewer = viewerKey(session);
  const { scope } = history;
  const memory = useMilestoneMemory(viewer);
  // A tab in the background shows nobody anything, so nothing is spent there.
  const visible = useSyncExternalStore(onVisibility, () => document.visibilityState === 'visible');
  const readable = session.vaults.read;

  const report = useMemo(
    () => milestonesOf(history, { readable, now, sizes: memory.sizes ? SIZES : [] }),
    [history, readable, now, memory.sizes],
  );
  const depth = useMemo(
    () => topicDepth(topics, history, { readable, now }),
    [topics, history, readable, now],
  );

  const key = JSON.stringify([viewer, scopeKey(scope)]);
  const [stored, setVisit] = useState(() => visitTo(key));
  let visit = stored.key === key ? stored : visitTo(key);
  if (visible && !memory.off && !visit.greeted && visit.card === null) {
    const due = dueOf(report.milestones, (m) => isNew(memory, scope, m));
    if (due) visit = { ...visit, card: cardOf(due), greeted: true };
  }
  // Looked up each time. A card leaves for good when the lines behind it are out of reach or
  // are others now, and one nobody asked for also when the history is no longer whole.
  const held = visit.card;
  const card = report.milestones.find(
    (m) =>
      m.id === held?.id && cardOf(m).evidence === held.evidence && (m.complete || visit.asked > 0),
  );
  if (visit.card !== null && !card) visit = { ...visit, card: null };
  if (visit !== stored) setVisit(visit);

  useEffect(() => {
    // Seen is seen, also while not everything was read.
    if (visible && card) updateMemory(viewer, (m) => withShown(m, scope, card));
  }, [visible, card, viewer, scope]);

  const id = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const summary = useRef<HTMLElement>(null);
  const opener = useRef<HTMLElement | null>(null);
  useEffect(() => {
    if (visit.asked > 0) heading.current?.focus();
  }, [visit.asked]);

  const close = (notice = '') => {
    setVisit({ ...visit, card: null, notice });
    // Back to the button that opened the card, or to the list when nobody asked for it.
    const back = opener.current;
    opener.current = null;
    back?.focus();
    if (!back || document.activeElement !== back) summary.current?.focus();
  };
  const show = (milestone: Milestone, button: HTMLElement) => {
    opener.current = button;
    setVisit({
      ...visit,
      card: cardOf(milestone),
      greeted: true,
      asked: visit.asked + 1,
      notice: '',
    });
  };
  const setOff = (off: boolean) => {
    updateMemory(viewer, (m) => ({ ...m, off }));
  };

  return (
    <section aria-labelledby={`${id}-title`} className="flex flex-col gap-4">
      <h2 id={`${id}-title`} className="text-lg text-fg">
        Milestones
      </h2>
      <div role="status">
        {card && visit.asked === 0 ? (
          <span className="sr-only">Milestone reached: {card.title}</span>
        ) : visit.notice ? (
          <p className="text-md text-fg-muted">{visit.notice}</p>
        ) : null}
      </div>
      {card ? (
        <article
          aria-labelledby={`${id}-card`}
          className="rounded-lg border border-line bg-surface p-4 shadow-sm motion-safe:animate-fade-in"
        >
          <p className="text-sm text-fg-muted tabular-nums">
            <time dateTime={card.day}>{card.day}</time>
          </p>
          <h3 id={`${id}-card`} ref={heading} tabIndex={-1} className="mt-1 text-lg text-fg">
            {card.title}
          </h3>
          <p className="mt-2 text-md text-fg">{card.explanation}</p>
          <p className="mt-1 text-sm text-fg-muted">{card.bounds}</p>
          <EvidenceList evidence={card.evidence} />
          {card.current && (
            <>
              <p className="mt-3 font-medium text-fg">{statusText(card.current)}</p>
              {card.current.state === 'unknown' && (
                <p className="text-sm text-fg-muted">{uncertain}</p>
              )}
              {card.current.evidence.length > 0 && (
                <EvidenceList evidence={card.current.evidence} />
              )}
            </>
          )}
          <div className="mt-4 flex flex-wrap gap-2">
            <Button onClick={() => close()}>Dismiss</Button>
            {memory.off ? null : (
              <Button
                variant="ghost"
                onClick={() => {
                  setOff(true);
                  close('Milestones no longer appear by themselves. They stay in the list below.');
                }}
              >
                Stop showing milestones
              </Button>
            )}
          </div>
        </article>
      ) : null}
      <details className="text-md">
        <summary ref={summary} className="cursor-pointer text-fg-muted">
          History, depth and choices
        </summary>
        <div className="mt-4 flex flex-col gap-6">
          {report.milestones.length === 0 ? (
            <p className="text-fg-muted">Nothing to mark in what was read here.</p>
          ) : (
            <ol aria-label="Milestones on record" className="flex flex-col gap-2">
              {report.milestones.map((milestone) => (
                <li key={milestone.id} className="flex flex-wrap items-center gap-x-4 gap-y-1">
                  <time dateTime={milestone.day} className="text-fg-muted tabular-nums">
                    {milestone.day}
                  </time>
                  <span className="min-w-0 flex-1 text-fg">
                    {milestone.title}
                    {milestone.current && (
                      <span className="block text-sm text-fg-muted">
                        {statusText(milestone.current)}
                        {milestone.current.state === 'unknown' && `. ${uncertain}`}
                      </span>
                    )}
                  </span>
                  <Button
                    variant="ghost"
                    onClick={(event) => {
                      show(milestone, event.currentTarget);
                    }}
                  >
                    {isNew(memory, scope, milestone) ? 'Show' : 'Show again'}
                    <span className="sr-only">: {milestone.title}</span>
                  </Button>
                </li>
              ))}
            </ol>
          )}
          {depth.length > 0 ? (
            <div>
              <h3 className="mb-2 text-lg text-fg">Depth by topic</h3>
              <TopicDepthList topics={depth} />
            </div>
          ) : null}
          {report.limits.length > 0 ? (
            <div>
              <h3 className="mb-2 text-lg text-fg">What this leaves out</h3>
              <ul className="flex list-disc flex-col gap-1 ps-4 text-sm text-fg-muted">
                {report.limits.map((limit) => (
                  <li key={limit}>{limit}</li>
                ))}
              </ul>
            </div>
          ) : null}
          <fieldset className="flex flex-col gap-2">
            <legend className="mb-2 text-lg text-fg">Choices, kept in this browser</legend>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={!memory.off}
                onChange={(event) => {
                  setOff(!event.target.checked);
                  // From the next visit on: ticking the box is not a wish to see one now.
                  setVisit({ ...visit, greeted: true, notice: '' });
                }}
              />
              Show a new milestone once, when I open this view
            </label>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={memory.sizes}
                onChange={(event) => {
                  const sizes = event.target.checked;
                  updateMemory(viewer, (m) => ({ ...m, sizes }));
                }}
              />
              Also mark how many notes are kept
            </label>
          </fieldset>
        </div>
      </details>
    </section>
  );
}
