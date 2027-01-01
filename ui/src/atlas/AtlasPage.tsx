// The Brain Atlas (design spec 8.1, 13.1, 13.2, 13.13): the caller's readable memory as
// a map, the accessible tree "Vaults you can read", filters, the time-travel scrubber,
// and the selected note beside the map. State that is part of the view (vault, note,
// as_of) lives in the address, so Back restores it.

import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type RefObject,
} from 'react';
import { flushSync } from 'react-dom';
import { Link, NavigationType, useLocation, useNavigate, useNavigationType } from 'react-router';

import { readStored, writeStored } from '../theme/storage';
import type { ApiError } from '../api/client';
import { useToolQuery } from '../api/hooks';
import { selectionAfter } from '../app/selection';
import { useApi, useReadySession } from '../app/session-context';
import { Button } from '../components/Button';
import { Page } from '../components/Page';
import { ServerError } from '../components/RetryLater';
import { LoadingState } from '../components/states';
import { useKeyboard } from '../keyboard/context';
import { useCharacterKeys } from '../keyboard/useCharacterKeys';
import { useLocalDay } from '../briefing/rediscovery/day';
import { currentDay, holdsOn, rawLine, replacedCount, replacedLater } from '../provenance';
import { OpenView, SavedViews } from '../saved-views/SavedViews';
import type { Restored } from '../saved-views/reference';
import type { SearchState } from '../search/grammar';
import { LazyWelcome } from '../welcome/LazyWelcome';
import { useFirstRun } from '../welcome/useFirstRun';
import type { NoteLoc } from '../api/generated';
import { AtlasCanvas, type AtlasCanvasHandle, type ViewInfo } from './AtlasCanvas';
import { AtlasFilters, FilterSummary } from './AtlasFilters';
import { AtlasToolbar } from './AtlasToolbar';
import { Presentation } from './presentation/Presentation';
import { AtlasTree } from './AtlasTree';
import { ZOOM_STEP, type Camera } from './camera';
import { Mentions, useMentions } from './code/mentions';
import { FindCode } from './code/FindCode';
import { NO_CODE, parentOf, placeOf, type CodePlace } from './code/place';
import { repositoryNames, RepositoryNamesContext } from './code/names';
import { reefsOf, useRepositories } from './code/repositories';
import { REPOSITORIES_ID, RepositoryList } from './code/RepositoryList';
import {
  MEMORY_CAP,
  sourceFor,
  useAtlasStore,
  type AtlasSnapshot,
  type AtlasStore,
  type FolderCount,
  type VaultState,
} from './data';
import { FocusView } from './focus/FocusView';
import { memoryOf, overviewIn } from './focus/memory';
import { addressOf, facetsOf, requestOf } from './focus/request';
import { SearchBar } from './focus/SearchBar';
import { asOfDay } from './day';
import { DecisionFocus } from './DecisionFocus';
import { layoutGroups, noteKey } from './layout';
import { evidenceOf, replacedLaterThan, supersedesAt } from './links';
import { NotePanel } from './NotePanel';
import { PathFinder } from './paths/PathFinder';
import { HadRead, LineList, Replacements } from './NoteLines';
import { currentFirst } from './lineOrder';
import { lineMarksFromRead } from './marks';
import {
  activeFilterCount,
  buildScene,
  buildWorld,
  edgeValidOn,
  folderSiblings,
  neighbourhood as neighbourhoodOf,
  NO_FILTERS,
  loadedOn,
  onlyVault,
  passes,
  passesNote,
  topFolder,
  relationsOf,
  sceneCache,
  sourcesOf,
  type Filters,
  type LoadedVault,
} from './model';
import { liveAccess } from '../live/bus';
import { liveBackendServed } from '../live/source';
import { COMPARE_OPEN } from '../timeline';
import { isTraceStepState } from './live/pulse';
import { useMemoryRefresh } from '../live/useMemoryRefresh';
import { MAP_BESIDE_PANEL, Onboarding, type FirstMemory } from './onboarding';
import { hasNotes } from './onboarding/stage';
import { useFirstWrite } from './onboarding/useFirstWrite';
import { AsOfBanner, Scrubber } from './Scrubber';
import { MapBar, SourcesPanel } from './SourcesPanel';
import { folderRowId, noteRowId, pathTo, treeRows, vaultRowId, type TreeRow } from './tree';
import { HOME, atlasSearch, inspectorHref, readAtlasLocation, type AtlasLocation } from './url';
import { useFillHeight } from './useFillHeight';

/** The most lines one `read` gives (its schema's `max_lines` maximum). */
const READ_MAX_LINES = 2000;

function linkedNoteMessage(vault: VaultState, path: string): string {
  if (vault.sources.some((source) => source.path === path)) return 'This link points to a source.';
  const message = 'The linked note is not on this map.';
  if (vault.partial)
    return `${message} Atlas loads up to ${MEMORY_CAP.toLocaleString()} notes at a time.`;
  if (vault.folder && topFolder(path) !== vault.folder)
    return `${message} Only one folder of this vault is loaded.`;
  if (vault.cut) return `${message} The server returned only part of this vault.`;
  return message;
}

/** The top folders of a vault with their counts; null until its listing names them all. */
function groupsOf(vault: VaultState | undefined): readonly FolderCount[] | null {
  if (!vault) return null;
  const held = vault.folders.map((f) => ({ path: f.path, notes: f.notes.length }));
  // A server that sends no index: the listing itself, once it is whole.
  if (!vault.folderIndex) return vault.status === 'ready' ? held : null;
  const named = new Set(vault.folderIndex.map((f) => f.path));
  return [...vault.folderIndex, ...held.filter((f) => !named.has(f.path))];
}

/**
 * A top folder as the address holds it. The vault's top has no name, and is said only
 * where it is a place of its own: a group of the one vault that holds notes.
 */
function folderInAddress(folder: string, grouped: boolean): string | null {
  return folder === '' && !grouped ? null : folder;
}

const CodeView = lazy(async () => ({ default: (await import('./code/CodeView')).CodeView }));
const Constellation = lazy(() => import('./constellation/Constellation'));
const skinKey = 'exograph.atlas.skin';
const DecisionFixture = lazy(() => import('./DecisionFixture'));

export default function AtlasPage() {
  const pathname = useLocation().pathname.replace(/\/+$/, '');
  if (pathname === '/atlas/fixture/map' || pathname === '/atlas/fixture/list') {
    return <DecisionFixture entry={pathname.endsWith('/map') ? 'map' : 'list'} />;
  }
  return <AtlasWorkspace />;
}

function AtlasWorkspace() {
  const location = useLocation();
  const [restored, setRestored] = useState<Restored | null>(null);
  // Unmount the old store, including cached reads, even when opening the
  // same note at the same time. Only the resolved selection enters the URL.
  if (location.hash.startsWith('#view=') || location.hash.startsWith('#bookmark=')) {
    return <OpenView key={location.key} hash={location.hash} onOpen={setRestored} />;
  }
  return <AtlasSession restored={restored} />;
}

/** How long a failure asks to be left alone, longest last; 0 when it does not. */
function waitOf(error: ApiError | null): number {
  return error && (error.status === 429 || error.status === 503) ? 1 + (error.retryAfter ?? 0) : 0;
}

/** The longer wait of the two, else the first: what Try again must not get ahead of. */
function longestWait(a: ApiError | null, b: ApiError | null): ApiError | null {
  return a === null || waitOf(b) > waitOf(a) ? b : a;
}

/** The view's heading, for the focus when what held it goes; as the skip link finds it. */
const HEADING: RefObject<HTMLElement | null> = {
  get current() {
    return document.querySelector<HTMLElement>('#main h1');
  },
};

/**
 * How long the server may count something the map does not have, before it is taken for a
 * source and not for the first note on its way.
 */
const COUNT_AHEAD_MS = 3000;

/**
 * Said when the map has no note to draw, and the memory is not known to be new: the
 * caller can read only sources, which are drawn where a note cites them, or there are files
 * that cannot be read, or the server has not counted. It leaves the map in sight and in
 * reach, for the repositories around the vaults. A memory without any of those has the first
 * steps instead (onboarding/), also with repositories.
 */
function NoNotes({
  sources,
  repositories,
  canWrite,
  pastDate,
  onNew,
}: {
  /** How many sources the caller can read; undefined while that is not known. */
  sources: number | undefined;
  repositories: number;
  canWrite: boolean;
  pastDate: boolean;
  onNew: () => void;
}) {
  return (
    <div className="pointer-events-none absolute inset-x-0 bottom-4 grid place-items-center px-4">
      <div className="pointer-events-auto flex max-w-[640px] flex-wrap items-center gap-4 rounded-lg border border-line bg-surface p-4 shadow-md">
        <div className="min-w-0 flex-1 basis-60">
          <h2 className="text-md font-medium text-fg">
            {sources === undefined
              ? 'No notes on the map yet.'
              : sources === 0
                ? 'No notes you can read yet.'
                : sources === 1
                  ? '1 note in sources/ is ready to search.'
                  : `${sources.toLocaleString()} notes in sources/ are ready to search.`}
          </h2>
          <p className="mt-1 text-sm text-fg-muted">
            {pastDate ? (
              <span id="atlas-new-note-reason">
                Writes are off while the map shows a past date.
              </span>
            ) : (
              'Notes you write, and notes agents write for you, appear here as discs on their vault.'
            )}
            {sources ? ' A note in sources/ is drawn once a note cites it.' : ''}
            {repositories > 0 ? ' Choose a repository to explore its code.' : ''}
          </p>
        </div>
        {sources ? (
          <Link
            to="/search"
            className="inline-flex min-h-9 items-center rounded-md border border-line-control bg-surface px-3 py-1 text-md font-medium text-fg hover:bg-surface-2"
          >
            Open Search
          </Link>
        ) : null}
        {canWrite ? (
          <Button
            aria-disabled={pastDate || undefined}
            aria-describedby={pastDate ? 'atlas-new-note-reason' : undefined}
            className="aria-disabled:cursor-not-allowed aria-disabled:border-line-control aria-disabled:bg-surface-2 aria-disabled:text-fg-subtle"
            onClick={() => {
              if (!pastDate) onNew();
            }}
          >
            New note
          </Button>
        ) : null}
      </div>
    </div>
  );
}

/**
 * The atlas on one memory: the overview, or the results of a search in its place. The
 * store stays while they change places, so Clear shows the overview at once, as it was.
 */
