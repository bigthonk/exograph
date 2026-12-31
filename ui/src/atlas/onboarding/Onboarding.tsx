// What the Atlas says while no note is on the map: how to save the first one and where it
// will show, or why this is no empty memory. It goes for good once a note is there. It
// calls no server and writes nothing; every note it speaks of came from the store or the
// live stream.

import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from 'react';
import { Link } from 'react-router';

import type { Session } from '../../api/generated';
import { Button } from '../../components/Button';
import { ServerError } from '../../components/RetryLater';
import { LoadingState } from '../../components/states';
import { isSinglePerson } from '../../inspector/gate';
import { liveAccess } from '../../live/bus';
import type { StreamStatus } from '../../live/types';
import { useLiveAccess } from '../../live/useLiveAccess';
import type { AtlasSnapshot } from '../data';
import { CopyPrompt } from './CopyPrompt';
import { FirstPlace } from './FirstPlace';
import { destinationOf, firstMemoryOf, hasNotes, onlyNoteOf, stageOf } from './stage';
import type { FirstMemory, Stage } from './stage';
import { LATE_MS, useFirstWrite } from './useFirstWrite';

export interface OnboardingProps {
  session: Session;
  snapshot: AtlasSnapshot;
  /** The filters hide every note on the map (`hidesEveryNote`). */
  filteredOut: boolean;
  /** The live stream's status, when the page knows it. */
  stream?: StreamStatus;
  /**
   * There are repositories on the map, which stays in reach: the panel stands beside it, in
   * the room that `MAP_BESIDE_PANEL` leaves, and in a narrow window at its foot.
   */
  besideMap?: boolean;
  /** Reads the map again, as the person asked. */
  onCheck: () => void;
  onClearFilters: () => void;
  /** Leaves the past date. */
  onNow: () => void;
  /** Opens quick capture. Without it, only the assistant's way is offered. */
  onAdd?: () => void;
  /**
   * The empty map has its first note. Called once, and once more when only the vault could be
   * told at first: a map read before the write's live event came has the note ahead of it.
   */
  onFirstMemory?: (memory: FirstMemory) => void;
  /**
   * The first write and whether it is late, from a page that watches for it (`useFirstWrite`)
   * before this is mounted. Without it, writes are seen from the mount on.
   */
  firstWrite?: ReturnType<typeof useFirstWrite>;
  /**
   * Whether the page waits for a first note: also from before this was mounted, as on the
   * welcome page, and not in a memory that has other things in it. Without it, an empty map
   * shown here is what tells.
   */
  waited?: boolean;
  /** Takes the focus when the panel goes while it has it, or when all of this does. */
  returnFocus: RefObject<HTMLElement | null>;
}

const PROMPT =
  'Remember one of my decisions in Exograph. Ask me which one first, save it in my words, then tell me which note it is in.';
const FIND_PROMPT = 'What did I decide? Check Exograph.';
/** Invented notes on a page of their own. It reads and writes no vault. */
const SAMPLE = '/atlas/fixture/map';

/** What the map's box gives up for the panel beside it. As wide as `BESIDE`. */
export const MAP_BESIDE_PANEL = 'min-[1100px]:right-96';
const BESIDE =
  'items-end min-[1100px]:left-auto min-[1100px]:w-96 min-[1100px]:items-stretch min-[1100px]:p-0';

const LINK = 'text-accent underline underline-offset-2';

/**
 * The panel. When it goes with the focus in it, it says so in `held` before its nodes leave
 * the page, so that the focus can go on instead of falling to the body.
 */
function Panel({
  panel,
  held,
  title,
  besideMap,
  children,
}: {
  panel: RefObject<HTMLElement | null>;
  held: RefObject<boolean>;
  title: string;
  besideMap: boolean;
  children?: ReactNode;
}) {
  const id = useId();
  useLayoutEffect(() => {
    const node = panel.current;
    return () => {
      held.current = node?.contains(document.activeElement) ?? false;
    };
  }, [panel, held]);
  return (
    <section
      ref={panel}
      tabIndex={-1}
      aria-labelledby={id}
      className={`pointer-events-auto max-h-full w-full max-w-xl space-y-4 scroll-pb-6 overflow-y-auto rounded-lg border border-line bg-surface px-5 pt-5 text-md wrap-anywhere text-fg-muted shadow-md ${
        besideMap
          ? 'min-[1100px]:rounded-none min-[1100px]:border-0 min-[1100px]:border-l min-[1100px]:shadow-none'
          : ''
      }`}
    >
      <h2 id={id} className="text-xl text-fg">
        {title}
      </h2>
      {children}
      {/* What does not fit fades out at the lower edge. At the end this is the padding. */}
      <div
        aria-hidden="true"
        data-testid="more-below"
        className="pointer-events-none sticky bottom-0 -mx-5 h-6 bg-linear-to-t from-surface to-transparent"
      />
    </section>
  );
}

