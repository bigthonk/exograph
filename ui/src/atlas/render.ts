// Paints a frame plan on a 2D canvas. Every colour is a design token read from the page
// (spec section 3), so the canvas follows the theme. Shapes are batched by style, so a
// frame of 1,000 notes is a few dozen draw calls.

import type { Camera, Viewport } from './camera';
import type { Group, Island, PlacedNote, VaultKind } from './layout';
import { edgeEnd, keptInside, type FramePlan, type Label } from './lod';
import type { SceneEdgeKind } from './model';

export interface Palette {
  sea: string;
  land: string;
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
}

const TOKENS = {
  sea: '--sea',
  land: '--land',
  coast: '--coast',
  fg: '--fg',
  fgMuted: '--fg-muted',
  fgSubtle: '--fg-subtle',
  surface: '--surface',
  line: '--line',
  accent: '--accent',
  focus: '--focus',
  firing: '--firing',
  driftChanged: '--drift-changed',
  danger: '--danger',
} as const;

/** Reads the token sheet as the page has resolved it for the current theme. */
export function readPalette(element: Element = document.documentElement): Palette {
  const style = getComputedStyle(element);
  const get = (name: string) => style.getPropertyValue(name).trim() || '#808080';
  const base = Object.fromEntries(
    Object.entries(TOKENS).map(([key, name]) => [key, get(name)]),
  ) as Record<keyof typeof TOKENS, string>;
  return {
    ...base,
    vault: {
      org: get('--vault-org'),
      team: get('--vault-team'),
      person: get('--vault-person'),
      agent: get('--vault-agent'),
    },
    edge: {
      relation: get('--edge-relation'),
      citation: get('--edge-citation'),
      anchor: get('--edge-anchor'),
      evidence: get('--edge-evidence'),
      supersedes: get('--edge-supersedes'),
    },
    prov: {
      stated: get('--prov-stated'),
      inferred: get('--prov-inferred'),
      hunch: get('--prov-hunch'),
    },
    font: getComputedStyle(document.body).fontFamily || 'system-ui, sans-serif',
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

/** The tree's focused row, as the map can ring it. */
export type TreeFocus =
  { kind: 'vault'; id: string; folder?: string } | { kind: 'note'; key: string };

export interface DrawInput {
  plan: FramePlan;
  camera: Camera;
  viewport: Viewport;
  dpr: number;
  palette: Palette;
  selected: string | null;
  hovered: string | null;
  /** The tree's focused item, ringed while the tree has keyboard focus. */
  treeFocus: TreeFocus | null;
  neighbourhood: ReadonlySet<string> | null;
  asOf: string | null;
  lineMarks: readonly LineMark[] | null;
  pulses: readonly LivePulse[];
  counts: ReadonlyMap<string, number>;
  reefs: ReadonlyArray<{ repo: string; x: number; y: number; r: number }>;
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
) {
  ctx.font = font;
  ctx.lineWidth = 3;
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
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = p.sea;
  ctx.fillRect(0, 0, viewport.width, viewport.height);

  // World space.
  const tx = viewport.width / 2 - camera.x * zoom;
  const ty = viewport.height / 2 - camera.y * zoom;
  ctx.setTransform(dpr * zoom, 0, 0, dpr * zoom, dpr * tx, dpr * ty);
  ctx.lineJoin = 'round';
  ctx.lineCap = 'round';

  // Islands: a contour line offshore, the land, the coast.
  for (const { island, muted } of plan.groups.length ? [] : plan.islands) {
    const path = coastPath(island);
    ctx.globalAlpha = muted ? 0.35 : 1;
    ctx.save();
    ctx.translate(island.cx, island.cy);
    ctx.scale(1.06, 1.06);
    ctx.translate(-island.cx, -island.cy);
    ctx.setLineDash([6 / zoom, 6 / zoom]);
    ctx.lineWidth = 1 / zoom;
    ctx.strokeStyle = p.coast;
    ctx.globalAlpha = (muted ? 0.35 : 1) * 0.35;
    ctx.stroke(path);
    ctx.restore();
    ctx.setLineDash([]);
    ctx.globalAlpha = muted ? 0.35 : 1;
    ctx.fillStyle = p.land;
    ctx.fill(path);
    ctx.lineWidth = 1.5 / zoom;
    ctx.strokeStyle = p.coast;
    ctx.stroke(path);
  }
  // The folders of the one vault, in place of its island.
  for (const { group, muted } of plan.groups) {
    const path = coastPath(group);
    ctx.globalAlpha = muted ? 0.35 : 1;
    ctx.fillStyle = p.land;
    ctx.fill(path);
    ctx.lineWidth = 1.5 / zoom;
    ctx.strokeStyle = p.coast;
    ctx.stroke(path);
  }
  ctx.globalAlpha = 1;

  // Reefs: the code repositories notes anchor to.
  for (const reef of input.reefs) {
    const path = new Path2D();
    polygon(path, reef.x, reef.y, Math.max(reef.r, 9 / zoom), 6, Math.PI / 6);
    ctx.fillStyle = p.surface;
    ctx.fill(path);
    ctx.lineWidth = 1.5 / zoom;
    ctx.strokeStyle = p.edge.anchor;
    ctx.stroke(path);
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
    if (input.selected) emphasised.add(input.selected);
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
      arc((isStrong ? strong : batches)[edge.kind], edge.from, to);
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
      ctx.lineWidth *= 1.4;
      ctx.stroke(strong[kind]);
    }
    ctx.globalAlpha = 1;
    ctx.fillStyle = p.edge.supersedes;
    ctx.fill(heads);
    ctx.setLineDash([]);
    ctx.lineCap = 'round';
    ctx.globalAlpha = 1;
  }

  // Discs, by vault kind; hollow when no line is shown.
  if (plan.discs.length) {
    const dimmed = input.neighbourhood;
    const groups = new Map<
      string,
      { solid: Path2D; hollow: Path2D; faint: boolean; color: string }
    >();
    for (const note of plan.discs) {
      const faint = dimmed !== null && !dimmed.has(note.key);
      const kind = input.kinds.get(note.note.vault) ?? 'org';
      const id = `${kind}${faint ? ':f' : ''}`;
      let group = groups.get(id);
      if (!group) {
        group = { solid: new Path2D(), hollow: new Path2D(), faint, color: p.vault[kind] };
        groups.set(id, group);
      }
      const shown = input.asOf === null ? note.note.lines : note.note.valid_lines;
      const target = shown > 0 ? group.solid : group.hollow;
      // A group shows its discs at any zoom, so there they keep a size that can be seen.
      const r = plan.groups.length ? Math.max(note.r, 3.5 / zoom) : note.r;
      target.moveTo(note.x + r, note.y);
      target.arc(note.x, note.y, r, 0, Math.PI * 2);
    }
    for (const group of groups.values()) {
      ctx.globalAlpha = group.faint ? 0.18 : 1;
      ctx.fillStyle = group.color;
      ctx.fill(group.solid);
      ctx.lineWidth = 1.25 / zoom;
      ctx.strokeStyle = p.land;
      ctx.stroke(group.solid);
      ctx.fillStyle = p.land;
      ctx.fill(group.hollow);
      ctx.lineWidth = 1.75 / zoom;
      ctx.strokeStyle = group.color;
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
    ctx.font = `700 12px ${sans}`;
    for (const note of plan.glyphs) {
      const sx = (note.x - camera.x) * zoom + viewport.width / 2;
      const sy = (note.y - camera.y) * zoom + viewport.height / 2;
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

  if (plan.lineMarks && input.lineMarks?.length) {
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
  }

  // Screen space: names and titles.
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  for (const { island, label, muted } of plan.islands) {
    if (!label) continue;
    ctx.globalAlpha = muted ? 0.5 : 1;
    const ink = p.vault[island.kind];
    drawLabel(ctx, label, `600 ${plan.lod === 0 ? 15 : 14}px ${sans}`, ink, p.land);
    if (plan.lod === 0) {
      const count = input.counts.get(island.id) ?? island.count;
      const text = `${count.toLocaleString()} ${count === 1 ? 'note' : 'notes'}`;
      ctx.font = `500 12px ${sans}`;
      const width = ctx.measureText(text).width + 16;
      const x = label.x - width / 2;
      const y = label.y + 16;
      ctx.fillStyle = p.surface;
      ctx.strokeStyle = p.line;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.roundRect(x, y, width, 20, 10);
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = p.fgMuted;
      ctx.fillText(text, label.x, y + 10.5);
    }
  }
  ctx.globalAlpha = 1;
  for (const { name, count, muted } of plan.groups) {
    ctx.globalAlpha = muted ? 0.5 : 1;
    if (name) drawLabel(ctx, name, `600 15px ${sans}`, p.fg, p.land);
    if (count) drawLabel(ctx, count, `500 12px ${sans}`, p.fgMuted, p.land);
  }
  ctx.globalAlpha = 1;
  for (const { label } of plan.sources) {
    if (label) drawLabel(ctx, label, `500 12px ${sans}`, p.edge.citation, p.land);
  }
  for (const { label } of plan.folders) {
    if (label) drawLabel(ctx, label, `600 11px ${sans}`, p.fgMuted, p.land);
  }
  {
    for (const reef of input.reefs) {
      const sx = (reef.x - camera.x) * zoom + viewport.width / 2;
      const sy = (reef.y - camera.y) * zoom + viewport.height / 2 + Math.max(reef.r * zoom, 9);
      drawLabel(
        ctx,
        {
          text: reef.repo,
          x: keptInside(sx, Math.min(240, reef.repo.length * 6.9), viewport.width),
          y: sy + 12,
          width: 240,
          height: 16,
        },
        `500 12px ${sans}`,
        p.coast,
        p.sea,
      );
    }
  }
  const dim = input.neighbourhood;
  for (const { note, label } of plan.titles) {
    ctx.globalAlpha = dim && !dim.has(note.key) ? 0.3 : 1;
    const strong = note.key === input.selected || note.key === input.hovered;
    drawLabel(ctx, label, `${strong ? 600 : 500} 12px ${sans}`, p.fg, p.land);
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
  for (const label of plan.edgeLabels) drawLabel(ctx, label, `500 12px ${sans}`, p.fg, p.land);
}
