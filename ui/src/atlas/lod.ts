// Level of detail (design spec 8.1): what a frame draws at a zoom, culled to the view.
// planFrame is pure; the renderer only paints its plan, and the tests check the plan at
// 1,000 notes.

import { visibleBounds, worldToScreen, type Camera, type Viewport } from './camera';
import type { FolderRegion, Group, Island, PlacedNote, Reef, ShelfCell } from './layout';
import {
  activeFilterCount,
  edgeValidOn,
  neighbourhood,
  passes,
  type Filters,
  type Scene,
  type SceneEdge,
} from './model';

/** 0: islands only. 1: folders and discs. 2: titles and vault edges. 3: line marks and glyphs. */
export type Lod = 0 | 1 | 2 | 3;

export function edgeEnd(edge: SceneEdge): { x: number; y: number } | null {
  if (edge.toNote) return edge.toNote;
  if (edge.toReef) return edge.toReef;
  if (edge.toShelf) return { x: edge.toShelf.x + edge.toShelf.w / 2, y: edge.toShelf.y };
  return null;
}

export function lodFor(zoom: number): Lod {
  if (zoom < 0.35) return 0;
  if (zoom < 0.7) return 1;
  // Line marks come in only above 1.20 (spec 8.1).
  if (zoom <= 1.2) return 2;
  return 3;
}

export interface FrameState {
  selected: string | null;
  hovered: string | null;
  /** The repository under the pointer, or with the list's focus: named before the others. */
  repo?: string | null;
  /** What a repository is called, by its id; the id itself unless given. */
  repoName?: (id: string) => string;
  /** The vault of the selection, of the tree's focus, or the one under the view's centre. */
  focusedVault: string | null;
  /** Neighbourhood focus: everything else is dimmed. */
  neighbourhood: ReadonlySet<string> | null;
  filters: Filters;
  asOf: string | null;
  /**
   * The selection's supersedes and evidence edges, from `links`, or the citations of the
   * chosen source: drawn from zoom 0.35.
   */
  extraEdges?: readonly SceneEdge[];
  /** The group whose notes are shown at any zoom: the folder in view. */
  openGroup?: string | null;
  /** Live vault note counts, so LOD 0 pill reservations match what render.ts paints. */
  counts?: ReadonlyMap<string, number>;
  /** True while a live-growth summary pill is visible in the top-left corner. */
  hasGrowth?: boolean;
  /** Root font size relative to 16px, so label boxes scale with drawn text. */
  textScale?: number;
}

