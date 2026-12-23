// The progressive-rendering prototype (issue 423), on a page of its own: it is not part
// of the app, and the app does not import it. The benchmark builds and serves it
// (../bench.mjs); `npm run dev` does not.
//
// What it changes against the production Atlas, and nothing else:
//
// - Progressive detail: a vault is drawn from the first page of its listing, and every
//   folder has its sector and its name before any of its notes has arrived.
// - Stable layout: notes keep their places while pages arrive and when a note is
//   written (stable-layout.ts).
// - A text view that stays: vaults, folders and notes as a list beside the map, from the
//   overview on, never replaced by a spinner (TextView.tsx).
//
// The map itself is the production canvas, frame planner and painter, untouched: they
// are handed a scene built another way (scene.ts).

import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';

import type { ApiClient } from '../../../api/client';
import { Button } from '../../../components/Button';
import { AtlasCanvas, type AtlasCanvasHandle, type ViewInfo } from '../../AtlasCanvas';
import { ZOOM_STEP } from '../../camera';
import { MEMORY_CAP, sourceFor } from '../../data';
import { noteKey } from '../../layout';
import { NO_FILTERS } from '../../model';
import { ProgressiveStore } from './loader';
import { buildStableScene, type SeatMemory, type StableLoaded } from './scene';
import { capacity, stableWorld } from './stable-layout';
import { textRows, vaultStatus, waitStatus } from './text-rows';
import { TextView } from './TextView';

/** The page never asks the server again sooner than this (design spec 12). */
const MIN_POLL_MS = 1000;
/** The map draws discs from zoom 0.35 (../../lod.ts); a focused vault is shown no further out. */
const DETAIL_ZOOM = 0.36;
/** After a flight has landed the map draws a crisp frame and reports its zoom (engine.ts REST_MS). */
const LANDED_MS = 250;

declare global {
  interface Window {
    /** With `?perf`, for the benchmark: whether the map's scene holds a note, and where each note is. */
    __exographProgressive?: {
      has: (vault: string, note: string) => boolean;
      places: () => Array<[key: string, x: number, y: number, r: number]>;
    };
  }
}

function flightMs(): number {
  const value = getComputedStyle(document.documentElement)
    .getPropertyValue('--duration-slow')
    .trim();
  const ms = value.endsWith('ms') ? Number.parseFloat(value) : Number.parseFloat(value) * 1000;
  return Number.isFinite(ms) ? ms : 0;
}

const n = (value: number) => value.toLocaleString('en-US');

export interface PrototypeProps {
  api: Pick<ApiClient, 'get'>;
  /** The vaults the session reads. */
  readable: readonly string[];
  /** The vault focused at the start (`?vault=`). */
  initialVault: string | null;
  /** How often to look for changes, in seconds (`?poll=`); 0 never. */
  pollSeconds: number;
}

