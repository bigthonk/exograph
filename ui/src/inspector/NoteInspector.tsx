// One note in the inspector (design spec 8.3, 8.4, wireframe 13.4): the note on the
// left, the lineage of the selected line on the right, the time-travel bar under both.

import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import {
  Link as RouterLink,
  NavigationType,
  useLocation,
  useNavigationType,
  useSearchParams,
} from 'react-router';

import { MAX_RETRY_AFTER } from '../api/client';
import type { AppendResult, Loc, NoteLoc } from '../api/generated';
import { useRetryAfter } from '../api/useRetryAfter';
import { SessionContext, useReadySession, useSession } from '../app/session-context';
import { Button } from '../components/Button';
import { Kbd } from '../components/Kbd';
import { ServerError } from '../components/RetryLater';
import { EmptyState, LoadingState } from '../components/states';
import { InspectorIcon, LockIcon } from '../components/icons';
import { useKeyboard } from '../keyboard/context';
import { useMemoryRefresh } from '../live/useMemoryRefresh';
import { useCharacterKeys } from '../keyboard/useCharacterKeys';
import {
  buildNote,
  currentDay,
  holdsOn,
  inspectHref,
  isComposeKind,
  isDefect,
  isSource,
  parseTextPlace,
  replacementAction,
  shortChecksum,
  versionOf,
  type ComposeKind,
  type ComposeRequest,
  type NoteRow,
} from '../provenance';
import { AsOfBar, BadAsOf } from './AsOfBar';
import { AtRest, REST_MS } from './AtRest';
import { onNewObservationRequest } from './compose-request';
import { ComposerHost } from './ComposerHost';
import { lineLocKey } from './current-state';
import { CurrentStateBanner, MissingLineBanner } from './CurrentStateBanner';
import { REASON_NOT_A_PERSON, writeGate, type WriteGate } from './gate';
import { optionId, provisionalId, type ProvisionalRow } from './ids';
import { LineList } from './LineList';
import { CorrectionComparison, LineageDrawer } from './LineageDrawer';
import { NoteText, type Match } from './NoteText';
import { Resume } from './Resume';
import { complete } from './resume-draft';
import { WhyPanel } from './WhyPanel';
import { noteTicks } from './ticks';
import { useAsOf } from './useAsOf';
import {
  useInspectorCurrentState,
  watchRefusals,
  type KnownLineMap,
  type RefusalWatch,
} from './useCurrentState';
import { useNote } from './useNote';
import { useWide } from './useWide';

/** How long the page waits for the index to list an appended line (spec 8.4). */
export const INDEX_WAIT_MS = 15_000;
/** How often it re-reads while waiting: never faster than once a second (spec 12). */
export const INDEX_POLL_MS = 1_000;

type Observation = Extract<NoteRow, { kind: 'observation' }>;
type BookmarkStep = { list: string; height: number };

interface Pending {
  ids: string[];
  /** For a replacement: the line it supersedes. */
  replaced: string | undefined;
  text: string[] | undefined;
  timedOut: boolean;
}

/** Not text entry: a slider, a button or a checkbox does not take Escape for itself. */
const NOT_TYPED = new Set(['range', 'checkbox', 'radio', 'button', 'submit', 'reset', 'color']);

/** Whether a key event's target is something being typed into. */
function isTyping(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT') {
    return true;
  }
  return target instanceof HTMLInputElement && !NOT_TYPED.has(target.type);
}

function isNoteLoc(loc: Loc): loc is NoteLoc {
  return 'note' in loc;
}

function scrollRowIntoView(number: number): boolean {
  const row = document.getElementById(optionId(number));
  if (!row) return false;
  const mainHeight = document.getElementById('main')?.clientHeight || window.innerHeight;
  const tall = row.offsetHeight > mainHeight / 2;
  if (tall) {
    // Apply top margin only for explicit start-aligned scrolling so `block: 'nearest'`
    // clicks on fully visible rows near the top edge never move them (issue 1518).
    const before = row.style.scrollMarginTop;
    row.style.scrollMarginTop = '16px';
    row.scrollIntoView({ block: 'start' });
    row.style.scrollMarginTop = before;
  } else {
    row.scrollIntoView({ block: 'center' });
  }
  return true;
}

// ---- the action bar ----

function ActionButton({
  ref,
  gate,
  label,
  shortcut,
  onClick,
  reasonId,
  variant = 'secondary',
}: {
  ref?: React.Ref<HTMLButtonElement>;
  gate: WriteGate;
  label: string;
  shortcut: string;
  onClick: () => void;
  reasonId: string;
  variant?: 'primary' | 'secondary';
}) {
  const disabled = !gate.open;
  return (
    <Button
      ref={ref}
      variant={variant}
      aria-disabled={disabled || undefined}
      aria-describedby={disabled ? reasonId : undefined}
      aria-keyshortcuts={shortcut}
      onClick={() => {
        if (!disabled) onClick();
      }}
      className={
        disabled
          ? 'cursor-not-allowed border-line-control bg-surface-2 text-fg-subtle hover:bg-surface-2'
          : ''
      }
    >
      {label}
      <Kbd>{shortcut}</Kbd>
    </Button>
  );
}

function GateReason({ gate, id }: { gate: WriteGate; id: string }) {
  if (gate.open || gate.hidden) return null;
  return (
    <p id={id} className="flex items-start gap-2 text-sm text-fg-muted">
      <LockIcon size={14} className="mt-1 shrink-0" />
      {gate.reason}
    </p>
  );
}

// ---- the page ----

interface NoteInspectorProps {
  note: string;
  vault: string | undefined;
  /** `as_of` as the address has it, valid or not. */
  asOf: string | undefined;
  /** The note was found: its vault and path, which the address is about to name. */
  onResolved: (vault: string, path: string) => void;
  /** A write made before this view opened (a new note's, say): shown as one made here. */
  appended?: AppendResult | undefined;
}

/**
 * The view, with one client for every read made under it: the note's own readings, the
 * status check's and the panel's. That client tells of each read the server refuses, so
 * what a refusal covers is withdrawn in one place (`useInspectorCurrentState`), whoever
 * asked.
 */
export function NoteInspector(props: NoteInspectorProps) {
  const sessionCtx = useSession();
  const watch = useMemo(() => watchRefusals(sessionCtx.api), [sessionCtx.api]);
  const watched = useMemo(() => ({ ...sessionCtx, api: watch.api }), [sessionCtx, watch]);
  return (
    <SessionContext.Provider value={watched}>
      <WatchedNote {...props} refusals={watch} />
    </SessionContext.Provider>
  );
}

