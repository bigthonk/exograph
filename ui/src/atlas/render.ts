// Paints a frame plan on a 2D canvas. Every colour is a design token read from the page
// (spec section 3), so the canvas follows the theme. Shapes are batched by style, so a
// frame of 1,000 notes is a few dozen draw calls.

import { edgeValidOn, passes, type Scene } from './model';
import type { Camera, Viewport } from './camera';
import type { Group, Island, PlacedNote, VaultKind } from './layout';
import { edgeEnd, outsideBounds, REEF_MIN, type FramePlan, type Label } from './lod';
import type { SceneEdgeKind } from './model';
import { readTextScale } from './textScale';

export interface Palette {
  sea: string;
  land: string;
  /** The area of one vault, on a map of several. */
  ground: string;
  coast: string;
  vault: Record<VaultKind, string>;
  fg: string;
  fgMuted: string;
  fgSubtle: string;
  surface: string;
  line: string;
  accent: string;
  focus: string;
  edge: {
    relation: string;
    citation: string;
    anchor: string;
    evidence: string;
    supersedes: string;
  };
  prov: { stated: string; inferred: string; hunch: string };
  firing: string;
  driftChanged: string;
  danger: string;
  font: string;
  /** Root font size relative to 16px, so canvas labels scale with browser font settings. */
  textScale?: number;
}

/** Reads the token sheet as the page has resolved it for the current theme. */
export function readPalette(element: Element = document.documentElement): Palette {
  const style = getComputedStyle(element);
  const get = (name: string) => style.getPropertyValue(name).trim() || '#808080';
  // The map is drawn in one ink on plain paper. Shapes and strokes tell its marks apart;
  // only a vault's name has a colour, that of its dot in the list beside the map.
  const paper = get('--map');
  const ink = get('--map-ink');
  const muted = get('--map-ink-muted');
  return {
    sea: paper,
    land: paper,
    ground: get('--map-ground'),
    surface: paper,
    line: get('--map-line'),
    coast: ink,
    fg: ink,
    fgMuted: muted,
    fgSubtle: muted,
    accent: ink,
    focus: ink,
    vault: {
      org: get('--vault-org'),
      team: get('--vault-team'),
      person: get('--vault-person'),
      agent: get('--vault-agent'),
    },
    edge: { relation: ink, citation: ink, anchor: ink, evidence: ink, supersedes: ink },
    prov: { stated: ink, inferred: ink, hunch: ink },
    firing: get('--firing'),
    driftChanged: get('--drift-changed'),
    danger: get('--danger'),
    font: getComputedStyle(document.body).fontFamily || 'system-ui, sans-serif',
    textScale: readTextScale(element),
  };
}

/** One observation line, as a mark around its note above zoom 1.2 (spec 8.1). */
export interface LineMark {
  /** circle = human, diamond = AI, hexagon = AI acting for a person. */
  shape: 'human' | 'ai' | 'ai-for-person';
  prov: 'stated' | 'inferred' | 'hunch' | null;
  superseded: boolean;
  anchored: boolean;
}

/** A pulse being painted: where, how, and how far along (0 to 1). */
export interface LivePulse {
  kind: 'hit' | 'read' | 'traverse' | 'write' | 'evidence' | 'refused';
  x: number;
  y: number;
  r: number;
  progress: number;
  /** For a traversal or trail: where it starts. */
  fromX?: number;
  fromY?: number;
  /** Reduced motion: a static outline instead of a pulse. */
  still: boolean;
}

/** What has the keyboard's focus beside the map: a vault or its folder, a note or a repository. */
export type MapFocus =
  | { kind: 'vault'; id: string; folder?: string }
  | { kind: 'note'; key: string }
  | { kind: 'repo'; id: string };

export interface DrawInput {
  plan: FramePlan;
  camera: Camera;
  viewport: Viewport;
  dpr: number;
  palette: Palette;
  selected: string | null;
  hovered: string | null;
  /** The repository under the pointer. */
  inkGroup?: string | null;
  inkFilters?: import('./model').Filters;
  inkScene?: Scene;
  inkProgress?: number;
  traceOnly?: boolean;
  projectMatches?: import('./code/mentions').ProjectMatches | null | undefined;
  previewItems?: readonly import('../api/generated').MapChild[] | undefined;
  hoveredRepo?: string | null;
  /** The focused item of the lists beside the map, ringed while they have keyboard focus. */
  treeFocus: MapFocus | null;
  neighbourhood: ReadonlySet<string> | null;
  asOf: string | null;
  lineMarks: readonly LineMark[] | null;
  pulses: readonly LivePulse[];
  counts: ReadonlyMap<string, number>;
  kinds: ReadonlyMap<string, VaultKind>;
}

