// The private recap of a week or a year: what mattered, the milestones behind it, and one
// deliberate way to a public picture. The recap and the picture are never on the page
// together, and nothing of the recap is handed to what makes the picture: that part lists
// the notes itself, with the access the viewer has then (../../sharing/export).

import { useId, useMemo, useRef, useState, useEffect } from 'react';

import type { NoteLoc, Session } from '../../api/generated';
import {
  milestonesOf,
  Milestones,
  SIZES,
  type History,
  type Topic,
} from '../../activity/milestones';
import { useMilestoneMemory, viewerKey } from '../../activity/milestones/memory';
import { rulesOf, type Exclusions } from '../../briefing/rediscovery/exclusions';
import { Button } from '../../components/Button';
import { accessKey, SharePanel, type ReadShare } from '../../sharing/export';
import { PeriodReview, type Coverage, type ReviewInput } from '../periods';
import { boundsOf, endsOf, step, type PeriodKind } from './days';
import { historyWithout, topicsWithout, withoutExcluded, type SourceLine } from './exclusions';
import { milestoneEvidence } from './milestone';

export interface RecapReviewProps {
  /** The signed-in viewer's session. Another viewer or reach starts the view anew. */
  session: Session;
  /** The viewer's day, `YYYY-MM-DD`, and the zone it is a day of. */
  today: string;
  timeZone: string;
  /** The days `evidence` and `metrics` were read for. */
  coverage: Coverage;
  /** Dated claims with the lines behind them, the strongest first (`../periods`). */
  evidence: ReviewInput['evidence'];
  metrics?: ReviewInput['metrics'];
  /**
   * One line of the viewer's current snapshot, or undefined when it cannot be read. It is
   * not asked for a line of a vault out of the session's reach.
   */
  readSource: (loc: NoteLoc) => SourceLine | undefined;
  /** What the milestones are worked out from, and when it was read. */
  milestones?: { history: History; topics?: readonly Topic[]; now: Date } | undefined;
  /** What the viewer never wants shown or counted: the same as on the discovery cards. */
  exclusions?: Exclusions | undefined;
  /** Lists the project's notes for a public picture: `shareReader(api, [scope])`. */
  readShare: ReadShare;
}

const NO_TOPICS: readonly Topic[] = [];

/** A session with no more than another one reaches, and nothing when that is somebody else's. */
function narrowed(session: Session, other: Session): Session {
  const who = ({ mode, caller }: Session) => JSON.stringify([mode, caller.actor, caller.chain]);
  const same = who(session) === who(other);
  const both = (mine: readonly string[], theirs: readonly string[]) =>
    same ? mine.filter((vault) => theirs.includes(vault)) : [];
  const { read, write } = session.vaults;
  return {
    ...session,
    vaults: {
      ...session.vaults,
      read: both(read, other.vaults.read),
      write: both(write, other.vaults.write),
    },
  };
}

export function RecapReview(props: RecapReviewProps) {
  // Kept over a new session: what is on a shared screen does not open up by itself.
  const [presenting, setPresenting] = useState(false);
  // Whatever was open belongs to one viewer and one reach.
  return <Review key={accessKey(props.session)} {...props} {...{ presenting, setPresenting }} />;
}

