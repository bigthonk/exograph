// The briefing: what changed in the whole memory while a person was away (the recap,
// ../recap/morning), then what needs their attention in one project since their last visit.
// Between the two, behind a button each, something older of the project and the private
// review of a week or a year (LookBack.tsx).
// The project's part is a read-only digest of four groups (changes, unreviewed inferences,
// open questions, stale evidence), the lines they pinned, and a way on from each item to its
// evidence and to the Atlas. It always says what it covers (Coverage.tsx), and it keeps a
// line's write time apart from the days it applies on (time.ts). It writes nothing to a vault.

import { Suspense, lazy, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router';

import { NO_CODE } from '../atlas/code/place';
import { atlasSearch } from '../atlas/url';
import { forgetMilestones, viewerKey } from '../activity/milestones/memory';
import { Button } from '../components/Button';
import { Page } from '../components/Page';
import { EmptyState, ErrorState, LoadingState } from '../components/states';
import { useCharacterKeys } from '../keyboard/useCharacterKeys';
import { LINK, LineText, currentDay } from '../provenance';
import {
  MorningRecap,
  forgetSeen,
  useMorning,
  viewerOf,
  type DiscoveryCard,
} from '../recap/morning';
import { Coverage } from './Coverage';
import { buildDigest, isPinned, isSeen, markOf, type Digest, type Item } from './digest';
import { forgetDiscoveries } from './discover/forget';
import { EffectiveChanges } from './effective-changes/EffectiveChanges';
import { BriefingIcon } from './icon';
import { ItemCard } from './ItemCard';
import { atlasHref, evidenceHref } from './links';
import { LookBack } from './LookBack';
import {
  GROUPS,
  rememberOpened,
  rememberScope,
  rememberUnfinished,
  rememberVisit,
  sameRef,
  togglePin,
  toggleSeen,
  useMemory,
  vaultMemory,
  visitWindow,
  type Group,
  type Memory,
} from './memory';
import { useLocalDay } from './rediscovery/day';
import { notesToRead, useRediscoveryState } from './rediscovery/state';
import {
  briefingHref,
  inFolder,
  noteName,
  readBriefingLocation,
  scopeKey,
  scopeName,
  type Part,
  type Scope,
} from './scope';
import { isDay } from './time';
import { useProject } from './useProject';

// Most visits open neither part, and together they outweigh the rest of the page.
const DailyDiscovery = lazy(() => import('./DailyDiscovery'));
const PrivateReview = lazy(() => import('./private-review/PrivateReview'));

const GROUP_TITLE: Record<Group, string> = {
  change: 'Changes',
  inference: 'Unreviewed inferences',
  question: 'Open questions',
  stale: 'Stale evidence',
};

const GROUP_ABOUT: Record<Group, string> = {
  change:
    'Decisions and replacements that were written down, or started or stopped applying, in the window.',
  inference:
    'Inferred lines and hunches that nobody has endorsed or replaced. They wait whatever their date.',
  question: 'Questions and disputes that no line has replaced.',
  stale:
    'Lines whose cited code changed, is gone or cannot be compared, and lines that cite a source that is not there.',
};

const GROUP_EMPTY: Record<Group, string> = {
  change: 'No decision or replacement falls in the window.',
  inference: 'No unreviewed inference in this project.',
  question: 'No open question or dispute in this project.',
  stale: 'No stale evidence in this project.',
};

/** The Atlas on a project: its vault, and its folder when that is one the Atlas lists. */
function projectAtlasHref(scope: Scope): string {
  return `/atlas${atlasSearch({
    vault: scope.vault,
    folder: scope.folder !== null && !scope.folder.includes('/') ? scope.folder : null,
    note: null,
    line: null,
    decision: null,
    compare: null,
    source: null,
    asOf: null,
    live: false,
    ...NO_CODE,
  })}`;
}

function Chooser({
  vaults,
  refused,
  recap,
}: {
  vaults: readonly string[];
  refused: boolean;
  recap: ReactNode;
}) {
  return (
    <Page title="Briefing" description="What changed, and what needs your attention.">
      {recap}
      {refused ? (
        <p
          role="alert"
          className="mb-4 rounded-md border border-line bg-surface-2 px-3 py-2 text-md"
        >
          That is not in a vault you can read.
        </p>
      ) : null}
      {vaults.length === 0 ? (
        <EmptyState icon={<BriefingIcon size={22} />} title="No vault you can read yet.">
          A briefing reports on the notes of one vault, or of one folder of it.
        </EmptyState>
      ) : (
        <section aria-labelledby="briefing-choose">
          <h2 id="briefing-choose" className="mb-2 text-lg text-fg">
            Choose a project
          </h2>
          <p className="mb-3 text-md text-fg-muted">
            A project is a vault, or one folder of it. Pick the vault first.
          </p>
          <ul className="flex flex-col gap-2">
            {vaults.map((vault) => (
              <li key={vault}>
                <Link className={LINK} to={briefingHref({ vault, folder: null })}>
                  {vault}
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}
    </Page>
  );
}

function GroupSection({
  group,
  digest,
  memory,
  onPin,
  onSeen,
  onOpen,
}: {
  group: Group;
  digest: Digest;
  memory: Memory;
  onPin: (item: Item) => void;
  onSeen: (item: Item) => void;
  onOpen: (item: Item) => void;
}) {
  const items = digest.groups[group];
  const fresh = items.filter((item) => !isSeen(memory, item));
  const seen = items.filter((item) => isSeen(memory, item));
  const incomplete = digest.incomplete[group];
  const headingId = `briefing-${group}`;
  const card = (item: Item, i: number, part: string) => (
    <li key={item.key}>
      <ItemCard
        item={item}
        headingId={`${headingId}-${part}-${String(i)}`}
        seen={isSeen(memory, item)}
        pinned={isPinned(memory, item)}
        onPin={() => {
          onPin(item);
        }}
        onSeen={() => {
          onSeen(item);
        }}
        onOpen={() => {
          onOpen(item);
        }}
      />
    </li>
  );
  return (
    <section aria-labelledby={headingId} className="mb-8" data-briefing-group={group}>
      <h2 id={headingId} className="text-lg text-fg">
        {GROUP_TITLE[group]}{' '}
        <span className="text-fg-muted tabular-nums">
          {String(fresh.length)}
          {incomplete ? ' or more' : ''}
        </span>
      </h2>
      <p className="mt-1 mb-3 text-md text-fg-muted">{GROUP_ABOUT[group]}</p>
      {incomplete ? (
        <p className="mb-3 rounded-md border border-warning bg-warning-soft px-3 py-2 text-md text-fg">
          This group may be incomplete: not everything was read. Coverage says what is missing.
        </p>
      ) : null}
      {items.length === 0 ? (
        <p className="text-md text-fg-muted">
          {incomplete ? 'None found in what was read.' : GROUP_EMPTY[group]}
        </p>
      ) : (
        <>
          {fresh.length > 0 ? (
            <ul aria-label={GROUP_TITLE[group]} className="flex flex-col gap-3">
              {fresh.map((item, i) => card(item, i, 'new'))}
            </ul>
          ) : (
            <p className="text-md text-fg-muted">You marked every item here as seen.</p>
          )}
          {seen.length > 0 ? (
            <details className="mt-3">
              <summary className="cursor-pointer text-md text-fg">
                Seen <span className="text-fg-muted tabular-nums">{String(seen.length)}</span>
              </summary>
              <ul aria-label={`${GROUP_TITLE[group]}, seen`} className="mt-3 flex flex-col gap-3">
                {seen.map((item, i) => card(item, i, 'seen'))}
              </ul>
            </details>
          ) : null}
        </>
      )}
      {group === 'change' && digest.unplaced.length > 0 ? (
        <details className="mt-3">
          <summary className="cursor-pointer text-md text-fg">
            {String(digest.unplaced.length)} decision{' '}
            {digest.unplaced.length === 1 ? 'line' : 'lines'} cannot be placed in time
          </summary>
          <p className="mt-2 text-md text-fg-muted">
            Nothing says to the day whether these were written down, or started to apply, in the
            window. They may be new; the briefing does not guess.
          </p>
          <ul className="mt-2 flex flex-col gap-2">
            {digest.unplaced.map((item) => (
              <li key={item.key} className="min-w-0 text-md">
                <Link
                  className={LINK}
                  to={evidenceHref(item)}
                  onClick={() => {
                    onOpen(item);
                  }}
                >
                  <LineText text={item.words} />
                </Link>{' '}
                <span className="text-sm text-fg-muted">{item.unplaced ?? ''}</span>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </section>
  );
}

export default function BriefingPage({
  discovery: Discovery = DailyDiscovery,
}: {
  /** The card of the project behind “Rediscover something older”. */
  discovery?: DiscoveryCard;
} = {}) {
  const morning = useMorning();
  const { session } = morning;
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const location = readBriefingLocation(params);
  const actor = session.caller.actor;
  const { memory, kept, update, forget } = useMemory(actor);
  // After Forget, this page records no visit and no project of its own accord for as long
  // as it stays open: the browser holds only what a person then pins, marks or opens.
  const [forgotten, setForgotten] = useState(false);
  const readable = session.vaults.read;

  // The project: the one in the address; else the one shown last; else the only vault.
  const refused = location.vault !== null && !readable.includes(location.vault);
  const only = readable.length === 1 ? readable[0] : undefined;
  const scope: Scope | null =
    location.vault !== null
      ? refused
        ? null
        : { vault: location.vault, folder: location.folder }
      : memory.last && readable.includes(memory.last.vault)
        ? memory.last
        : only !== undefined
          ? { vault: only, folder: null }
          : null;
  const key = scope ? scopeKey(scope) : null;

  // Read before any other note; useProject takes them as they are when a reading starts:
  // those with a pin, and that of the older line this day already has.
  const today = useLocalDay();
  const { state: offered } = useRediscoveryState(actor);
  const first = scope
    ? [
        ...vaultMemory(memory, scope.vault).pins.map((pin) => pin.note),
        ...notesToRead(offered, scope, today),
      ]
    : [];
  const project = useProject(scope, first);
  const { loaded } = project;

  // On rollover, start another reading before React commits the comparison
  // or remembers a visit based on yesterday's data.
  const [readingDay, setReadingDay] = useState(today);
  if (readingDay !== today) {
    setReadingDay(today);
    project.reload();
  }

  // Keep the Inspector's server-day convention for the existing cards,
  // including writes already stamped tomorrow. Only the local calendar
  // drives the comparison and advances the project checkpoint.
  const digestDay = useMemo(
    () => currentDay(loaded?.notes.flatMap((note) => note.lines.map((line) => line.written)) ?? []),
    [loaded],
  );
  const visit = key === null ? undefined : memory.visits[key];
  // A hosted server's day may be behind this browser's: it then goes on stamping lines
  // with the day before the visit, so the window starts a day earlier. `exograph ui` runs
  // beside the browser and shares its clock.
  const margin = session.mode === 'hosted' ? 1 : 0;
  const auto = visitWindow(visit, today, {
    unfinished: key === null ? null : (memory.unfinished[key] ?? null),
    margin,
  });
  const asked = location.since;
  const explicit = asked !== null && isDay(asked) && asked <= today ? asked : null;
  const since = explicit ?? auto.since;
  // Only write time needs the hosted margin. The last visit itself is
  // the day to compare against, including when reopening today's window.
  const checkpoint = explicit ?? auto.visited ?? auto.since;
  const digest = useMemo(
    () => (loaded ? buildDigest(loaded, { since, today: digestDay }, memory) : null),
    [loaded, since, digestDay, memory],
  );
  const stale = project.error !== undefined && loaded !== undefined;
  // Whether this reading settles the window: only Changes depends on it, so a gap that
  // cannot shorten Changes does not hold the visit back.
  const settled = !project.loading && (digest !== null || project.error !== undefined);
  const changesWhole = digest !== null && !digest.incomplete.change && !stale;
  const visitedToday = visit !== undefined && visit.day >= today;

  const vault = scope?.vault ?? null;
  const folder = scope?.folder ?? null;
  useEffect(() => {
    if (vault !== null && !forgotten) update((m) => rememberScope(m, { vault, folder }));
  }, [vault, folder, forgotten, update]);
  // The visit moves on only when the changes were read whole, on the page's own window.
  // After a reading that was short of them, or that failed, the start of this window is
  // kept instead, and no later window starts after it: nothing written meanwhile is lost
  // to a window that fell back to yesterday.
  const { day: nextDay, previous: nextPrevious, since: nextSince } = auto.next;
  const autoSince = auto.since;
  useEffect(() => {
    if (vault === null || !settled || asked !== null || forgotten) return;
    if (changesWhole) {
      const next = { day: nextDay, previous: nextPrevious, since: nextSince };
      update((m) => rememberVisit(m, { vault, folder }, next));
    } else if (!visitedToday) {
      update((m) => rememberUnfinished(m, { vault, folder }, autoSince));
    }
  }, [
    vault,
    folder,
    settled,
    changesWhole,
    visitedToday,
    asked,
    forgotten,
    nextDay,
    nextPrevious,
    nextSince,
    autoSince,
    update,
  ]);

  const body = useRef<HTMLDivElement>(null);
  const move = (step: number) => {
    const links = [...(body.current?.querySelectorAll<HTMLElement>('[data-briefing-open]') ?? [])];
    // A closed "Seen" list holds links that cannot take focus.
    const shown = links.filter((link) => !link.closest('details:not([open])'));
    if (shown.length === 0) return;
    const at = shown.findIndex((link) => link === document.activeElement);
    const next = at < 0 ? (step > 0 ? 0 : shown.length - 1) : at + step;
    shown[Math.min(Math.max(next, 0), shown.length - 1)]?.focus();
  };
  useCharacterKeys({
    j: () => {
      move(1);
    },
    k: () => {
      move(-1);
    },
  });

  const recap = <MorningRecap morning={morning} />;
  if (!scope) return <Chooser vaults={readable} refused={refused} recap={recap} />;

  const { show } = location;
  /** The part that is open stays open, on the new project or window. */
  const go = (next: Scope, day: string | null, replace = false, part: Part | null = show) => {
    void navigate(briefingHref(next, day, part), { replace });
  };
  const onPin = (item: Item) => {
    update((m) => togglePin(m, item.vault, item));
  };
  const onSeen = (item: Item) => {
    update((m) => toggleSeen(m, item.vault, markOf(item), item));
  };
  const onOpen = (item: Item) => {
    update((m) => rememberOpened(m, item.vault, item.group, item));
  };

  const folders = (loaded?.folders ?? []).filter((folder) => folder.path !== '');
  const folderOptions =
    scope.folder !== null && !folders.some((folder) => folder.path === scope.folder)
      ? [{ path: scope.folder, notes: null }, ...folders]
      : folders;
  const opened = vaultMemory(memory, scope.vault).opened;
  const left =
    opened && inFolder(opened.note, scope.folder)
      ? {
          ref: opened,
          item:
            digest?.groups[opened.group].find((item) => sameRef(item, opened)) ??
            GROUPS.flatMap((g) => digest?.groups[g] ?? []).find((item) => sameRef(item, opened)) ??
            digest?.pins
              .flatMap((pin) => (pin.state === 'shown' ? [pin.item] : []))
              .find((item) => sameRef(item, opened)) ??
            digest?.unplaced.find((item) => sameRef(item, opened)),
        }
      : null;
  const pinCount = vaultMemory(memory, scope.vault).pins.length;
  const seenCount = vaultMemory(memory, scope.vault).seen.length;

  return (
    <Page
      title="Briefing"
      description={`What needs your attention in ${scopeName(scope)}, from ${since} to today.`}
      actions={
        <Link
          to={projectAtlasHref(scope)}
          className="inline-flex min-h-9 items-center rounded-md border border-line-control bg-surface px-3 py-1 text-md font-medium text-fg hover:bg-surface-2"
        >
          Open this project on the Atlas
        </Link>
      }
    >
      {loaded && digest && !project.loading && !stale ? (
        <EffectiveChanges
          project={loaded}
          checkpoint={checkpoint}
          today={today}
          incomplete={digest.incomplete.change || digest.notes.listed === 0}
          activity={morning.reading?.window}
          onOpen={(ref) => {
            update((m) => rememberOpened(m, scope.vault, 'change', ref));
          }}
        />
      ) : null}
      {recap}
      <LookBack
        show={show}
        onShow={(part) => {
          // What it shows was read a while ago. An access that ended since takes the project
          // off the page with the answer.
          if (part) void morning.checkAccess();
          // To open a part is not a step of Back. Back from where it leads finds it open.
          go(scope, asked, true, part);
        }}
      >
        {/* The router moves in a transition, and one keeps the page as it was, the buttons
            too, while a boundary that is already shown waits for code. So each part has a
            boundary of its own, which says at once that it is opening. */}
        <Suspense key={show} fallback={<LoadingState label="Opening" lines={3} />}>
          {show === 'discover' ? (
            <Discovery
              session={session}
              scope={scope}
              loaded={loaded}
              error={project.error}
              window={morning.reading?.window ?? null}
            />
          ) : show === 'review' ? (
            <PrivateReview session={session} loaded={loaded} error={project.error} />
          ) : null}
        </Suspense>
      </LookBack>
      <div ref={body}>
        <form
          aria-label="Project and window"
          className="mb-4 flex flex-wrap items-end gap-4"
          onSubmit={(event) => {
            event.preventDefault();
          }}
        >
          <label className="flex flex-col gap-1 text-sm text-fg-muted">
            Vault
            <select
              className="min-h-9 rounded-md border border-line-control bg-surface px-2 py-1 text-md text-fg"
              value={scope.vault}
              onChange={(event) => {
                go({ vault: event.target.value, folder: null }, asked);
              }}
            >
              {readable.map((vault) => (
                <option key={vault} value={vault}>
                  {vault}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-sm text-fg-muted">
            Folder
            <select
              className="min-h-9 rounded-md border border-line-control bg-surface px-2 py-1 text-md text-fg"
              value={scope.folder ?? ''}
              onChange={(event) => {
                go({ vault: scope.vault, folder: event.target.value || null }, asked);
              }}
            >
              <option value="">Every folder</option>
              {folderOptions.map((folder) => (
                <option key={folder.path} value={folder.path}>
                  {folder.path}
                  {folder.notes === null ? '' : ` (${String(folder.notes)})`}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-sm text-fg-muted">
            Since
            <input
              type="date"
              className="min-h-9 rounded-md border border-line-control bg-surface px-2 py-1 text-md text-fg"
              value={since}
              max={today}
              onChange={(event) => {
                const day = event.target.value;
                // Each day typed on the way is not a step of Back.
                if (isDay(day) && day <= today) go(scope, day, true);
              }}
            />
          </label>
          {asked !== null ? (
            <Button
              onClick={() => {
                go(scope, null);
              }}
            >
              Since my last visit
            </Button>
          ) : null}
        </form>
        <p className="mb-6 text-md text-fg-muted" data-briefing-window>
          {asked !== null && explicit === null
            ? `“${asked}” is not a day up to today, so the window starts where it would without it. `
            : null}
          {explicit !== null
            ? `From ${since}, the day in the address, to today, ${today}.`
            : auto.basis === 'unfinished'
              ? `From ${since} to today, ${today}. An earlier briefing of this project could not be read whole, so this one starts where that one did.`
              : auto.basis === 'yesterday'
                ? `From yesterday, ${since}, to today, ${today}. This browser remembers no earlier visit to this project.`
                : auto.visited !== null && since < auto.visited
                  ? `From ${since}, the day before your last visit on ${auto.visited}, to today, ${today}. The server’s day may be behind this browser’s, and write time is known only to the day.`
                  : `From ${since}, the day of your last visit, to today, ${today}. That day is included, because write time is known only to the day.`}
          {digestDay > today
            ? ` The cards below use the server’s day, ${digestDay}, to include writes it has already stamped. Effective changes uses your local day.`
            : null}
        </p>

        {project.error ? (
          <div className="mb-4">
            <ErrorState error={project.error} onRetry={project.reload} />
          </div>
        ) : null}

        {!digest ? (
          project.error ? null : (
            <LoadingState label="Reading the project" lines={5} />
          )
        ) : (
          <>
            {project.loading ? (
              <p role="status" className="mb-4 text-md text-fg-muted">
                Reading the project again…
              </p>
            ) : null}
            <Coverage
              digest={digest}
              stale={stale}
              onReadAll={project.readAll}
              onReload={project.reload}
            >
              <details className="mt-3 text-md text-fg-muted">
                <summary className="cursor-pointer text-fg">Kept in this browser</summary>
                <p className="mt-2">
                  The day of your last visit to each project, {String(pinCount)}{' '}
                  {pinCount === 1 ? 'pin' : 'pins'} and {String(seenCount)} seen{' '}
                  {seenCount === 1 ? 'mark' : 'marks'} for this vault, and the item you last opened:
                  as vault, note path and line id, for {actor}. Beside them, what the last recap you
                  marked as seen is compared with, which older lines you were offered, snoozed,
                  dismissed or left out, and which milestones you were shown. No line of a note and
                  no token: only a topic you excluded or dismissed is kept as its word or two. The
                  server keeps none of it, and another browser starts from yesterday. It stays here
                  after you sign out, until you forget it.
                  {kept
                    ? ''
                    : ' This browser refused to store it, so it lasts only as long as this page.'}
                </p>
                <div className="mt-2">
                  <Button
                    onClick={() => {
                      setForgotten(true);
                      forget();
                      forgetSeen(viewerOf(session));
                      forgetDiscoveries(actor);
                      forgetMilestones(viewerKey(session));
                      // The project stays on the page: its address says which, now that
                      // nothing remembers it. An open part closes, for it would start to
                      // remember again.
                      go(scope, asked, true, null);
                    }}
                  >
                    Forget what this browser keeps
                  </Button>
                </div>
              </details>
            </Coverage>

            {left ? (
              <section
                aria-labelledby="briefing-left"
                className="mb-6 rounded-lg border border-line bg-surface-2 p-4"
              >
                <h2 id="briefing-left" className="text-lg text-fg">
                  Where you left off
                </h2>
                <p className="mt-1 min-w-0 text-md text-fg">
                  {left.item ? (
                    <LineText text={left.item.words} />
                  ) : (
                    <>A line of {noteName(left.ref.note)} that is not in this briefing any more.</>
                  )}
                </p>
                <div className="mt-3 flex flex-wrap gap-2">
                  <Link className={LINK} to={evidenceHref({ vault: scope.vault, ...left.ref })}>
                    Back to its evidence
                  </Link>
                  <Link className={LINK} to={atlasHref({ vault: scope.vault, ...left.ref })}>
                    Back to it on the Atlas
                  </Link>
                </div>
              </section>
            ) : null}

            {digest.pins.length > 0 || digest.pinsElsewhere > 0 ? (
              <section aria-labelledby="briefing-pins" className="mb-8">
                <h2 id="briefing-pins" className="mb-3 text-lg text-fg">
                  Pinned{' '}
                  <span className="text-fg-muted tabular-nums">{String(digest.pins.length)}</span>
                </h2>
                <ul aria-label="Pinned" className="flex flex-col gap-3">
                  {digest.pins.map((pin, i) => (
                    <li key={`${pin.ref.note}\n${pin.ref.line}`}>
                      {pin.state === 'shown' ? (
                        <ItemCard
                          item={pin.item}
                          headingId={`briefing-pin-${String(i)}`}
                          seen={false}
                          pinned
                          plain={!pin.grouped}
                          canSee={false}
                          onPin={() => {
                            onPin(pin.item);
                          }}
                          onSeen={() => undefined}
                          onOpen={() => {
                            onOpen(pin.item);
                          }}
                        />
                      ) : (
                        <div className="flex flex-wrap items-center gap-3 rounded-lg border border-line bg-surface p-4 text-md">
                          <p className="min-w-0 flex-1 text-fg">
                            {pin.state === 'gone'
                              ? `A pinned line of ${pin.ref.note}: that note is no longer in this project.`
                              : pin.state === 'unread'
                                ? `A pinned line of ${pin.ref.note}: the note was not read to its end this time.`
                                : `A pinned line of “${pin.title}” is no longer in the note. A line’s id changes when its words change.`}
                          </p>
                          <Button
                            variant="ghost"
                            aria-label={`Unpin: a line of ${pin.ref.note}`}
                            onClick={() => {
                              update((m) => togglePin(m, scope.vault, pin.ref));
                            }}
                          >
                            Unpin
                          </Button>
                        </div>
                      )}
                    </li>
                  ))}
                </ul>
                {digest.pinsElsewhere > 0 ? (
                  <p className="mt-3 text-md text-fg-muted">
                    {String(digest.pinsElsewhere)} more{' '}
                    {digest.pinsElsewhere === 1 ? 'pin is' : 'pins are'} in other folders of this
                    vault.{' '}
                    <Link
                      className={LINK}
                      to={briefingHref({ vault: scope.vault, folder: null }, null, show)}
                    >
                      Brief the whole vault
                    </Link>
                  </p>
                ) : null}
              </section>
            ) : null}

            {GROUPS.map((group) => (
              <GroupSection
                key={group}
                group={group}
                digest={digest}
                memory={memory}
                onPin={onPin}
                onSeen={onSeen}
                onOpen={onOpen}
              />
            ))}
          </>
        )}
      </div>
    </Page>
  );
}