function islandPath(island: Pick<Island, 'coast'>): Path2D {
  const path = new Path2D();
  const pts = island.coast;
  const n = pts.length;
  const mid = (i: number) => {
    const a = pts[i % n] ?? [0, 0];
    const b = pts[(i + 1) % n] ?? [0, 0];
    return [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2] as const;
  };
  const start = mid(0);
  path.moveTo(start[0], start[1]);
  for (let i = 1; i <= n; i++) {
    const p = pts[i % n] ?? [0, 0];
    const m = mid(i);
    path.quadraticCurveTo(p[0], p[1], m[0], m[1]);
  }
  path.closePath();
  return path;
}

const coastCache = new WeakMap<Pick<Island, 'coast'>, Path2D>();
function coastPath(island: Pick<Island, 'coast'>): Path2D {
  let path = coastCache.get(island);
  if (!path) {
    path = islandPath(island);
    coastCache.set(island, path);
  }
  return path;
}

/** A gentle arc, so edges between near neighbours do not hide behind discs. */
function arc(path: Path2D, from: { x: number; y: number }, to: { x: number; y: number }) {
  const mx = (from.x + to.x) / 2;
  const my = (from.y + to.y) / 2;
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  path.moveTo(from.x, from.y);
  path.quadraticCurveTo(mx - dy * 0.12, my + dx * 0.12, to.x, to.y);
}

/**
 * An arrowhead on `arc(from, to)` at its `from` end, pointing at `from` and touching
 * the disc of radius `r` there.
 */
function arrowAtStart(
  path: Path2D,
  from: { x: number; y: number },
  to: { x: number; y: number },
  r: number,
  zoom: number,
) {
  // The arc leaves `from` towards its control point (see `arc`).
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  const cx = (from.x + to.x) / 2 - dy * 0.12;
  const cy = (from.y + to.y) / 2 + dx * 0.12;
  const length = Math.hypot(cx - from.x, cy - from.y);
  if (length === 0) return;
  const ux = (cx - from.x) / length;
  const uy = (cy - from.y) / length;
  const tipX = from.x + ux * (r + 1.5 / zoom);
  const tipY = from.y + uy * (r + 1.5 / zoom);
  const back = 8 / zoom;
  const wing = 4 / zoom;
  path.moveTo(tipX, tipY);
  path.lineTo(tipX + ux * back - uy * wing, tipY + uy * back + ux * wing);
  path.lineTo(tipX + ux * back + uy * wing, tipY + uy * back - ux * wing);
  path.closePath();
}

function drawLabel(
  ctx: CanvasRenderingContext2D,
  label: Label,
  font: string,
  color: string,
  halo: string,
  scale = 1,
) {
  ctx.font = font;
  ctx.lineWidth = Math.max(5, Math.round(5 * scale));
  ctx.strokeStyle = halo;
  ctx.fillStyle = color;
  ctx.strokeText(label.text, label.x, label.y, label.width);
  ctx.fillText(label.text, label.x, label.y, label.width);
}

function polygon(path: Path2D, x: number, y: number, r: number, sides: number, rotation: number) {
  for (let i = 0; i < sides; i++) {
    const a = rotation + (i / sides) * Math.PI * 2;
    const px = x + Math.cos(a) * r;
    const py = y + Math.sin(a) * r;
    if (i === 0) path.moveTo(px, py);
    else path.lineTo(px, py);
  }
  path.closePath();
}

function markPath(shape: LineMark['shape'], x: number, y: number, r: number): Path2D {
  const path = new Path2D();
  if (shape === 'human') path.arc(x, y, r, 0, Math.PI * 2);
  else if (shape === 'ai') polygon(path, x, y, r * 1.2, 4, 0);
  else polygon(path, x, y, r * 1.1, 6, Math.PI / 6);
  return path;
}