function Review({
  session,
  today,
  timeZone,
  coverage,
  evidence,
  metrics,
  readSource,
  milestones,
  exclusions,
  readShare,
  presenting,
  setPresenting,
}: RecapReviewProps & { presenting: boolean; setPresenting: (on: boolean) => void }) {
  const id = useId();
  const [kind, setKind] = useState<PeriodKind>('week');
  const [asked, setAsked] = useState(today);
  const [sharing, setSharing] = useState(false);
  const day = asked > today ? today : asked;
  const bounds = boundsOf(kind, day);
  const last = step(kind, day, 'later') > today;

  // The export looks at the server, and may learn of a change before the page does. The recap
  // then shows no more than both sessions reach, until the page brings the new one.
  const [heard, setHeard] = useState<Session | null>(null);
  const stale = heard !== null && accessKey(heard) !== accessKey(session);
  const viewer = useMemo(() => (heard ? narrowed(session, heard) : session), [session, heard]);

  const rules = useMemo(() => rulesOf(exclusions ?? {}), [exclusions]);
  const given = milestones?.history;
  const history = useMemo(
    () => given && historyWithout(given, rules, viewer.vaults.read),
    [given, rules, viewer.vaults.read],
  );
  const topics = useMemo(
    () => topicsWithout(milestones?.topics ?? NO_TOPICS, rules),
    [milestones?.topics, rules],
  );
  const memory = useMilestoneMemory(viewerKey(session));
  const now = milestones?.now;
  const reached = useMemo(() => {
    // Whoever stopped the milestones does not get them back as a highlight.
    if (!history || !now || memory.off) return [];
    const { milestones: found } = milestonesOf(history, {
      readable: viewer.vaults.read,
      now,
      sizes: memory.sizes ? SIZES : [],
    });
    return milestoneEvidence(found, history);
  }, [history, now, memory.off, memory.sizes, viewer.vaults.read]);
  const shown = withoutExcluded(
    { evidence: [...evidence, ...reached], ...(metrics ? { metrics } : {}), readSource },
    rules,
    viewer.vaults.read,
  );

  const shareButton = useRef<HTMLButtonElement>(null);
  const wasSharing = useRef(false);
  useEffect(() => {
    if (wasSharing.current && !sharing) shareButton.current?.focus();
    wasSharing.current = sharing;
  }, [sharing]);

  if (sharing) {
    return (
      <SharePanel
        session={session}
        period={{ ...endsOf(bounds, today), label: `${bounds.from} – ${bounds.through}` }}
        read={readShare}
        exclusions={exclusions}
        onSession={setHeard}
        onClose={() => {
          setSharing(false);
        }}
      />
    );
  }

  return (
    <section aria-label="Private recap" className="flex flex-col gap-5 text-md text-fg">
      <div className="mx-auto flex w-full max-w-3xl flex-wrap items-center gap-x-5 gap-y-3">
        <fieldset className="flex items-center gap-4">
          <legend className="sr-only">Length of the recap</legend>
          {(['week', 'year'] as const).map((option) => (
            <label key={option} className="flex items-center gap-2">
              <input
                type="radio"
                name={`${id}-kind`}
                checked={kind === option}
                onChange={() => {
                  setKind(option);
                }}
              />
              {option === 'week' ? 'Week' : 'Year'}
            </label>
          ))}
        </fieldset>
        <div className="flex items-center gap-2">
          <Button
            onClick={() => {
              setAsked(step(kind, day, 'earlier'));
            }}
          >
            Earlier {kind}
          </Button>
          {/* Never disabled under the focus: at the last period a press changes nothing. */}
          <Button
            aria-disabled={last}
            className={last ? 'cursor-default text-fg-subtle' : ''}
            onClick={() => {
              if (!last) setAsked(step(kind, day, 'later'));
            }}
          >
            Later {kind}
          </Button>
        </div>
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={presenting}
            onChange={(event) => {
              setPresenting(event.target.checked);
            }}
          />
          Hide sources, to show it on this screen
        </label>
      </div>
      {stale && (
        <p role="status" className="mx-auto w-full max-w-3xl">
          Your access changed after this recap was read. What may no longer be yours to read is left
          out. Load the page again for the rest.
        </p>
      )}
      {/* A box of its own: as an item of the column the review would shrink to its words. */}
      <div>
        <PeriodReview
          kind={kind}
          day={day}
          timeZone={timeZone}
          coverage={coverage}
          {...shown}
          mode={presenting ? 'presentation' : 'draft'}
        />
      </div>
      {!presenting && (
        <div className="mx-auto flex w-full max-w-3xl flex-col gap-6">
          <div className="flex flex-col items-start gap-2 border-t border-line pt-5">
            <Button
              ref={shareButton}
              onClick={() => {
                setSharing(true);
              }}
            >
              Make a public picture…
            </Button>
            <p className="text-sm text-fg-muted">
              Only the rough size of your memory, drawn with made-up dots. You choose what counts
              and see the file before you save it. This recap stays here.
            </p>
          </div>
          {history && now && (
            <Milestones session={viewer} history={history} topics={topics} now={now} />
          )}
        </div>
      )}
    </section>
  );
}