function WatchedNote({
  note: notePath,
  vault,
  asOf: asOfParam,
  onResolved,
  appended: handed,
  refusals,
}: NoteInspectorProps & {
  /** Every refused read made under this view, and where its address led. */
  refusals: RefusalWatch;
}) {
  const session = useReadySession();
  const sessionCtx = useSession();
  const { overlayOpen } = useKeyboard();
  const [params, setParams] = useSearchParams();
  const lineParam = params.get('line') ?? undefined;
  const atParam = params.get('at');
  const composeParam = params.get('compose');
  const compose: ComposeKind | undefined = isComposeKind(composeParam) ? composeParam : undefined;

  // `as_of` is a day or an RFC 3339 time (spec 2). Anything else is refused, and the
  // last good date (or Now) stays shown (spec 8.1, 9).
  const { asOf, bad: badAsOf } = useAsOf(asOfParam);

  // The note this view reads: as first asked, by title or path. The address may name it
  // by its vault and path once found; that is the same note, read once.
  const [target] = useState({ note: notePath, vault });
  const query = useNote(target);
  const note = useMemo(() => buildNote(query.reads), [query.reads]);
  // Never reuse a reading after a refusal, even while another refresh is in
  // flight. A successful read supplies a new snapshot.
  const [unavailable, setUnavailable] = useState<typeof query.reads>();
  const failure = query.refreshError ?? query.error;
  const denied =
    failure && failure.code !== 'network' && failure.status !== 429 && failure.status < 500;
  if (unavailable !== query.reads && (denied || unavailable)) {
    setUnavailable(denied ? query.reads : undefined);
  }
  const allRows = useMemo(() => note?.rows ?? [], [note]);
  // At a past date, the lines valid on it; relations are current (spec 8.1).
  const rows = useMemo(
    () => (asOf ? allRows.filter((r) => r.kind === 'relation' || holdsOn(r.line, asOf)) : allRows),
    [allRows, asOf],
  );
  const observations = useMemo(
    () => rows.filter((r): r is Observation => r.kind === 'observation'),
    [rows],
  );

  // The text of the file, where the list of lines would leave nothing to read: a source,
  // whose lines a search finds by number, or a note with no lines.
  const match = useMemo<Match | undefined>(() => {
    const place = atParam === null ? undefined : parseTextPlace(atParam);
    if (!place || !note) return undefined;
    const moved = query.reads.some(
      ({ loc }) => !isNoteLoc(loc) || versionOf(loc.checksum) !== place.version,
    );
    return { number: place.number, moved };
  }, [atParam, note, query.reads]);
  const written = useMemo(() => [...(note?.text.values() ?? [])].some((t) => t.trim()), [note]);
  const textDue = note !== undefined && (isSource(note.path) || allRows.length === 0);
  // Once shown it stays, so that a first observation added to a note, or one further
  // down a note still being read, does not take away what the person is reading.
  const [textKept, setTextKept] = useState(false);
  if (textDue && !textKept) setTextKept(true);
  const textShown = textKept && written;

  // The day shown, one for the list and the panel, so they agree on what is replaced. A
  // line this session was refused does not count: its date is not the reader's to know.
  const dayFor = useCallback(
    (denied: ReadonlySet<string>) =>
      asOf ??
      currentDay(
        allRows.flatMap((r) =>
          r.kind === 'observation' && !denied.has(lineLocKey(r.line.loc)) ? [r.line.written] : [],
        ),
      ),
    [asOf, allRows],
  );

  // The address always names the note's vault once it is known, and its path (spec 2).
  const knownVault = note?.vault;
  const knownPath = note?.path;
  useEffect(() => {
    if (!knownVault || !knownPath || (vault === knownVault && notePath === knownPath)) return;
    onResolved(knownVault, knownPath);
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        next.set('vault', knownVault);
        next.set('note', knownPath);
        return next;
      },
      { replace: true },
    );
  }, [knownVault, knownPath, vault, notePath, setParams, onResolved]);

  // ---- selection ----
  const [selectedNumber, setSelectedNumber] = useState<number | undefined>(undefined);
  const [pending, setPending] = useState<Pending | undefined>(() =>
    handed
      ? {
          ids: handed.written.map((w) => w.line_id),
          replaced: undefined,
          text: handed.text,
          timedOut: false,
        }
      : undefined,
  );
  const [activeProvisional, setActiveProvisional] = useState<string | undefined>(
    () => handed?.written[0]?.line_id,
  );
  const selected: Observation | undefined =
    observations.find((o) => o.number === selectedNumber && o.line.loc.line_id === lineParam) ??
    observations.find((o) => o.line.loc.line_id === lineParam);
  // The line the lineage and the actions are about: none while a just-written line,
  // not yet indexed, holds the focus (spec 7, 8.3).
  // A past day does not show the just-written row, so it holds no focus there.
  const focusedProvisional = asOf ? undefined : activeProvisional;
  const current: Observation | undefined = focusedProvisional === undefined ? selected : undefined;
  const listRef = useRef<HTMLUListElement>(null);
  const scrolledTo = useRef<string | undefined>(undefined);
  const drawerLineRef = useRef<string | undefined>(undefined);
  const pendingDrawerLine = useRef<string | undefined>(undefined);
  // Ignore the old address only until the router commits a navigation. Another
  // link can win the race, so the requested line might never be rendered.
  const pendingFromKey = useRef<string | undefined>(undefined);
  const lastLocationKey = useRef<string | undefined>(undefined);
  // Only this mounted note can restore its list layout. Back from another note
  // has lost the drawer, so show the returning line's status as for a bookmark.
  const listState = `inspector-list-${useId()}`;
  const location = useLocation();
  const navigation = useNavigationType();

  // Below 1100px the lineage is a modal drawer, opened with Enter, a click, or the
  // Why this line / Inspect historical citation button; j and k only move the selection.
  const wide = useWide();
  // The address can lag a click by a render. Wait for the requested row so a
  // refusal of the previous selection cannot cancel this opening.
  const [drawer, setDrawer] = useState<'closed' | 'open' | number>('closed');
  const drawerHasTarget =
    current !== undefined || (focusedProvisional === undefined && lineParam !== undefined);
  if (drawer === current?.number) setDrawer('open');
  if (drawer === 'open' && !drawerHasTarget) setDrawer('closed');
  const drawerShown = !wide && drawer === 'open' && drawerHasTarget;
  // A same-note link followed inside the drawer keeps the layout behind it, even
  // after dismissal. A new address opened outside the drawer gets its own layout.
  const [drawerFromList, setDrawerFromList] = useState(false);
  const [drawerEntries, setDrawerEntries] = useState<ReadonlySet<string>>(() => new Set());
  if (
    drawerShown &&
    drawerFromList &&
    navigation === NavigationType.Push &&
    location.state === null &&
    !drawerEntries.has(location.key)
  ) {
    setDrawerEntries(new Set(drawerEntries).add(location.key));
  }
  const fromList = location.state === listState || drawerEntries.has(location.key);
  // A narrow bookmark grows with its warning. Keep its measured height only
  // while stepping through this list or opening and closing the composer.
  // A new link or Back opens the warning at its natural height again.
  const step = location.state as BookmarkStep | null;
  const bookmarkStep = navigation !== NavigationType.Pop && step?.list === listState ? step : null;
  // What opened the drawer gets the focus back (spec 7): the list, or the button.
  const drawerOpener = useRef<HTMLElement | null>(null);
  const titleRef = useRef<HTMLHeadingElement>(null);
  const focusList = useCallback(() => {
    (listRef.current ?? titleRef.current)?.focus({ preventScroll: true });
  }, []);
  const closeDrawer = useCallback(() => {
    setDrawer('closed');
  }, []);

  const update = useCallback(
    (
      change: (next: URLSearchParams) => void,
      replace = false,
      state: string | BookmarkStep | null = fromList ? listState : bookmarkStep,
    ) => {
      setParams(
        (current) => {
          const next = new URLSearchParams(current);
          change(next);
          return next;
        },
        { replace, state },
      );
    },
    [setParams, fromList, listState, bookmarkStep],
  );

  // ---- writes ----
  const gate = writeGate(session, note?.vault ?? vault, asOf, note?.path);
  const reasonId = useId();
  const [announcement, setAnnouncement] = useState('');
  // A write handed over is announced once the note is read, by its title.
  const [handedOnce] = useState(handed);
  const handedSaid = useRef(false);
  const title = note?.title;
  const listed = note !== undefined;
  useEffect(() => {
    // Said once, as any announcement: emptying the region later empties it.
    if (!handedOnce || !listed || handedSaid.current) return;
    handedSaid.current = true;
    setAnnouncement(appendedSummary(handedOnce, title));
  }, [handedOnce, listed, title]);

  const openComposer = (kind: ComposeKind) => {
    if (!gate.open || !note) return;
    if (kind !== 'new' && !current) return;
    update((next) => {
      next.set('compose', kind);
    });
  };

  // The palette's New observation: the composer, as `n`, or the reason it is off. With
  // no note shown (still loading, or not found), the palette opens the composer on its
  // own instead.
  const composeBlockedRef = useRef(false);
  const onNewObservation = useRef<() => boolean>(() => false);
  useEffect(() => {
    onNewObservation.current = () => {
      if (!note) return false;
      if (composeBlockedRef.current) return false;
      if (note.vault && !session.vaults.read.includes(note.vault)) return false;
      if (gate.open) {
        openComposer('new');
      } else {
        // Emptied first, so a live region says the same reason again when asked again.
        const reason = gate.hidden ? REASON_NOT_A_PERSON : gate.reason;
        setAnnouncement('');
        window.setTimeout(() => setAnnouncement(reason), 100);
      }
      return true;
    };
  });
  useEffect(() => onNewObservationRequest(() => onNewObservation.current()), []);

  const request: ComposeRequest | undefined =
    compose && note && gate.open && (compose === 'new' || current)
      ? {
          kind: compose,
          vault: note.vault ?? vault ?? '',
          note: note.path,
          title: note.title,
          checksum: note.checksum,
          ...(compose !== 'new' && current ? { line: current.line, raw: current.raw } : {}),
        }
      : undefined;

  // A write made elsewhere while the note is open (an assistant's, say) is read in the
  // background, so a line it replaced is not called current. Not under an open composer
  // or a Resume draft in use: the composer reads the note itself, and a new revision
  // clears the draft. One reading follows when they close, if one was left out.
  const [resumeInUse, setResumeInUse] = useState(false);
  const memory = useMemoryRefresh(query.refresh, request !== undefined || resumeInUse, {
    onItsWay: query.refreshing,
    callOff: query.cancelRefresh,
    landed: query.refreshes,
  });
  // A draft can stay in use for as long as the page is open, so the page says when it
  // may be out of date and offers the reading. Under a composer nothing is said: it
  // closes with the write, and the reading follows.
  const mayHaveChanged = memory.waiting && resumeInUse && request === undefined;
  // The reading the person asks for from that notice is theirs: it shows as busy, and a
  // failure of it is said, with the wait the server asked for.
  // Asked stays asked under a composer opened over the notice, which comes back after it.
  const noticeDue = memory.waiting && resumeInUse;
  const [askedAgain, setAskedAgain] = useState(false);
  if (!noticeDue && askedAgain) setAskedAgain(false);
  const { readNow } = memory;
  const readAgain = useCallback(() => {
    setAskedAgain(true);
    readNow();
  }, [readNow]);
  const changed = useMemo(
    () =>
      mayHaveChanged
        ? {
            read: readAgain,
            reading: query.refreshing,
            failed: askedAgain && !query.refreshing ? query.refreshError : undefined,
          }
        : undefined,
    [mayHaveChanged, readAgain, query.refreshing, query.refreshError, askedAgain],
  );
  // The notice goes when that reading lands, and its button with it: the focus goes to
  // Resume, of the draft kept or of the note as it is now.
  const resumeButton = useRef<HTMLButtonElement | null>(null);
  const focusResume = useRef(false);
  useEffect(() => {
    if (noticeDue) {
      focusResume.current = askedAgain;
      return;
    }
    if (!focusResume.current) return;
    focusResume.current = false;
    const focused = document.activeElement;
    if (focused === null || focused === document.body) resumeButton.current?.focus();
  }, [noticeDue, askedAgain]);

  const clearSelection = useCallback(() => {
    scrolledTo.current = undefined;
    pendingDrawerLine.current = undefined;
    pendingFromKey.current = lineParam !== undefined ? location.key : undefined;
    setSelectedNumber(undefined);
    setActiveProvisional(undefined);
    setDrawer('closed');
    update((next) => {
      next.delete('line');
    });
  }, [update, lineParam, location.key]);

  const closeComposer = useCallback(() => {
    update((next) => {
      next.delete('compose');
    }, true);
  }, [update]);

  // A panel action can move between drawer and sidebar while the form is up.
  // Keep the ref, not the old button. On cancellation the drawer takes focus
  // first, then the action. If the sidebar went away, return to the list.
  const replaceButton = useRef<HTMLButtonElement>(null);
  const endorseButton = useRef<HTMLButtonElement>(null);
  const panelAction = useRef<typeof replaceButton | null>(null);
  useEffect(() => {
    if (compose || !panelAction.current) return;
    const button = panelAction.current.current;
    panelAction.current = null;
    if (button) button.focus();
    else focusList();
  }, [compose, focusList]);

  const appended = (result: AppendResult) => {
    panelAction.current = null;
    const ids = result.written.map((w) => w.line_id);
    setPending({
      ids,
      replaced: compose === 'replace' ? current?.line.loc.line_id : undefined,
      text: result.text,
      timedOut: false,
    });
    setActiveProvisional(ids[0]);
    setAnnouncement(appendedSummary(result, note?.title));
    closeComposer();
    query.reload();
  };

  // Caught up: every appended line is listed, and a replaced line names its replacement,
  // in the whole note, whatever day is shown.
  const allObservations = useMemo(
    () => allRows.filter((r): r is Observation => r.kind === 'observation'),
    [allRows],
  );
  const knownLines = useMemo<KnownLineMap>(() => {
    const map = new Map<string, { line: Observation['line']; raw: string | undefined }>();
    for (const obs of allObservations) {
      if (obs.line.loc.line_id) {
        map.set(lineLocKey(obs.line.loc), { line: obs.line, raw: obs.raw });
      }
    }
    return map;
  }, [allObservations]);

  // A bookmarked line may exist in the note even when `asOf` hides it from the filtered list.
  const hiddenByDateRow: Observation | undefined =
    current === undefined && focusedProvisional === undefined && lineParam
      ? allObservations.find((o) => o.line.loc.line_id === lineParam)
      : undefined;
  const inspectedRow = current ?? hiddenByDateRow;
  // When a bookmarked line is hidden by `asOf`, the reader can still inspect its historical
  // citation in place (wide panel or narrow drawer) without dropping the selected `as_of`.
  const archiveScope = JSON.stringify([lineParam ?? null, asOf ?? null]);
  const [archivedInspect, setArchivedInspect] = useState<string | null>(null);
  const showingArchivedInPanel = hiddenByDateRow !== undefined && archivedInspect === archiveScope;
  const panelRow = current ?? (showingArchivedInPanel ? hiddenByDateRow : undefined);

  const currentKey =
    current && note ? `${note.vault ?? ''}:${note.path}:${String(current.number)}` : undefined;
  const inspectedKey =
    inspectedRow && note
      ? `${note.vault ?? ''}:${note.path}:${String(inspectedRow.number)}`
      : undefined;
  const [restedKey, setRestedKey] = useState<string | undefined>(currentKey);

  const {
    day,
    sharedSession,
    currentState,
    safePanelLine,
    sessionScopeKey,
    deniedLineKeys,
    blockedKeys,
    noteRefused,
  } = useInspectorCurrentState({
    sessionCtx,
    refusals,
    session,
    noteAsked: target,
    noteVault: note?.vault,
    notePath: note?.path,
    noteTitle: note?.title,
    noteChecksum: note?.checksum,
    noteReady: note !== undefined,
    noteReading: query.reads,
    refreshes: query.refreshes,
    inspectedLine: inspectedRow?.line,
    inspectedRaw: inspectedRow?.raw,
    inspectedKey,
    panelLine: panelRow?.line,
    currentKey,
    restedKey,
    hasCurrent: current !== undefined,
    wide,
    dayFor,
    asOf,
    knownLines,
    delayMs: REST_MS,
  });

  // What the note's dates and counts are taken from: every line but the refused ones,
  // whose dates, kinds and number are withheld with their text. Of a note refused as a
  // whole, none.
  const readableRows = useMemo(
    () =>
      noteRefused
        ? []
        : deniedLineKeys.size > 0
          ? allRows.filter(
              (r) => r.kind !== 'observation' || !deniedLineKeys.has(lineLocKey(r.line.loc)),
            )
          : allRows,
    [allRows, deniedLineKeys, noteRefused],
  );
  // The bar's ticks are the dates of every line of the note, whatever date is shown.
  const ticks = useMemo(
    () => noteTicks(readableRows.flatMap((r) => (r.kind === 'observation' ? [r.line] : []))),
    [readableRows],
  );
  // When a line of this note starts to hold, so a row viewed as of a day is marked
  // replaced only once its replacement had started.
  const startOf = useMemo(() => {
    const starts = new Map<string, string>();
    for (const r of readableRows) {
      if (r.kind === 'observation' && r.line.loc.line_id && r.line.valid) {
        starts.set(
          `${r.line.loc.vault}\n${r.line.loc.note}\n${r.line.loc.line_id}`,
          r.line.valid.from,
        );
      }
    }
    return (loc: NoteLoc) => starts.get(`${loc.vault}\n${loc.note}\n${loc.line_id ?? ''}`);
  }, [readableRows]);

  const noteAccessDenied = Boolean(note?.vault && !session.vaults.read.includes(note.vault));
  const lineAccessDenied =
    noteAccessDenied ||
    (inspectedRow !== undefined && deniedLineKeys.has(lineLocKey(inspectedRow.line.loc))) ||
    (currentState.status === 'ready' && currentState.evaluation.accessDenied);
  // No composer over a line or a note that is withheld.
  const composeOff = noteAccessDenied || lineAccessDenied || noteRefused;
  useLayoutEffect(() => {
    composeBlockedRef.current = composeOff;
  }, [composeOff]);
  // Close the drawer state itself on access denial so global shortcuts (j/k/Escape) stay
  // enabled and navigating to another line does not unexpectedly reopen a stale drawer.
  if (drawer === 'open' && lineAccessDenied) setDrawer('closed');
  // The drawer makes the app (including the composer) inert. Yield the modal
  // to the form, keeping the drawer's place for Cancel or Escape.
  const drawerMounted = drawerShown && !lineAccessDenied;
  const effectiveDrawerShown = drawerMounted && !request;
  // A sticky refusal must never cover rows with empty space from the previous warning.
  const stickyRefusal = lineAccessDenied || noteRefused;
  // With no bookmark, selecting a row never adds anything before the list. A refused
  // or date-hidden row has no opener, so its explanation must be on the page.
  const missing =
    !inspectedRow && lineParam && focusedProvisional === undefined && !noteAccessDenied;
  const reserveStatus =
    (Boolean(missing) && !fromList) ||
    (inspectedRow !== undefined && (hiddenByDateRow !== undefined || !fromList));
  const asideRef = useRef<HTMLElement>(null);
  const bookmarkRef = useRef<HTMLDivElement>(null);
  const drawerRef = useRef<HTMLDivElement>(null);
  // A click on the same line after reading Evidence also returns to its status.
  const showStatus = useCallback(() => {
    const panel = asideRef.current ?? drawerRef.current;
    if (panel) panel.scrollTop = 0;
    if (bookmarkRef.current) bookmarkRef.current.scrollTop = 0;
  }, []);
  useLayoutEffect(showStatus, [showStatus, inspectedKey]);
  const openDrawer = useCallback(
    (number?: number) => {
      drawerOpener.current =
        document.activeElement instanceof HTMLElement ? document.activeElement : listRef.current;
      setDrawerFromList(!reserveStatus);
      setDrawer(number ?? 'open');
    },
    [reserveStatus],
  );
  const select = useCallback(
    (number: number) => {
      const row = observations.find((o) => o.number === number);
      if (!row) return;
      showStatus();
      const nextLine = row.line.loc.line_id;
      scrolledTo.current = nextLine ? `${nextLine}\0${asOf ?? ''}` : undefined;
      pendingDrawerLine.current = undefined;
      pendingFromKey.current = nextLine !== lineParam ? location.key : undefined;
      setSelectedNumber(number);
      setActiveProvisional(undefined);
      const height = bookmarkRef.current?.getBoundingClientRect().height;
      // A new line is a new entry in the history, so Back returns to the last one (spec 2).
      update(
        (next) => {
          if (row.line.loc.line_id) next.set('line', row.line.loc.line_id);
          else next.delete('line');
        },
        false,
        height ? { list: listState, height } : reserveStatus ? null : listState,
      );
      document.getElementById(optionId(number))?.scrollIntoView({ block: 'nearest' });
    },
    [observations, update, reserveStatus, showStatus, asOf, lineParam, listState, location.key],
  );

  const showLineInNote = () => {
    if (!current || lineAccessDenied || noteRefused) return;
    pendingDrawerLine.current = undefined;
    if (scrollRowIntoView(current.number)) {
      scrolledTo.current = current.line.loc.line_id
        ? `${current.line.loc.line_id}\0${asOf ?? ''}`
        : undefined;
    }
    listRef.current?.focus({ preventScroll: true });
  };

  const effectiveRequest: ComposeRequest | undefined = request && !composeOff ? request : undefined;
  // Clear rejected compose URL params so navigating away from a denied line does not
  // activate a stale compose=replace/new on the next readable selection.
  useEffect(() => {
    if (compose && composeOff) closeComposer();
  }, [compose, composeOff, closeComposer]);
  const openSafeComposer = (kind: ComposeKind) => {
    if (composeOff) return;
    openComposer(kind);
  };
  const visibleRows = noteRefused
    ? []
    : deniedLineKeys.size > 0
      ? rows.filter((r) => r.kind !== 'observation' || !deniedLineKeys.has(lineLocKey(r.line.loc)))
      : rows;
  // The lines of the day shown that this session may still read: what j and k step over,
  // and what a correction comparison may offer.
  const visibleObservations = useMemo(
    () =>
      noteRefused
        ? []
        : deniedLineKeys.size > 0
          ? observations.filter((o) => !deniedLineKeys.has(lineLocKey(o.line.loc)))
          : observations,
    [observations, deniedLineKeys, noteRefused],
  );
  const stepVisible = (delta: 1 | -1) => {
    const allowed = visibleObservations;
    if (allowed.length === 0) return;
    const at = selected ? allowed.indexOf(selected) : -1;
    const next =
      at < 0
        ? delta > 0
          ? allowed[0]
          : allowed[allowed.length - 1]
        : allowed[Math.min(Math.max(at + delta, 0), allowed.length - 1)];
    if (next) select(next.number);
    listRef.current?.focus({ preventScroll: true });
  };
  const safeNote =
    deniedLineKeys.size > 0 && note
      ? (() => {
          const deniedNums = new Set<number>();
          const safeRows = note.rows.filter((r) => {
            if (r.kind === 'observation' && deniedLineKeys.has(lineLocKey(r.line.loc))) {
              deniedNums.add(r.number);
              return false;
            }
            return true;
          });
          const safeText = new Map<number, string>();
          for (const [num, text] of note.text) {
            if (!deniedNums.has(num)) safeText.set(num, text);
          }
          return { ...note, rows: safeRows, text: safeText };
        })()
      : note;

  // Focusing the historical citation (Evidence section) from the current-state banner.
  const focusCitationInDrawer = useRef(false);
  const focusEvidenceIn = useCallback((container: ParentNode | null) => {
    if (!container) return false;
    const headings = container.querySelectorAll<HTMLElement>('h3');
    for (const h of headings) {
      if (h.textContent.trim() === 'Evidence') {
        h.tabIndex = -1;
        h.scrollIntoView({ block: 'nearest' });
        h.focus();
        return true;
      }
    }
    return false;
  }, []);
  const inspectCitation = () => {
    if (hiddenByDateRow) {
      setArchivedInspect(archiveScope);
    }
    if (wide) {
      if (currentKey) setRestedKey(currentKey);
      if (!focusEvidenceIn(asideRef.current)) {
        window.requestAnimationFrame(() => {
          focusEvidenceIn(asideRef.current);
        });
      }
    } else if (effectiveDrawerShown) {
      // Asked from the drawer itself: it is open, and Evidence is in it now or a frame on.
      const inDrawer = () => focusEvidenceIn(drawerRef.current);
      if (!inDrawer()) window.requestAnimationFrame(inDrawer);
    } else {
      focusCitationInDrawer.current = true;
      openDrawer();
    }
  };
  useEffect(() => {
    if (!effectiveDrawerShown || !focusCitationInDrawer.current) return;
    focusCitationInDrawer.current = false;
    const frame = window.requestAnimationFrame(() => {
      focusEvidenceIn(drawerRef.current);
    });
    return () => {
      window.cancelAnimationFrame(frame);
    };
  }, [effectiveDrawerShown, focusEvidenceIn]);
  const listedIds = new Set(allObservations.map((o) => o.line.loc.line_id));
  const caughtUp =
    pending !== undefined &&
    pending.ids.every((id) => listedIds.has(id)) &&
    (pending.replaced === undefined ||
      allObservations.some(
        (o) =>
          o.line.loc.line_id === pending.replaced &&
          (o.line.superseded_by ?? []).some((s) => s.line_id && pending.ids.includes(s.line_id)),
      ));
  // Once caught up, the new line is selected; the address names it after render, as a
  // router update may not happen during one.
  const [lineToName, setLineToName] = useState<string | undefined>(undefined);
  if (pending && caughtUp) {
    setPending(undefined);
    setActiveProvisional(undefined);
    // The new line is named in the address whatever day is shown, and selected when
    // this day shows it.
    const first = observations.find((o) => o.line.loc.line_id === pending.ids[0]);
    if (first) setSelectedNumber(first.number);
    setLineToName(pending.ids[0]);
  }
  const named = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (!lineToName || named.current === lineToName) return;
    named.current = lineToName;
    if (lineParam !== lineToName) {
      pendingFromKey.current = location.key;
    }
    update(
      (next) => {
        next.set('line', lineToName);
      },
      true,
      // A write handed over by the standalone composer opens a fresh address.
      handedOnce?.written[0]?.line_id === lineToName ? null : listState,
    );
  }, [lineToName, handedOnce, update, lineParam, listState, location.key]);

  // While waiting, re-read a second after each read settles, never over one in flight,
  // for at most 15 seconds (spec 8.4, 12); and never before a 429 or 503's Retry-After.
  const waiting = pending !== undefined && !pending.timedOut;
  const { reload, busy } = query;
  // At most a day (MAX_RETRY_AFTER), so the timer below can always hold it.
  const holdOff = Math.min(query.error?.retryAfter ?? 0, MAX_RETRY_AFTER);
  // Retry after the 15 seconds waits out a 429 or 503 too (spec 9).
  const { wait: retryWait } = useRetryAfter(query.error);
  useEffect(() => {
    if (!waiting || busy) return;
    const poll = window.setTimeout(reload, Math.max(INDEX_POLL_MS, holdOff * 1000));
    return () => {
      window.clearTimeout(poll);
    };
  }, [waiting, busy, reload, holdOff]);
  useEffect(() => {
    if (!waiting) return;
    const stop = window.setTimeout(() => {
      setPending((p) => (p ? { ...p, timedOut: true } : p));
    }, INDEX_WAIT_MS);
    return () => {
      window.clearTimeout(stop);
    };
  }, [waiting]);

  // After an append, the provisional row takes the focus (spec 7).
  useEffect(() => {
    if (focusedProvisional === undefined) return;
    listRef.current?.focus();
    document
      .getElementById(provisionalId(focusedProvisional))
      ?.scrollIntoView({ block: 'nearest' });
  }, [focusedProvisional]);
  // A write handed over from the composer on its own: its line takes the focus once
  // listed, as the provisional row would have (spec 7).
  const handedLine = handedOnce?.written[0]?.line_id;
  const handedFocus = useRef(handedLine !== undefined);
  const handedShown =
    focusedProvisional === handedLine || selected?.line.loc.line_id === handedLine;
  useEffect(() => {
    if (!handedFocus.current || !handedShown || !listRef.current) return;
    handedFocus.current = false;
    listRef.current.focus();
  }, [handedShown, listed]);

  // A provisional row is a line written now; a past day does not show it (spec 8.1).
  const provisional: ProvisionalRow[] =
    pending && !asOf
      ? pending.ids
          .map((id, i) => ({ line_id: id, text: pending.text?.[i] }))
          .filter((p) => !listedIds.has(p.line_id))
      : [];
  // At a past day the replaced line shows as it held then, unmarked (spec 8.1).
  const supersedingFor = new Set(pending?.replaced && !asOf ? [pending.replaced] : []);

  // ---- keys (spec 6) ----
  useCharacterKeys(
    effectiveRequest !== undefined || effectiveDrawerShown || noteAccessDenied
      ? {}
      : {
          j: () => {
            stepVisible(1);
          },
          k: () => {
            stepVisible(-1);
          },
          c: () => {
            openSafeComposer('replace');
          },
          s: () => {
            openSafeComposer('replace');
          },
          e: () => {
            openSafeComposer('endorse');
          },
          n: () => {
            openSafeComposer('new');
          },
        },
  );

  // Escape clears the selection wherever the focus is on the page, when no dialog is open
  // and nothing is being typed into (spec 6). The list handles it first when focused.
  // A line named in the address counts, even one this day or this note does not show.
  const hasSelection =
    selected !== undefined || focusedProvisional !== undefined || lineParam !== undefined;
  useEffect(() => {
    if (overlayOpen || effectiveRequest !== undefined || effectiveDrawerShown || !hasSelection) {
      return;
    }
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      if (isTyping(event.target)) return;
      event.preventDefault();
      clearSelection();
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
    };
  }, [overlayOpen, effectiveRequest, effectiveDrawerShown, hasSelection, clearSelection]);

  // The scrubber never covers a focused control (spec 7).
  useEffect(() => {
    const main = document.getElementById('main');
    if (!main) return;
    const before = main.style.scrollPaddingBottom;
    main.style.scrollPaddingBottom = '64px';
    return () => {
      main.style.scrollPaddingBottom = before;
    };
  }, []);

  // Bring an addressed line into view when no banner above the note needs to stay in sight
  // (from 1100px, where the status is in the sticky panel, or below 1100px after following
  // a same-note link inside the drawer). A line chosen in the list records itself in
  // `scrolledTo`, so clicking or stepping never jumps the list.
  const addressedNumber =
    lineParam !== undefined &&
    !lineAccessDenied &&
    !noteRefused &&
    current?.line.loc.line_id === lineParam
      ? current.number
      : undefined;
  const canAutoScroll = wide || !reserveStatus;
  const scrollKey = lineParam === undefined ? undefined : `${lineParam}\0${asOf ?? ''}`;
  useEffect(() => {
    if (!effectiveDrawerShown) {
      drawerLineRef.current = undefined;
      if (pendingDrawerLine.current !== undefined && pendingDrawerLine.current !== lineParam) {
        pendingDrawerLine.current = undefined;
      }
    } else if (drawerLineRef.current === undefined) {
      drawerLineRef.current = lineParam;
    } else if (lineParam !== undefined && drawerLineRef.current !== lineParam) {
      pendingDrawerLine.current = lineParam;
      drawerLineRef.current = lineParam;
    }
    if (pendingFromKey.current === location.key) return;
    pendingFromKey.current = undefined;
    const prevLocationKey = lastLocationKey.current;
    lastLocationKey.current = location.key;
    if (
      prevLocationKey !== undefined &&
      prevLocationKey !== location.key &&
      !wide &&
      reserveStatus &&
      !effectiveDrawerShown &&
      navigation === NavigationType.Pop &&
      lineParam !== undefined &&
      pendingDrawerLine.current !== lineParam
    ) {
      // History restores the warning, so the row needs locating again if we widen.
      scrolledTo.current = undefined;
      bookmarkRef.current?.scrollIntoView({ block: 'nearest' });
    }
    if (scrollKey === undefined || addressedNumber === undefined) {
      scrolledTo.current = undefined;
      return;
    }
    const fromDrawerNavigation = pendingDrawerLine.current === lineParam;
    if (!canAutoScroll && !fromDrawerNavigation) return;
    if (!fromDrawerNavigation && scrolledTo.current === scrollKey) return;
    if (scrollRowIntoView(addressedNumber)) {
      scrolledTo.current = scrollKey;
      if (fromDrawerNavigation) {
        pendingDrawerLine.current = undefined;
        if (effectiveDrawerShown) {
          drawerOpener.current = listRef.current;
        }
      }
    }
  }, [
    lineParam,
    scrollKey,
    canAutoScroll,
    wide,
    reserveStatus,
    effectiveDrawerShown,
    navigation,
    location.key,
    addressedNumber,
  ]);

  const setAsOf = (next: string | undefined) => {
    update(
      (params) => {
        if (next) params.set('as_of', next);
        else params.delete('as_of');
        params.delete('compose');
      },
      false,
      fromList ? listState : null,
    );
  };

  // ---- render ----
  // First in every state of the view, so it is one live region from the first render:
  // text set while the note loads, a handed write's, is a change it reads out.
  const live = (
    <div aria-live="polite" className="sr-only">
      {announcement}
    </div>
  );

  const badDate = badAsOf ? <BadAsOf value={badAsOf} onNow={() => setAsOf(undefined)} /> : null;
  // The bar is always there (spec 4); without the note's dates it has no ticks yet.
  const bar = <AsOfBar ticks={ticks} asOf={asOf} onChange={setAsOf} />;

  if (query.error && query.reads.length === 0) {
    return (
      <div className="flex flex-col">
        {live}
        {badDate}
        <NoteError error={query.error} asOf={asOf} onRetry={query.reload} />
        {bar}
      </div>
    );
  }
  if (!note) {
    return (
      <div className="flex flex-col">
        {live}
        {badDate}
        <div className="rounded-lg border border-line bg-surface p-6">
          <LoadingState label="Loading the note" lines={6} />
        </div>
        {bar}
      </div>
    );
  }

  // Counted over the lines listed: a refused line is in no count.
  const counts = {
    lines: visibleObservations.length,
    relations: visibleRows.length - visibleObservations.length,
    stated: visibleObservations.filter((o) => o.line.provenance === 'stated').length,
    inferred: visibleObservations.filter((o) => o.line.provenance === 'inferred').length,
    hunch: visibleObservations.filter((o) => o.line.provenance === 'hunch').length,
    defects: visibleObservations.filter((o) => isDefect(o.line)).length,
  };

  const whole = !query.busy && !query.paused && !query.error;
  const lineage = (
    <SessionContext.Provider value={sharedSession}>
      {lineAccessDenied ? (
        <p className="text-md text-fg-muted">
          Your current access does not include this line, so its details are withheld.
        </p>
      ) : panelRow && safePanelLine ? (
        <WhyPanel
          line={safePanelLine}
          raw={panelRow.raw}
          withheld={noteRefused}
          asOf={asOf}
          now={day}
          startOf={startOf}
          viewer={session.caller.actor}
          currentState={currentState}
          readableVaults={session.vaults.read}
          knownLines={knownLines}
          sessionScopeKey={sessionScopeKey}
          deniedLineKeys={deniedLineKeys}
          blockedKeys={blockedKeys}
          hasRawSupersededBy={(panelRow.line.superseded_by?.length ?? 0) > 0}
          actions={
            current ? (
              <>
                {!noteRefused && (gate.open || !gate.hidden) ? (
                  <div className="flex flex-col gap-2">
                    <div className="flex flex-wrap gap-2">
                      <ActionButton
                        ref={replaceButton}
                        gate={gate}
                        variant="primary"
                        label={replacementAction(current.line.provenance)}
                        shortcut="c"
                        reasonId={`${reasonId}-line`}
                        onClick={() => {
                          panelAction.current = replaceButton;
                          openSafeComposer('replace');
                        }}
                      />
                      <ActionButton
                        ref={endorseButton}
                        gate={gate}
                        label="Endorse"
                        shortcut="e"
                        reasonId={`${reasonId}-line`}
                        onClick={() => {
                          panelAction.current = endorseButton;
                          openSafeComposer('endorse');
                        }}
                      />
                    </div>
                    <GateReason gate={gate} id={`${reasonId}-line`} />
                  </div>
                ) : null}
                {note.vault && session.vaults.read.includes(note.vault) ? (
                  <CorrectionComparison
                    selected={current}
                    visible={visibleObservations}
                    asOf={asOf}
                    ready={complete(note, query.reads)}
                    unavailable={noteRefused || unavailable === query.reads}
                    stale={!!failure}
                  />
                ) : null}
              </>
            ) : null
          }
        />
      ) : focusedProvisional ? (
        <p className="text-md text-fg-muted">
          This line is written and waits for the index. Its lineage appears once it is listed.
        </p>
      ) : lineParam ? (
        <div className="flex flex-col gap-2">
          <p className="text-md text-fg">
            Line <span className="font-mono">{lineParam}</span> is not in this note
            {asOf ? ` on ${asOf}` : ''}.
          </p>
          <p className="text-md text-fg-muted">
            Select a line to see who wrote it, on what evidence, and what replaced it.
          </p>
        </div>
      ) : allRows.length === 0 && !pending && (whole || isSource(note.path)) ? (
        <p className="text-md text-fg-muted">
          {isSource(note.path)
            ? 'This is a source, kept as it was added. Observations in your notes can cite it.'
            : 'This note has no observation lines, so there is no author or evidence to show.'}
        </p>
      ) : (
        <p className="text-md text-fg-muted">
          Select a line to see who wrote it, on what evidence, and what replaced it.
        </p>
      )}
    </SessionContext.Provider>
  );

  const status =
    !wide && missing && lineParam ? (
      <MissingLineBanner lineId={lineParam} asOf={asOf} complete={whole} />
    ) : inspectedRow ? (
      <CurrentStateBanner
        line={inspectedRow.line}
        raw={lineAccessDenied || noteRefused ? undefined : inspectedRow.raw}
        asOf={asOf}
        hiddenByDate={hiddenByDateRow !== undefined}
        accessDenied={lineAccessDenied || noteRefused}
        query={currentState}
        onInspectCitation={inspectCitation}
      />
    ) : null;
  const bookmarkStatus =
    !wide && missing && lineParam ? (
      <MissingLineBanner lineId={lineParam} asOf={asOf} complete={whole} />
    ) : inspectedRow ? (
      <CurrentStateBanner
        line={inspectedRow.line}
        raw={lineAccessDenied || noteRefused ? undefined : inspectedRow.raw}
        asOf={asOf}
        hiddenByDate={hiddenByDateRow !== undefined}
        accessDenied={lineAccessDenied || noteRefused}
        query={currentState}
        onInspectCitation={inspectCitation}
        quoteLine
        onShowInNote={current && !lineAccessDenied && !noteRefused ? showLineInNote : undefined}
      />
    ) : null;

  return (
    <div className="flex flex-col">
      {live}
      {badDate}
      {asOf ? (
        <div
          role="status"
          className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-warning bg-warning-soft px-4 py-3 text-md text-fg"
        >
          <span>
            Viewing lines valid on <span className="font-medium tabular-nums">{asOf}</span>. Edges
            are current. Writes are off.
          </span>
          <Button variant="secondary" className="min-h-8" onClick={() => setAsOf(undefined)}>
            Return to Now
          </Button>
        </div>
      ) : null}
      {query.error ? (
        <div className="mb-4">
          <ServerError error={query.error} onRetry={query.reload} />
        </div>
      ) : null}

      {!wide && reserveStatus ? (
        <div
          ref={bookmarkRef}
          aria-hidden={effectiveDrawerShown || undefined}
          style={{ height: stickyRefusal ? undefined : bookmarkStep?.height }}
          className={`overflow-y-auto ${stickyRefusal ? 'sticky top-1 z-10 max-h-[40dvh]' : ''}`}
        >
          {bookmarkStatus}
        </div>
      ) : null}

      <div className="grid min-w-0 items-start gap-6 min-[1100px]:grid-cols-[minmax(0,1fr)_minmax(360px,440px)]">
        {/* The note */}
        {noteAccessDenied ? (
          <div className="rounded-lg border border-line bg-surface">
            <EmptyState
              icon={<InspectorIcon size={22} />}
              title="Your current access does not include this note."
              action={
                <RouterLink
                  to="/search"
                  className="inline-flex min-h-9 items-center rounded-md border border-line-control bg-surface px-3 py-1 text-md font-medium text-fg hover:bg-surface-2"
                >
                  Open Search
                </RouterLink>
              }
            >
              Read access for this vault is unavailable under your current session, so its contents
              are withheld.
            </EmptyState>
          </div>
        ) : (
          <section
            aria-labelledby="inspector-note-title"
            className="min-w-0 rounded-lg border border-line bg-surface shadow-sm"
          >
            <header className="flex flex-wrap items-start justify-between gap-4 border-b border-line p-4">
              {/* Below 1100px the title has the first row to itself, and the buttons the
                  second, so that the header is as high with a line chosen as without. */}
              <div className="min-w-0 basis-full min-[1100px]:basis-auto">
                {/* Of a note refused as a whole, only where it is: the address names that. */}
                <h2
                  ref={titleRef}
                  tabIndex={-1}
                  id="inspector-note-title"
                  className="text-lg break-words text-fg"
                >
                  {noteRefused ? note.path : note.title}
                </h2>
                <p className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-fg-muted">
                  {note.vault ? <span className="font-medium text-fg">{note.vault}</span> : null}
                  <span className="font-mono text-mono break-all">{note.path}</span>
                  {noteRefused ? null : (
                    <span className="font-mono text-mono" title={note.checksum}>
                      {shortChecksum(note.checksum)}
                    </span>
                  )}
                </p>
                <p className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-sm text-fg-muted tabular-nums">
                  {noteRefused ? null : allRows.length === 0 && textShown ? (
                    whole ? (
                      <span>
                        {note.text.size === 1
                          ? '1 line of text'
                          : `${String(note.text.size)} lines of text`}
                      </span>
                    ) : null
                  ) : (
                    <span>{counts.lines === 1 ? '1 line' : `${String(counts.lines)} lines`}</span>
                  )}
                  {counts.relations > 0 ? (
                    <span>
                      {counts.relations === 1
                        ? '1 relation'
                        : `${String(counts.relations)} relations`}
                    </span>
                  ) : null}
                  {counts.stated > 0 ? (
                    <span className="text-prov-stated">{counts.stated} stated</span>
                  ) : null}
                  {counts.inferred > 0 ? (
                    <span className="text-prov-inferred">{counts.inferred} inferred</span>
                  ) : null}
                  {counts.hunch > 0 ? (
                    <span className="text-prov-hunch">{counts.hunch} hunch</span>
                  ) : null}
                  {counts.defects > 0 ? (
                    <span className="text-warning">
                      {counts.defects === 1 ? '1 defect' : `${String(counts.defects)} defects`}
                    </span>
                  ) : null}
                </p>
              </div>
              {wide ? null : current && !lineAccessDenied ? (
                <Button variant="secondary" onClick={() => openDrawer()}>
                  Why this line
                </Button>
              ) : (
                // The place of that button, kept while there is no line for it: a button
                // that appeared with the first line chosen moved the list down (issue 1518).
                // Not shown, so it is neither reached nor read.
                <Button
                  variant="secondary"
                  aria-hidden="true"
                  tabIndex={-1}
                  disabled
                  style={{ visibility: 'hidden' }}
                >
                  Why this line
                </Button>
              )}
              {!noteRefused && (gate.open || !gate.hidden) ? (
                <div className="flex flex-col items-end gap-2">
                  <ActionButton
                    gate={gate}
                    label="New observation"
                    shortcut="n"
                    reasonId={`${reasonId}-note`}
                    onClick={() => {
                      openSafeComposer('new');
                    }}
                  />
                  <GateReason gate={gate} id={`${reasonId}-note`} />
                </div>
              ) : null}
            </header>

            {noteRefused ? null : (
              <Resume
                key={JSON.stringify([
                  note.vault,
                  note.path,
                  note.checksum,
                  day,
                  !!asOf,
                  deniedLineKeys.size,
                ])}
                note={safeNote ?? note}
                day={day.slice(0, 10)}
                historical={!!asOf}
                onUse={setResumeInUse}
                changed={changed}
                buttonRef={resumeButton}
                ready={
                  !query.busy &&
                  !query.error &&
                  !pending &&
                  !!note.vault &&
                  session.vaults.read.includes(note.vault) &&
                  deniedLineKeys.size === 0 &&
                  complete(note, query.reads)
                }
              />
            )}

            <div className="p-3">
              {noteRefused ? null : visibleRows.length === 0 && provisional.length === 0 ? (
                textShown && allRows.length === 0 ? null : (
                  <EmptyState icon={<InspectorIcon size={22} />} title="No lines here">
                    {whole && !written
                      ? 'This note is empty.'
                      : asOf
                        ? `No line of this note is valid on ${asOf}.`
                        : 'None in what is read of this note so far.'}
                  </EmptyState>
                )
              ) : (
                <LineList
                  onClear={clearSelection}
                  clearable={hasSelection}
                  onOpen={wide ? undefined : openDrawer}
                  listRef={listRef}
                  title={note.title}
                  rows={visibleRows}
                  selected={selected?.number}
                  onSelect={select}
                  provisional={provisional}
                  activeProvisional={focusedProvisional}
                  supersedingFor={supersedingFor}
                  day={day}
                  startOf={startOf}
                />
              )}
              {textShown && !noteRefused ? (
                <div className={rows.length > 0 || provisional.length > 0 ? 'mt-6' : undefined}>
                  <NoteText
                    text={(safeNote ?? note).text}
                    match={match}
                    reading={query.busy}
                    partial={query.reads.some((read) => read.cut)}
                    pastDate={asOf !== undefined}
                  />
                </div>
              ) : null}
              {pending?.timedOut && !noteRefused ? (
                <div className="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-md border border-line bg-surface-2 px-4 py-3 text-md text-fg-muted">
                  <span>
                    The index has not listed the new line yet. It is written; it will appear once
                    indexed.
                  </span>
                  <Button
                    variant="secondary"
                    aria-disabled={retryWait > 0 || undefined}
                    aria-describedby={retryWait > 0 ? 'inspector-pending-wait' : undefined}
                    onClick={() => {
                      if (retryWait > 0) return;
                      setPending((p) => (p ? { ...p, timedOut: false } : p));
                      query.reload();
                    }}
                    className={
                      retryWait > 0
                        ? 'cursor-not-allowed border-line-control bg-surface-2 text-fg-subtle hover:bg-surface-2'
                        : ''
                    }
                  >
                    Retry
                  </Button>
                  {retryWait > 0 ? (
                    <span id="inspector-pending-wait" className="sr-only">
                      The server asked to wait before trying again.
                    </span>
                  ) : null}
                </div>
              ) : null}
              {query.continuing && !noteRefused ? (
                <div className="mt-3 flex items-center justify-between gap-3 text-md text-fg-muted">
                  <LoadingState label="Loading more of the note" lines={1} />
                  <Button variant="ghost" onClick={query.stop}>
                    Stop
                  </Button>
                </div>
              ) : null}
              {query.paused && !noteRefused ? (
                <div className="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-md border border-line bg-surface-2 px-4 py-3 text-md text-fg-muted">
                  <span className="tabular-nums">
                    The note goes on from line {query.paused.next[0]}.
                  </span>
                  <Button variant="secondary" onClick={query.resume}>
                    Load the rest
                  </Button>
                </div>
              ) : null}
            </div>
            {noteRefused ? (
              // The frame of the note stays, and with it the button that opened the drawer.
              <EmptyState
                icon={<InspectorIcon size={22} />}
                title="Your current access does not include this note."
              >
                The last read of it was refused, so what was read before is withheld. It is shown
                again once the note can be read.
              </EmptyState>
            ) : null}
          </section>
        )}

        {/* The lineage of the selected line: beside the note from 1100px. */}
        {wide ? (
          <aside
            ref={asideRef}
            aria-label="Why this line"
            className={`min-w-0 rounded-lg border border-line bg-surface p-4 shadow-sm min-[1100px]:sticky min-[1100px]:top-6 min-[1100px]:overflow-y-auto [@media(max-height:26rem)]:pt-0 ${
              // Leave room for the date bar and any past-day notice. In short
              // windows keep a readable panel and let the page scroll it clear.
              asOf || badAsOf
                ? 'min-[1100px]:max-h-[max(8rem,100dvh-336px)]'
                : 'min-[1100px]:max-h-[max(8rem,100dvh-248px)]'
            }`}
          >
            {/* A key marks the line and shows its status at once. Its lineage follows at rest. */}
            <AtRest about={currentKey} onShown={setRestedKey} status={status}>
              {lineage}
            </AtRest>
          </aside>
        ) : null}
      </div>

      {/* An unread or refused row has no drawer opener. Keep the explanation out of
          flow, so dismissing it at the bottom cannot change the scroll limit. */}
      {!wide &&
      !reserveStatus &&
      !effectiveDrawerShown &&
      (missing || lineAccessDenied || noteRefused) &&
      status ? (
        <div
          role="alert"
          className="fixed inset-x-4 bottom-16 z-10 mx-auto max-h-[40dvh] max-w-lg overflow-y-auto rounded-lg bg-surface p-2 shadow-lg"
        >
          <Button
            variant="ghost"
            onClick={() => {
              clearSelection();
              focusList();
            }}
          >
            Dismiss
          </Button>
          {status}
        </div>
      ) : null}
      {bar}

      {drawerMounted ? (
        <LineageDrawer
          suspended={!!request}
          panel={drawerRef}
          onClose={closeDrawer}
          returnFocus={drawerOpener}
          fallbackFocus={focusList}
        >
          {status}
          {missing ? null : lineage}
        </LineageDrawer>
      ) : null}
      {effectiveRequest ? (
        <ComposerHost request={effectiveRequest} onDone={appended} onCancel={closeComposer} />
      ) : null}
    </div>
  );
}