function drawLineMarks(
  ctx: CanvasRenderingContext2D,
  note: PlacedNote,
  marks: readonly LineMark[],
  palette: Palette,
  zoom: number,
) {
  const size = 4.5;
  const ring = Math.max(note.r + 12, (marks.length * (size * 2.6)) / (Math.PI * 2));
  marks.forEach((mark, i) => {
    const a = -Math.PI / 2 + (i / Math.max(1, marks.length)) * Math.PI * 2;
    const x = note.x + Math.cos(a) * ring;
    const y = note.y + Math.sin(a) * ring;
    const color = mark.prov === null ? palette.fgSubtle : palette.prov[mark.prov];
    const path = markPath(mark.shape, x, y, size);
    ctx.lineWidth = 1.25 / zoom;
    ctx.setLineDash([]);
    if (mark.prov === 'stated') {
      ctx.fillStyle = color;
      ctx.fill(path);
    } else if (mark.prov === 'inferred') {
      ctx.strokeStyle = color;
      ctx.stroke(path);
      ctx.fillStyle = color;
      ctx.fill(markPath(mark.shape, x, y, size * 0.4));
    } else if (mark.prov === 'hunch') {
      ctx.strokeStyle = color;
      ctx.setLineDash([1.6, 1.4]);
      ctx.stroke(path);
      ctx.setLineDash([]);
    } else {
      ctx.strokeStyle = color;
      ctx.stroke(path);
    }
    if (mark.superseded) {
      ctx.strokeStyle = palette.fg;
      ctx.beginPath();
      ctx.moveTo(x - size * 1.5, y);
      ctx.lineTo(x + size * 1.5, y);
      ctx.stroke();
    }
    if (mark.anchored) {
      const s = size * 1.7;
      const c = size * 0.7;
      ctx.strokeStyle = palette.edge.anchor;
      ctx.beginPath();
      for (const [sx, sy] of [
        [-1, -1],
        [1, -1],
        [1, 1],
        [-1, 1],
      ] as const) {
        ctx.moveTo(x + sx * s, y + sy * (s - c));
        ctx.lineTo(x + sx * s, y + sy * s);
        ctx.lineTo(x + sx * (s - c), y + sy * s);
      }
      ctx.stroke();
    }
  });
}