function CheckAgain({
  reading,
  found = 'Nothing new yet.',
  onCheck,
}: {
  reading: boolean;
  /** What a check that changed nothing found. */
  found?: string;
  onCheck: () => void;
}) {
  const [asked, setAsked] = useState(false);
  return (
    <>
      <Button
        onClick={() => {
          setAsked(true);
          onCheck();
        }}
      >
        Check again
      </Button>
      <span role="status" className="text-sm">
        {asked ? (reading ? 'Checking…' : `Checked. ${found}`) : ''}
      </span>
    </>
  );
}

function Storage({ session, vault }: { session: Session; vault: string }) {
  const folder = <code>vaults/{vault}/</code>;
  return (
    <p>
      {session.mode === 'local' ? (
        <>
          Notes are Markdown files on the computer that runs Exograph. This one goes under {folder}{' '}
          in your Exograph folder, which is <code>~/exograph</code> unless you chose another. You
          can open and copy the files without Exograph.
        </>
      ) : (
        <>
          Notes are Markdown files on the server you’re signed in to, not on this computer. This one
          goes under {folder} there. Whoever can read that server’s disk can read it.
        </>
      )}{' '}
      What your assistant reads from them goes to its provider, like the rest of the chat.
    </p>
  );
}

function Steps({
  session,
  snapshot,
  vault,
}: {
  session: Session;
  snapshot: AtlasSnapshot;
  vault: string;
}) {
  return (
    <div className="space-y-5">
      <section className="space-y-2">
        <h3 className="text-lg text-fg">1 of 3. Ask your assistant to save one</h3>
        <CopyPrompt label="Prompt for your assistant" prompt={PROMPT} />
        <p>
          Keep the word “Exograph” in it. Without it, an assistant may use a memory of its own.{' '}
          {session.mode === 'local' ? (
            <>
              No assistant connected yet?{' '}
              <Link to="/setup" className={LINK}>
                Open Setup
              </Link>
              .
            </>
          ) : (
            'Your assistant needs its own credential from whoever runs this server.'
          )}
        </p>
      </section>
      <section className="space-y-2">
        <h3 className="text-lg text-fg">2 of 3. See it land here</h3>
        <FirstPlace vaults={snapshot.overview?.vaults ?? []} destination={vault} waiting={false} />
        <p>
          Nothing is there yet. Your note will be a disc in <strong>{vault}</strong>, unless you ask
          for another vault.
        </p>
        <Storage session={session} vault={vault} />
      </section>
      <section className="space-y-2">
        <h3 className="text-lg text-fg">3 of 3. Find it again</h3>
        <p>
          Start a new chat and ask: <q>{FIND_PROMPT}</q>
        </p>
      </section>
    </div>
  );
}

function Empty({
  stage,
  props: { session, snapshot, stream, onCheck, onAdd, besideMap },
  guide,
}: {
  stage: Extract<Stage, { kind: 'empty' }>;
  props: OnboardingProps;
  /** No note has been on this map yet, so say how to make one. */
  guide: boolean;
}) {
  const [open, setOpen] = useState(true);
  const stepsId = useId();
  const vault = destinationOf(session);
  const teach = guide && !stage.cut;
  return (
    <>
      {stage.cut ? (
        <p>The server left out part of this map to keep its answer small, so there may be more.</p>
      ) : vault === null ? (
        <p>You can read here but not write. Notes that others save show here.</p>
      ) : null}
      {teach && vault !== null ? (
        <>
          <Button
            variant="ghost"
            className="-ms-3 -mt-2 mb-1"
            aria-expanded={open}
            aria-controls={stepsId}
            onClick={() => {
              setOpen(!open);
            }}
          >
            {open ? 'Hide the steps' : 'Show how to save the first one'}
          </Button>
          <div id={stepsId} hidden={!open}>
            <Steps session={session} snapshot={snapshot} vault={vault} />
          </div>
        </>
      ) : null}
      <p className="text-sm">
        {stream === 'lost'
          ? 'Live updates have stopped, so this page may not notice a new note. Check again once one is saved.'
          : 'This page looks again when a note is saved and when you come back to it.'}
      </p>
      <div className="flex flex-wrap items-center gap-3">
        {onAdd && vault !== null && isSinglePerson(session) ? (
          <Button onClick={onAdd}>Write one yourself</Button>
        ) : null}
        <CheckAgain reading={snapshot.pendingAsOf !== undefined} onCheck={onCheck} />
      </div>
      {besideMap ? <p className="text-sm">Choose a repository to explore its code.</p> : null}
      {teach ? (
        <p className="text-sm">
          Curious first?{' '}
          <Link to={SAMPLE} className={LINK}>
            See a sample decision
          </Link>
          . It is invented and adds nothing to your memory.
        </p>
      ) : null}
    </>
  );
}