/** What a write did, for the screen reader: "Appended 1 line to Refunds." */
function appendedSummary(result: AppendResult, title?: string): string {
  const n = result.written.length;
  return `Appended ${n === 1 ? '1 line' : `${String(n)} lines`} to ${title ?? result.note}.`;
}

// ---- errors (spec 9) ----

function NoteError({
  error,
  asOf,
  onRetry,
}: {
  error: NonNullable<ReturnType<typeof useNote>['error']>;
  asOf: string | undefined;
  onRetry: () => void;
}) {
  if (error.code === 'not_found') {
    return (
      <div className="rounded-lg border border-line bg-surface">
        <EmptyState
          icon={<InspectorIcon size={22} />}
          title="That note is not in a vault you can read."
          action={
            <RouterLink
              to="/search"
              className="inline-flex min-h-9 items-center rounded-md border border-line-control bg-surface px-3 py-1 text-md font-medium text-fg hover:bg-surface-2"
            >
              Open Search
            </RouterLink>
          }
        >
          It may have moved, or it may be in a vault your identity does not reach.
        </EmptyState>
      </div>
    );
  }
  if (error.code === 'ambiguous') {
    const candidates = (error.body?.error.candidates ?? []).filter(isNoteLoc);
    return (
      <section
        aria-labelledby="inspector-ambiguous"
        className="rounded-lg border border-line bg-surface p-6"
      >
        <h2 id="inspector-ambiguous" className="text-lg text-fg">
          More than one note has this name
        </h2>
        <p className="mt-1 text-md text-fg-muted">{error.message} Pick one:</p>
        <ul className="mt-4 flex flex-col gap-2">
          {candidates.map((c) => (
            <li key={`${c.vault}/${c.note}`}>
              <RouterLink
                to={inspectHref({ vault: c.vault, note: c.note, as_of: asOf })}
                className="flex flex-wrap items-baseline gap-3 rounded-md border border-line px-4 py-3 hover:bg-surface-2"
              >
                <span className="font-medium text-accent">{c.vault}</span>{' '}
                <span className="font-mono text-mono text-fg">{c.note}</span>
              </RouterLink>
            </li>
          ))}
        </ul>
      </section>
    );
  }
  const retry =
    error.code === 'not_indexed' ||
    error.code === 'network' ||
    error.status >= 500 ||
    error.status === 429;
  return <ServerError error={error} {...(retry ? { onRetry } : {})} />;
}