/** Draws one frame. The canvas is aria-hidden; the tree carries every name. */
export function drawFrame(ctx: CanvasRenderingContext2D, input: DrawInput) {
  const { plan, camera, viewport, dpr, palette: p } = input;
  const zoom = camera.zoom;
  const sans = p.font;
  const scale = p.textScale ?? 1;
  const px = (n: number) => `${+(n * scale).toFixed(2)}px`;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = p.sea;
  ctx.fillRect(0, 0, viewport.width, viewport.height);

  // World space.
  const tx = viewport.width / 2 - camera.x * zoom;
  const ty = viewport.height / 2 - camera.y * zoom;
  ctx.setTransform(dpr * zoom, 0, 0, dpr * zoom, dpr * tx, dpr * ty);
  ctx.lineJoin = 'round';
  ctx.lineCap = 'round';

  // Separate access scopes only on the multi-vault map.
  if (!plan.groups.length && input.kinds.size > 1) {
    ctx.save();
    ctx.fillStyle = p.ground;
    ctx.strokeStyle = p.line;
    ctx.lineWidth = 0.85 / zoom;
    for (const { island, muted } of plan.islands) {
      ctx.globalAlpha = muted ? 0.35 : 1;
      const path = coastPath(island);
      ctx.fill(path);
      ctx.stroke(path);
    }
    ctx.restore();
  }

  // At low magnification show the actual membership and known cross-links
  // without changing the positions of the notes when their labels appear.
  const groupsByPath = new Map(
    (input.inkScene?.world.groups ?? [])
      .filter((g) => input.inkFilters?.folder == null || input.inkFilters.folder === g.path)
      .map((g) => [g.path, g]),
  );
  const scene = input.inkScene;
  const pivot = input.hovered ?? input.selected;
  const nearby = new Set<string>();
  if (pivot) {
    nearby.add(pivot);
    for (const e of plan.edges)
      if (e.from.key === pivot || e.toNote?.key === pivot) {
        nearby.add(e.from.key);
        if (e.toNote) nearby.add(e.toNote.key);
      }
  }
  const detail = plan.lod >= 2 && groupsByPath.size > 0;
  const local = (n: { x: number; y: number }) =>
    Math.abs(n.x - camera.x) * zoom <= viewport.width / 2 &&
    Math.abs(n.y - camera.y) * zoom <= viewport.height / 2;
  const seenPairs = new Set<string>();
  if (scene && input.inkFilters && groupsByPath.size) {
    const branches = new Path2D(),
      dots = new Path2D(),
      connections = new Path2D(),
      activePaths = new Path2D();
    const visible = new Set<string>();
    for (const note of scene.notes.values()) {
      const group = groupsByPath.get(note.folder);
      if (!group || !passes(input.inkFilters, note, group.vault)) continue;
      visible.add(note.key);
      arc(branches, { x: group.cx, y: group.cy }, note);
      if (plan.groups.some((g) => g.open && g.group.path === note.folder)) continue;
      const r = 1.65 / zoom;
      dots.moveTo(note.x + r, note.y);
      dots.arc(note.x, note.y, r, 0, Math.PI * 2);
    }
    for (const e of scene.edges) {
      const target = e.toReef ?? e.toNote;
      if (
        target &&
        visible.has(e.from.key) &&
        (!e.toNote || visible.has(e.toNote.key)) &&
        edgeValidOn(e, input.asOf)
      ) {
        const g = groupsByPath.get(e.from.folder);
        const dest = e.toNote ? groupsByPath.get(e.toNote.folder) : null;
        const hot =
          (plan.lod < 2 && (input.inkGroup === g?.path || input.inkGroup === dest?.path)) ||
          (input.hoveredRepo != null && e.toReef?.repo === input.hoveredRepo);
        const pair = [e.from.key, e.toNote?.key ?? e.toReef?.repo].sort().join('\n');
        if (seenPairs.has(pair)) continue;
        seenPairs.add(pair);
        if (input.traceOnly && !hot) continue;
        if (detail) {
          if (!local(e.from) || !local(target)) continue;
          if (pivot) continue;
          if (g !== dest && !hot && zoom > 1.15) continue;
        }
        const path = hot ? activePaths : connections;
        if (g && dest !== g) {
          const dx = (dest?.cx ?? target.x) - g.cx,
            dy = (dest?.cy ?? target.y) - g.cy;
          const bend = dx < 0 ? -0.18 : 0.18;
          path.moveTo(e.from.x, e.from.y);
          path.bezierCurveTo(
            g.cx + dx * 0.26 - dy * bend,
            g.cy + dy * 0.26 + dx * bend,
            g.cx + dx * 0.74 - dy * bend,
            g.cy + dy * 0.74 + dx * bend,
            target.x,
            target.y,
          );
        } else arc(path, e.from, target);
      }
    }
    ctx.strokeStyle = p.fg;
    ctx.lineWidth = 0.55 / zoom;
    ctx.globalAlpha = Math.max(0.05, Math.min(0.36, 0.42 / zoom - 0.14));
    if (!input.traceOnly && !pivot && plan.lod < 2) ctx.stroke(branches);
    ctx.globalAlpha =
      (plan.lod < 2 && input.inkGroup != null) ||
      input.hoveredRepo ||
      input.selected ||
      input.hovered
        ? 0.055
        : detail
          ? Math.min(0.53, 0.22 + zoom * 0.1)
          : 0.22;
    ctx.lineWidth = (detail ? 0.75 : 0.55) / zoom;
    ctx.stroke(connections);
    ctx.globalAlpha = 0.77;
    ctx.lineWidth = 0.81 / zoom;
    ctx.stroke(activePaths);
    ctx.globalAlpha = 1;
    ctx.fillStyle = p.fg;
    ctx.fill(dots);
    const match = input.projectMatches;
    const repo = match && scene.world.reefByRepo.get(match.repo);
    if (
      match &&
      repo &&
      (!detail || local(repo)) &&
      (!input.traceOnly || pivot || input.hoveredRepo)
    ) {
      ctx.save();
      ctx.setLineDash([1.3 / zoom, 3 / zoom]);
      ctx.lineWidth = 0.9 / zoom;
      for (const key of match.keys) {
        const note = scene.notes.get(key);
        if (
          !note ||
          !visible.has(key) ||
          scene.edgesByNote.get(key)?.some((e) => e.toReef === repo)
        )
          continue;
        ctx.globalAlpha =
          input.hoveredRepo === repo.repo || key === input.hovered || key === input.selected
            ? 0.9
            : 0.43;
        const path = new Path2D();
        arc(path, note, repo);
        ctx.stroke(path);
      }
      ctx.restore();
    }
  }
  for (const { reef } of plan.reefs) {
    ctx.save();
    ctx.translate(reef.x, reef.y);
    ctx.scale(1 / zoom, 1 / zoom);
    const r = Math.max(reef.r * zoom, REEF_MIN);
    const items = (input.previewItems ?? [])
      .filter((i) => i.node.startsWith(reef.repo + '/'))
      .slice(0, 75);
    const dots = new Path2D(),
      lines = new Path2D();
    for (const [i, item] of items.entries()) {
      const angle = i * 2.39996,
        dist = r * (0.48 + (0.48 * ((i * 13) % 23)) / 22);
      const x = Math.cos(angle) * dist,
        y = Math.sin(angle) * dist;
      lines.moveTo(0, 0);
      lines.quadraticCurveTo(x * 0.5 - y * 0.24, y * 0.5 + x * 0.24, x, y);
      const size = item.kind === 'dir' ? 2.55 : 1.2;
      dots.moveTo(x + size, y);
      dots.arc(x, y, size, 0, 2 * Math.PI);
      if (r > 105 && i < 16 && item.kind === 'dir') {
        ctx.textAlign = 'center';
        ctx.font = `${px(11)} monospace`;
        ctx.strokeStyle = p.sea;
        ctx.lineWidth = 3;
        const label = item.node.slice(reef.repo.length + 1);
        const yOff = Math.round(7 * scale);
        ctx.strokeText(label, x, y - yOff);
        ctx.fillStyle = p.fg;
        ctx.fillText(label, x, y - yOff);
      }
    }
    ctx.strokeStyle = p.fg;
    ctx.lineWidth = 0.75;
    ctx.stroke(lines);
    ctx.fillStyle = p.fg;
    ctx.fill(dots);
    ctx.beginPath();
    ctx.arc(0, 0, input.hoveredRepo === reef.repo ? 10 : 7, 0, Math.PI * 2);
    ctx.fill();
    ctx.beginPath();
    ctx.arc(0, 0, 2, 0, Math.PI * 2);
    ctx.fillStyle = p.sea;
    ctx.fill();
    ctx.restore();
  }

  if (plan.lod >= 1) {
    // Folder regions: the ground's edge, and a line between each two folders.
    ctx.setLineDash([4 / zoom, 4 / zoom]);
    ctx.lineWidth = 1 / zoom;
    ctx.strokeStyle = p.coast;
    ctx.globalAlpha = 0.4;
    const regions = new Path2D();
    const grounds = new Set<string>();
    for (const { region } of plan.folders) {
      if (region.group) continue;
      if (!grounds.has(region.vault)) {
        grounds.add(region.vault);
        regions.moveTo(region.cx + region.r, region.cy);
        regions.arc(region.cx, region.cy, region.r, 0, Math.PI * 2);
      }
      if (region.a0 > 0) {
        const angle = -Math.PI / 2 + region.a0;
        regions.moveTo(region.cx, region.cy);
        regions.lineTo(
          region.cx + Math.cos(angle) * region.r,
          region.cy + Math.sin(angle) * region.r,
        );
      }
    }
    ctx.stroke(regions);
    ctx.setLineDash([]);
    ctx.globalAlpha = 1;
  }

  // The sources that something drawn cites, each a sheet with its title below.
  if (plan.sources.length) {
    const sheets = new Path2D();
    for (const { cell } of plan.sources) {
      // Never too small to see: at least 10 by 12 pixels, about the same middle.
      const w = Math.max(cell.w, 10 / zoom);
      const h = Math.max(cell.h, 12 / zoom);
      sheets.rect(cell.x + (cell.w - w) / 2, cell.y + (cell.h - h) / 2, w, h);
    }
    ctx.fillStyle = p.edge.citation;
    ctx.fill(sheets);
  }

  // Edges, batched by kind.
  if (plan.edges.length) {
    const emphasised = new Set<string>();
    if (input.selected && !input.hovered) emphasised.add(input.selected);
    if (input.hovered) emphasised.add(input.hovered);
    const kinds = ['relation', 'citation', 'anchor', 'evidence', 'supersedes'] as const;
    const paths = () =>
      Object.fromEntries(kinds.map((k) => [k, new Path2D()])) as Record<SceneEdgeKind, Path2D>;
    const batches = paths();
    const strong = paths();
    // Arrowheads of supersedes edges, at the replacement (spec 8.1).
    const heads = new Path2D();
    for (const edge of plan.edges) {
      const to = edgeEnd(edge);
      if (!to) continue;
      const isStrong =
        emphasised.has(edge.from.key) ||
        (edge.toNote !== undefined && emphasised.has(edge.toNote.key));
      if (!isStrong && (input.traceOnly || pivot) && detail) continue;
      if (!isStrong && groupsByPath.size && (edge.kind === 'relation' || edge.kind === 'anchor'))
        continue;
      if (detail && isStrong && input.hovered && (input.inkProgress ?? 1) < 1) {
        // Trace the same quadratic from the hovered end. Reduced motion skips this.
        const reverse = edge.from.key !== input.hovered;
        const a = reverse ? to : edge.from,
          b = reverse ? edge.from : to;
        const dx = b.x - a.x,
          dy = b.y - a.y,
          bend = reverse ? -0.12 : 0.12;
        const cx = dx / 2 - bend * dy,
          cy = dy / 2 + bend * dx;
        const t = 1 - (1 - (input.inkProgress ?? 1)) ** 3;
        const path = strong[edge.kind];
        path.moveTo(a.x, a.y);
        path.quadraticCurveTo(
          a.x + t * cx,
          a.y + t * cy,
          a.x + 2 * t * (1 - t) * cx + t * t * dx,
          a.y + 2 * t * (1 - t) * cy + t * t * dy,
        );
      } else arc((isStrong ? strong : batches)[edge.kind], edge.from, to);
      if (edge.kind === 'supersedes') arrowAtStart(heads, edge.from, to, edge.from.r, zoom);
    }
    const style = (kind: SceneEdgeKind, alpha: number) => {
      ctx.globalAlpha = alpha;
      if (kind === 'relation') {
        ctx.strokeStyle = p.edge.relation;
        ctx.lineWidth = 1.25 / zoom;
        ctx.setLineDash([]);
        ctx.lineCap = 'round';
      } else if (kind === 'citation') {
        ctx.strokeStyle = p.edge.citation;
        ctx.lineWidth = 1.25 / zoom;
        ctx.setLineDash([5 / zoom, 4 / zoom]);
        ctx.lineCap = 'butt';
      } else if (kind === 'evidence') {
        // 1px dotted: round caps on very short dashes.
        ctx.strokeStyle = p.edge.evidence;
        ctx.lineWidth = 1 / zoom;
        ctx.setLineDash([0.01 / zoom, 3 / zoom]);
        ctx.lineCap = 'round';
      } else if (kind === 'supersedes') {
        ctx.strokeStyle = p.edge.supersedes;
        ctx.lineWidth = 1.5 / zoom;
        ctx.setLineDash([]);
        ctx.lineCap = 'round';
      } else {
        ctx.strokeStyle = p.edge.anchor;
        ctx.lineWidth = 1.5 / zoom;
        ctx.setLineDash([]);
        ctx.lineCap = 'square';
      }
    };
    for (const kind of kinds) {
      // The focused vault's edges sit quietly behind; the selection's stand out.
      style(kind, plan.lod >= 2 ? 0.22 : 0.45);
      ctx.stroke(batches[kind]);
      style(kind, 1);
      ctx.lineWidth *= detail ? 0.8 : 1.4;
      ctx.stroke(strong[kind]);
    }
    ctx.globalAlpha = 1;
    ctx.fillStyle = p.edge.supersedes;
    ctx.fill(heads);
    ctx.setLineDash([]);
    ctx.lineCap = 'round';
    ctx.globalAlpha = 1;
  }

  // Discs; hollow when no line is shown.
  if (plan.discs.length) {
    const dimmed = input.neighbourhood;
    const groups = new Map<boolean, { solid: Path2D; hollow: Path2D; faint: boolean }>();
    for (const note of plan.discs) {
      const faint =
        (detail && !!pivot && !nearby.has(note.key)) || (dimmed !== null && !dimmed.has(note.key));
      let group = groups.get(faint);
      if (!group) {
        group = { solid: new Path2D(), hollow: new Path2D(), faint };
        groups.set(faint, group);
      }
      const shown = input.asOf === null ? note.note.lines : note.note.valid_lines;
      const target = shown > 0 ? group.solid : group.hollow;
      // A group shows its discs at any zoom, so there they keep a size that can be seen.
      const r = note.r;
      target.moveTo(note.x + r, note.y);
      target.arc(note.x, note.y, r, 0, Math.PI * 2);
    }
    for (const group of groups.values()) {
      ctx.globalAlpha = group.faint ? 0.18 : 1;
      ctx.fillStyle = p.fg;
      ctx.fill(group.solid);
      ctx.lineWidth = 1.25 / zoom;
      ctx.strokeStyle = p.land;
      ctx.stroke(group.solid);
      ctx.fillStyle = p.land;
      ctx.fill(group.hollow);
      ctx.lineWidth = 1.75 / zoom;
      ctx.strokeStyle = p.fg;
      ctx.stroke(group.hollow);
    }
    ctx.globalAlpha = 1;
  }

  // Glyphs: a quotation mark for a citation, angle brackets for a code anchor, and a
  // drift mark when an anchor drifted (spec 8.1).
  if (plan.glyphs.length) {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.font = `700 ${px(12)} ${sans}`;
    for (const note of plan.glyphs) {
      const sx = (note.x - camera.x) * zoom + viewport.width / 2;
      const sy = (note.y - camera.y) * zoom + viewport.height / 2;
      if (plan.groups.length && note.key !== input.selected && note.key !== input.hovered) continue;
      const off = note.r * zoom * 0.8 + 6;
      if (note.note.cites) {
        ctx.fillStyle = p.edge.citation;
        ctx.fillText('\u201D', sx + off, sy - off + 2);
      }
      if (note.note.anchored) {
        ctx.fillStyle = p.edge.anchor;
        ctx.fillText('<>', sx - off - 2, sy - off);
        if (note.note.drifted > 0) {
          const path = new Path2D();
          polygon(path, sx - off - 2, sy - off - 11, 4.5, 3, -Math.PI / 2);
          ctx.fillStyle = p.driftChanged;
          ctx.fill(path);
        }
      }
    }
    ctx.setTransform(dpr * zoom, 0, 0, dpr * zoom, dpr * tx, dpr * ty);
  }

  if (plan.lineMarks && input.lineMarks?.length && (!detail || input.lineMarks.length <= 8)) {
    drawLineMarks(ctx, plan.lineMarks, input.lineMarks, p, zoom);
  }

  // Live pulses (M4), in world space.
  for (const pulse of input.pulses) {
    ctx.strokeStyle = p.firing;
    ctx.fillStyle = p.firing;
    if (pulse.still) {
      ctx.globalAlpha = 1;
      ctx.lineWidth = 2.5 / zoom;
      ctx.beginPath();
      ctx.arc(pulse.x, pulse.y, pulse.r + 5 / zoom, 0, Math.PI * 2);
      ctx.stroke();
      continue;
    }
    const t = pulse.progress;
    if (pulse.fromX !== undefined && pulse.fromY !== undefined) {
      ctx.globalAlpha = 1 - t * 0.6;
      const x = pulse.fromX + (pulse.x - pulse.fromX) * t;
      const y = pulse.fromY + (pulse.y - pulse.fromY) * t;
      if (pulse.kind === 'evidence') {
        // A trail back to the evidence: a line in the evidence edge's colour behind the dot.
        ctx.strokeStyle = p.edge.evidence;
        ctx.fillStyle = p.edge.evidence;
        ctx.lineWidth = 2 / zoom;
        ctx.beginPath();
        ctx.moveTo(pulse.fromX, pulse.fromY);
        ctx.lineTo(x, y);
        ctx.stroke();
      }
      ctx.beginPath();
      ctx.arc(x, y, 3.5 / zoom, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.globalAlpha = (1 - t) * 0.9;
    ctx.lineWidth = 2.5 / zoom;
    ctx.beginPath();
    ctx.arc(pulse.x, pulse.y, pulse.r + (4 + t * 18) / zoom, 0, Math.PI * 2);
    ctx.stroke();
  }
  ctx.globalAlpha = 1;

  // Rings: the selection, the hovered note, the tree's focus.
  const ring = (x: number, y: number, r: number, color: string, width: number, gap: number) => {
    ctx.strokeStyle = color;
    ctx.lineWidth = width / zoom;
    ctx.beginPath();
    ctx.arc(x, y, r + gap / zoom, 0, Math.PI * 2);
    ctx.stroke();
  };
  const notes = new Map(plan.discs.map((n) => [n.key, n]));
  const hovered = input.hovered ? notes.get(input.hovered) : undefined;
  if (hovered && hovered.key !== input.selected)
    ring(hovered.x, hovered.y, hovered.r, p.fgMuted, 1.5, 2);
  const selected = input.selected ? notes.get(input.selected) : undefined;
  if (selected) ring(selected.x, selected.y, selected.r, p.accent, 2.5, 3);
  if (input.treeFocus?.kind === 'note') {
    const n = notes.get(input.treeFocus.key);
    if (n) ring(n.x, n.y, n.r, p.focus, 2, n.key === input.selected ? 7 : 4);
  } else if (input.treeFocus?.kind === 'vault') {
    const { id, folder } = input.treeFocus;
    const place: Group | Island | undefined = plan.groups.length
      ? plan.groups.find((g) => g.group.vault === id && g.group.path === folder)?.group
      : plan.islands.find((i) => i.island.id === id)?.island;
    if (place) {
      ctx.save();
      ctx.translate(place.cx, place.cy);
      const k = 1 + 6 / zoom / place.r;
      ctx.scale(k, k);
      ctx.translate(-place.cx, -place.cy);
      ctx.strokeStyle = p.focus;
      ctx.lineWidth = 2 / zoom / k;
      ctx.stroke(coastPath(place));
      ctx.restore();
    }
  } else if (input.treeFocus?.kind === 'repo') {
    const id = input.treeFocus.id;
    const reef = plan.reefs.find((r) => r.reef.repo === id)?.reef;
    if (reef) ring(reef.x, reef.y, Math.max(reef.r, REEF_MIN / zoom), p.focus, 2, 4);
  }

  // Screen space: names and titles.
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  for (const { island, label, pill, muted } of plan.islands) {
    if (!label) continue;
    // A vault the filter hides keeps a name that can be read, without its colour.
    const ink = muted ? p.fgMuted : p.vault[island.kind];
    drawLabel(ctx, label, `600 ${px(plan.lod === 0 ? 15 : 14)} ${sans}`, ink, p.land, scale);
    if (plan.lod === 0) {
      const count = input.counts.get(island.id) ?? island.count;
      const text = pill?.text ?? `${count.toLocaleString()} ${count === 1 ? 'note' : 'notes'}`;
      ctx.font = `500 ${px(12)} ${sans}`;
      const padX = Math.round(16 * scale);
      const pillH = pill?.height ?? Math.round(20 * scale);
      const measured = ctx.measureText(text).width + padX;
      const width = pill ? Math.min(pill.width, measured) : measured;
      const cx = pill ? pill.x : label.x;
      const cy = pill ? pill.y : label.y + Math.round(16 * scale) + pillH / 2;
      const x = cx - width / 2;
      const y = cy - pillH / 2;
      ctx.fillStyle = p.surface;
      ctx.strokeStyle = p.line;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.roundRect(x, y, width, pillH, pillH / 2);
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = p.fgMuted;
      ctx.fillText(text, cx, cy + 0.5, Math.max(1, width - padX + Math.round(4 * scale)));
    }
  }
  for (const { name, count, muted } of plan.groups) {
    if (name)
      drawLabel(
        ctx,
        name,
        `italic ${px(18)} Georgia, serif`,
        muted ? p.fgMuted : p.fg,
        p.land,
        scale,
      );
    if (count) drawLabel(ctx, count, `500 ${px(12)} ${sans}`, p.fgMuted, p.land, scale);
  }
  ctx.globalAlpha = 1;
  for (const { label } of plan.sources) {
    if (label) drawLabel(ctx, label, `500 ${px(12)} ${sans}`, p.edge.citation, p.land, scale);
  }
  for (const { label } of plan.folders) {
    if (label) drawLabel(ctx, label, `600 ${px(11)} ${sans}`, p.fgMuted, p.land, scale);
  }
  for (const { label } of plan.reefs) {
    if (label) drawLabel(ctx, label, `500 ${px(12)} ${sans}`, p.coast, p.sea, scale);
  }
  const dim = input.neighbourhood;
  for (const { note, label } of plan.titles) {
    ctx.globalAlpha =
      (detail && pivot && !nearby.has(note.key)) || (dim && !dim.has(note.key)) ? 0.32 : 1;
    const strong = note.key === input.selected || note.key === input.hovered;
    if (plan.groups.length && !strong) {
      const mx = label.width / 2 + 3;
      const my = Math.round(10 * scale);
      if (
        label.x < mx ||
        label.x > viewport.width - mx ||
        label.y < my ||
        label.y > viewport.height - my
      )
        continue;
    }
    drawLabel(
      ctx,
      label,
      `${strong ? 600 : 500} ${px(12)} ${sans}`,
      strong ? p.fg : p.fgMuted,
      p.land,
      scale,
    );
  }
  ctx.globalAlpha = 1;
  for (const label of plan.edgeLabels) {
    if (!label.leader) continue;
    ctx.beginPath();
    ctx.moveTo(label.leader.x, label.leader.y);
    ctx.lineTo(label.x, label.y);
    ctx.lineWidth = 1;
    ctx.strokeStyle = p.fg;
    ctx.stroke();
  }
  for (const label of plan.edgeLabels)
    drawLabel(ctx, label, `500 ${px(12)} ${sans}`, p.fg, p.land, scale);
  if (plan.outside && pivot) {
    const { sources, links, title } = plan.outside;
    const message =
      [
        sources ? String(sources) + ' source' + (sources === 1 ? '' : 's') : '',
        links ? String(links) + ' connection' + (links === 1 ? '' : 's') : '',
      ]
        .filter(Boolean)
        .join(' · ') + ' outside view';
    ctx.font = `${px(12)} ${sans}`;
    const box = outsideBounds(viewport.width, scale);
    const cy = box.y + Math.round(box.height / 2);
    const padCitation = Math.round(40 * scale);
    const padMessage = Math.round(22 * scale);
    const citation =
      sources === 1 && !links && title && ctx.measureText(title).width + padCitation <= box.width
        ? title
        : null;
    const pad = citation ? padCitation : padMessage;
    const w = Math.min(box.width, ctx.measureText(citation ?? message).width + pad);
    const maxTextW = Math.max(1, w - pad + Math.round(8 * scale));
    ctx.fillStyle = p.surface;
    ctx.strokeStyle = p.line;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.roundRect(box.x, box.y, w, box.height, Math.round(box.height / 2));
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = p.fg;
    if (citation) {
      ctx.fillText('↗', box.x + Math.round(14 * scale), cy);
      ctx.fillText(citation, box.x + Math.round(9 * scale) + w / 2, cy, maxTextW);
    } else ctx.fillText(message, box.x + w / 2, cy, maxTextW);
  }
}