export function Prototype({ api, readable, initialVault, pollSeconds }: PrototypeProps) {
  const source = useMemo(() => sourceFor(api), [api]);
  const store = useMemo(() => new ProgressiveStore(source, readable), [source, readable]);
  const snapshot = useSyncExternalStore(store.subscribe, store.getSnapshot);
  const overview = snapshot.overview;
  const [focused, setFocused] = useState<string | null>(initialVault);
  const [selected, setSelected] = useState<string | null>(null);
  const [zoom, setZoom] = useState(0);
  const canvas = useRef<AtlasCanvasHandle>(null);

  useEffect(() => {
    void store.load();
    return () => {
      store.dispose();
    };
  }, [store]);
  // The focused vault is listed once the overview names it, and listed again if it was
  // dropped to make room. Not when the overview is only read again: a vault whose
  // listing failed would be tried again with every look, and it waits for the person.
  const focusedHeld = focused !== null && snapshot.vaults.has(focused);
  const focusedNamed =
    focused !== null && (overview?.vaults.some((v) => v.id === focused) ?? false);
  useEffect(() => {
    if (focused !== null && focusedNamed) store.focus(focused);
  }, [focused, focusedHeld, focusedNamed, store]);
  useEffect(() => {
    if (pollSeconds <= 0) return;
    const timer = window.setInterval(
      () => {
        void store.refresh();
      },
      Math.max(MIN_POLL_MS, pollSeconds * 1000),
    );
    return () => {
      window.clearInterval(timer);
    };
  }, [store, pollSeconds]);

  // The world changes only when a vault's count crosses a capacity step.
  const worldKey = overview
    ? JSON.stringify([overview.vaults.map((v) => [v.id, capacity(v.notes)]), overview.reefs])
    : '';
  const world = useMemo(
    () => stableWorld(overview?.vaults ?? [], overview?.reefs ?? []),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- keyed by content, not identity
    [worldKey],
  );
  const loaded = useMemo<StableLoaded[]>(
    () =>
      [...snapshot.vaults].map(([id, v]) => ({
        id,
        folders: v.folders,
        sources: v.sources,
        edges: v.edges,
        folderIndex: v.folderIndex,
      })),
    [snapshot.vaults],
  );
  // The seats the notes took, for as long as the page is open: a note that is drawn
  // stays where it is when others are written. Building a scene again from the same
  // listing gives the same seats, so the memory is safe to fill while rendering.
  const [seats] = useState<SeatMemory>(() => new Map());
  const scene = useMemo(() => buildStableScene(world, loaded, seats), [world, loaded, seats]);
  const counts = useMemo(
    () => new Map((overview?.vaults ?? []).map((v) => [v.id, v.notes])),
    [overview],
  );
  const completeVaults = useMemo(
    () =>
      new Set(
        [...snapshot.vaults]
          .filter(([, v]) => v.status === 'ready' && !v.partial && !v.cut && !v.stale)
          .map(([id]) => id),
      ),
    [snapshot.vaults],
  );
  const rows = useMemo(() => textRows(snapshot), [snapshot]);

  // The canvas frames a vault or zooms, but has no call that frames a vault at a zoom:
  // a large island fits only below the zoom that draws discs. So the vault is framed,
  // and once that flight has landed the map zooms in on its centre if it must. A
  // production change would give the engine the one call instead.
  const zoomNow = useRef(0);
  const landing = useRef(0);
  const frameForDetail = useCallback((id: string) => {
    canvas.current?.frameVault(id);
    window.clearTimeout(landing.current);
    landing.current = window.setTimeout(() => {
      const at = zoomNow.current;
      if (at > 0 && at < DETAIL_ZOOM) canvas.current?.zoomBy(DETAIL_ZOOM / at);
    }, flightMs() + LANDED_MS);
  }, []);
  useEffect(
    () => () => {
      window.clearTimeout(landing.current);
    },
    [],
  );
  // The vault the address names is framed once its island is on the map.
  const framed = useRef(false);
  const initialOnMap = initialVault !== null && world.byId.has(initialVault);
  useEffect(() => {
    if (framed.current || !initialOnMap) return;
    framed.current = true;
    frameForDetail(initialVault);
  }, [initialOnMap, initialVault, frameForDetail]);
  useEffect(() => {
    if (!new URLSearchParams(window.location.search).has('perf')) return;
    window.__exographProgressive = {
      has: (vault, note) => scene.notes.has(noteKey(vault, note)),
      places: () => [...scene.notes.values()].map((n) => [n.key, n.x, n.y, n.r]),
    };
  }, [scene]);

  const pickVault = useCallback(
    (id: string) => {
      setFocused(id);
      // Picked again after its listing failed: the effect does not run for a vault
      // that is already focused, and the store lists it only if it has nothing.
      store.focus(id);
      setSelected(null);
      frameForDetail(id);
    },
    [frameForDetail, store],
  );
  const pickNote = useCallback((key: string | null) => {
    setSelected(key);
    if (key !== null) canvas.current?.revealNote(key);
  }, []);
  const onView = useCallback((view: ViewInfo) => {
    zoomNow.current = view.zoom;
    setZoom(view.zoom);
  }, []);

  const focusedState = focused === null ? undefined : snapshot.vaults.get(focused);
  const total = (overview?.vaults ?? []).reduce((sum, v) => sum + v.notes, 0);

  return (
    <div
      className="flex h-screen flex-col bg-bg text-fg"
      data-progressive-held={snapshot.held}
      data-progressive-state={
        focusedState ? (focusedState.stale ? 'stale' : focusedState.status) : 'none'
      }
      data-progressive-pages={focusedState?.pages ?? 0}
      data-progressive-restarts={focusedState?.restarts ?? 0}
    >
      <header className="flex flex-wrap items-center gap-3 border-b border-line bg-surface px-4 py-2">
        <h1 className="text-lg text-fg">Atlas prototype: progressive detail</h1>
        <p className="text-sm text-fg-muted">
          Not the product. Issue 423 compares it with the Atlas on the same root.
        </p>
        <div className="ml-auto flex items-center gap-2">
          <span className="text-sm text-fg-muted tabular-nums">{Math.round(zoom * 100)}%</span>
          <Button onClick={() => canvas.current?.zoomBy(1 / ZOOM_STEP)}>Zoom out</Button>
          <Button onClick={() => canvas.current?.zoomBy(ZOOM_STEP)}>Zoom in</Button>
          <Button onClick={() => canvas.current?.fit()}>Fit</Button>
          <Button
            onClick={() => {
              void store.refresh(true);
            }}
          >
            Check for changes
          </Button>
        </div>
      </header>
      <p role="status" className="border-b border-line bg-surface px-4 py-2 text-sm text-fg">
        {snapshot.error
          ? overview
            ? `Looking for changes failed, so what is shown may be out of date: ${snapshot.error.message}`
            : `The vaults could not be listed: ${snapshot.error.message}`
          : !overview
            ? 'Listing the vaults you can read.'
            : focused === null
              ? `${n(snapshot.held)} of ${n(total)} notes shown. Pick a vault in the list to show its notes.`
              : vaultStatus(focused, focusedState, MEMORY_CAP)}
        {snapshot.waitUntil !== null ? ` ${waitStatus(snapshot.waitUntil)}` : ''}
      </p>
      <div className="flex min-h-0 flex-1">
        <div className="flex w-96 shrink-0 flex-col border-r border-line bg-surface">
          {overview ? (
            <TextView
              rows={rows}
              selectedKey={selected}
              focusedVault={focused}
              onPickVault={pickVault}
              onPickNote={pickNote}
            />
          ) : (
            <p className="px-4 py-2 text-sm text-fg-muted">
              {snapshot.error ? 'No list yet.' : 'The list follows the first answer.'}
            </p>
          )}
        </div>
        <div className="relative min-w-0 flex-1">
          <AtlasCanvas
            ref={canvas}
            scene={scene}
            selected={selected !== null && scene.notes.has(selected) ? selected : null}
            focusedVault={focused !== null && world.byId.has(focused) ? focused : null}
            completeVaults={completeVaults}
            neighbourhood={null}
            filters={NO_FILTERS}
            asOf={null}
            treeFocus={null}
            lineMarks={null}
            extraEdges={[]}
            counts={counts}
            onSelectNote={pickNote}
            onFocusVault={pickVault}
            onFocusNote={(vault) => {
              pickVault(vault);
            }}
            onOpenNote={pickNote}
            onView={onView}
          />
        </div>
      </div>
    </div>
  );
}