function Saved({
  write,
  late,
  props: { snapshot, onCheck },
}: {
  write: Extract<Stage, { kind: 'first-write' }>['write'];
  late: boolean;
  props: OnboardingProps;
}) {
  return (
    <>
      <p>
        The note is <code>{write.note}</code>.{' '}
        {late
          ? 'It is taking longer than usual to reach the map. The note is saved either way.'
          : 'It shows on the map once it is indexed, usually within 15 seconds.'}
      </p>
      <FirstPlace vaults={snapshot.overview?.vaults ?? []} destination={write.vault} waiting />
      <div className="flex flex-wrap items-center gap-3">
        <CheckAgain
          reading={snapshot.pendingAsOf !== undefined}
          found="Not on the map yet."
          onCheck={onCheck}
        />
      </div>
    </>
  );
}

function titleOf(stage: Stage): string {
  switch (stage.kind) {
    case 'loading':
      return stage.indexing ? 'The index is not ready yet' : 'Loading the map';
    case 'denied':
      return stage.error?.status === 401
        ? 'Sign in again to see this map'
        : 'You can’t see this map';
    case 'disconnected':
      return 'Not connected to Exograph';
    case 'failed':
      return 'The map could not be read';
    case 'filtered':
      return stage.by === 'date'
        ? 'No notes on the map at this date'
        : 'No notes match these filters';
    case 'empty':
      return 'No notes on the map yet';
    case 'first-write':
      return `Saved in ${stage.write.vault}`;
    case 'shown':
      return '';
  }
}

function Body({
  stage,
  props,
  guide,
  late,
}: {
  stage: Stage;
  props: OnboardingProps;
  guide: boolean;
  late: boolean;
}) {
  const reading = props.snapshot.pendingAsOf !== undefined;
  switch (stage.kind) {
    case 'loading':
      return stage.indexing ? (
        <>
          <p>Exograph is still reading this memory. That usually takes a few seconds.</p>
          <div className="flex flex-wrap items-center gap-3">
            <CheckAgain reading={reading} found="Not ready yet." onCheck={props.onCheck} />
          </div>
        </>
      ) : (
        <LoadingState label="Loading the map" />
      );
    case 'denied':
      return (
        <>
          {stage.error ? <ServerError error={stage.error} onRetry={props.onCheck} /> : null}
          <p>
            This does not say whether there are notes. Ask whoever runs this Exograph for access.
          </p>
        </>
      );
    case 'disconnected':
    case 'failed':
      return (
        <>
          <ServerError error={stage.error} onRetry={props.onCheck} />
          <p>
            Until the server answers, this page can’t tell what is saved. It has changed nothing.
          </p>
        </>
      );
    case 'filtered':
      return stage.by === 'date' ? (
        <Button onClick={props.onNow}>Back to now</Button>
      ) : (
        <Button onClick={props.onClearFilters}>Clear filters</Button>
      );
    case 'empty':
      return <Empty stage={stage} props={props} guide={guide} />;
    case 'first-write':
      return <Saved write={stage.write} late={late} props={props} />;
    case 'shown':
      return null;
  }
}

/** One panel for each thing to say, so that a new one starts afresh and can be told apart. */
function keyOf(stage: Stage): string {
  const more =
    'error' in stage && stage.error
      ? `${stage.error.status} ${stage.error.code}`
      : stage.kind === 'filtered'
        ? stage.by
        : stage.kind === 'loading'
          ? stage.indexing
          : '';
  return `${stage.kind} ${more}`;
}