function AtlasSession({ restored }: { restored: Restored | null }) {
  const session = useReadySession();
  const api = useApi();
  const location = useLocation();
  const loc = useMemo(
    () => readAtlasLocation(new URLSearchParams(location.search)),
    [location.search],
  );
  const source = useMemo(() => sourceFor(api), [api]);
  const request = useMemo(() => requestOf(loc), [loc]);
  // The results refuse a date that is none, so nothing is asked on it.
  const badDay = request !== null && loc.asOf !== null && asOfDay(loc.asOf) === null;
  const { store, snapshot } = useAtlasStore(source, session.vaults.read, badDay ? null : loc.asOf);
  // Whether the other of the two was here before: the field keeps the focus then, and
  // the overview comes back as it was left.
  const [seen, setSeen] = useState({ focused: request !== null, swapped: false });
  if (seen.focused !== (request !== null)) setSeen({ focused: request !== null, swapped: true });
  if (request !== null) {
    return (
      <FocusView
        loc={loc}
        state={request}
        store={store}
        overview={snapshot.overview}
        fieldFirst={seen.swapped}
      />
    );
  }
  return <LiveAtlas restored={restored} store={store} snapshot={snapshot} resumed={seen.swapped} />;
}

function LiveAtlas({
  restored,
  store,
  snapshot,
  resumed,
}: {
  restored: Restored | null;
  store: AtlasStore;
  snapshot: AtlasSnapshot;
  /** A search's results were in its place until now. */
  resumed: boolean;
}) {
  const session = useReadySession();
  const api = useApi();
  const navigate = useNavigate();
  const location = useLocation();
  const [skin, setSkin] = useState(() =>
    readStored(skinKey, ['constellation', 'classic'] as const, 'constellation'),
  );
  const [openedAt] = useState(restored ? location.key : null);
  const [dismissed, setDismissed] = useState(false);
  const navigationType = useNavigationType();
  const loc = useMemo(
    () => readAtlasLocation(new URLSearchParams(location.search)),
    [location.search],
  );
  const memory = useMemo(() => memoryOf(api), [api]);
  // The overview a search took the place of, when this is the one it goes back to.
  const [kept] = useState(() => {
    if (!resumed) return null;
    // Back to its own entry, or here from Clear.
    const was = memory.overviewOf(location.key) ?? memory.overviewOf(overviewIn(location.state));
    if (!was) return null;
    // Code covers the map and changes nothing of it, so it does not tell two of them apart.
    const map = readAtlasLocation(new URLSearchParams(was.search));
    const same =
      atlasSearch({ ...map, ...NO_CODE }) === atlasSearch({ ...loc, ...NO_CODE, asOf: null });
    return same ? was : null;
  });
  const locRef = useRef(loc);
  // Before the screen shows it: a key pressed right then starts from what is shown.
  useLayoutEffect(() => {
    locRef.current = loc;
  }, [loc]);
  // A trace step clicked on another view opens the atlas with this state; naming its
  // note then replaces that entry, so one click is one history entry.
  const openedForStep = useRef(false);
  useEffect(() => {
    openedForStep.current = isTraceStepState(location.state);
  }, [location.state]);

  const readable = session.vaults.read;
  const overview = snapshot.overview;
  const asOf = snapshot.asOf;

  // Deliberate changes add a history entry, so Back restores the view (spec 2); browsing
  // the tree with the arrow keys and correcting a refused date replace the current one.
  const update = useCallback(
    (patch: Partial<AtlasLocation>, how: 'push' | 'replace' = 'push') => {
      const current = locRef.current;
      const next = { ...current, ...patch };
      // A vault or a note chosen on the map or in the tree is seen on the map.
      if (patch.repo === undefined && (patch.vault !== undefined || patch.note !== undefined)) {
        Object.assign(next, NO_CODE);
      }
      if (
        patch.vault !== undefined &&
        patch.vault !== current.vault &&
        patch.folder === undefined
      ) {
        next.folder = null;
      }
      // An open comparison (src/timeline) stays open while a note is selected, but its
      // pair and its open source belong to the note and line they were chosen on, as
      // does the decision in view.
      if (
        next.vault !== current.vault ||
        next.note !== current.note ||
        next.line !== current.line
      ) {
        if (patch.source === undefined) next.source = null;
        if (patch.decision === undefined) next.decision = null;
        if (current.compare !== null && patch.compare === undefined) {
          next.compare = next.note === null ? null : COMPARE_OPEN;
        }
      }
      const search = atlasSearch(next);
      locRef.current = next;
      if (search === atlasSearch(current)) return;
      void navigate({ pathname: '/atlas', search }, { replace: how === 'replace' });
    },
    [navigate],
  );

  // The address's as_of drives the map; a date the server refuses goes back to the last good one.
  useEffect(() => {
    const s = store.getSnapshot();
    if (s.pendingAsOf !== undefined ? s.pendingAsOf === loc.asOf : s.asOf === loc.asOf) return;
    if (s.status === 'loading' && s.overview === null && s.pendingAsOf === undefined) return;
    void store.setAsOf(loc.asOf).then((ok) => {
      if (!ok && store.getSnapshot().asOfError && locRef.current.asOf === loc.asOf) {
        update({ asOf: store.getSnapshot().asOf }, 'replace');
      }
    });
  }, [loc.asOf, store, update]);
  useEffect(() => {
    if (
      snapshot.asOfError &&
      locRef.current.asOf !== snapshot.asOf &&
      snapshot.pendingAsOf === undefined
    ) {
      update({ asOf: snapshot.asOf }, 'replace');
    }
  }, [snapshot.asOfError, snapshot.asOf, snapshot.pendingAsOf, update]);

  // The world: islands from vault counts; it changes only when those do.
  // Around them, the repositories of the index, whether or not a note points at them.
  const [codeReady, setCodeReady] = useState(false);
  const repositories = useRepositories(codeReady);
  const reefs = useMemo(
    () => reefsOf(overview?.reefs ?? [], repositories.list),
    [overview, repositories.list],
  );
  const names = useMemo(
    () => repositoryNames([...(overview?.reefs ?? []), ...repositories.list.map((r) => r.id)]),
    [overview, repositories.list],
  );
  // With one vault that holds notes, its folders take the island's place, once its
  // listing has named them.
  const only = useMemo(() => onlyVault(overview?.vaults ?? []), [overview]);
  const groups = useMemo(
    () => (only === null ? null : groupsOf(snapshot.vaults.get(only))),
    [only, snapshot.vaults],
  );
  // Arranged once for the screen the page opened on: turning it later moves nothing.
  const [tall] = useState(() => window.innerWidth < 768 && window.innerHeight > window.innerWidth);
  const worldKey = overview ? JSON.stringify([overview.vaults, reefs, only, groups]) : '';
  const world = useMemo(
    () =>
      only === null
        ? buildWorld(overview?.vaults ?? [], overview ? reefs : [])
        : layoutGroups(overview?.vaults ?? [], only, groups ?? [], reefs, tall),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- keyed by content, not identity
    [worldKey],
  );
  const loaded = useMemo<LoadedVault[]>(
    () => loadedOn(snapshot.asOf, snapshot.drawn),
    [snapshot.drawn, snapshot.asOf],
  );
  const cache = useMemo(() => sceneCache(), []);
  const scene = useMemo(() => buildScene(world, loaded, cache), [world, loaded, cache]);
  const counts = useMemo(
    () => new Map((overview?.vaults ?? []).map((v) => [v.id, v.notes])),
    [overview],
  );

  // The one vault that holds notes is always the one in focus: there is no other to pick.
  const focusedVault = loc.vault !== null && world.byId.has(loc.vault) ? loc.vault : only;
  const selectedKey = loc.vault !== null && loc.note !== null ? noteKey(loc.vault, loc.note) : null;
  const selected = selectedKey ? (scene.notes.get(selectedKey) ?? null) : null;

  // A folder filter belongs to the vault it was chosen in: focusing another lets it go.
  const [chosen, setChosen] = useState<{ filters: Filters; vault: string | null }>(() => {
    // Back from inspecting a step restores this entry's filters. The listings
    // and paths themselves are rebuilt against the current session.
    const prior =
      kept ?? (navigationType === NavigationType.Pop ? memory.overviewOf(location.key) : null);
    return {
      filters: prior?.filters ?? restored?.filters ?? NO_FILTERS,
      vault: prior ? prior.vault : (restored?.loc.vault ?? null),
    };
  });
  const filters = useMemo(
    () =>
      chosen.filters.folder !== null && chosen.vault !== focusedVault
        ? { ...chosen.filters, folder: null }
        : chosen.filters,
    [chosen, focusedVault],
  );
  const setFilters = useCallback(
    (next: Filters) => {
      setChosen({ filters: next, vault: focusedVault });
    },
    [focusedVault],
  );
  const [filtersOpen, setFiltersOpen] = useState(true);
  const [panelOpen, setPanelOpen] = useState(false);
  const [view, setView] = useState<ViewInfo>({ zoom: 0, lod: 0, visibleVaults: [] });
  // Neighbourhood focus follows the selection to another note, and stays when the
  // selection is cleared (the first Escape).
  const [focus, setFocus] = useState<{ key: string; set: ReadonlySet<string> | null } | null>(() =>
    restored?.centre
      ? { key: noteKey(restored.centre.vault, restored.centre.path), set: null }
      : null,
  );
  const centre = focus ? (selected ?? scene.notes.get(focus.key)) : null;
  const hood = useMemo(
    () =>
      focus === null
        ? null
        : centre && (focus.set === null || centre.key !== focus.key)
          ? neighbourhoodOf(scene, centre.key)
          : focus.set,
    [focus, centre, scene],
  );
  const setHood = (next: null) => {
    setFocus(next);
  };
  // A vault and folder named in the address start open, the folder's row focused.
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(() =>
    kept ? kept.expanded : loc.vault ? new Set(pathTo(loc.vault, loc.folder ?? '')) : new Set(),
  );
  const [focusId, setFocusId] = useState<string | null>(() =>
    loc.vault && loc.folder ? folderRowId(loc.vault, loc.folder) : null,
  );
  // One vault's folders are in sight from the start; its row can still be closed.
  const [opened, setOpened] = useState<string | null>(() =>
    kept ? onlyVault(snapshot.overview?.vaults ?? []) : null,
  );
  if (only !== null && opened !== only) {
    setOpened(only);
    setExpanded(new Set([...expanded, vaultRowId(only)]));
  }
  // Back and Forward restore the vault and folder the address names: open in the tree,
  // and with no note named, the folder's row is where the tree's focus sits. (The page's
  // own changes already did that; the initial address is read above.)
  const addressKey = [loc.vault, loc.folder, loc.note].join('\u0000');
  const [seenAddress, setSeenAddress] = useState(addressKey);
  if (seenAddress !== addressKey) {
    setSeenAddress(addressKey);
    if (navigationType === NavigationType.Pop && loc.vault !== null) {
      const ids = pathTo(loc.vault, loc.folder ?? '');
      if (!ids.every((id) => expanded.has(id))) setExpanded(new Set([...expanded, ...ids]));
      if (loc.note === null)
        setFocusId(loc.folder ? folderRowId(loc.vault, loc.folder) : vaultRowId(loc.vault));
    }
  }
  // The code of a repository, over the map (code/CodeView.tsx). The map and the selection
  // stay as they are underneath, so closing it, or Back, shows them again.
  const code = useMemo(() => placeOf(loc), [loc]);
  const [arrivedAtCode] = useState(code !== null);
  // From the results of a search the page is not new, and the code's heading is given the focus.
  const [arrived, setArrived] = useState(arrivedAtCode && !resumed);
  if (arrived && code === null) setArrived(false);
  const [focusedRepo, setFocusedRepo] = useState<string | null>(null);
  const [previewId, setPreviewId] = useState<string | null>(null);
  const previewRepo =
    focusedRepo ?? (previewId && reefs.includes(previewId) ? previewId : reefs[0]);
  const preview = useToolQuery(
    'map',
    previewRepo && repositories.list.some((r) => r.id === previewRepo && r.indexed)
      ? { node: previewRepo, budget_tokens: 8000 }
      : null,
  );
  const mentionRepo =
    asOf === null && !loc.q && !activeFilterCount(filters)
      ? code
        ? code.path === null
          ? code.repo
          : undefined
        : (previewId ?? undefined)
      : undefined;
  const projectMatches = useMentions(mentionRepo);
  const bridges = useMemo(() => {
    if (projectMatches || !previewRepo || asOf !== null) return projectMatches;
    const name = previewRepo.split('/').pop()?.toLowerCase() ?? '';
    if (name.length < 3) return null;
    const keys = new Set<string>();
    for (const n of scene.notes.values())
      if (n.note.title.toLowerCase().includes(name)) keys.add(n.key);
    return { repo: previewRepo, keys, notes: [], partial: true };
  }, [projectMatches, scene, previewRepo, asOf]);
  const openCode = useCallback(
    (place: CodePlace) => {
      setPanelOpen(false);
      update(place);
    },
    [update],
  );
  const closeCode = useCallback(() => {
    update(NO_CODE);
  }, [update]);
  const openRepository = useCallback(
    (repo: string) => {
      openCode({ ...NO_CODE, repo });
    },
    [openCode],
  );
  const [focusRequest, setFocusRequest] = useState(0);
  const [treeHasFocus, setTreeHasFocus] = useState(false);
  const canvas = useRef<AtlasCanvasHandle>(null);
  const vaultButton = useRef<HTMLButtonElement>(null);
  const repositoryButton = useRef<HTMLButtonElement>(null);
  // Back on the map, the focus goes to the repository that was open, in the list.
  const openedRepo = useRef(loc.repo);
  useEffect(() => {
    const before = openedRepo.current;
    openedRepo.current = loc.repo;
    if (before === null || loc.repo !== null || document.activeElement !== document.body) return;
    const row = document.querySelector<HTMLElement>(`[data-repository="${CSS.escape(before)}"]`);
    if (row?.offsetParent) row.focus();
    else if (repositoryButton.current?.offsetParent) repositoryButton.current.focus();
    else document.getElementById(REPOSITORIES_ID)?.focus();
  }, [loc.repo]);

  // What making room never drops: the vaults on screen and the focused one.
  const keep = useMemo(
    () => (focusedVault ? [...view.visibleVaults, focusedVault] : view.visibleVaults),
    [focusedVault, view.visibleVaults],
  );
  const completeVaults = useMemo(
    () =>
      new Set(
        [...snapshot.vaults.entries()]
          .filter(([, v]) => v.status === 'ready' && v.folder === null && !v.partial && !v.cut)
          .map(([id]) => id),
      ),
    [snapshot.vaults],
  );
  // The focused vault (the selection's) is always loaded, and loaded again if dropped.
  const focusedListing = focusedVault ? snapshot.vaults.get(focusedVault)?.folder : undefined;
  // A vault too big to hold whole is listed for one folder: the filter's, else the group
  // the address names, so Back and a link list the group they show.
  const listedFolder =
    filters.folder ??
    (only !== null && loc.vault === only && loc.folder && (counts.get(only) ?? 0) > MEMORY_CAP
      ? loc.folder
      : null);
  useEffect(() => {
    if (!focusedVault) return;
    // Follow the committed address. A pin can target an already loaded
    // whole-vault listing that stopped short of the requested folder.
    if (focusedListing == null && listedFolder && (counts.get(focusedVault) ?? 0) > MEMORY_CAP)
      store.loadFolder(focusedVault, listedFolder, keep);
    else store.ensureVault(focusedVault, keep);
  }, [focusedVault, focusedListing, listedFolder, counts, store, keep]);
  useEffect(() => {
    // A neighbourhood can survive clearing its note. Only that detached
    // centre needs a separate load, and only while opening this entry.
    if (
      restored?.centre &&
      openedAt === location.key &&
      !selectedKey &&
      !centre &&
      focus?.set === null &&
      overview &&
      restored.centre.vault !== focusedVault
    )
      store.ensureVault(restored.centre.vault, keep);
  }, [
    restored,
    openedAt,
    location.key,
    selectedKey,
    centre,
    focusedVault,
    focus,
    overview,
    store,
    keep,
  ]);
  // A vault listed for one folder is listed whole again once that folder filter no
  // longer applies to it (another vault focused, or the filter cleared).
  useEffect(() => {
    for (const [id, state] of snapshot.vaults) {
      if (state.folder === null) continue;
      const wanted = id === focusedVault && listedFolder ? listedFolder : null;
      if (state.folder !== wanted) store.loadFolder(id, wanted, keep);
    }
  }, [snapshot.vaults, focusedVault, listedFolder, store, keep]);

  // A note named in the address: expand its branch and bring it into view once loaded.
  const revealed = useRef<string | null>(kept?.camera ? selectedKey : null);
  useEffect(() => {
    if (!selected) {
      revealed.current = null;
      return;
    }
    if (revealed.current === selected.key) return;
    revealed.current = selected.key;
    setExpanded((open) => {
      const ids = pathTo(selected.note.vault, selected.folder);
      if (ids.every((id) => open.has(id))) return open;
      return new Set([...open, ...ids]);
    });
    setFocusId(noteRowId(selected.key));
    canvas.current?.revealNote(selected.key);
  }, [selected]);

  // The group in view: the camera follows the folder in the address, whether it was
  // chosen on the map or in the tree, or restored by Back.
  const openGroup = world.groups && loc.vault === only ? loc.folder : null;
  const framedGroup = useRef<string | null>(kept?.camera ? openGroup : null);
  useEffect(() => {
    if (!world.groups?.length || only === null || framedGroup.current === openGroup) return;
    framedGroup.current = openGroup;
    // A note is brought into view on its own, by the effect above.
    if (loc.note !== null) return;
    if (openGroup === null) canvas.current?.fit();
    else canvas.current?.frameFolder(only, openGroup);
  }, [world, only, openGroup, loc.note]);

  const framed = useRef(false);
  useEffect(() => {
    if (!framed.current && focus?.set === null && hood) {
      framed.current = true;
      canvas.current?.frameNotes(hood);
    }
  }, [focus, hood]);

  // Kept as it changes, for a search to give back.
  useEffect(() => {
    memory.keepOverview(location.key, {
      search: atlasSearch({ ...loc, asOf: null }),
      filters: chosen.filters,
      vault: chosen.vault,
      expanded,
    });
  }, [memory, location.key, loc, chosen, expanded]);
  const onCamera = useCallback(
    (next: Camera) => {
      memory.keepCamera(next);
    },
    [memory],
  );
  // An overview opened afresh is fitted: where the last one was is over.
  useLayoutEffect(() => {
    memory.openOverview(kept?.camera ?? null);
  }, [memory, kept]);
  // Back in place of the results, the field they were cleared from keeps the focus.
  const field = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (!resumed) return;
    // Code opened from the results takes it instead, from the heading of the page.
    if (arrivedAtCode) document.querySelector<HTMLElement>('[data-atlas-code] h2')?.focus();
    else field.current?.focus();
  }, [resumed, arrivedAtCode]);
  const facets = useMemo(
    () => facetsOf(filters, focusedVault, readable),
    [filters, focusedVault, readable],
  );
  const onSearch = (next: SearchState) => {
    const empty = new Set((overview?.vaults ?? []).filter((v) => v.notes === 0).map((v) => v.id));
    // Edited in the field, the folder or its vault is the person's own choice.
    const keptToFolder =
      next.path === facets.state.path && next.vault.join() === facets.state.vault.join();
    const unsearched = keptToFolder ? facets.unsearched.filter((id) => !empty.has(id)) : [];
    void navigate(
      {
        pathname: '/atlas',
        search: atlasSearch({ ...HOME, ...addressOf(next), asOf: next.as_of || loc.asOf }),
      },
      { state: { filtersLeft: facets.left, unsearched, overview: location.key } },
    );
  };

  const onView = useCallback(
    (next: ViewInfo) => {
      setView(next);
      if (next.lod < 1) return;
      // Loading what is on screen never drops the focused vault, even off screen.
      const keep = focusedVault ? [...next.visibleVaults, focusedVault] : next.visibleVaults;
      for (const id of next.visibleVaults) store.ensureVault(id, keep);
    },
    [store, focusedVault],
  );

  const rows = useMemo(
    () =>
      treeRows({
        vaults: overview?.vaults ?? [],
        states: snapshot.vaults,
        expanded,
        asOf,
        // The tree lists a vault's notes as they come, before the map draws them.
        visible: (note) => passesNote(filters, note, topFolder(note.path), focusedVault),
        folderVisible: (vault, folder) =>
          filters.hiddenVaults.has(vault)
            ? false
            : filters.folder === null || vault !== focusedVault || folder === filters.folder,
      }),
    [overview, snapshot.vaults, expanded, asOf, filters, focusedVault],
  );

  // Clearing the selection keeps neighbourhood focus on the neighbourhood last shown.
  const deselect = useCallback(
    (how: 'push' | 'replace' = 'push') => {
      const finish = () => {
        if (focus !== null && hood !== null && selectedKey !== null)
          setFocus({ key: selectedKey, set: hood });
        update({ note: null, line: null }, how);
      };
      if (!canvas.current?.dismissGraph?.(finish)) finish();
    },
    [focus, hood, selectedKey, update],
  );
  const select = useCallback(
    (key: string | null, how: 'push' | 'replace' = 'push') => {
      if (key === null) {
        deselect(how);
        return;
      }
      const note = scene.notes.get(key);
      if (!note) return;
      setExpanded((open) => new Set([...open, ...pathTo(note.note.vault, note.folder)]));
      setFocusId(noteRowId(key));
      update(
        {
          vault: note.note.vault,
          folder: folderInAddress(note.folder, note.note.vault === only),
          note: note.note.path,
          line: null,
        },
        how,
      );
    },
    [scene, update, deselect, only],
  );
  // By vault and path, so a note the tree lists opens even before its vault is drawn.
  const openNote = useCallback(
    (vault: string, path: string) => {
      void navigate(inspectorHref(vault, path, asOf));
    },
    [navigate, asOf],
  );
  const open = useCallback(
    (key: string) => {
      const note = scene.notes.get(key);
      if (note) openNote(note.note.vault, note.note.path);
    },
    [scene, openNote],
  );

  const toggleHood = useCallback(() => {
    if (hood) {
      setHood(null);
      return;
    }
    if (!selectedKey || !scene.notes.has(selectedKey)) return;
    const set = neighbourhoodOf(scene, selectedKey);
    setFocus({ key: selectedKey, set });
    canvas.current?.frameNotes(set);
  }, [hood, selectedKey, scene]);

  // Live firing (spec 8.6): off by default, and in the address as live=1 (spec 2).
  // While on, the map tells what each call did (liveOverlay/). Until M4's routes are
  // served, Live is hidden.
  const liveServed = liveBackendServed();
  const live = liveServed && loc.live;
  const [idleMotion, setIdleMotion] = useState(false);
  const [display, setDisplay] = useState(false);
  const toggleLive = useCallback(() => {
    update({ live: !locRef.current.live });
  }, [update]);

  const step = useCallback(
    (delta: number) => {
      if (!selectedKey) return;
      const siblings = folderSiblings(scene, selectedKey).filter((n) =>
        passes(filters, n, focusedVault),
      );
      const at = siblings.findIndex((n) => n.key === selectedKey);
      const next = siblings[at + delta];
      if (next) {
        select(next.key, 'replace');
        canvas.current?.revealNote(next.key);
        if (treeHasFocus) setFocusRequest((n) => n + 1);
      }
    },
    [selectedKey, scene, filters, focusedVault, select, treeHasFocus],
  );

  // The sources of the vault in focus, or of every vault loaded, and the one chosen. With a
  // note selected, `source` in the address belongs to the comparison (src/timeline).
  const sources = useMemo(
    () =>
      sourcesOf(
        scene,
        (id) => (focusedVault === null || id === focusedVault) && !filters.hiddenVaults.has(id),
        (note) => passes(filters, note, focusedVault),
      ),
    [scene, focusedVault, filters],
  );
  const sourceKey =
    focusedVault !== null && loc.source !== null && loc.note === null
      ? noteKey(focusedVault, loc.source)
      : null;
  const chosenSource = sources.find((entry) => entry.key === sourceKey) ?? null;
  const [sourcesOpen, setSourcesOpen] = useState(loc.source !== null && loc.note === null);
  // Back to an address that names a source: the panel that shows it opens with it.
  const [seenSource, setSeenSource] = useState(sourceKey);
  if (seenSource !== sourceKey) {
    setSeenSource(sourceKey);
    if (sourceKey !== null && navigationType === NavigationType.Pop) setSourcesOpen(true);
  }
  const sourcesButton = useRef<HTMLButtonElement>(null);

  // Atlas keys fire only while the tree or the toolbar has focus (spec 6).
  const inAtlasControls = () => {
    // Not while code covers the map they act on.
    if (code !== null) return false;
    const active = document.activeElement;
    return active instanceof Element && active.closest('[data-atlas-keys]') !== null;
  };
  const zoomIn = () => {
    if (inAtlasControls()) canvas.current?.zoomBy(ZOOM_STEP);
  };
  useCharacterKeys({
    '+': zoomIn,
    '=': zoomIn,
    '-': () => {
      if (inAtlasControls()) canvas.current?.zoomBy(1 / ZOOM_STEP);
    },
    '0': () => {
      if (inAtlasControls()) canvas.current?.fit();
    },
    f: () => {
      if (inAtlasControls()) toggleHood();
    },
    '[': () => {
      if (inAtlasControls()) step(-1);
    },
    ']': () => {
      if (inAtlasControls()) step(1);
    },
    l: () => {
      if (inAtlasControls()) toggleLive();
    },
  });
  // Escape always works, even with character key shortcuts off (spec 6); an open
  // dialog takes it first.
  const { overlayOpen } = useKeyboard();
  const escape = useRef<() => boolean>(() => false);
  // Before the screen shows the change: the next Escape acts on what is shown.
  useLayoutEffect(() => {
    escape.current = () => {
      if (code !== null) {
        const up = parentOf(code);
        if (up) openCode(up);
        else closeCode();
      } else if (sourceKey !== null) update({ source: null });
      else if (sourcesOpen && document.activeElement?.closest('[data-sources]')) {
        setSourcesOpen(false);
        sourcesButton.current?.focus();
      } else if (selectedKey && loc.line !== null) {
        const panel = document.activeElement?.closest('aside[aria-labelledby="atlas-note-title"]');
        panel?.querySelector<HTMLElement>('[role="listbox"]')?.focus();
        update({ line: null });
      } else if (selectedKey) deselect();
      else if (hood) setHood(null);
      else return false;
      return true;
    };
  });
  useEffect(() => {
    if (overlayOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      if (escape.current()) event.preventDefault();
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
    };
  }, [overlayOpen]);

  const onFocusRow = useCallback(
    (row: TreeRow, fromKeyboard: boolean, clicked = false) => {
      setFocusId(row.id);
      if (fromKeyboard) setFocusRequest((n) => n + 1);
      // Tabbing past the tree is not a choice, and leaves the code that is open.
      else if (!clicked && locRef.current.repo !== null) return;
      // Leaving the code that is open is a step of its own, for Back to return to.
      const how = fromKeyboard && locRef.current.repo === null ? 'replace' : 'push';
      const folder =
        row.kind === 'vault' ? null : folderInAddress(row.folder ?? '', row.vault === only);
      if (row.kind === 'note' && row.key) {
        if (clicked) setPanelOpen(false);
        // Brought into view now if drawn; else by the effect above once its vault is.
        if (scene.notes.has(row.key)) revealed.current = row.key;
        update({ vault: row.vault, folder, note: row.note?.path ?? null, line: null }, how);
        canvas.current?.revealNote(row.key);
      } else {
        update({ vault: row.vault, folder, note: null, line: null }, how);
        canvas.current?.revealVault(row.vault);
      }
    },
    [update, scene, only],
  );
  const onToggle = useCallback(
    (row: TreeRow, next: boolean) => {
      setExpanded((current) => {
        const set = new Set(current);
        if (next) set.add(row.id);
        else set.delete(row.id);
        return set;
      });
      if (next && row.kind === 'vault') store.ensureVault(row.vault, keep);
    },
    [store, keep],
  );

  // The selected note's lines: listed beside the map, and drawn as line marks above
  // zoom 1.2. `read` takes no as_of for a note (contract): on a past date the lines are
  // those whose valid range holds that day (spec 8.1). An undated line is not counted
  // then, as GET /api/graph does not count it, so the list matches the note's count.
  const read = useToolQuery(
    'read',
    selected
      ? {
          note: selected.note.path,
          vault: selected.note.vault,
          verbosity: 'detailed',
          // As many lines as one read gives; a longer note says it was cut.
          max_lines: READ_MAX_LINES,
        }
      : null,
  );
  // While the next note's answer is on its way the hook still holds the last one; it
  // is never painted onto another note or date.
  const readData = read.loading ? undefined : read.data;
  // The day the graph counts a past note's lines on: the UTC day of a time, as
  // `resolved` names it. The list and the marks follow that day, not the text of as_of.
  const resolvedDay = overview?.resolved?.input === asOf ? overview.resolved.date : undefined;
  const lineDay = asOf === null ? null : (resolvedDay ?? asOfDay(asOf) ?? asOf);
  const readLines = useMemo(() => {
    const lines = readData?.lines;
    return lines && lineDay !== null
      ? lines.filter((line) => line.valid !== undefined && holdsOn(line, lineDay))
      : lines;
  }, [readData, lineDay]);
  // When each line of the note starts to hold, so a line is marked replaced only once its
  // replacement has started by the day shown (as the inspector marks it).
  const startOf = useMemo(() => {
    const starts = new Map<string, string>();
    for (const line of readData?.lines ?? []) {
      if (line.loc.line_id && line.valid)
        starts.set(`${line.loc.vault}\n${line.loc.note}\n${line.loc.line_id}`, line.valid.from);
    }
    return (loc: NoteLoc) => starts.get(`${loc.vault}\n${loc.note}\n${loc.line_id ?? ''}`);
  }, [readData]);
  // The day the lines are ordered and marked for: a replacement may start only later. Now,
  // it moves on at midnight while the map is open.
  useLocalDay();
  const markDay = lineDay ?? currentDay((readData?.lines ?? []).map((line) => line.written));
  const allLines = useMemo(
    () =>
      (readData?.lines ?? []).map((line) => ({ line, raw: readData && rawLine(readData, line) })),
    [readData],
  );
  const shownLines = useMemo(() => {
    const shown = new Set(readLines);
    return currentFirst(
      allLines.filter(({ line }) => shown.has(line)),
      markDay,
      startOf,
    );
  }, [allLines, readLines, markDay, startOf]);
  const superseded = useMemo(
    () =>
      readData && !readData.truncated && !readData.cut && !shownLines.some(({ line }) => line.cut)
        ? shownLines.filter(({ line, raw }) => replacedCount(line, markDay, { raw, startOf }) > 0)
            .length
        : undefined,
    [readData, shownLines, markDay, startOf],
  );
  // The line the address names, once the note's lines show it is one of them.
  const decision = shownLines.find(({ line }) => line.loc.line_id === loc.line);
  const selectedLine = decision?.line.loc.line_id ?? null;
  const selectLine = useCallback(
    (line: string | null, how: 'push' | 'replace') => {
      update({ line }, how);
    },
    [update],
  );

  // The selection's [supersedes] steps both ways, and what its selected line's author
  // had read, from `links` (GET /api/graph leaves both out). `links` has no as_of.
  const replacedLinks = useToolQuery(
    'links',
    selected
      ? {
          vault: selected.note.vault,
          note: selected.note.path,
          kind: ['relation'],
          direction: 'both',
          limit: 200,
        }
      : null,
  );
  const evidenceLinks = useToolQuery(
    'links',
    selected && selectedLine !== null
      ? {
          vault: selected.note.vault,
          note: selected.note.path,
          line_id: selectedLine,
          kind: ['evidence'],
          direction: 'out',
          limit: 200,
        }
      : null,
  );
  const replacedData = replacedLinks.loading ? undefined : replacedLinks.data;
  const evidenceData = evidenceLinks.loading ? undefined : evidenceLinks.data;
  // A write made elsewhere while the map is open (an assistant's, say): the map, the
  // selected note's lines and its links are read again, each staying until its answer.
  // The welcome page of an empty memory is this page too, so the first note ends it.
  useMemoryRefresh(() => {
    void store.refresh();
    repositories.refresh();
    read.refresh();
    replacedLinks.refresh();
    evidenceLinks.refresh();
  });
  const supersedes = useMemo(
    () =>
      selected ? supersedesAt(scene, selected.key, replacedData?.edges ?? [], selectedLine) : null,
    [scene, selected, replacedData, selectedLine],
  );
  const evidence = useMemo(
    () =>
      selected && selectedLine !== null
        ? evidenceOf(scene, selected.key, evidenceData?.edges ?? [])
        : null,
    [scene, selected, selectedLine, evidenceData],
  );
  const extraEdges = useMemo(
    () => [...(supersedes?.edges ?? []), ...(evidence?.edges ?? [])],
    [supersedes, evidence],
  );
  // A line narrows the spotlight without fitting or laying out the map again.
  // Keep the explicit neighbourhood (f) intact when the line is cleared.
  const context = useMemo(() => {
    if (!decision || !selected) return null;
    const relations = (scene.edgesByNote.get(selected.key) ?? []).filter(
      (e) =>
        e.kind === 'relation' && e.toNote && e.from.key !== e.toNote.key && edgeValidOn(e, asOf),
    );
    const keys = new Set([selected.key]);
    for (const edge of [...relations, ...extraEdges]) {
      if (
        !passes(filters, edge.from, focusedVault) ||
        (edge.toNote && !passes(filters, edge.toNote, focusedVault))
      )
        continue;
      keys.add(edge.from.key);
      if (edge.toNote) keys.add(edge.toNote.key);
    }
    const known = { raw: decision.raw, startOf };
    const replaced = replacedCount(decision.line, markDay, known);
    // The map of a past day names no replacement that came after it.
    const later = asOf === null ? replacedLater(decision.line, markDay, known) : undefined;
    return { relations, keys, replaced, later };
  }, [decision, selected, scene, asOf, filters, focusedVault, extraEdges, markDay, startOf]);
  const citing = useMemo(
    () => (chosenSource ? new Set(chosenSource.citations.map((edge) => edge.from.key)) : null),
    [chosenSource],
  );
  // Its citing notes are brought into view once, where the panel does not cover them:
  // when it is chosen, and when Back returns to it.
  const shownSource = useRef<string | null>(null);
  useEffect(() => {
    if (sourceKey === null) shownSource.current = null;
    if (!citing || !sourcesOpen || shownSource.current === sourceKey) return;
    shownSource.current = sourceKey;
    const panel = document.getElementById('atlas-sources');
    const beside = panel !== null && panel.offsetTop === 0;
    canvas.current?.showNotes(citing, chosenSource?.citations[0]?.toShelf ?? null, {
      left: beside ? panel.offsetWidth : 0,
      bottom: panel && !beside ? panel.offsetHeight : 0,
    });
  }, [citing, chosenSource, sourceKey, sourcesOpen]);
  const lineMarks = useMemo(() => {
    if (!selected || view.lod !== 3) return null;
    if (!readLines || !readData) return null;
    // Struck through only when replaced on the day shown, as the list marks it.
    return lineMarksFromRead(
      readLines,
      (line) => replacedCount(line, markDay, { raw: rawLine(readData, line), startOf }) > 0,
    );
  }, [selected, view.lod, readLines, readData, markDay, startOf]);
  const drift = useMemo(
    () =>
      (readLines ?? [])
        .flatMap((l) => l.anchors.map((a) => a.drift))
        .filter((d): d is 'changed' | 'gone' | 'unresolved' => d !== 'none'),
    [readLines],
  );

  const treeFocus = useMemo(() => {
    if (focusedRepo !== null) return { kind: 'repo' as const, id: focusedRepo };
    if (!treeHasFocus || focusId === null) return null;
    if (focusId.startsWith('n:')) return { kind: 'note' as const, key: focusId.slice(2) };
    const row = rows.find((r) => r.id === focusId);
    if (!row) return null;
    return row.kind === 'folder' && row.folder !== undefined
      ? { kind: 'vault' as const, id: row.vault, folder: row.folder }
      : { kind: 'vault' as const, id: row.vault };
  }, [treeHasFocus, focusId, rows, focusedRepo]);

  const describe = useCallback(
    (row: TreeRow) => {
      if (row.unloaded)
        return 'Its notes are not loaded: the vault holds more notes than the map keeps. Press Enter to load this folder.';
      if (row.partOf !== undefined)
        return `Only part of its ${row.partOf.toLocaleString()} notes are loaded: the vault holds more notes than the map keeps. Pick it in Filters to load it whole.`;
      if (row.kind !== 'note' || !row.key || !row.note) return null;
      const parts: string[] = [];
      if (row.note.cites) parts.push('Cites a source.');
      if (row.note.anchored) parts.push('Anchored to code.');
      if (row.note.drifted > 0)
        parts.push(
          row.note.drifted === 1
            ? 'A code anchor changed, is gone or is unresolved.'
            : `${String(row.note.drifted)} code anchors changed, are gone or are unresolved.`,
        );
      if (row.key === selectedKey) {
        for (const r of relationsOf(scene, row.key)) parts.push(`${r.text}.`);
      }
      return parts.length ? parts.join(' ') : null;
    },
    [scene, selectedKey],
  );

  const shown = useMemo(() => {
    let n = 0;
    for (const note of scene.notes.values()) if (passes(filters, note, focusedVault)) n += 1;
    return n;
  }, [scene, filters, focusedVault]);
  const filterCount = activeFilterCount(filters);
  const categories = useMemo(() => {
    const set = new Set<string>();
    for (const note of scene.notes.values()) for (const c of note.note.categories) set.add(c);
    return [...set].sort();
  }, [scene]);
  const focusedState = focusedVault ? snapshot.vaults.get(focusedVault) : undefined;
  // The map places notes only once the listing settles. A missing disc says
  // nothing about whether the Inspector can still read the linked note.
  const linkedPath = loc.note;
  const missing =
    linkedPath !== null &&
    !selected &&
    focusedState?.status === 'ready' &&
    !focusedState.refreshing &&
    snapshot.pendingAsOf === undefined &&
    loc.asOf === asOf;
  // Focus can refill a partial vault or start a folder listing. Give those
  // effects a chance to run before filling the live region for this address.
  const [announceAt, setAnnounceAt] = useState<AtlasLocation | null>(null);
  useEffect(() => {
    if (!missing) return;
    const frame = requestAnimationFrame(() => setAnnounceAt(loc));
    return () => cancelAnimationFrame(frame);
  }, [missing, loc]);
  // Every folder of the focused vault, with its count, even past the memory cap (the
  // server's folder_index); else the folders of the notes held.
  const folders = useMemo(
    () =>
      focusedState?.folderIndex ??
      (focusedState?.folders ?? []).map((f) => ({ path: f.path, notes: null })),
    [focusedState],
  );
  const canWriteVault = selected ? session.vaults.write.includes(selected.note.vault) : false;
  const empty =
    snapshot.status === 'ready' && overview !== null && overview.vaults.every((v) => v.notes === 0);
  const listing = [...snapshot.vaults.values()].some((v) => v.status === 'loading');
  const vaultErrors = [...snapshot.vaults.entries()].filter(([, v]) => v.status === 'error');
  const readyEmpty =
    empty &&
    !snapshot.error &&
    !listing &&
    ![...snapshot.vaults.values()].some((v) => v.refreshing) &&
    vaultErrors.length === 0 &&
    snapshot.pendingAsOf === undefined;
  // What the walkthrough's address waits for before it opens: an answer on its way may
  // still be a failure, which is shown in the sample's place and would take the choices
  // made there with it. A listing counts with or without a note named in it: the one of
  // the vault in focus (the address's, or the only one that holds notes) from before it is
  // asked for, any other under way, and those that the address's date will ask for again
  // once the map has it.
  const pendingListing =
    listing ||
    loc.asOf !== asOf ||
    [...snapshot.vaults.values()].some((v) => v.refreshing) ||
    (focusedVault !== null &&
      focusedState === undefined &&
      (overview?.vaults.some((vault) => vault.id === focusedVault) ?? false));
  const firstRun = useFirstRun(
    store,
    snapshot,
    openedAt !== location.key && !location.search && filterCount === 0,
    readyEmpty,
    // The selection's lines, relations and evidence, and the count of repositories, each
    // have their own words and Try again in the Atlas.
    Boolean(read.error || replacedLinks.error || evidenceLinks.error || repositories.error),
    pendingListing ||
      read.loading ||
      replacedLinks.loading ||
      evidenceLinks.loading ||
      repositories.loading,
  );
  // The first steps (onboarding/) are for a memory the server has counted no note, source or
  // unreadable file in. Its repositories say nothing of that: `exograph init --repo .` makes
  // a new memory with one. The first run may have asked already, for the same counts. The
  // last ones hold while either asks again, so that nothing jumps.
  const latest = repositories.counts ?? firstRun.counts;
  const [known, setKnown] = useState(latest);
  if (latest && latest !== known) setKnown(latest);
  const counted = latest ?? known;
  const noteless = counted?.noteless === true;
  const hasCode = counted !== undefined && counted.repositories > 0;
  const [begun, setBegun] = useState(false);
  // Whether this memory is new is being asked, or could not be.
  const asking = !firstRun.settled;
  // Not behind the welcome page, or they would show for a moment whenever that gives way.
  const starts = readyEmpty && asOf === null && !overview.cut && !asking && noteless;
  if (!begun && starts && !firstRun.show) setBegun(true);
  // It never has the welcome page, and asking about that at each reading would put the steps
  // away and bring them back afresh.
  if (begun && hasCode && !firstRun.dismissed) firstRun.dismiss();
  // A count can be ahead of the map, so the first note is not taken for a source at once,
  // nor at all when its write was seen. What stays off the map is one.
  // Watched from here, so that the panel knows of a write from before it was shown.
  const seenWrite = useFirstWrite(readable);
  // The welcome page waits for the first note as well, which may be on the map before the
  // steps are ever opened.
  const [welcomed, setWelcomed] = useState(false);
  // Only a memory that was seen without a note or a source has a first note. In any other, a
  // write is like all the writes before it, also while a filter has the panel over the map.
  const isNew = begun || welcomed;
  const onMap = hasNotes(snapshot);
  const [hadNotes, setHadNotes] = useState(false);
  if (onMap && !hadNotes) setHadNotes(true);
  // Notes were there, and are gone: that write is not on its way any more.
  const firstWrite = !isNew || (hadNotes && !onMap) ? null : seenWrite.write;
  // Where the person was when it was seen, or was on the map, which can be read before the
  // write's event comes: to tell whether they went on from there.
  const [cameFrom, setCameFrom] = useState<Pick<AtlasLocation, 'vault' | 'folder'> | null>(null);
  if ((firstWrite || (isNew && onMap)) && !cameFrom)
    setCameFrom({ vault: loc.vault, folder: loc.folder });
  const elsewhere =
    cameFrom !== null &&
    (loc.note !== null ||
      loc.repo !== null ||
      loc.asOf !== null ||
      loc.vault !== cameFrom.vault ||
      loc.folder !== cameFrom.folder);
  // Someone who went on and came back, with Back or otherwise, chose the view they are in.
  const [wasThere, setWasThere] = useState(false);
  if (cameFrom && !elsewhere && !wasThere) setWasThere(true);
  const [wentOn, setWentOn] = useState(false);
  if (wasThere && elsewhere && !wentOn) setWentOn(true);
  // Each reading leaves this as it is, so that asking again never starts the wait over.
  const outgrown =
    isNew && !onMap && asOf === null && firstWrite === null && counted !== undefined && !noteless;
  useEffect(() => {
    if (!outgrown) return;
    const timer = window.setTimeout(() => {
      setBegun(false);
      setWelcomed(false);
    }, COUNT_AHEAD_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, [outgrown]);
  if (firstRun.show && !firstRun.reopened && !onMap && !welcomed) setWelcomed(true);
  // When a refused count may be asked for again: the error itself only says how long the wait
  // was, counted from when it came.
  const countHeld = useRef(0);
  useEffect(() => {
    countHeld.current = Date.now() + Math.max(0, waitOf(repositories.error ?? null) - 1) * 1000;
  }, [repositories.error]);
  // First asked for after the vaults, or without them when the graph failed, and not while
  // the first run asks the same question: a server that wants time, or cannot answer, is
  // told of once and asked once.
  const graphFailed = overview === null && snapshot.status === 'error';
  const mayAsk =
    (overview !== null || (graphFailed && waitOf(snapshot.error) === 0)) &&
    !firstRun.show &&
    firstRun.settled;
  if (mayAsk && !codeReady) setCodeReady(true);
  // In a memory still waiting for its first note there is no note to look for, search or go
  // back to, and a repository opens from the list as well as from the map. The room of the
  // bars for that goes to the first steps, also while a failure is told in their place. The
  // bars are back with the note, or a filter, and stay while Live is on, which is turned off
  // there. One the person has been in is not taken from them, unless the welcome page did.
  const [barsUsed, setBarsUsed] = useState(resumed);
  if (firstRun.show && !firstRun.reopened && barsUsed) setBarsUsed(false);
  const barsAway =
    begun &&
    !onMap &&
    !hadNotes &&
    overview !== null &&
    !overview.cut &&
    snapshot.asOfError === null &&
    asOf === null &&
    loc.note === null &&
    code === null &&
    filterCount === 0 &&
    !live &&
    !sourcesOpen &&
    !barsUsed;
  const bar = {
    hidden: barsAway,
    onFocus: () => {
      setBarsUsed(true);
    },
  };
  const { ref: frameRef, height } = useFillHeight(
    firstRun.show,
    `${only ?? ''} ${barsAway ? 'away' : ''}`,
  );
  // The first note, once it is drawn: selected, unless the person went on to something else
  // from where they were, or their filters hide it, or the window is a phone's, where its
  // panel would cover the disc that was promised.
  const awaited = useRef<{ key: string; access: number } | null>(null);
  const selectAwaited = useCallback(() => {
    const wanted = awaited.current;
    if (wanted === null) return;
    // A live call named it. Once the trace has let go of its calls (live/bus.ts), the note is
    // not selected for that, so its name does not get into the address either.
    if (wanted.access !== liveAccess()) {
      awaited.current = null;
      return;
    }
    const { key } = wanted;
    const stays = elsewhere || wentOn;
    const drawn = scene.notes.get(key);
    if (!stays && !drawn) return;
    awaited.current = null;
    if (stays || !drawn || window.innerWidth < 768) return;
    if (passes(filters, drawn, focusedVault)) select(key, 'replace');
  }, [scene, elsewhere, wentOn, filters, focusedVault, select]);
  useEffect(selectAwaited, [selectAwaited]);
  // Classic handles deep links to tools outside the graph view.
  const canChooseSkin =
    !live &&
    !loc.q &&
    code === null &&
    !firstRun.show &&
    !barsAway &&
    loc.source === null &&
    loc.line === null &&
    !restored &&
    !display;
  const sky = canChooseSkin && skin === 'constellation';
  useEffect(() => {
    if (!sky || !overview) return;
    const visible = overview.vaults
      .filter((v) => v.notes > 0 && !filters.hiddenVaults.has(v.id))
      .map((v) => v.id);
    for (const id of visible) store.ensureVault(id, visible);
  }, [sky, overview, store, filters.hiddenVaults]);
  if (firstRun.show) {
    return (
      <LazyWelcome
        onOpenAtlas={() => {
          setBegun(true);
          firstRun.openAtlas();
        }}
      />
    );
  }
  // A refusal that asks for time is shown before any other failure, the longest wait
  // first: Try again on it is never offered while the store would still hold back.
  const vaultError = vaultErrors.map(([, v]) => v.error).reduce(longestWait, null);
  // With no note on the map, the panel over it tells of a failure, and no banner repeats it.
  // An index that cannot answer yet keeps its banner, which has the server's own words, and
  // so does a failure while code is open in the map's place, panel and all.
  const unread = onMap ? null : longestWait(snapshot.error, vaultError);
  const notReady = unread?.code === 'not_indexed';
  const failure = notReady || code !== null ? null : unread;
  // The steps, and the way back from a past date, are for a memory without a note or a
  // source. Any other keeps its box on a past date too, with its sources and repositories.
  // A first write that was seen is told of, also when the count has it before the map does.
  const notNew =
    empty &&
    filterCount === 0 &&
    unread === null &&
    readable.length > 0 &&
    (asOf === null ? !begun && firstWrite === null : !noteless);
  const onboarding =
    failure !== null || (overview !== null && unread === null && !asking && !notNew);
  // With code to explore, the map keeps a place of its own beside the panel, once there is one.
  const besideMap = onboarding && overview !== null && !onMap && (isNew || noteless) && hasCode;
  const onFirstMemory = ({ vault, note }: FirstMemory) => {
    // Which note it is can still come, with the event of its write.
    if (note === undefined) return;
    setWelcomed(false);
    // The panel hands on a name only under the access it was heard under.
    awaited.current = { key: noteKey(vault, note), access: liveAccess() };
    store.ensureVault(vault, keep);
    // A listing that is ahead of the overview has drawn it already.
    selectAwaited();
  };
  const notices = [...snapshot.vaults.entries()].filter(
    ([, v]) => v.notice !== null || v.partial || v.cut,
  );
  const resolved = asOf === null ? null : (overview?.resolved?.date ?? asOf);

  // A vault too big to hold whole (spec 12) is listed again for the folder chosen, or
  // whole when the folder filter is cleared. The top folder ("") cannot be asked for on
  // its own, so it is filtered here from what is held.
  const onFilters = (next: Filters) => {
    if (next.folder !== filters.folder && focusedVault && next.folder !== '') {
      const tooBig = (counts.get(focusedVault) ?? 0) > MEMORY_CAP;
      if (tooBig || focusedState?.partial === true || (focusedState?.folder ?? null) !== null)
        store.loadFolder(focusedVault, next.folder, keep);
    }
    setFilters(next);
  };
  // A folder the tree names from the index: its vault is focused (the row's focus put
  // it in the address) and listed for that folder, as picking it in Filters does.
  const loadFolder = (row: TreeRow) => {
    if (row.folder === undefined || row.folder === '') return;
    if (row.vault === only) {
      focusFolder(row.vault, row.folder);
      return;
    }
    store.loadFolder(row.vault, row.folder, [...keep, row.vault]);
    setChosen({ filters: { ...filters, folder: row.folder }, vault: row.vault });
  };

  // A folder in view: its notes show, and a big vault is listed for it (above). A filter
  // on another folder would show it empty, so it is let go.
  const focusFolder = (vault: string, folder: string) => {
    if (filters.folder !== null && filters.folder !== folder)
      setFilters({ ...filters, folder: null });
    setExpanded((open) => new Set([...open, ...pathTo(vault, folder)]));
    setFocusId(folder === '' ? vaultRowId(vault) : folderRowId(vault, folder));
    update({ vault, folder, note: null, line: null });
  };
  const group = world.groups?.find((g) => g.path === openGroup);
  const vaultsHeld = (overview?.vaults ?? []).length;
  const notesIn = (n: number) => `${n.toLocaleString()} ${n === 1 ? 'note' : 'notes'}`;
  const place = !overview
    ? ''
    : group
      ? `${group.vault} · ${group.name} · ${notesIn(group.count)}`
      : focusedVault !== null
        ? `${focusedVault} · ${notesIn(counts.get(focusedVault) ?? 0)}`
        : `${vaultsHeld.toLocaleString()} ${vaultsHeld === 1 ? 'vault' : 'vaults'}`;
  // A note of any vault may cite a source of this one.
  const sourceNotice = [...scene.vaults.keys()].some(
    (id) => snapshot.vaults.get(id)?.asOf !== snapshot.asOf,
  )
    ? 'The sources of the day chosen, and what cites them, are not all loaded.'
    : [...scene.vaults.keys()].some(
          (id) => (focusedVault === null || id === focusedVault) && !completeVaults.has(id),
        )
      ? 'Not every note is loaded, so more notes may cite these sources.'
      : filterCount > 0
        ? 'Only the notes your filters show are counted.'
        : null;

  const sidePanel = (
    <div
      id="atlas-side-panel"
      className={`w-60 shrink-0 flex-col border-r border-line bg-surface max-md:absolute max-md:inset-y-0 max-md:left-0 max-md:z-30 max-md:shadow-md ${
        panelOpen ? 'flex' : 'hidden md:flex'
      }`}
    >
      <div className="min-h-0 flex-1 overflow-y-auto">
        <SavedViews
          restored={restored !== null}
          ready={
            !!overview &&
            snapshot.pendingAsOf === undefined &&
            (!loc.note || !!selected) &&
            !read.loading
          }
          view={{
            loc: {
              vault: focusedVault,
              folder: loc.folder,
              note: selected?.note.path ?? null,
              line: selectedLine,
              // A saved view is of the map: it holds no comparison (src/timeline).
              decision: null,
              compare: null,
              source: null,
              asOf,
              live,
              ...NO_CODE,
            },
            filters,
            pins: restored?.pins ?? [],
            centre: centre ? { vault: centre.note.vault, path: centre.note.path } : null,
          }}
          categoryVaults={() => {
            const ids = new Set<string>();
            const missing = new Set(filters.categories);
            if (!missing.size) return [];
            for (const { note } of scene.notes.values()) {
              for (const c of note.categories) {
                if (filters.categories.has(c)) ids.add(note.vault);
                missing.delete(c);
              }
            }
            // A scrub or an eviction can hide all witnesses to a category.
            return missing.size ? readable : [...ids];
          }}
          onSelect={({ vault, path, ...place }) => {
            setPanelOpen(false);
            const folder = topFolder(path);
            if ((counts.get(vault) ?? 0) > MEMORY_CAP && folder) {
              setChosen({ vault, filters: { ...filters, folder } });
            }
            update({ vault, folder: folder || null, note: path, line: null, ...place });
          }}
        />
        <FindCode place={code} onOpen={openCode} />
        <RepositoryList
          repositories={repositories}
          held={graphFailed || firstRun.error !== undefined}
          open={code?.repo ?? null}
          onOpen={openRepository}
          onFocus={setFocusedRepo}
        />
        <h2 className="px-4 pt-3 pb-1 text-xs text-fg-subtle uppercase">Vaults you can read</h2>
        {/* The tree is the atlas's keyboard home; the canvas only draws its focus. */}
        <div
          onFocus={() => {
            setTreeHasFocus(true);
          }}
          onBlur={(event) => {
            if (!event.currentTarget.contains(event.relatedTarget)) setTreeHasFocus(false);
          }}
        >
          {overview ? (
            rows.length > 0 ? (
              <AtlasTree
                rows={rows}
                focusId={focusId}
                selectedKey={selectedKey}
                describe={describe}
                onFocusRow={onFocusRow}
                onToggle={onToggle}
                onLoadFolder={loadFolder}
                onOpen={(row) => {
                  if (row.note) openNote(row.vault, row.note.path);
                }}
                onPan={(dx, dy) => canvas.current?.pan(dx * 96, dy * 96)}
                focusRequest={focusRequest}
              />
            ) : (
              <p className="px-4 py-2 text-sm text-fg-muted">No vaults you can read.</p>
            )
          ) : (
            <div className="px-4">
              <LoadingState label="Loading the vaults" lines={4} />
            </div>
          )}
        </div>
        {/* What is not drawn is said, never silently left out (spec 12, 16). */}
        <div role="status">
          {overview?.cut ? (
            <p className="mx-3 my-2 rounded-md bg-warning-soft p-2 text-sm text-fg">
              The server cut the list of vaults at its size limit; some vaults are not shown.
            </p>
          ) : null}
          {notices.map(([id, v]) => (
            <p
              key={`notice:${id}`}
              className="mx-3 my-2 rounded-md bg-warning-soft p-2 text-sm text-fg"
            >
              {[
                v.partial
                  ? `${id} has ${v.total.toLocaleString()} notes; ${v.loaded.toLocaleString()} are drawn. Pick a folder in Filters to draw the rest; notes at the vault's top that are not drawn can be found with Search.`
                  : null,
                v.cut
                  ? `The server cut part of ${id} at its size limit; some of its notes are not drawn.`
                  : null,
                v.notice,
              ]
                .filter(Boolean)
                .join(' ')}
            </p>
          ))}
          {snapshot.notDrawn > 0 ? (
            <p className="mx-3 my-2 text-sm text-fg-muted">
              {snapshot.notDrawn.toLocaleString()} notes are not drawn, to keep the map fast. Focus
              a vault to draw its notes.
            </p>
          ) : null}
        </div>
        <button
          type="button"
          aria-expanded={filtersOpen}
          aria-controls="atlas-filters"
          onClick={() => {
            setFiltersOpen((o) => !o);
          }}
          className="mt-2 flex w-full items-center justify-between gap-2 border-y border-line px-4 py-2 text-sm font-semibold text-fg hover:bg-surface-2"
        >
          <span>
            Filters
            {filterCount > 0 ? (
              <span className="ml-2 text-accent tabular-nums">{filterCount}</span>
            ) : null}
          </span>
          <span aria-hidden="true" className="text-fg-subtle">
            {filtersOpen ? '−' : '+'}
          </span>
        </button>
        <div id="atlas-filters" hidden={!filtersOpen}>
          <AtlasFilters
            filters={filters}
            // One vault holds every note: hiding it, or the empty ones, shows nothing new.
            vaults={
              only !== null && filters.hiddenVaults.size === 0
                ? []
                : (overview?.vaults ?? []).map((v) => v.id)
            }
            focusedVault={focusedVault}
            folders={folders}
            categories={categories}
            onChange={onFilters}
          />
        </div>
      </div>
      <FilterSummary
        shown={shown}
        held={snapshot.held}
        total={(overview?.vaults ?? []).reduce((n, v) => n + v.notes, 0)}
        active={filterCount}
        onClear={() => {
          onFilters(NO_FILTERS);
        }}
      />
    </div>
  );

  const scrubber = (
    <Scrubber
      bar={bar}
      ticks={overview?.ticks ?? []}
      asOf={asOf}
      resolved={resolved}
      pending={snapshot.pendingAsOf !== undefined}
      error={snapshot.asOfError}
      onChange={(next) => {
        store.clearAsOfError();
        update({ asOf: next });
      }}
      onDismissError={() => {
        store.clearAsOfError();
      }}
    />
  );
  const skinControl = canChooseSkin ? (
    <label className="inline-flex items-center gap-2 text-sm text-fg-muted">
      <span className="sr-only sm:not-sr-only">Skin</span>
      <select
        aria-label="Atlas skin"
        value={skin}
        className="min-h-8 max-w-[60vw] rounded-md border border-line-control bg-surface px-2 py-1 text-sm text-fg"
        onChange={(e) => {
          const next = e.target.value === 'constellation' ? 'constellation' : 'classic';
          setSkin(next);
          writeStored(skinKey, next, 'constellation');
        }}
      >
        <option value="constellation">Constellation</option>
        <option value="classic">Classic</option>
      </select>
    </label>
  ) : null;
  if (
    sky &&
    overview &&
    !failure &&
    !notReady &&
    !missing &&
    !vaultError &&
    !snapshot.error &&
    !empty
  ) {
    return (
      <Page title="Atlas" wide actions={skinControl}>
        <AsOfBanner asOf={asOf} resolved={resolved} />
        <div ref={frameRef} data-atlas-held={snapshot.held}>
          <Constellation
            scene={scene}
            day={asOf}
            filters={filters}
            vault={focusedVault}
            extra={extraEdges}
            selected={selectedKey}
            select={select}
            open={open}
            total={overview.vaults.reduce((sum, v) => sum + v.notes, 0)}
            clear={() => setFilters(NO_FILTERS)}
            filtered={filterCount > 0}
          />
          {scrubber}
        </div>
      </Page>
    );
  }
  const page = (
    <Page
      title="Atlas"
      wide
      description={
        barsAway
          ? null
          : only === null
            ? 'Every vault you can read, as islands: notes, their relations, citations and code. Around them, every indexed repository, to explore its code.'
            : `The notes of ${only} by folder. Choose a group to see its notes and how they connect, or a repository to explore its code.`
      }
      actions={
        <div className="flex max-w-[calc(100vw-2rem)] flex-wrap items-center gap-2">
          {skinControl}
          <button
            ref={vaultButton}
            type="button"
            aria-expanded={panelOpen}
            aria-controls="atlas-side-panel"
            onClick={() => {
              setPanelOpen((o) => !o);
            }}
            className="min-h-8 rounded-md border border-line-control px-3 py-1 text-sm text-fg hover:bg-surface-2 md:hidden"
          >
            Vaults
          </button>
          <button
            ref={repositoryButton}
            type="button"
            aria-expanded={panelOpen}
            aria-controls="atlas-side-panel"
            onClick={() => {
              // Once the panel is shown, its repositories: the vaults can be a long way up.
              flushSync(() => {
                setPanelOpen(true);
              });
              document.getElementById(REPOSITORIES_ID)?.focus();
            }}
            className="min-h-8 rounded-md border border-line-control px-3 py-1 text-sm text-fg hover:bg-surface-2 md:hidden"
          >
            Repositories
          </button>
          {/* It moves the map, so it is out of reach while code covers that. */}
          <div
            {...bar}
            inert={code !== null}
            className={code !== null ? 'hidden md:invisible md:block' : ''}
          >
            <AtlasToolbar
              presentation={
                <Presentation
                  scene={scene}
                  hasNotes={shown > 0}
                  mapOpen={code === null}
                  snapshot={snapshot}
                  filters={filters}
                  focusedVault={focusedVault}
                  idleMotion={idleMotion}
                  setIdleMotion={setIdleMotion}
                  display={display}
                  setDisplay={setDisplay}
                />
              }
              zoom={view.zoom}
              filtersOpen={filtersOpen}
              filterCount={filterCount}
              neighbourhood={hood !== null}
              canFocus={selected !== null}
              onToggleFilters={() => {
                setFiltersOpen((o) => !o);
                setPanelOpen(true);
              }}
              onPan={(dx, dy) => canvas.current?.pan(dx, dy)}
              onZoom={(f) => canvas.current?.zoomBy(f)}
              onFit={() => canvas.current?.fit()}
              onNeighbourhood={toggleHood}
              {...(liveServed ? { live, onToggleLive: toggleLive } : {})}
            />
          </div>
        </div>
      }
    >
      <div
        ref={frameRef}
        style={height ? { height } : undefined}
        data-atlas-held={snapshot.held}
        className="flex min-h-[420px] flex-col overflow-hidden rounded-lg border border-line bg-surface shadow-sm"
      >
        <div {...bar}>
          <SearchBar
            state={facets.state}
            field={field}
            hidden={facets.hidden}
            onSearch={onSearch}
            onClear={null}
          />
        </div>
        <AsOfBanner asOf={asOf} resolved={resolved} />
        <div role="status" aria-label="Linked note">
          {missing && code === null && announceAt === loc ? (
            <p className="bg-warning-soft px-4 py-2 text-sm text-fg">
              {linkedNoteMessage(focusedState, linkedPath)}{' '}
              <Link
                className="font-medium underline underline-offset-2"
                to={`/inspect?${selectionAfter('', location.search, true)}`}
              >
                Open in Inspector
              </Link>
            </p>
          ) : null}
        </div>
        {restored?.missing && openedAt === location.key && !dismissed ? (
          <div className="flex items-center justify-between gap-2 bg-warning-soft px-4 py-2 text-sm">
            <p role="status">
              Some saved items could not be loaded. Showing what you can still read.
            </p>
            <Button
              variant="ghost"
              onClick={() => {
                setDismissed(true);
                if (vaultButton.current?.offsetWidth) vaultButton.current.focus();
                else document.getElementById('atlas-saved-views')?.focus();
              }}
            >
              Dismiss
            </Button>
          </div>
        ) : null}
        {firstRun.error ? (
          <div hidden={!firstRun.check}>
            <ServerError error={firstRun.error} onRetry={firstRun.reload} />
          </div>
        ) : null}
        {snapshot.error && failure === null && !firstRun.preparing ? (
          <div className="border-b border-line p-3">
            <ServerError
              error={snapshot.error}
              onRetry={() => {
                store.retry();
              }}
            />
          </div>
        ) : null}
        {vaultErrors.length > 0 && failure === null ? (
          <div className="border-b border-line p-3">
            <ServerError
              error={vaultError ?? new Error('A vault could not be loaded.')}
              onRetry={() => {
                store.retry();
              }}
            />
          </div>
        ) : null}
        <div className="atlas-stage relative flex min-h-0 flex-1">
          {sidePanel}
          <div className="relative flex min-w-0 flex-1 flex-col">
            <div
              inert={code !== null}
              className="flex min-h-0 min-w-0 flex-1 flex-col"
              data-sources=""
            >
              <div {...bar}>
                <MapBar
                  place={place}
                  onAll={
                    openGroup === null
                      ? null
                      : () => {
                          if (filters.folder !== null) onFilters({ ...filters, folder: null });
                          update({ folder: null, note: null, line: null, source: null });
                          sourcesButton.current?.focus();
                        }
                  }
                  sources={scene.vaults.size > 0 ? sources.length : null}
                  open={sourcesOpen}
                  controls="atlas-sources"
                  toggle={sourcesButton}
                  onToggle={() => {
                    if (sourcesOpen && sourceKey !== null) update({ source: null });
                    setSourcesOpen(!sourcesOpen);
                  }}
                />
              </div>
              <div className="relative min-h-0 flex-1">
                {sourcesOpen ? (
                  <SourcesPanel
                    id="atlas-sources"
                    sources={sources}
                    chosen={sourceKey}
                    asOf={asOf}
                    notice={sourceNotice}
                    onChoose={(entry) => {
                      if (!entry) {
                        update({ source: null });
                        return;
                      }
                      update({ vault: entry.vault, note: null, line: null, source: entry.path });
                    }}
                    onSelectNote={(key) => {
                      select(key);
                      canvas.current?.revealNote(key);
                    }}
                  />
                ) : null}
                <div className={`absolute inset-0 ${besideMap ? MAP_BESIDE_PANEL : ''}`}>
                  <AtlasCanvas
                    idleMotion={idleMotion && !display && code === null}
                    ref={canvas}
                    scene={scene}
                    selected={selected ? selected.key : null}
                    focusedVault={focusedVault}
                    completeVaults={completeVaults}
                    neighbourhood={citing ?? hood ?? context?.keys ?? null}
                    filters={filters}
                    asOf={asOf}
                    treeFocus={treeFocus}
                    lineMarks={lineMarks}
                    extraEdges={chosenSource ? chosenSource.citations : extraEdges}
                    openGroup={openGroup}
                    onFocusFolder={focusFolder}
                    counts={counts}
                    onSelectNote={select}
                    onOpenRepo={openRepository}
                    onPreviewRepo={setPreviewId}
                    projectMatches={bridges}
                    previewItems={preview.data?.children}
                    repoName={names.of}
                    onFocusVault={(id) => {
                      setFocusId(vaultRowId(id));
                      update({ vault: id, note: null, line: null });
                    }}
                    onFocusNote={(vault, path) => {
                      // A note not loaded yet, from a trace step: the address names it, its
                      // vault loads, and it is selected once there (one history entry).
                      const folder = path.includes('/') ? (path.split('/')[0] ?? '') : '';
                      setExpanded((open) => new Set([...open, ...pathTo(vault, folder)]));
                      setFocusId(noteRowId(noteKey(vault, path)));
                      update(
                        { vault, folder: folder || null, note: path, line: null },
                        openedForStep.current ? 'replace' : 'push',
                      );
                    }}
                    onOpenNote={open}
                    onView={onView}
                    start={kept?.camera ?? null}
                    onCamera={onCamera}
                    live={live}
                    displayOpen={display}
                  />
                </div>
                {(snapshot.status === 'loading' && !overview && failure === null) ||
                (groups === null && focusedState?.status === 'loading' && only !== null) ||
                firstRun.loading ? (
                  <div className="absolute inset-0 grid place-items-center bg-map">
                    <div className="w-72 rounded-lg border border-line bg-surface p-4 shadow-md">
                      <p className="mb-3 text-md font-medium text-fg">Loading the atlas</p>
                      <LoadingState label="Loading the atlas" />
                    </div>
                  </div>
                ) : null}
                {readyEmpty && notNew && !asking ? (
                  <NoNotes
                    // The map counts every note but the sources, and has none: what the
                    // server counts are sources, unless it left some of the map out.
                    sources={overview.cut ? undefined : repositories.notes}
                    repositories={repositories.total}
                    canWrite={session.vaults.write.length > 0}
                    pastDate={asOf !== null}
                    onNew={() => void navigate('/inspect?compose=new')}
                  />
                ) : null}
                {onboarding ? (
                  <Onboarding
                    besideMap={besideMap}
                    session={session}
                    snapshot={failure ? { ...snapshot, error: failure } : snapshot}
                    // Not while a vault with notes is being listed: they may match.
                    filteredOut={
                      filterCount > 0 &&
                      (!onMap || (scene.notes.size > 0 && shown === 0 && !listing))
                    }
                    waited={isNew}
                    firstWrite={{ write: firstWrite, late: seenWrite.late }}
                    onCheck={() => {
                      if (failure) store.retry();
                      else void store.load();
                      // The map leaves out sources; only the count tells of them.
                      // One that failed is asked for anew, once any wait it asked for is over.
                      if (!repositories.error) repositories.refresh();
                      else if (Date.now() >= countHeld.current) repositories.reload();
                    }}
                    onClearFilters={() => {
                      onFilters(NO_FILTERS);
                    }}
                    onNow={() => {
                      // Now may be the welcome page, or a question to the server first.
                      HEADING.current?.focus({ preventScroll: true });
                      update({ asOf: null });
                    }}
                    onAdd={() => void navigate('/inspect?compose=new')}
                    onFirstMemory={onFirstMemory}
                    returnFocus={HEADING}
                  />
                ) : null}
              </div>
            </div>
            {code !== null ? (
              <Mentions.Provider value={projectMatches}>
                <Suspense fallback={<p role="status">Opening source…</p>}>
                  <CodeView
                    place={code}
                    arrived={arrived}
                    pastDate={asOf !== null}
                    onOpen={openCode}
                    onClose={closeCode}
                  />
                </Suspense>
              </Mentions.Provider>
            ) : null}
          </div>
          {selected && code === null ? (
            <NotePanel
              note={selected}
              lineFocused={decision !== undefined}
              asOf={asOf}
              canWrite={canWriteVault}
              relations={relationsOf(scene, selected.key)}
              lineMarks={lineMarks}
              drift={drift}
              superseded={superseded}
              neighbourhood={hood !== null}
              onOpen={() => {
                open(selected.key);
              }}
              onNeighbourhood={toggleHood}
              onNewObservation={() => {
                void navigate(inspectorHref(selected.note.vault, selected.note.path, null, 'new'));
              }}
              onSelect={(key) => {
                select(key);
                canvas.current?.revealNote(key);
              }}
              onClose={() => {
                deselect();
              }}
            >
              <LineList
                title={selected.note.title}
                lines={shownLines}
                truncated={readData?.truncated === true}
                startOf={startOf}
                loading={read.loading}
                error={read.error}
                selected={selectedLine}
                day={lineDay}
                markDay={markDay}
                onSelect={selectLine}
                onRetry={read.reload}
              />
              <p role="status" aria-label="Line selection" aria-live="polite" className="sr-only">
                {context &&
                  (context.replaced > 0
                    ? `Decision details below. ${context.replaced} ${context.replaced === 1 ? 'replacement' : 'replacements'}.`
                    : context.later
                      ? `Decision details below. Will be replaced from ${context.later}.`
                      : 'Decision details below.')}
              </p>
              {decision && context ? (
                <DecisionFocus
                  key={`${selected.key}:${selectedLine ?? ''}`}
                  selection={decision}
                  startOf={startOf}
                  lineDay={markDay}
                  lines={shownLines}
                  asOf={asOf}
                  relations={context.relations}
                  onSelectNote={(key) => {
                    select(key);
                    canvas.current?.revealNote(key);
                  }}
                  // Graph relations can span vaults (src/mcp/api/graph.rs). Distinguish
                  // incomplete coverage here from other vaults still off screen.
                  partial={
                    !completeVaults.has(selected.note.vault)
                      ? 'vault'
                      : overview?.vaults.some((v) => v.notes > 0 && !completeVaults.has(v.id))
                        ? 'other-vaults'
                        : undefined
                  }
                  onOverview={() => {
                    setHood(null);
                    update({ note: null, line: null });
                    if (!panelOpen && vaultButton.current?.offsetWidth) vaultButton.current.focus();
                    else {
                      const branch = [
                        ...pathTo(selected.note.vault, selected.folder),
                        noteRowId(selected.key),
                      ];
                      const target = branch
                        .reverse()
                        .find((id) => rows.some((row) => row.id === id));
                      if (target) {
                        setFocusId(target);
                        setFocusRequest((n) => n + 1);
                      } else vaultButton.current?.focus();
                    }
                  }}
                />
              ) : null}
              <PathFinder
                key={selected.key}
                start={selected}
                scene={scene}
                snapshot={snapshot}
                filters={filters}
                evidence={evidence?.edges}
                checkingLine={read.loading}
                evidencePartial={
                  loc.line !== null &&
                  (!selectedLine || !evidenceData || evidenceData.more || !!evidenceData.cut)
                }
                line={selectedLine}
              />
              {evidence ? (
                <HadRead
                  items={evidence.items}
                  notes={evidence.notes}
                  more={evidenceData?.more ?? false}
                  loading={evidenceLinks.loading}
                  error={evidenceLinks.error}
                  onSelectNote={(key) => {
                    select(key);
                    canvas.current?.revealNote(key);
                  }}
                  onOpenNote={openNote}
                  onRetry={evidenceLinks.reload}
                />
              ) : null}
              <Replacements
                items={supersedes?.items ?? []}
                laterOf={(item) => replacedLaterThan(item, allLines, markDay, startOf)}
                more={replacedData?.more ?? false}
                error={replacedLinks.error}
                onSelectNote={(key) => {
                  select(key);
                  canvas.current?.revealNote(key);
                }}
                onOpenNote={openNote}
                onRetry={replacedLinks.reload}
              />
            </NotePanel>
          ) : null}
        </div>
        {scrubber}
      </div>
    </Page>
  );
  return <RepositoryNamesContext value={names}>{page}</RepositoryNamesContext>;
}
