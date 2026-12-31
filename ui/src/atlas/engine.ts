// The atlas engine: the camera, the frame loop, pointer, wheel and pinch, and live
// pulses, outside React, so moving the camera re-renders nothing. AtlasCanvas creates
// one per canvas and hands it the page's latest inputs.

import {
  FIT_MARGIN,
  fitBounds,
  interpolate,
  isOnScreen,
  panBy,
  screenToWorld,
  worldToScreen,
  zoomAt,
  ZOOM_STEP,
  type Camera,
  type Viewport,
} from './camera';
import { subscribeLiveDiscard, subscribeLiveEvents } from '../live/bus';
import { additions, drawGrowth, type Additions, type Growth } from './growth';
import { subscribeAtlas, type AtlasPulse, type FiringPlace } from './firing';
import { noteKey, type VaultKind, type ShelfCell } from './layout';
import { lodFor, outsideBounds, planFrame, type Lod } from './lod';
import {
  boundsOf,
  hitGroup,
  hitIsland,
  hitNote,
  hitReef,
  passes,
  type Filters,
  type Scene,
  type SceneEdge,
} from './model';
import {
  drawFrame,
  readPalette,
  type LineMark,
  type LivePulse,
  type MapFocus,
  type Palette,
} from './render';
import { subscribeTextScale } from './textScale';

export interface ViewInfo {
  zoom: number;
  lod: Lod;
  visibleVaults: readonly string[];
}

export interface EngineInputs {
  scene: Scene;
  selected: string | null;
  focusedVault: string | null;
  /**
   * The vaults whose listing is whole: ready, not limited to a folder, not cut and not
   * past the memory cap. A note one of them lacks is not on its way.
   */
  completeVaults: ReadonlySet<string>;
  neighbourhood: ReadonlySet<string> | null;
  filters: Filters;
  asOf: string | null;
  treeFocus: MapFocus | null;
  lineMarks: readonly LineMark[] | null;
  /** The selection's supersedes and evidence edges, from `links`, or a source's citations. */
  extraEdges: readonly SceneEdge[];
  /** The group in view, when one vault alone holds notes: its notes show at any zoom. */
  openGroup?: string | null;
  counts: ReadonlyMap<string, number>;
  onSelectNote: (key: string | null) => void;
  onFocusVault: (id: string) => void;
  /** A repository was pressed: its code opens. */
  onPreviewRepo?: (id: string) => void;
  traceOnly?: boolean;
  projectMatches?: import('./code/mentions').ProjectMatches | null | undefined;
  previewItems?: readonly import('../api/generated').MapChild[] | undefined;
  onOpenRepo?: (id: string) => void;
  /** What the map calls a repository, by its id. */
  repoName?: (id: string) => string;
  onFocusFolder?: (vault: string, folder: string) => void;
  /** Names a note in the address that the map has not loaded, so its vault loads. */
  onFocusNote: (vault: string, path: string) => void;
  onOpenNote: (key: string) => void;
  onView: (view: ViewInfo) => void;
  /**
   * While Live is on: hears what growth is about to draw, and answers which of the links
   * Live has drawn already, so that none is drawn twice.
   */
  onGrowth?: (changes: Additions) => ReadonlySet<SceneEdge>;
  /** Where to start, in place of a first fit: the overview a search took the place of. */
  start?: Camera | null;
  /** Each place the camera is sent to, once someone or something has moved it. */
  onCamera?: (camera: Camera) => void;
}

/** How long a focus request waits for its note to load. */
const PENDING_FOCUS_MS = 10_000;
/** A crisp frame is reused, moved and scaled, for at most this long while moving (spec 8.1). */
const REUSE_MS = 200;
/** After this long at rest, a crisp frame is always drawn. */
const REST_MS = 130;
/** A crisp frame slower than this is worth reusing while the camera moves. */
const SLOW_FRAME_MS = 8;
const PULSES_PER_SECOND = 3;
const STILL_PULSE_MS = 2000;

/** Whether the world has a place for the first view to frame. */
function somethingDrawn({ world }: Scene): boolean {
  return world.islands.length > 0 || world.reefs.length > 0;
}

function readDuration(name: string): number {
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  if (!value) return 0;
  const ms = value.endsWith('ms') ? Number.parseFloat(value) : Number.parseFloat(value) * 1000;
  return Number.isFinite(ms) ? ms : 0;
}