export interface Label {
  text: string;
  /** Screen position of the label's centre. */
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface IslandPlan {
  island: Island;
  /** Null when the name gives way to one placed before it (spec 8.1). */
  label: Label | null;
  /** Planned LOD 0 count pill, shared with render.ts so painted pills match reservations. */
  pill?: Label | null;
  /** Hidden by the vault filter: drawn faint, no discs. */
  muted: boolean;
}

export interface GroupPlan {
  group: Group;
  /** Its name, cut to its own width; null when even that has no room. */
  name: Label | null;
  /** "110 notes", or "12 of 110 notes" while filters hide some. */
  count: Label | null;
  /** Its notes are drawn, so its name moves to its top edge. */
  open: boolean;
  /** Hidden by the folder filter: drawn faint. */
  muted: boolean;
}

export interface FramePlan {
  lod: Lod;
  islands: IslandPlan[];
  /** The repositories in view; one whose name would cover another name is drawn without it. */
  reefs: Array<{ reef: Reef; label: Label | null }>;
  /** The one vault's folders, drawn instead of islands. */
  groups: GroupPlan[];
  /** The sources at the end of a drawn edge. No other source is on the map. */
  sources: Array<{ cell: ShelfCell; label: Label | null }>;
  folders: Array<{ region: FolderRegion; label: Label | null }>;
  discs: PlacedNote[];
  edges: SceneEdge[];
  outside?: { sources: number; links: number; title: string | null };
  edgeLabels: Array<Label & { leader?: { x: number; y: number } }>;
  titles: Array<{ note: PlacedNote; label: Label }>;
  /** Notes that carry citation and code glyphs. */
  glyphs: PlacedNote[];
  /** The note whose line marks are drawn, above zoom 1.2. */
  lineMarks: PlacedNote | null;
  /** Islands in view, for loading their notes at zoom 0.35 and above. */
  visibleVaults: string[];
}

/** Rough text widths, so the plan does not need a canvas to measure. */
const CHAR = { vault: 8.4, folder: 7.6, title: 6.9 };
/** The least radius a repository is drawn at, in screen pixels. */
export const REEF_MIN = 15;
const MAX_TITLES = 320;

const s = (n: number, scale: number) => Math.round(n * scale);
const countWord = (n: number, word: string) => `${n.toLocaleString()} ${word}${n === 1 ? '' : 's'}`;

export const growthTop = (scale: number, hasOutside: boolean) =>
  hasOutside ? 18 + s(27, scale) : 14;

export function outsideBounds(viewportWidth: number, scale = 1, outside?: FramePlan['outside']) {
  const maxW = Math.max(120, viewportWidth - 20);
  let text = '',
    citation = false,
    width = Math.min(s(280, scale), maxW);
  if (outside) {
    const cw = CHAR.title * scale * 1.15;
    const t = outside.sources === 1 && !outside.links ? outside.title : null;
    const cit = t ? measureCut(t, maxW, cw, s(40, scale)) : null;
    if (t && cit?.text === t) {
      citation = true;
      text = t;
      width = cit.width;
    } else {
      text = `${[outside.sources ? countWord(outside.sources, 'source') : '', outside.links ? countWord(outside.links, 'connection') : ''].filter(Boolean).join(' · ')} outside view`;
      width = measureCut(text, maxW, cw, s(22, scale)).width;
    }
  }
  return { x: 10, y: 10, width, height: s(27, scale), text, citation };
}

export function overlaps(a: Label, b: Label): boolean {
  return (
    Math.abs(a.x - b.x) * 2 < a.width + b.width + 8 &&
    Math.abs(a.y - b.y) * 2 < a.height + b.height + 2
  );
}

function free(label: Label, taken: readonly Label[]): boolean {
  for (const other of taken) if (overlaps(label, other)) return false;
  return true;
}

/** The sea kept between a name and the side of the canvas. */
const EDGE = 4;

/**
 * Where a name centred on `anchor` goes so that the side of the canvas does not cut it:
 * moved inwards, but never off the point it names, so it leaves the canvas with its
 * island. A name too wide to keep the sea on both sides stays where it is.
 */
export function keptInside(anchor: number, width: number, viewportWidth: number): number {
  const half = width / 2;
  if (width + EDGE * 2 > viewportWidth) return anchor;
  const inside = Math.min(Math.max(anchor, half + EDGE), viewportWidth - half - EDGE);
  return Math.min(Math.max(inside, anchor - half), anchor + half);
}

/** The notes at an end of what is selected: a note, a neighbourhood or a source. */
function partOfSelection(scene: Scene, state: FrameState): Set<string> {
  const part = new Set(state.neighbourhood);
  if (state.selected) part.add(state.selected);
  const edges = state.selected ? (scene.edgesByNote.get(state.selected) ?? []) : [];
  for (const e of [...edges, ...(state.extraEdges ?? [])]) {
    part.add(e.from.key);
    if (e.toNote) part.add(e.toNote.key);
  }
  return part;
}

const seg = typeof Intl < 'u' && 'Segmenter' in Intl ? new Intl.Segmenter() : null;

export const graphemes = (text: string) =>
  seg ? [...seg.segment(text)].map((x) => x.segment) : Array.from(text);

function measureCut(text: string, maxW: number, char: number, pad = 8) {
  const max = maxW - pad;
  if (max <= 0) return { text: null as string | null, width: 0 };
  let total = 0,
    cutW = 0,
    n = 0,
    out = '';
  for (const g of graphemes(text)) {
    const w =
      (g.length > 1 || g.charCodeAt(0) > 127 || 'MWmw@#%'.includes(g)
        ? 1.35
        : "ilI.,|:;'! ".includes(g)
          ? 0.5
          : 1) * char;
    if (!cutW) {
      if (total + char + w > max) cutW = total + char;
      else {
        out += g;
        n++;
      }
    }
    total += w;
  }
  const fits = total <= max;
  return {
    text: fits ? text : n >= 4 ? `${out}…` : null,
    width: Math.min(maxW, Math.ceil(fits ? total : n >= 4 ? cutW : total) + pad),
  };
}

function fitLabel(text: string, maxW: number, char: number, pad = 8) {
  const r = measureCut(text, maxW, char, pad);
  return { text: r.text ?? text, width: r.width };
}

/** A text of a group and the room its own land gives it. */
interface Slot {
  text: string;
  x: number;
  y: number;
  char: number;
  height: number;
  room: number;
}

/**
 * The names and counts of the groups in view: in the middle of each, or on its top edge
 * while its notes show. Each is first cut to its own group's width, where no other
 * group's text belongs; then those cut are written whole wherever nothing is in the way.
 */
function planGroups(
  groups: ReadonlyArray<{ group: Group; region: FolderRegion | undefined }>,
  camera: Camera,
  viewport: Viewport,
  state: FrameState,
  part: ReadonlySet<string>,
  r: (n: number) => number,
  char: { vault: number; title: number },
): GroupPlan[] {
  const slots: Array<{ plan: GroupPlan; of: 'name' | 'count'; slot: Slot }> = [];
  const plans = groups.map(({ group, region }): GroupPlan => {
    const open =
      lodFor(camera.zoom) >= 2 ||
      group.path === state.openGroup ||
      (region?.notes.some((n) => part.has(n.key)) ?? false);
    const muted = state.filters.folder !== null && state.filters.folder !== group.path;
    const plan: GroupPlan = { group, open, muted, name: null, count: null };
    const total = countWord(group.count, 'note');
    // Only a folder held whole can say how many of its notes the filters show.
    const shown =
      activeFilterCount(state.filters) > 0 && region?.notes.length === group.count
        ? region.notes.filter((n) => passes(state.filters, n, state.focusedVault)).length
        : group.count;
    const counted = shown === group.count ? total : `${shown.toLocaleString()} of ${total}`;
    const middle = worldToScreen(camera, viewport, group.cx, group.cy);
    const rad = group.r * camera.zoom;
    const y = open ? middle.y - rad : middle.y - r(9);
    const at = { x: middle.x, room: rad * 2 };
    slots.push(
      { plan, of: 'name', slot: { ...at, text: group.name, y, char: char.vault, height: r(20) } },
      {
        plan,
        of: 'count',
        slot: {
          ...at,
          text: counted,
          y: y + r(18),
          char: char.title,
          height: r(16),
        },
      },
    );
    return plan;
  });
  const maxGroupW = Math.max(0, viewport.width - EDGE * 2);
  const place = ({ plan, of, slot }: (typeof slots)[number], room: number) => {
    const fit = measureCut(slot.text, room, slot.char);
    if (!fit.text) return;
    const label: Label = {
      text: fit.text,
      x: keptInside(slot.x, fit.width, viewport.width),
      y: slot.y,
      width: fit.width,
      height: slot.height,
    };
    const others = plans
      .filter((p) => p !== plan)
      .flatMap((p) => [p.name, p.count])
      .filter((l) => l !== null);
    if (free(label, others)) plan[of] = label;
  };
  const ordered = [
    ...slots.filter((x) => x.of === 'name'),
    ...slots.filter((x) => x.of === 'count'),
  ];
  for (const x of ordered) place(x, Math.min(x.slot.room, maxGroupW));
  for (const x of ordered)
    if (x.slot.room >= 28 && x.plan[x.of]?.text !== x.slot.text) place(x, maxGroupW);
  // A count under no name would be a count of nothing.
  for (const plan of plans) if (plan.name === null) plan.count = null;
  return plans;
}

export function planFrame(
  scene: Scene,
  camera: Camera,
  viewport: Viewport,
  state: FrameState,
): FramePlan {
  const scale = state.textScale ?? 1;
  const char = {
    vault: CHAR.vault * scale,
    folder: CHAR.folder * scale,
    title: CHAR.title * scale,
  };
  const r = (n: number) => Math.round(n * scale);
  const headingH = r(20);
  const labelH = r(16);
  const mk = (
    fit: { text: string; width: number },
    x: number,
    y: number,
    height = labelH,
  ): Label => ({
    ...fit,
    x: keptInside(x, fit.width, viewport.width),
    y,
    height,
  });
  const groups = scene.world.groups;
  // Groups take the place of the islands-only view.
  const lod = groups ? (Math.max(1, lodFor(camera.zoom)) as Lod) : lodFor(camera.zoom);
  const view = visibleBounds(camera, viewport);
  const pad = 40 / camera.zoom;
  const inView = (x: number, y: number, r: number) =>
    x + r >= view.minX - pad &&
    x - r <= view.maxX + pad &&
    y + r >= view.minY - pad &&
    y - r <= view.maxY + pad;

  // Islands and their names. The hovered vault's name is placed first, then the focused
  // vault's, then the others in vault-id order, and a name that would overlap one placed
  // before it is hidden: no two names are drawn over each other. A name near the side of
  // the canvas moves inwards.
  const taken: Label[] = [];
  const islands: IslandPlan[] = [];
  const visibleVaults: string[] = [];
  const hoveredVault = state.hovered ? (scene.notes.get(state.hovered)?.note.vault ?? null) : null;
  const rank = (id: string) => (id === hoveredVault ? 0 : id === state.focusedVault ? 1 : 2);
  const viewMaxW = Math.max(0, viewport.width - EDGE * 2);
  const pillH = r(20);
  const pillOff = r(16) + pillH / 2;
  const halfHeading = Math.ceil(headingH / 2);
  const padY = lod === 0 ? pillOff + Math.ceil(pillH / 2) : halfHeading;
  const minY = EDGE + halfHeading;
  const maxY = viewport.height - EDGE - padY;
  for (const island of scene.world.islands) {
    if (!inView(island.cx, island.cy, island.r)) continue;
    visibleVaults.push(island.id);
    if (groups) continue;
    const atTop = lod > 0;
    const anchor = worldToScreen(
      camera,
      viewport,
      island.cx,
      atTop ? island.cy - island.r * 0.9 : island.cy,
    );
    const rawY = atTop ? anchor.y + r(14) : anchor.y - r(10);
    const label = mk(
      fitLabel(island.id, viewMaxW, char.vault),
      anchor.x,
      rawY + padY > 0 && rawY - halfHeading < viewport.height && maxY >= minY
        ? Math.max(minY, Math.min(maxY, rawY))
        : rawY,
      headingH,
    );
    islands.push({ island, label, pill: null, muted: state.filters.hiddenVaults.has(island.id) });
  }
  // A stable sort: within a rank the order stays the vault-id order of the islands.
  for (const planned of [...islands].sort((a, b) => rank(a.island.id) - rank(b.island.id))) {
    if (!planned.label) continue;
    let pill: Label | null = null;
    if (lod === 0) {
      const count = state.counts?.get(planned.island.id) ?? planned.island.count;
      pill = mk(
        fitLabel(countWord(count, 'note'), viewMaxW, char.title, r(16)),
        planned.label.x,
        planned.label.y + pillOff,
        pillH,
      );
    }
    if (free(planned.label, taken) && (!pill || free(pill, taken))) {
      taken.push(planned.label);
      if (pill) {
        taken.push(pill);
        planned.pill = pill;
      }
    } else {
      planned.label = null;
      planned.pill = null;
    }
  }

  const part = groups ? partOfSelection(scene, state) : null;
  const groupPlans = planGroups(
    (groups ?? [])
      .filter((group) => inView(group.cx, group.cy, group.r))
      .map((group) => ({
        group,
        region: scene.vaults.get(group.vault)?.folders.find((f) => f.group === group),
      })),
    camera,
    viewport,
    state,
    part ?? new Set(),
    r,
    char,
  );
  for (const { name, count } of groupPlans)
    for (const label of [name, count]) if (label) taken.push(label);

  // The repositories' names, after the vaults' and the groups': the one pointed at or
  // focused first.
  const reefs: FramePlan['reefs'] = [];
  for (const reef of scene.world.reefs) {
    if (!inView(reef.x, reef.y, reef.r)) continue;
    reefs.push({ reef, label: null });
  }
  const pointedAt = (r: { reef: Reef }) => (r.reef.repo === state.repo ? 0 : 1);
  for (const planned of [...reefs].sort((a, b) => pointedAt(a) - pointedAt(b))) {
    const { reef } = planned;
    const at = worldToScreen(camera, viewport, reef.x, reef.y);
    const fit = fitLabel(state.repoName?.(reef.repo) ?? reef.repo, viewMaxW, char.title);
    const away = Math.max(reef.r * camera.zoom, REEF_MIN) + r(12);
    // Under its mark, or over it where another name is in the way.
    const [below, above] = [away, -away].map((dy) => mk(fit, at.x, at.y + dy));
    const place = [below, above].find((label) => label && free(label, taken));
    planned.label = place ?? (pointedAt(planned) === 0 ? (below ?? null) : null);
    if (planned.label) taken.push(planned.label);
  }

  const visible = (n: PlacedNote) => passes(state.filters, n, state.focusedVault);
  // On an island every note the filters show has its disc. On a group, only where a disc
  // can say something: with room for titles, in the group in view, or at an end of what is
  // selected. Elsewhere the group's name and count stand for its notes.
  const discDrawn = (n: PlacedNote) =>
    part === null || lodFor(camera.zoom) >= 2 || n.folder === state.openGroup || part.has(n.key);
  const plan: FramePlan = {
    lod,
    islands,
    reefs,
    groups: groupPlans,
    sources: [],
    folders: [],
    discs: [],
    edges: [],
    edgeLabels: [],
    titles: [],
    glyphs: [],
    lineMarks: null,
    visibleVaults,
  };
  if (lod === 0) return plan;

  // Folder regions; their names give way to vault names (spec 8.1).
  for (const id of visibleVaults) {
    const layout = scene.vaults.get(id);
    if (!layout || state.filters.hiddenVaults.has(id)) continue;
    for (const region of layout.folders) {
      if (!inView(region.cx, region.cy, region.r)) continue;
      let label: Label | null = null;
      if (region.path && !region.group) {
        const at = worldToScreen(camera, viewport, region.labelX, region.labelY);
        const candidate = mk(
          fitLabel(region.path.toUpperCase(), viewMaxW, char.folder),
          at.x,
          at.y,
        );
        if (free(candidate, taken)) {
          taken.push(candidate);
          label = candidate;
        }
      }
      plan.folders.push({ region, label });
      for (const note of region.notes) {
        if (inView(note.x, note.y, note.r) && visible(note) && discDrawn(note))
          plan.discs.push(note);
      }
    }
  }

  // Keep the ink small on screen while the distances between notes expand.
  if (state.repoName && plan.groups.length) {
    plan.discs = plan.discs.map((n) => ({
      ...n,
      r: Math.min(6.4, 1.2 + Math.sqrt(n.r) * Math.min(1.25, camera.zoom * 0.75)) / camera.zoom,
    }));
  }
  const shown = new Set(plan.discs.map((n) => n.key));
  const selected = state.selected
    ? (plan.discs.find((n) => n.key === state.selected) ?? scene.notes.get(state.selected) ?? null)
    : null;
  const hovered = state.hovered
    ? (plan.discs.find((n) => n.key === state.hovered) ?? scene.notes.get(state.hovered) ?? null)
    : null;

  // Edges: the selection's and the hovered note's always; from 0.35 those within the
  // selection's neighbourhood (or the focused one, with f); the focused vault's
  // relations and anchors from 0.7.
  const edges = new Set<SceneEdge>();
  const endsShown = (e: SceneEdge) =>
    visible(e.from) && (e.toNote ? visible(e.toNote) : true) && edgeValidOn(e, state.asOf);
  const onScreen = (e: SceneEdge) => {
    const to = edgeEnd(e);
    if (!to) return false;
    const minX = Math.min(e.from.x, to.x);
    const maxX = Math.max(e.from.x, to.x);
    const minY = Math.min(e.from.y, to.y);
    const maxY = Math.max(e.from.y, to.y);
    return maxX >= view.minX && minX <= view.maxX && maxY >= view.minY && minY <= view.maxY;
  };
  for (const note of [selected, hovered]) {
    if (!note) continue;
    for (const e of scene.edgesByNote.get(note.key) ?? []) if (endsShown(e)) edges.add(e);
  }
  const hood =
    state.neighbourhood ?? (lod >= 1 && selected ? neighbourhood(scene, selected.key) : null);
  // A chosen source shows its citations alone.
  const sourceChosen = !selected && (state.extraEdges?.length ?? 0) > 0;
  if (hood && !sourceChosen) {
    for (const key of hood) {
      for (const e of scene.edgesByNote.get(key) ?? []) {
        if (
          e.kind !== 'citation' &&
          hood.has(e.from.key) &&
          (!e.toNote || hood.has(e.toNote.key)) &&
          endsShown(e)
        ) {
          edges.add(e);
        }
      }
    }
  }
  // From `links`: current, whatever the date (`links` has no as_of), and only between
  // notes the filters show.
  for (const e of state.extraEdges ?? []) {
    if (visible(e.from) && (e.toNote ? visible(e.toNote) : true)) edges.add(e);
  }
  if (lod >= 2 && state.focusedVault && !sourceChosen) {
    for (const e of scene.edges) {
      if (
        e.from.note.vault === state.focusedVault &&
        (e.kind === 'relation' || e.kind === 'anchor') &&
        endsShown(e) &&
        onScreen(e)
      ) {
        edges.add(e);
      }
    }
  }
  // An edge never ends in the middle of a group whose discs are not drawn.
  plan.edges = [...edges].filter((e) => discDrawn(e.from) && (!e.toNote || discDrawn(e.toNote)));

  // A source on a distant shelf should not send a line across every note.
  // Keep its count. On-screen endpoints remain individually inspectable.
  if (state.repoName && plan.groups.length && lod >= 2) {
    const here = (p: { x: number; y: number }) =>
      p.x >= view.minX && p.x <= view.maxX && p.y >= view.minY && p.y <= view.maxY;
    const pivot = state.hovered ?? state.selected;
    let title: string | null = null;
    const sources = new Set<string>(),
      links = new Set<string>();
    plan.edges = plan.edges.filter((edge) => {
      const dest = edgeEnd(edge);
      if (!dest || (here(edge.from) && here(dest))) return true;
      if (pivot && (edge.from.key === pivot || edge.toNote?.key === pivot)) {
        if (edge.toShelf) {
          title = edge.toShelf.title;
          sources.add(JSON.stringify([edge.toShelf.vault, edge.toShelf.path]));
        } else
          links.add(
            edge.from.key === pivot
              ? (edge.toNote?.key ?? edge.toReef?.repo ?? edge.kind)
              : edge.from.key,
          );
      }
      return false;
    });
    if (sources.size || links.size)
      plan.outside = { sources: sources.size, links: links.size, title };
  }
  // Titles: the selection always; at 0.35 small folders; from 0.7 every disc with room,
  // which means clear of other names and of other discs.
  const outside = plan.outside ? outsideBounds(viewport.width, scale, plan.outside) : null;
  const topW = state.hasGrowth ? viewport.width : outside ? outside.width + 10 : 0;
  const topH = state.hasGrowth
    ? growthTop(scale, Boolean(outside)) + r(31)
    : outside
      ? outside.height + 10
      : 0;
  const topBox: Label | null = topH
    ? { text: '', x: topW / 2, y: topH / 2, width: topW + 8, height: topH + 14 }
    : null;
  if (topBox) {
    for (const g of plan.groups) {
      if (g.name && overlaps(g.name, topBox)) g.name = g.count = null;
      else if (g.count && overlaps(g.count, topBox)) g.count = null;
    }
    for (const rf of plan.reefs) if (rf.label && overlaps(rf.label, topBox)) rf.label = null;
  }
  const titleTaken = topBox ? [topBox, ...taken.filter((l) => !overlaps(l, topBox))] : [...taken];
  const DISC_CELL = 48;
  const discGrid = new Map<string, Array<{ key: string; x: number; y: number; r: number }>>();
  for (const note of plan.discs) {
    const at = worldToScreen(camera, viewport, note.x, note.y);
    // A name may cross a disc's edge (it has a halo), never its core.
    const r =
      state.repoName && plan.groups.length ? note.r * camera.zoom + 3 : note.r * camera.zoom * 0.55;
    const cell = `${Math.floor(at.x / DISC_CELL)},${Math.floor(at.y / DISC_CELL)}`;
    const list = discGrid.get(cell);
    const disc = { key: note.key, x: at.x, y: at.y, r };
    if (list) list.push(disc);
    else discGrid.set(cell, [disc]);
  }
  const clearOfDiscs = (label: Label, own: string) => {
    const minX = label.x - label.width / 2;
    const maxX = label.x + label.width / 2;
    const minY = label.y - label.height / 2;
    const maxY = label.y + label.height / 2;
    const reach = 22 * camera.zoom;
    for (
      let gx = Math.floor((minX - reach) / DISC_CELL);
      gx <= Math.floor((maxX + reach) / DISC_CELL);
      gx++
    ) {
      for (
        let gy = Math.floor((minY - reach) / DISC_CELL);
        gy <= Math.floor((maxY + reach) / DISC_CELL);
        gy++
      ) {
        for (const d of discGrid.get(`${gx},${gy}`) ?? []) {
          if (d.key === own) continue;
          const cx = Math.max(minX, Math.min(d.x, maxX));
          const cy = Math.max(minY, Math.min(d.y, maxY));
          if (Math.hypot(d.x - cx, d.y - cy) < d.r) return false;
        }
      }
    }
    return true;
  };
  const titled = new Set<string>();
  const addTitle = (note: PlacedNote, force: boolean, endpoint = false) => {
    if (titled.has(note.key)) return;
    const at = worldToScreen(
      camera,
      viewport,
      note.x,
      note.y + (plan.discs.find((d) => d.key === note.key)?.r ?? note.r),
    );
    const titleYOff = r(10);
    const fit = fitLabel(note.note.title, Math.min(r(220), viewMaxW), char.title, 6);
    const label: Label = {
      text: fit.text,
      x: at.x,
      y: at.y + titleYOff,
      width: fit.width,
      height: labelH,
    };
    const boundY = Math.max(Math.ceil(label.height / 2) + 2, r(11));
    if (state.repoName && plan.groups.length) {
      const center = worldToScreen(camera, viewport, note.x, note.y);
      const offset =
        (plan.discs.find((d) => d.key === note.key)?.r ?? note.r) * camera.zoom + r(12);
      const dx = label.width / 2 + offset;
      const choices: [number, number][] = [
        [0, offset],
        [0, -offset],
        [dx, 0],
        [-dx, 0],
        [dx, offset],
        [-dx, -offset],
      ];
      for (const [x, y] of choices) {
        const alt = { ...label, x: center.x + x, y: center.y + y };
        if (alt.x + alt.width / 2 > viewport.width - 160 && alt.y > viewport.height - 56) continue;
        if (
          alt.x - alt.width / 2 < 3 ||
          alt.x + alt.width / 2 > viewport.width - 3 ||
          alt.y < boundY ||
          alt.y > viewport.height - boundY ||
          !free(alt, titleTaken) ||
          !clearOfDiscs(alt, note.key)
        )
          continue;
        titled.add(note.key);
        titleTaken.push(alt);
        plan.titles.push({ note, label: alt });
        return;
      }
      if (!force) return;
    }
    if (force) {
      label.x = keptInside(label.x, label.width, viewport.width);
      label.y = Math.max(boundY, Math.min(viewport.height - boundY, label.y));
      const step = labelH + 6,
        hw = label.width / 2;
      search: if (!free(label, titleTaken))
        for (const x of [label.x, EDGE + hw, viewport.width - EDGE - hw])
          for (let k = 0; k * step < viewport.height; k++)
            for (const d of k ? [-k, k] : [0]) {
              const y = label.y + d * step;
              if (
                y >= boundY &&
                y <= viewport.height - boundY &&
                free({ ...label, x, y }, titleTaken)
              ) {
                label.x = x;
                label.y = y;
                break search;
              }
            }
    }
    if (endpoint && !free(label, titleTaken)) label.y -= 2 * (note.r * camera.zoom + titleYOff);
    if (force || (free(label, titleTaken) && (endpoint || clearOfDiscs(label, note.key)))) {
      titled.add(note.key);
      titleTaken.push(label);
      plan.titles.push({ note, label });
    }
  };
  if (selected && shown.has(selected.key)) addTitle(selected, true);
  if (hovered && hovered !== selected && shown.has(hovered.key)) addTitle(hovered, true);
  // The sources with an edge, and the notes citing the chosen one.
  for (const cell of new Set(plan.edges.flatMap((e) => (e.toShelf ? [e.toShelf] : [])))) {
    const at = worldToScreen(camera, viewport, cell.x + cell.w / 2, cell.y + cell.h);
    const label = mk(
      fitLabel(cell.title, Math.min(r(220), viewMaxW), char.title),
      at.x,
      at.y + r(12),
    );
    const clear = free(label, titleTaken);
    if (clear) titleTaken.push(label);
    plan.sources.push({ cell, label: clear ? label : null });
  }
  if (!selected) {
    for (const e of state.extraEdges ?? [])
      if (shown.has(e.from.key) && plan.titles.length < MAX_TITLES) addTitle(e.from, false, true);
  }
  // At title zoom, name the selected note's neighbours before their links.
  if (lod >= 2 && selected) {
    for (const edge of plan.edges) {
      if (plan.titles.length >= MAX_TITLES) break;
      const other =
        edge.from.key === selected.key
          ? edge.toNote
          : edge.toNote?.key === selected.key
            ? edge.from
            : null;
      if (other && shown.has(other.key)) addTitle(other, false, true);
    }
  }
  // Prefer the arc. For short edges between neighbours, move the label off
  // the curve with a leader. The halo can cover a disc, never another label.
  for (const e of plan.edges) {
    const to = edgeEnd(e);
    if (
      !to ||
      ![state.selected, state.hovered].some((k) => k === e.from.key || k === e.toNote?.key)
    )
      continue;
    if (
      state.repoName &&
      plan.groups.length &&
      (e.kind === 'citation' || plan.edgeLabels.length >= 3)
    )
      continue;
    const text =
      e.kind === 'evidence'
        ? 'had read'
        : e.kind === 'citation'
          ? 'cites'
          : e.kind === 'anchor'
            ? 'anchors to'
            : e.kind === 'relation'
              ? (e.name ?? 'relates_to').replaceAll('_', ' ')
              : e.kind;
    const dx = to.x - e.from.x;
    const dy = to.y - e.from.y;
    let best: FramePlan['edgeLabels'][number] | undefined;
    positions: for (const rawOffset of [0, -20, 20, -40, 40]) {
      const offset = r(rawOffset);
      for (const t of [0.5, 0.4, 0.6, 0.3, 0.7]) {
        const bend = 2 * t * (1 - t) * 0.12;
        const at = worldToScreen(
          camera,
          viewport,
          e.from.x + t * dx - bend * dy,
          e.from.y + t * dy + bend * dx,
        );
        const label = {
          x: at.x,
          y: at.y + offset,
          text,
          width: text.length * char.title + 8,
          height: labelH,
          ...(offset ? { leader: at } : {}),
        };
        if (
          at.x < label.width / 2 ||
          at.x > viewport.width - label.width / 2 ||
          label.y < r(8) ||
          label.y > viewport.height - r(8)
        )
          continue;
        if (!free(label, titleTaken)) continue;
        best ??= label;
        if (clearOfDiscs(label, '')) {
          best = label;
          break positions;
        }
      }
    }
    if (best) {
      titleTaken.push(best);
      plan.edgeLabels.push(best);
    }
  }
  if (lod === 1) {
    for (const { region } of plan.folders) {
      if (region.notes.length < 8 || (region.group && region.path === state.openGroup)) {
        for (const note of region.notes)
          if (shown.has(note.key) && note !== selected) addTitle(note, false);
      }
    }
  } else {
    const byWeight = [...plan.discs]
      .filter((n) => n !== selected && n !== hovered)
      .sort((a, b) => b.note.lines - a.note.lines || (a.key < b.key ? -1 : 1));
    for (const note of byWeight) {
      if (state.repoName && plan.groups.length) {
        const capacity = Math.max(
          state.openGroup != null ? 16 : 4,
          Math.floor((viewport.width * viewport.height * Math.min(3, camera.zoom)) / 56000),
        );
        if (plan.titles.length >= capacity) break;
        const at = worldToScreen(camera, viewport, note.x, note.y);
        if (at.x < 54 || at.x > viewport.width - 54 || at.y < 10 || at.y > viewport.height - 28)
          continue;
      }
      if (plan.titles.length >= MAX_TITLES) break;
      addTitle(note, false);
    }
  }

  // Glyphs on the selection from 0.35, on every visible note above 1.2.
  if (lod === 3) {
    plan.glyphs = plan.discs.filter((n) => n.note.cites || n.note.anchored);
    plan.lineMarks = selected && shown.has(selected.key) ? selected : null;
  } else if (
    selected &&
    shown.has(selected.key) &&
    (selected.note.cites || selected.note.anchored)
  ) {
    plan.glyphs = [selected];
  }
  return plan;
}
