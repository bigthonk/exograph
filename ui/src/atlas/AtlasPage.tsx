// The Brain Atlas (design spec 8.1, 13.1, 13.2, 13.13): the caller's readable memory as
// a map, the accessible tree "Vaults you can read", filters, the time-travel scrubber,
// and the selected note beside the map. State that is part of the view (vault, note,
// as_of) lives in the address, so Back restores it.

import { lazy, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Link, NavigationType, useLocation, useNavigate, useNavigationType } from 'react-router';

import type { ApiError } from '../api/client';
import { useToolQuery } from '../api/hooks';
import { selectionAfter } from '../app/selection';
import { useApi, useReadySession } from '../app/session-context';
import { Button } from '../components/Button';
import { Page } from '../components/Page';
import { ServerError } from '../components/RetryLater';
import { EmptyState, LoadingState } from '../components/states';
import { useKeyboard } from '../keyboard/context';
import { useCharacterKeys } from '../keyboard/useCharacterKeys';
import { holdsOn, rawLine, replacedCount } from '../provenance';
import { OpenView, SavedViews } from '../saved-views/SavedViews';
import type { Restored } from '../saved-views/reference';
import { useFirstRun } from '../welcome/useFirstRun';
import { Welcome } from '../welcome/Welcome';
import type { NoteLoc } from '../api/generated';
import { AtlasCanvas, type AtlasCanvasHandle, type ViewInfo } from './AtlasCanvas';
import { AtlasFilters, FilterSummary } from './AtlasFilters';
import { AtlasToolbar } from './AtlasToolbar';
import { AtlasTree } from './AtlasTree';
import { ZOOM_STEP } from './camera';
import { CodeView } from './code/CodeView';
import { FindCode } from './code/FindCode';
import { NO_CODE, parentOf, placeOf, type CodePlace } from './code/place';
import { reefsOf, useRepositories } from './code/repositories';
import { REPOSITORIES_ID, RepositoryList } from './code/RepositoryList';
import { MEMORY_CAP, sourceFor, useAtlasStore, type VaultState } from './data';
import { asOfDay } from './day';
import { DecisionFocus } from './DecisionFocus';
import { noteKey } from './layout';
import { evidenceOf, supersedesAt } from './links';
import { NotePanel } from './NotePanel';
import { HadRead, LineList, Replacements } from './NoteLines';
import { lineMarksFromRead } from './marks';
import {
  activeFilterCount,
  buildScene,
  buildWorld,
  edgeValidOn,
  folderSiblings,
  neighbourhood as neighbourhoodOf,
  NO_FILTERS,
  passes,
  passesNote,
  topFolder,
  relationsOf,
  type Filters,
  type LoadedVault,
} from './model';
import { liveBackendServed } from '../live/source';
import { COMPARE_OPEN } from '../timeline';
import { isTraceStepState } from './live/pulse';
import { useMemoryRefresh } from '../live/useMemoryRefresh';
import { useLiveFiring } from './live/useLiveFiring';
import { AsOfBanner, Scrubber } from './Scrubber';
import { folderRowId, noteRowId, pathTo, treeRows, vaultRowId, type TreeRow } from './tree';
import { atlasSearch, inspectorHref, readAtlasLocation, type AtlasLocation } from './url';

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

/** Keeps a box as tall as the window allows below its top, less the view's padding. */
function useFillHeight(hidden: boolean) {
  const ref = useRef<HTMLDivElement>(null);
  const [height, setHeight] = useState<number | null>(null);
  useLayoutEffect(() => {
    if (hidden) return;
    const measure = () => {
      const el = ref.current;
      if (!el) return;
      const top = el.getBoundingClientRect().top + (el.closest('main')?.scrollTop ?? 0);
      const padding = window.innerWidth >= 768 ? 24 : 16;
      setHeight(Math.max(420, Math.floor(window.innerHeight - top - padding)));
    };
    measure();
    window.addEventListener('resize', measure);
    return () => {
      window.removeEventListener('resize', measure);
    };
  }, [hidden]);
  return { ref, height };
}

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
  return <LiveAtlas restored={restored} />;
}

/** How long a failure asks to be left alone, longest last; 0 when it does not. */
function waitOf(error: ApiError | null): number {
  return error && (error.status === 429 || error.status === 503) ? 1 + (error.retryAfter ?? 0) : 0;
}