/** Frame times kept for the performance script (`?perf` on the atlas URL). */
export interface PerfStats {
  /** Every frame's cost in ms, reused or crisp. */
  frames: number[];
  /** Crisp frames' cost in ms. */
  crisp: number[];
  /** When each frame finished (performance.now()), as `frames`. */
  ends: number[];
  /** When the page handed over new inputs (data, date, selection, …), in order. */
  updates: number[];
  /** For each frame, as `frames`, how many updates had been handed over when it drew. */
  drawn: number[];
}

declare global {
  interface Window {
    __exographAtlasPerf?: PerfStats;
  }
}

export class AtlasEngine {
  private inputs: EngineInputs;
  private camera: Camera = { x: 0, y: 0, zoom: 0.3 };
  private viewport: Viewport = { width: 0, height: 0 };
  private fitted = false;
  /**
   * Whether the view is still the first fit, which nobody has moved or chosen anything
   * in. The page around the canvas can settle after the map has arrived, so until then
   * a new size is fitted again.
   */
  private untouched = true;
  private hovered: string | null = null;
  private traceStarted = -Infinity;
  private inkGroup: string | null = null;
  private hoveredRepo: string | null = null;
  /** The discs of the last frame, when some notes have none (groups): only those are hit. */
  private drawn: ReadonlySet<string> | null = null;
  private frame = 0;
  private palette: Palette | null = null;
  private flight: { from: Camera; to: Camera; start: number; duration: number } | null = null;
  private lastMove = 0;
  private snapshot: {
    canvas: HTMLCanvasElement | null;
    copied: boolean;
    camera: Camera;
    at: number;
  } | null = null;
  private growth: Growth | null = null;
  private writers = new Map<string, { actor: string; time: number }>();
  private restTimer = 0;
  private pulses: Array<{ pulse: LivePulse; start: number; duration: number }> = [];
  /**
   * A note the address now names but the map has not loaded: framed when it arrives,
   * unless the person moves first.
   */
  private pendingFrame: { key: string; until: number; named: boolean } | null = null;
  private readonly pulseLog = new Map<string, number[]>();
  private lastView = { lod: -1, zoom: 0, vaults: '' };
  private readonly cleanups: Array<() => void> = [];