export function Onboarding(props: OnboardingProps) {
  const { session, snapshot, filteredOut, onFirstMemory, returnFocus, besideMap = false } = props;
  const readable = session.vaults.read;
  const seen = useFirstWrite(readable);
  const { write, late } = props.firstWrite ?? seen;
  // A write is given under the access it was heard under (live/bus.ts). What this panel
  // keeps of it has that number, and is let go of once the trace has let go of its calls.
  const access = useLiveAccess();
  // An empty map at Now was shown; then notes came, and that is said once.
  const [waited, setWaited] = useState(false);
  const [arrival, setArrival] = useState<{
    first: FirstMemory | null;
    /**
     * The note it is, while the live event of its write is awaited. Undefined until it is
     * listed: a count does not say which note it counted. Null once no event is awaited.
     */
    only: string | null | undefined;
    told: boolean;
    /** The access under which the write in `first` was heard, while `first` names a note. */
    access: number;
  } | null>(null);
  const onMap = hasNotes(snapshot);
  // Once a note was there, a write seen before it is no longer awaited.
  const awaited = arrival === null ? write : null;
  const stage = stageOf({ readable, snapshot, filteredOut, write: awaited });

  if (onMap && arrival === null) {
    setArrival({
      first:
        (props.waited ?? waited) && snapshot.asOf === null ? firstMemoryOf(snapshot, write) : null,
      only: undefined,
      told: false,
      access,
    });
  } else if (arrival?.first?.note !== undefined && arrival.access !== access) {
    // The trace let go of the call that named the note, and so does this: the map's own
    // answer is left, as it is told when no call was seen. No later call names the note.
    setArrival({ ...arrival, first: firstMemoryOf(snapshot, null), only: null });
  } else if (!waited && (stage.kind === 'first-write' || (stage.kind === 'empty' && !stage.cut))) {
    setWaited(true);
  }
  // The map can be read before the event of the write comes, which then says that this note is
  // the one. Another in its place is not the first, and nor is it told of after a past date.
  const unnamed =
    arrival?.first && arrival.first.note === undefined && arrival.only !== null && !arrival.told
      ? arrival
      : null;
  if (unnamed) {
    const now = onlyNoteOf(snapshot);
    if (
      now === null ||
      now.vault !== unnamed.first?.vault ||
      (unnamed.only !== undefined && now.note !== unnamed.only)
    ) {
      setArrival({ ...unnamed, only: null });
    } else if (now.note !== undefined && write?.vault === now.vault && write.note === now.note) {
      setArrival({ ...unnamed, first: write, access });
    } else if (now.note !== undefined && unnamed.only === undefined) {
      setArrival({ ...unnamed, only: now.note });
    }
  }
  // Coming back from a filter, a date or an emptied map is no first note.
  if (arrival && !arrival.told && stage.kind !== 'shown') setArrival({ ...arrival, told: true });
  const report = useRef(onFirstMemory);
  useLayoutEffect(() => {
    report.current = onFirstMemory;
  });
  const first = arrival?.first ?? null;
  const firstHeard = arrival?.access;
  const reported = useRef(false);
  useEffect(() => {
    if (!first) return;
    // An effect can run after a discard that came since its render: a name from before it
    // is not handed on. Nor is the vault told once more when a discard has taken the name.
    if (first.note === undefined ? reported.current : firstHeard !== liveAccess()) return;
    reported.current = true;
    report.current?.(first);
  }, [first, firstHeard]);
  // An event that is still not there is not waited for: a later write is no first note. One that
  // came in time can wait for the listing.
  const waiting = unnamed !== null && write === null;
  useEffect(() => {
    if (!waiting) return;
    const timer = window.setTimeout(() => {
      setArrival((now) => now && { ...now, only: null });
    }, LATE_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, [waiting]);

  // The panel changed or went with the focus in it: the focus goes to the next one, or on.
  const panel = useRef<HTMLElement>(null);
  const held = useRef(false);
  const key = keyOf(stage);
  useLayoutEffect(() => {
    if (!held.current) return;
    held.current = false;
    (panel.current ?? returnFocus.current)?.focus({ preventScroll: true });
  }, [key, returnFocus]);
  // All of this goes, as when the page has other words for the memory. A child's nodes are
  // still there when its parent's effects end.
  useLayoutEffect(
    () => () => {
      const node = document.activeElement;
      if (panel.current?.contains(node)) returnFocus.current?.focus({ preventScroll: true });
    },
    [returnFocus],
  );

  let said = '';
  if (stage.kind === 'first-write') said = `Saved in ${stage.write.vault}. Waiting for the map.`;
  else if (stage.kind === 'shown' && first && !arrival?.told && readable.includes(first.vault)) {
    said =
      first.note === undefined
        ? `The first note is on the map, in ${first.vault}.`
        : `The first note is on the map: ${first.note}, in ${first.vault}.`;
  }
  return (
    <>
      {/* Mounted before its words, so that they are read out. */}
      <p role="status" className="sr-only">
        {said}
      </p>
      {stage.kind === 'shown' ? null : (
        <div
          data-onboarding={stage.kind}
          className={`pointer-events-none absolute inset-0 flex justify-center p-2 sm:p-4 ${
            besideMap ? BESIDE : 'items-center'
          }`}
        >
          <Panel key={key} panel={panel} held={held} title={titleOf(stage)} besideMap={besideMap}>
            <Body stage={stage} props={props} guide={arrival === null} late={late} />
          </Panel>
        </div>
      )}
    </>
  );
}