/**
 * Said when the caller can read no note. It leaves the map in sight and in reach, for the
 * repositories around the vaults.
 */
function NoNotes({
  repositories,
  canWrite,
  pastDate,
  onNew,
}: {
  repositories: number;
  canWrite: boolean;
  pastDate: boolean;
  onNew: () => void;
}) {
  return (
    <div className="pointer-events-none absolute inset-x-0 bottom-4 grid place-items-center px-4">
      <div className="pointer-events-auto flex max-w-[640px] flex-wrap items-center gap-4 rounded-lg border border-line bg-surface p-4 shadow-md">
        <div className="min-w-0 flex-1 basis-60">
          <h2 className="text-md font-medium text-fg">No notes you can read yet.</h2>
          <p className="mt-1 text-sm text-fg-muted">
            {pastDate ? (
              <span id="atlas-new-note-reason">
                Writes are off while the map shows a past date.
              </span>
            ) : (
              'Notes you write, and notes agents write for you, appear here as discs on their vault.'
            )}
            {repositories > 0 ? ' Choose a repository to explore its code.' : ''}
          </p>
        </div>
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

function LiveAtlas({ restored }: { restored: Restored | null }) {
  const session = useReadySession();
  const api = useApi();
  const navigate = useNavigate();
  const location = useLocation();
  const [openedAt] = useState(restored ? location.key : null);
  const [dismissed, setDismissed] = useState(false);
  const navigationType = useNavigationType();
  const loc = useMemo(
    () => readAtlasLocation(new URLSearchParams(location.search)),
    [location.search],
  );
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
  const source = useMemo(() => sourceFor(api), [api]);
  const { store, snapshot } = useAtlasStore(source, readable, loc.asOf);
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
  const worldKey = overview ? JSON.stringify([overview.vaults, reefs]) : '';
  const world = useMemo(
    () => buildWorld(overview?.vaults ?? [], overview ? reefs : []),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- keyed by content, not identity
    [worldKey],
  );
  const loaded = useMemo<LoadedVault[]>(
    () =>
      [...snapshot.vaults.entries()]
        // A vault is drawn once its listing is in, so its notes take their places once
        // and keep them (spec 8.1); the tree lists them as they come.
        .filter(([, v]) => v.loaded > 0 && v.status !== 'loading')
        .map(([id, v]) => ({ id, folders: v.folders, sources: v.sources, edges: v.edges })),
    [snapshot.vaults],
  );
  const scene = useMemo(() => buildScene(world, loaded), [world, loaded]);
  const counts = useMemo(
    () => new Map((overview?.vaults ?? []).map((v) => [v.id, v.notes])),
    [overview],
  );

  const focusedVault = loc.vault !== null && world.byId.has(loc.vault) ? loc.vault : null;
  const selectedKey = loc.vault !== null && loc.note !== null ? noteKey(loc.vault, loc.note) : null;
  const selected = selectedKey ? (scene.notes.get(selectedKey) ?? null) : null;

  // A folder filter belongs to the vault it was chosen in: focusing another lets it go.
  const [chosen, setChosen] = useState<{ filters: Filters; vault: string | null }>({
    filters: restored?.filters ?? NO_FILTERS,
    vault: restored?.loc.vault ?? null,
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
    loc.vault ? new Set(pathTo(loc.vault, loc.folder ?? '')) : new Set(),
  );
  const [focusId, setFocusId] = useState<string | null>(() =>
    loc.vault && loc.folder ? folderRowId(loc.vault, loc.folder) : null,
  );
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
  const [arrived, setArrived] = useState(code !== null);
  if (arrived && code === null) setArrived(false);
  const [focusedRepo, setFocusedRepo] = useState<string | null>(null);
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
  useEffect(() => {
    if (!focusedVault) return;
    // Follow the committed address. A pin can target an already loaded
    // whole-vault listing that stopped short of the requested folder.
    if (focusedListing == null && filters.folder && (counts.get(focusedVault) ?? 0) > MEMORY_CAP)
      store.loadFolder(focusedVault, filters.folder, keep);
    else store.ensureVault(focusedVault, keep);
  }, [focusedVault, focusedListing, filters.folder, counts, store, keep]);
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
      const wanted = id === focusedVault && filters.folder ? filters.folder : null;
      if (state.folder !== wanted) store.loadFolder(id, wanted, keep);
    }
  }, [snapshot.vaults, focusedVault, filters.folder, store, keep]);

  // A note named in the address: expand its branch and bring it into view once loaded.
  const revealed = useRef<string | null>(null);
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

  const framed = useRef(false);
  useEffect(() => {
    if (!framed.current && focus?.set === null && hood) {
      framed.current = true;
      canvas.current?.frameNotes(hood);
    }
  }, [focus, hood]);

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
      if (focus !== null && hood !== null && selectedKey !== null)
        setFocus({ key: selectedKey, set: hood });
      update({ note: null, line: null }, how);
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
        { vault: note.note.vault, folder: note.folder || null, note: note.note.path, line: null },
        how,
      );
    },
    [scene, update, deselect],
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
  // While on, events paint on the map. Until M4's routes are served, Live is hidden.
  const liveServed = liveBackendServed();
  const live = liveServed && loc.live;
  useLiveFiring(live, api);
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
      const folder = row.kind === 'vault' ? null : (row.folder ?? null) || null;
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
    [update, scene],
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
  // When each line of the note starts to hold, so a line seen on a past day is marked
  // replaced only once its replacement had started (as the inspector marks it).
  const startOf = useMemo(() => {
    const starts = new Map<string, string>();
    for (const line of readData?.lines ?? []) {
      if (line.loc.line_id && line.valid)
        starts.set(`${line.loc.vault}\n${line.loc.note}\n${line.loc.line_id}`, line.valid.from);
    }
    return (loc: NoteLoc) => starts.get(`${loc.vault}\n${loc.note}\n${loc.line_id ?? ''}`);
  }, [readData]);
  const shownLines = useMemo(
    () =>
      readData ? (readLines ?? []).map((line) => ({ line, raw: rawLine(readData, line) })) : [],
    [readData, readLines],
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
    const replaced = replacedCount(decision.line, lineDay ?? undefined, {
      raw: decision.raw,
      startOf,
    });
    return { relations, keys, replaced };
  }, [decision, selected, scene, asOf, filters, focusedVault, extraEdges, lineDay, startOf]);
  const lineMarks = useMemo(() => {
    if (!selected || view.lod !== 3) return null;
    if (!readLines || !readData) return null;
    // Struck through only when replaced on the day shown, as the list marks it.
    return lineMarksFromRead(
      readLines,
      (line) =>
        replacedCount(line, lineDay ?? undefined, { raw: rawLine(readData, line), startOf }) > 0,
    );
  }, [selected, view.lod, readLines, readData, lineDay, startOf]);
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
    return row ? { kind: 'vault' as const, id: row.vault } : null;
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
  const firstRun = useFirstRun(
    store,
    snapshot,
    openedAt !== location.key && !location.search && filterCount === 0,
    readyEmpty,
  );
  // First asked for after the vaults, or without them when the graph failed, and not while
  // the first run asks the same question: a server that wants time, or cannot answer, is
  // told of once and asked once.
  const graphFailed = overview === null && snapshot.status === 'error';
  const mayAsk =
    (overview !== null || (graphFailed && waitOf(snapshot.error) === 0)) &&
    !firstRun.show &&
    firstRun.settled;
  if (mayAsk && !codeReady) setCodeReady(true);
  const { ref: frameRef, height } = useFillHeight(firstRun.show);
  if (firstRun.show) return <Welcome onOpenAtlas={firstRun.openAtlas} />;
  // A refusal that asks for time is shown before any other failure, the longest wait
  // first: Try again on it is never offered while the store would still hold back.
  const vaultError = vaultErrors
    .map(([, v]) => v.error)
    .reduce<ApiError | null>((shown, e) => (waitOf(e) > waitOf(shown) ? e : (shown ?? e)), null);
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
    store.loadFolder(row.vault, row.folder, [...keep, row.vault]);
    setChosen({ filters: { ...filters, folder: row.folder }, vault: row.vault });
  };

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
          onSelect={({ vault, path }) => {
            setPanelOpen(false);
            const folder = topFolder(path);
            if ((counts.get(vault) ?? 0) > MEMORY_CAP && folder) {
              setChosen({ vault, filters: { ...filters, folder } });
            }
            update({ vault, folder: folder || null, note: path, line: null });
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
            vaults={(overview?.vaults ?? []).map((v) => v.id)}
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

  return (
    <Page
      title="Atlas"
      wide
      description="Every vault you can read, as islands: notes as discs, with their relations, citations and code anchors. Around them, every indexed repository, to explore its code."
      actions={
        <div className="flex items-center gap-2">
          <button
            ref={vaultButton}
            type="button"
            aria-expanded={panelOpen}
            aria-controls="atlas-side-panel"
            onClick={() => {
              setPanelOpen((o) => !o);
            }}
            className="h-8 rounded-md border border-line-control px-3 text-sm text-fg hover:bg-surface-2 md:hidden"
          >
            Vaults
          </button>
          <button
            ref={repositoryButton}
            type="button"
            aria-expanded={panelOpen}
            aria-controls="atlas-side-panel"
            onClick={() => {
              setPanelOpen(true);
              // Once the panel is shown, its repositories: the vaults can be a long way up.
              requestAnimationFrame(() => {
                document.getElementById(REPOSITORIES_ID)?.focus();
              });
            }}
            className="h-8 rounded-md border border-line-control px-3 text-sm text-fg hover:bg-surface-2 md:hidden"
          >
            Repositories
          </button>
          {/* It moves the map, so it is out of reach while code covers that. */}
          <div inert={code !== null} className={code !== null ? 'invisible' : ''}>
            <AtlasToolbar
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
        {snapshot.error && !firstRun.preparing ? (
          <div className="border-b border-line p-3">
            <ServerError
              error={snapshot.error}
              onRetry={() => {
                store.retry();
              }}
            />
          </div>
        ) : null}
        {vaultErrors.length > 0 ? (
          <div className="border-b border-line p-3">
            <ServerError
              error={vaultError ?? new Error('A vault could not be loaded.')}
              onRetry={() => {
                store.retry();
              }}
            />
          </div>
        ) : null}
        <div className="relative flex min-h-0 flex-1">
          {sidePanel}
          <div className="relative min-w-0 flex-1">
            <div inert={code !== null}>
              <AtlasCanvas
                ref={canvas}
                scene={scene}
                selected={selected ? selected.key : null}
                focusedVault={focusedVault}
                completeVaults={completeVaults}
                neighbourhood={hood ?? context?.keys ?? null}
                filters={filters}
                asOf={asOf}
                treeFocus={treeFocus}
                lineMarks={lineMarks}
                extraEdges={extraEdges}
                counts={counts}
                onSelectNote={select}
                onOpenRepo={openRepository}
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
              />
              {(snapshot.status === 'loading' && !overview) || firstRun.loading ? (
                <div className="absolute inset-0 grid place-items-center bg-sea">
                  <div className="w-72 rounded-lg border border-line bg-surface p-4 shadow-md">
                    <p className="mb-3 text-md font-medium text-fg">Loading the atlas</p>
                    <LoadingState label="Loading the atlas" />
                  </div>
                </div>
              ) : null}
              {readyEmpty && !(firstRun.check && firstRun.error) && !firstRun.loading ? (
                <NoNotes
                  repositories={repositories.total}
                  canWrite={session.vaults.write.length > 0}
                  pastDate={asOf !== null}
                  onNew={() => void navigate('/inspect?compose=new')}
                />
              ) : null}
              {!empty && filterCount > 0 && snapshot.held > 0 && shown === 0 && !listing ? (
                <div className="pointer-events-none absolute inset-x-0 top-6 grid place-items-center">
                  <div className="pointer-events-auto rounded-lg border border-line bg-surface shadow-md">
                    <EmptyState
                      title="No notes match these filters."
                      action={
                        <Button
                          onClick={() => {
                            onFilters(NO_FILTERS);
                          }}
                        >
                          Clear filters
                        </Button>
                      }
                    />
                  </div>
                </div>
              ) : null}
            </div>
            {code !== null ? (
              <CodeView
                place={code}
                arrived={arrived}
                pastDate={asOf !== null}
                onOpen={openCode}
                onClose={closeCode}
              />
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
                onSelect={selectLine}
                onRetry={read.reload}
              />
              <p role="status" aria-label="Line selection" aria-live="polite" className="sr-only">
                {context &&
                  (context.replaced > 0
                    ? `Decision details below. ${context.replaced} ${context.replaced === 1 ? 'replacement' : 'replacements'}.`
                    : 'Decision details below.')}
              </p>
              {decision && context ? (
                <DecisionFocus
                  key={`${selected.key}:${selectedLine ?? ''}`}
                  selection={decision}
                  startOf={startOf}
                  lineDay={lineDay}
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
        <Scrubber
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
      </div>
    </Page>
  );
}