  constructor(
    private readonly canvas: HTMLCanvasElement,
    private readonly box: HTMLElement,
    inputs: EngineInputs,
  ) {
    this.inputs = inputs;
    if (inputs.start) {
      this.camera = inputs.start;
      this.fitted = true;
      this.untouched = false;
    }
    if (new URLSearchParams(window.location.search).has('perf')) {
      window.__exographAtlasPerf = { frames: [], crisp: [], ends: [], updates: [], drawn: [] };
    }
    this.cleanups.push(
      subscribeTextScale(() => {
        this.palette = null;
        this.snapshot = null;
        this.schedule();
      }),
    );
    this.resize();
    if (typeof ResizeObserver !== 'undefined') {
      const observer = new ResizeObserver(() => {
        this.resize();
      });
      observer.observe(box);
      this.cleanups.push(() => {
        observer.disconnect();
      });
    }
    // The theme: re-read the tokens when <html> changes theme or motion.
    const themes = new MutationObserver(() => {
      this.palette = null;
      this.snapshot = null;
      this.schedule();
    });
    themes.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['data-theme', 'data-motion'],
    });
    this.cleanups.push(() => {
      themes.disconnect();
    });
    this.cleanups.push(
      subscribeAtlas((signal) => {
        if (signal.type === 'pulse') this.fire(signal.pulse);
        else if (signal.type === 'fit') this.fit();
        else this.focusPlaces(signal.places);
      }),
    );
    this.cleanups.push(
      subscribeLiveEvents((event, meta) => {
        if (meta.replayed || !event.write || !event.ok) return;
        const actor = event.chain?.at(-1);
        if (!actor) return;
        const time = performance.now();
        for (const [k, v] of this.writers) if (time - v.time > 20000) this.writers.delete(k);
        this.writers.set(noteKey(event.write.vault, event.write.note), { actor, time });
      }),
    );
    // Who wrote is known from the trace alone. Once the trace lets go of its calls, no
    // growth names an actor from them: not one to come, and not the one being drawn.
    this.cleanups.push(
      subscribeLiveDiscard(() => {
        this.writers.clear();
        if (!this.growth?.author) return;
        const unsigned = { ...this.growth };
        delete unsigned.author;
        this.growth = unsigned;
        // A slow frame may have been kept with the label in it.
        this.snapshot = null;
        this.schedule();
      }),
    );
    this.listen();
  }

  dispose() {
    cancelAnimationFrame(this.frame);
    clearTimeout(this.restTimer);
    this.frame = 0;
    for (const cleanup of this.cleanups) cleanup();
    this.cleanups.length = 0;
  }

  /** The page's latest inputs; the next frame draws them. */
  update(inputs: EngineInputs) {
    window.__exographAtlasPerf?.updates.push(performance.now());
    if (
      inputs.asOf !== this.inputs.asOf ||
      inputs.focusedVault !== this.inputs.focusedVault ||
      inputs.filters !== this.inputs.filters
    ) {
      this.growth = null;
    } else if (inputs.scene !== this.inputs.scene) {
      const changes = additions(this.inputs, inputs);
      if (changes.notes.length || changes.edges.length) {
        const start = performance.now();
        const keys = new Set([
          ...changes.notes.map((n) => n.key),
          ...changes.edges.map((e) => e.from.key),
        ]);
        const actors = new Set(
          [...keys].map((key) => {
            const w = this.writers.get(key);
            this.writers.delete(key);
            return w && start - w.time < 20000 ? w.actor : undefined;
          }),
        );
        const author = actors.size === 1 ? [...actors][0] : undefined;
        const told = inputs.onGrowth?.(changes);
        this.growth = { ...changes, start, told, ...(author ? { author } : {}) };
      }
    }
    const before = this.inputs.scene.world;
    this.inputs = inputs;
    // The groups come with the vault's listing, after its count, and the repositories can
    // come after both: a view nobody has moved is fitted again.
    const grown = inputs.scene.world !== before && this.firstFit();
    if ((!this.fitted || grown) && this.viewport.width > 0 && somethingDrawn(inputs.scene)) {
      this.fitted = true;
      this.camera = fitBounds(inputs.scene.world.bounds, this.viewport);
    }
    this.snapshot = null;
    const pending = this.pendingFrame;
    if (pending) {
      // The address names the note a render or two after it was asked for. Once it has,
      // another note or none (Back, a click elsewhere) means the person moved on.
      if (inputs.selected === pending.key) pending.named = true;
      const moved = pending.named && inputs.selected !== pending.key;
      if (moved || performance.now() > pending.until) this.pendingFrame = null;
      else if (inputs.scene.notes.has(pending.key)) {
        this.pendingFrame = null;
        this.frameNotes([pending.key]);
      }
    }
    this.schedule();
  }

  /** Whether the view is still the first fit, with nothing chosen in it. */
  private firstFit(): boolean {
    return this.untouched && this.inputs.selected === null;
  }

  private remembered: Camera | null = null;
  rememberView() {
    this.flight = null;
    this.hovered = null;
    this.hoveredRepo = null;
    this.remembered = { ...this.camera };
  }
  project({ x, y }: { x: number; y: number }) {
    return worldToScreen(this.remembered ?? this.camera, this.viewport, x, y);
  }
  restoreView() {
    if (this.remembered) this.setCamera(this.remembered);
    this.remembered = null;
  }
  get zoom(): number {
    return this.camera.zoom;
  }

  // ---- camera ----

  private schedule() {
    if (this.frame === 0) {
      this.frame = requestAnimationFrame((now) => {
        this.tick(now);
      });
    }
  }

  private setCamera(next: Camera, animate = false) {
    this.untouched = false;
    this.inputs.onCamera?.(next);
    const duration = animate ? readDuration('--duration-slow') : 0;
    const now = performance.now();
    if (duration > 0) {
      this.flight = { from: { ...this.camera }, to: next, start: now, duration };
    } else {
      this.flight = null;
      this.camera = next;
    }
    this.lastMove = now;
    this.schedule();
  }

  fit() {
    this.pendingFrame = null;
    this.setCamera(fitBounds(this.inputs.scene.world.bounds, this.viewport), true);
  }

  zoomBy(factor: number) {
    this.pendingFrame = null;
    this.setCamera(zoomAt(this.camera, this.viewport, factor), true);
  }

  pan(dx: number, dy: number) {
    this.pendingFrame = null;
    this.setCamera(panBy(this.camera, dx, dy), true);
  }

  /** Brings a note into view, zooming in enough to draw discs if needed. */
  revealNote(key: string) {
    this.untouched = false;
    const note = this.inputs.scene.notes.get(key);
    if (!note) return;
    if (this.camera.zoom < 0.5) this.setCamera({ x: note.x, y: note.y, zoom: 0.8 }, true);
    else if (!isOnScreen(this.camera, this.viewport, note.x, note.y, 48)) {
      this.setCamera({ x: note.x, y: note.y, zoom: this.camera.zoom }, true);
    } else this.schedule();
  }

  /** Brings an island into view. */
  revealVault(id: string) {
    this.untouched = false;
    const island = this.inputs.scene.world.byId.get(id);
    if (!island) return;
    if (!isOnScreen(this.camera, this.viewport, island.cx, island.cy, 32)) {
      this.setCamera({ x: island.cx, y: island.cy, zoom: this.camera.zoom }, true);
    } else this.schedule();
  }

  /** Frames a set of notes: neighbourhood focus. */
  frameNotes(keys: Iterable<string>) {
    const notes = [...keys].flatMap((k) => {
      const n = this.inputs.scene.notes.get(k);
      return n ? [n] : [];
    });
    const bounds = boundsOf(notes);
    if (bounds) this.setCamera(fitBounds(bounds, this.viewport, 48, 2), true);
  }

  /**
   * Makes a set of notes, and the source they cite, visible beside a panel that covers
   * part of the map (`inset`, in CSS pixels). The map stays where it is when they all are.
   */
  showNotes(
    keys: Iterable<string>,
    cell: ShelfCell | null,
    inset: { left: number; bottom: number },
  ) {
    const notes = [...keys].flatMap((k) => this.inputs.scene.notes.get(k) ?? []);
    const bounds = boundsOf(notes);
    if (!bounds) return;
    if (cell) {
      bounds.minX = Math.min(bounds.minX, cell.x);
      bounds.maxX = Math.max(bounds.maxX, cell.x + cell.w);
      bounds.minY = Math.min(bounds.minY, cell.y);
      bounds.maxY = Math.max(bounds.maxY, cell.y + cell.h);
    }
    const { width, height } = this.viewport;
    const from = worldToScreen(this.camera, this.viewport, bounds.minX, bounds.minY);
    const to = worldToScreen(this.camera, this.viewport, bounds.maxX, bounds.maxY);
    if (
      from.x >= inset.left + 16 &&
      from.y >= 16 &&
      to.x <= width - 16 &&
      to.y <= height - inset.bottom - 32
    )
      return;
    const room = {
      width: Math.max(1, width - inset.left),
      height: Math.max(1, height - inset.bottom),
    };
    const { x, y, zoom } = fitBounds(bounds, room, 64, 1.2);
    this.pendingFrame = null;
    this.setCamera({ x: x - inset.left / 2 / zoom, y: y + inset.bottom / 2 / zoom, zoom }, true);
  }

  /** Frames one island. */
  frameVault(id: string) {
    const island = this.inputs.scene.world.byId.get(id);
    if (!island) return;
    const r = island.r;
    this.setCamera(
      fitBounds(
        { minX: island.cx - r, minY: island.cy - r, maxX: island.cx + r, maxY: island.cy + r },
        this.viewport,
      ),
      true,
    );
  }

  /** Frames one group. */
  frameFolder(vault: string, folder: string) {
    const group = this.inputs.scene.world.groups?.find(
      (g) => g.vault === vault && g.path === folder,
    );
    if (!group) return;
    this.pendingFrame = null;
    const { cx, cy, r } = group;
    this.setCamera(
      fitBounds(
        { minX: cx - r, minY: cy - r, maxX: cx + r, maxY: cy + r },
        this.viewport,
        FIT_MARGIN,
        2,
      ),
      true,
    );
  }

  private resize() {
    const rect = this.box.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const previous = this.viewport;
    this.viewport = { width: rect.width, height: rect.height };
    this.canvas.width = Math.max(1, Math.round(rect.width * dpr));
    this.canvas.height = Math.max(1, Math.round(rect.height * dpr));
    this.canvas.style.width = `${rect.width}px`;
    this.canvas.style.height = `${rect.height}px`;
    const first = !this.fitted || this.firstFit();
    if (first && rect.width > 0 && somethingDrawn(this.inputs.scene)) {
      this.fitted = true;
      this.camera = fitBounds(this.inputs.scene.world.bounds, this.viewport);
    }
    // The note was revealed against the old width before the panel took its
    // space. Only bring it back if the narrower canvas just hid it.
    if (rect.width < previous.width && this.inputs.selected && !this.flight) {
      const note = this.inputs.scene.notes.get(this.inputs.selected);
      if (
        note &&
        isOnScreen(this.camera, previous, note.x, note.y, 48) &&
        !isOnScreen(this.camera, this.viewport, note.x, note.y, 48)
      ) {
        this.revealNote(note.key);
      }
    }
    this.snapshot = null;
    this.schedule();
  }

  // ---- frames ----

  private focusedVaultNow(): string | null {
    return (
      this.inputs.focusedVault ??
      hitIsland(this.inputs.scene.world, this.camera.x, this.camera.y)?.id ??
      null
    );
  }

  private tick(now: number) {
    this.frame = 0;
    const canvas = this.canvas;
    // An unsized canvas has nothing to draw, so the context waits for a real size.
    if (this.viewport.width === 0 || this.viewport.height === 0) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const inkProgress = Math.min(1, Math.max(0, (now - this.traceStarted) / 380));
    let again = inkProgress < 1;
    const fl = this.flight;
    if (fl) {
      const t = Math.min(1, (now - fl.start) / fl.duration);
      this.camera = interpolate(fl.from, fl.to, t);
      this.lastMove = now;
      if (t >= 1) this.flight = null;
      else again = true;
    }
    this.pulses = this.pulses.filter((p) => now - p.start < p.duration);
    const active: LivePulse[] = this.pulses.map((p) => ({
      ...p.pulse,
      progress: Math.min(1, (now - p.start) / p.duration),
    }));
    if (active.length) again = true;

    const p = this.inputs;
    const pal = (this.palette ??= readPalette());
    const dpr = window.devicePixelRatio || 1;
    const moving = now - this.lastMove < REST_MS;
    const snap = this.snapshot;
    const started = performance.now();
    const ratio = snap ? this.camera.zoom / snap.camera.zoom : 1;
    const vw = this.viewport.width;
    const vh = this.viewport.height;
    if (this.growth && now - this.growth.start >= 3000) this.growth = null;
    const reuse =
      !this.growth &&
      moving &&
      snap &&
      now - snap.at < REUSE_MS &&
      ratio > 0.5 &&
      ratio < 2 &&
      active.length === 0;
    if (reuse && !snap.copied) {
      // Copy only on the first move that needs this frame, before painting over it.
      // Reading the canvas in the tick that drew it can force the browser to rasterise
      // the entire scene synchronously, blocking input even when the frame is never reused.
      let copy = snap.canvas;
      if (!copy || copy.width !== canvas.width || copy.height !== canvas.height) {
        copy = document.createElement('canvas');
        copy.width = canvas.width;
        copy.height = canvas.height;
      }
      const target = copy.getContext('2d');
      if (target) {
        target.drawImage(canvas, 0, 0);
        snap.canvas = copy;
        snap.copied = true;
      }
    }
    if (reuse && snap.copied && snap.canvas) {
      // Reuse the last crisp frame, moved and scaled to the camera (spec 8.1).
      const dx = (snap.camera.x - this.camera.x) * this.camera.zoom;
      const dy = (snap.camera.y - this.camera.y) * this.camera.zoom;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.fillStyle = pal.sea;
      ctx.fillRect(0, 0, vw, vh);
      ctx.drawImage(
        snap.canvas,
        vw / 2 - (vw / 2) * ratio + dx,
        vh / 2 - (vh / 2) * ratio + dy,
        vw * ratio,
        vh * ratio,
      );
    } else {
      const plan = planFrame(p.scene, this.camera, this.viewport, {
        selected: p.selected,
        hovered: this.hovered,
        repo: this.hoveredRepo ?? (p.treeFocus?.kind === 'repo' ? p.treeFocus.id : null),
        ...(p.repoName ? { repoName: p.repoName } : {}),
        focusedVault: this.focusedVaultNow(),
        neighbourhood: p.neighbourhood,
        filters: p.filters,
        asOf: p.asOf,
        extraEdges: p.extraEdges,
        openGroup: p.openGroup ?? null,
        counts: p.counts,
        textScale: pal.textScale ?? 1,
      });
      this.drawn = p.scene.world.groups ? new Set(plan.discs.map((n) => n.key)) : null;
      const kinds = new Map<string, VaultKind>(p.scene.world.islands.map((i) => [i.id, i.kind]));
      drawFrame(ctx, {
        plan,
        camera: this.camera,
        viewport: this.viewport,
        dpr,
        palette: pal,
        selected: p.selected,
        hovered: this.hovered,
        hoveredRepo: this.hoveredRepo,
        inkGroup: this.inkGroup,
        inkProgress,
        traceOnly: p.traceOnly ?? false,
        inkFilters: p.filters,
        inkScene: p.scene,
        projectMatches: p.projectMatches,
        previewItems: p.previewItems,
        treeFocus: p.treeFocus,
        neighbourhood: p.neighbourhood,
        asOf: p.asOf,
        lineMarks: p.lineMarks,
        pulses: active,
        counts: p.counts,
        kinds,
      });
      if (this.growth) {
        const outBox =
          plan.outside && (this.hovered ?? p.selected)
            ? outsideBounds(this.viewport.width, pal.textScale ?? 1)
            : null;
        drawGrowth(
          ctx,
          this.growth,
          this.camera,
          this.viewport,
          dpr,
          pal,
          now,
          document.documentElement.dataset['motion'] === 'reduce',
          outBox ? outBox.y + outBox.height + 8 : 14,
        );
        again = true;
      }
      const cost = performance.now() - started;
      // Keep the buffer across slow frames. Its old pixels are stale until the next copy.
      this.snapshot =
        cost > SLOW_FRAME_MS
          ? { canvas: snap?.canvas ?? null, copied: false, camera: { ...this.camera }, at: now }
          : null;
      const stats = window.__exographAtlasPerf;
      if (stats) {
        stats.crisp.push(cost);
        if (stats.crisp.length > 4000) stats.crisp.shift();
      }
      // Tell the page what is in view when it changes: it loads the vaults zoomed into
      // and shows the zoom in whole percent, so React hears of nothing finer.
      const vaults = plan.visibleVaults.join('\n');
      const lod = lodFor(this.camera.zoom);
      const last = this.lastView;
      if (
        last.lod !== lod ||
        last.vaults !== vaults ||
        Math.round(last.zoom * 100) !== Math.round(this.camera.zoom * 100)
      ) {
        this.lastView = { lod, vaults, zoom: this.camera.zoom };
        p.onView({ zoom: this.camera.zoom, lod, visibleVaults: plan.visibleVaults });
      }
    }
    const stats = window.__exographAtlasPerf;
    if (stats) {
      const end = performance.now();
      stats.frames.push(end - started);
      stats.ends.push(end);
      stats.drawn.push(stats.updates.length);
      if (stats.frames.length > 4000) {
        stats.frames.shift();
        stats.ends.shift();
        stats.drawn.shift();
      }
    }
    if (again) this.schedule();
    // Once the camera rests, a crisp frame (spec 8.1: after 130ms of rest).
    if (moving && !again) {
      clearTimeout(this.restTimer);
      this.restTimer = window.setTimeout(() => {
        this.schedule();
      }, REST_MS);
    }
  }

  // ---- live firing (M4) ----

  private placeAt(place: FiringPlace) {
    const scene = this.inputs.scene;
    if (place.repo !== undefined) {
      const reef = scene.world.reefByRepo.get(place.repo);
      return reef ? { x: reef.x, y: reef.y, r: reef.r, region: `repo:${reef.repo}` } : null;
    }
    if (place.vault !== undefined && place.note !== undefined) {
      const note = scene.notes.get(noteKey(place.vault, place.note));
      if (note && passes(this.inputs.filters, note, this.inputs.focusedVault)) {
        return { x: note.x, y: note.y, r: note.r, region: `vault:${place.vault}` };
      }
    }
    if (place.vault !== undefined) {
      const island = scene.world.byId.get(place.vault);
      // A vault the overview did not list is never painted.
      if (island) return { x: island.cx, y: island.cy, r: 24, region: `vault:${island.id}` };
    }
    return null;
  }

  private fire(pulse: AtlasPulse) {
    const now = performance.now();
    const still = readDuration('--duration-fast') === 0;
    const duration = still ? STILL_PULSE_MS : Math.max(240, readDuration('--duration-live') || 480);
    const from = pulse.from ? this.placeAt(pulse.from) : null;
    // Places drawn at one point (notes of a vault not loaded fall back to its island)
    // pulse once, and take one of their region's pulses.
    const points = new Set<string>();
    for (const place of pulse.places) {
      const at = this.placeAt(place);
      if (!at) continue;
      const point = `${String(at.x)},${String(at.y)}`;
      if (points.has(point)) continue;
      points.add(point);
      // At most 3 pulses a second in any one region (spec 8.6).
      const log = (this.pulseLog.get(at.region) ?? []).filter((t) => now - t < 1000);
      if (log.length >= PULSES_PER_SECOND) continue;
      log.push(now);
      this.pulseLog.set(at.region, log);
      const live: LivePulse = { kind: pulse.kind, x: at.x, y: at.y, r: at.r, progress: 0, still };
      if (from && (pulse.kind === 'traverse' || pulse.kind === 'evidence') && !still) {
        live.fromX = from.x;
        live.fromY = from.y;
      }
      this.pulses.push({ pulse: live, start: now, duration });
    }
    this.schedule();
  }

  /** Pulses being painted, for tests. */
  get livePulses(): readonly LivePulse[] {
    return this.pulses.map((p) => p.pulse);
  }

  /**
   * Flies to the places and selects the first note among them. A note the map has not
   * loaded yet (its vault loads on focus) is put in the address, which loads its vault
   * and selects it; the camera frames it when it arrives, for up to PENDING_FOCUS_MS.
   * Any camera move of the person's, or another note chosen, drops that wait.
   */
  private focusPlaces(places: readonly FiringPlace[]) {
    this.pendingFrame = null;
    const notes = places.flatMap((place) =>
      place.vault !== undefined && place.note !== undefined
        ? [{ vault: place.vault, note: place.note, key: noteKey(place.vault, place.note) }]
        : [],
    );
    const loaded = notes.filter((n) => this.inputs.scene.notes.has(n.key));
    const first = loaded[0];
    if (first) {
      this.inputs.onSelectNote(first.key);
      this.frameNotes(loaded.map((n) => n.key));
      return;
    }
    // A vault listed whole has loaded what it holds: a note it lacks is not on its way,
    // so the person's selection stays, and only the vault is framed below. Any other
    // vault the map knows (still loading, held in part, or not loaded) may hold it, and
    // while the map is still empty (the atlas just opened) the address can name any
    // note: the page resolves it once the vaults are known, and drops a vault the
    // viewer cannot read.
    const world = this.inputs.scene.world;
    const wanted = notes.find(
      (n) =>
        (world.islands.length === 0 || world.byId.has(n.vault)) &&
        !this.inputs.completeVaults.has(n.vault),
    );
    if (wanted) {
      this.inputs.onFocusNote(wanted.vault, wanted.note);
      this.frameVault(wanted.vault);
      this.pendingFrame = {
        key: wanted.key,
        until: performance.now() + PENDING_FOCUS_MS,
        named: false,
      };
      return;
    }
    const vault = places.find(
      (p) => p.vault !== undefined && this.inputs.scene.world.byId.has(p.vault),
    )?.vault;
    if (vault !== undefined) {
      this.frameVault(vault);
      return;
    }
    // Only code: frame the first reef the map has.
    const reef = places
      .flatMap((p) =>
        p.repo === undefined ? [] : [this.inputs.scene.world.reefByRepo.get(p.repo)],
      )
      .find((r) => r !== undefined);
    if (reef) {
      const r = Math.max(reef.r, 24);
      this.setCamera(
        fitBounds(
          { minX: reef.x - r, minY: reef.y - r, maxX: reef.x + r, maxY: reef.y + r },
          this.viewport,
        ),
        true,
      );
    }
  }

  // ---- pointer ----

  private listen() {
    const canvas = this.canvas;
    const pointers = new Map<number, { x: number; y: number }>();
    let down: { x: number; y: number; moved: boolean } | null = null;
    let pinch: { distance: number; zoom: number } | null = null;

    const local = (event: { clientX: number; clientY: number }) => {
      const rect = canvas.getBoundingClientRect();
      return { x: event.clientX - rect.left, y: event.clientY - rect.top };
    };
    const noteAt = (x: number, y: number) => {
      const drawn = this.drawn;
      if (lodFor(this.camera.zoom) === 0 && drawn === null) return null;
      const world = screenToWorld(this.camera, this.viewport, x, y);
      const p = this.inputs;
      // A disc's hit area is at least 24 by 24 CSS pixels (spec 8.1).
      return hitNote(
        p.scene,
        world.x,
        world.y,
        12 / this.camera.zoom,
        (n) => passes(p.filters, n, p.focusedVault) && (drawn === null || drawn.has(n.key)),
        Boolean(p.scene.world.groups),
      );
    };

    const reefAt = (x: number, y: number) => {
      const world = screenToWorld(this.camera, this.viewport, x, y);
      return hitReef(this.inputs.scene.world, world.x, world.y, 12 / this.camera.zoom);
    };
    /** The group under a point, unless it is the one in view. */
    const groupAt = (x: number, y: number) => {
      const world = screenToWorld(this.camera, this.viewport, x, y);
      const group = hitGroup(this.inputs.scene.world, world.x, world.y);
      return group && group.path !== (this.inputs.openGroup ?? null) ? group : null;
    };

    const onDown = (event: PointerEvent) => {
      if (event.pointerType === 'mouse' && event.button !== 0) return;
      canvas.setPointerCapture(event.pointerId);
      this.untouched = false;
      const at = local(event);
      pointers.set(event.pointerId, at);
      this.flight = null;
      // The user takes the map: a focus still waiting for its note is dropped.
      this.pendingFrame = null;
      if (pointers.size === 2) {
        const [a, b] = [...pointers.values()];
        if (a && b)
          pinch = {
            distance: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)),
            zoom: this.camera.zoom,
          };
        down = null;
      } else {
        down = { ...at, moved: false };
      }
    };
    const onMove = (event: PointerEvent) => {
      const at = local(event);
      const before = pointers.get(event.pointerId);
      if (!before) {
        const key = noteAt(at.x, at.y)?.key ?? null;
        const repo = key ? null : (reefAt(at.x, at.y)?.repo ?? null);
        canvas.style.cursor = key || repo || groupAt(at.x, at.y) ? 'pointer' : 'grab';
        const group = groupAt(at.x, at.y)?.path ?? null;
        if (key !== this.hovered || repo !== this.hoveredRepo || group !== this.inkGroup) {
          this.inkGroup = group;
          if (key !== this.hovered)
            this.traceStarted =
              key && readDuration('--duration-fast') > 0 ? performance.now() : -Infinity;
          this.hovered = key;
          this.hoveredRepo = repo;
          if (repo) this.inputs.onPreviewRepo?.(repo);
          this.schedule();
        }
        return;
      }
      pointers.set(event.pointerId, at);
      if (pinch && pointers.size === 2) {
        const [a, b] = [...pointers.values()];
        if (!a || !b) return;
        const distance = Math.hypot(a.x - b.x, a.y - b.y);
        const factor = (pinch.zoom * (distance / pinch.distance)) / this.camera.zoom;
        this.setCamera(
          zoomAt(this.camera, this.viewport, factor, { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }),
        );
        return;
      }
      if (!down) return;
      if (!down.moved && Math.hypot(at.x - down.x, at.y - down.y) < 4) return;
      down.moved = true;
      canvas.style.cursor = 'grabbing';
      this.setCamera(panBy(this.camera, at.x - before.x, at.y - before.y));
    };
    const onUp = (event: PointerEvent) => {
      const at = local(event);
      pointers.delete(event.pointerId);
      if (pointers.size < 2) pinch = null;
      const press = down;
      down = null;
      if (!press || press.moved) {
        canvas.style.cursor = 'grab';
        return;
      }
      const p = this.inputs;
      const note = noteAt(at.x, at.y);
      if (note) {
        p.onSelectNote(note.key);
        return;
      }
      const reef = reefAt(at.x, at.y);
      if (reef && p.onOpenRepo) {
        // The code covers the map, so the pointer does not leave the canvas by moving.
        this.hoveredRepo = null;
        p.onOpenRepo(reef.repo);
        return;
      }
      if (p.scene.world.groups) {
        const group = groupAt(at.x, at.y);
        if (group) p.onFocusFolder?.(group.vault, group.path);
        else p.onSelectNote(null);
        return;
      }
      const world = screenToWorld(this.camera, this.viewport, at.x, at.y);
      const island = hitIsland(p.scene.world, world.x, world.y);
      if (island) p.onFocusVault(island.id);
      else p.onSelectNote(null);
    };
    const onCancel = (event: PointerEvent) => {
      pointers.delete(event.pointerId);
      pinch = null;
      down = null;
    };
    const onLeave = () => {
      if (this.hovered !== null || this.hoveredRepo !== null || this.inkGroup !== null) {
        this.inkGroup = null;
        this.hovered = null;
        this.hoveredRepo = null;
        this.schedule();
      }
    };
    const onDouble = (event: MouseEvent) => {
      const at = local(event);
      const note = noteAt(at.x, at.y);
      if (note) this.inputs.onOpenNote(note.key);
      else this.setCamera(zoomAt(this.camera, this.viewport, ZOOM_STEP * ZOOM_STEP, at), true);
    };
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      this.pendingFrame = null;
      const at = local(event);
      const scale = event.deltaMode === 1 ? 33 : event.deltaMode === 2 ? 400 : 1;
      // A trackpad pinch arrives as a wheel with Ctrl held, in finer steps.
      const factor = Math.exp(-event.deltaY * scale * (event.ctrlKey ? 0.01 : 0.0016));
      const over = reefAt(at.x, at.y);
      if (over && factor > 1 && this.camera.zoom * factor >= 3.3 && this.inputs.onOpenRepo) {
        this.inputs.onOpenRepo(over.repo);
        return;
      }
      this.setCamera(zoomAt(this.camera, this.viewport, factor, at));
    };
    const listeners: Array<[string, EventListener, AddEventListenerOptions?]> = [
      ['pointerdown', onDown as EventListener],
      ['pointermove', onMove as EventListener],
      ['pointerup', onUp as EventListener],
      ['pointercancel', onCancel as EventListener],
      ['pointerleave', onLeave],
      ['dblclick', onDouble as EventListener],
      ['wheel', onWheel as EventListener, { passive: false }],
    ];
    for (const [type, listener, options] of listeners)
      canvas.addEventListener(type, listener, options);
    this.cleanups.push(() => {
      for (const [type, listener] of listeners) canvas.removeEventListener(type, listener);
    });
  }
}
