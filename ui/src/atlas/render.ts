// Paints a frame plan on a 2D canvas. Every colour is a design token read from the page
// (spec section 3), so the canvas follows the theme. Shapes are batched by style, so a
// frame of 1,000 notes is a few dozen draw calls.

import type { Camera, Viewport } from './camera';
import type { Island, PlacedNote, VaultKind } from './layout';
import type { FramePlan, Label } from './lod';
import type { SceneEdge, SceneEdgeKind } from './model';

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

export interface DrawInput {
  plan: FramePlan;
  camera: Camera;
  viewport: Viewport;
  dpr: number;
  palette: Palette;
  selected: string | null;
  hovered: string | null;
  /** The tree's focused item, ringed while the tree has keyboard focus. */
  treeFocus: { kind: 'vault'; id: string } | { kind: 'note'; key: string } | null;
  neighbourhood: ReadonlySet<string> | null;
  asOf: string | null;
  lineMarks: readonly LineMark[] | null;
  pulses: readonly LivePulse[];
  counts: ReadonlyMap<string, number>;
  reefs: ReadonlyArray<{ repo: string; x: number; y: number; r: number }>;
  shelves: ReadonlyMap<string, ReadonlyArray<{ x: number; y: number; w: number; h: number }>>;
  kinds: ReadonlyMap<string, VaultKind>;
}

function islandPath(island: Island): Path2D {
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

const coastCache = new WeakMap<Island, Path2D>();
function coastPath(island: Island): Path2D {
  let path = coastCache.get(island);
  if (!path) {
    path = islandPath(island);
    coastCache.set(island, path);
  }
  return path;
}

function edgeEnd(edge: SceneEdge): { x: number; y: number } | null {
  if (edge.toNote) return edge.toNote;
  if (edge.toReef) return edge.toReef;
  if (edge.toShelf) return { x: edge.toShelf.x + edge.toShelf.w / 2, y: edge.toShelf.y };
  return null;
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
  for (const { island, muted } of plan.islands) {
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

    // The source shelves.
    const shelves = new Path2D();
    for (const id of plan.visibleVaults) {
      for (const cell of input.shelves.get(id) ?? []) shelves.rect(cell.x, cell.y, cell.w, cell.h);
    }
    ctx.fillStyle = p.edge.citation;
    ctx.globalAlpha = 0.7;
    ctx.fill(shelves);
    ctx.globalAlpha = 1;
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
      target.moveTo(note.x + note.r, note.y);
      target.arc(note.x, note.y, note.r, 0, Math.PI * 2);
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
    const id = input.treeFocus.id;
    const island = plan.islands.find((i) => i.island.id === id)?.island;
    if (island) {
      ctx.save();
      ctx.translate(island.cx, island.cy);
      const k = 1 + 6 / zoom / island.r;
      ctx.scale(k, k);
      ctx.translate(-island.cx, -island.cy);
      ctx.strokeStyle = p.focus;
      ctx.lineWidth = 2 / zoom / k;
      ctx.stroke(coastPath(island));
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
  for (const { label } of plan.folders) {
    if (label) drawLabel(ctx, label, `600 11px ${sans}`, p.fgMuted, p.land);
  }
  {
    for (const reef of input.reefs) {
      const sx = (reef.x - camera.x) * zoom + viewport.width / 2;
      const sy = (reef.y - camera.y) * zoom + viewport.height / 2 + Math.max(reef.r * zoom, 9);
      drawLabel(
        ctx,
        { text: reef.repo, x: sx, y: sy + 12, width: 240, height: 16 },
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
  // Relation types along the selection's and hovered note's edges.
  for (const edge of plan.edges) {
    if (edge.kind !== 'relation' || !edge.toNote || !edge.name) continue;
    const touches = [input.selected, input.hovered].some(
      (k) => k !== null && (edge.from.key === k || edge.toNote?.key === k),
    );
    if (!touches) continue;
    const mx = ((edge.from.x + edge.toNote.x) / 2 - camera.x) * zoom + viewport.width / 2;
    const my = ((edge.from.y + edge.toNote.y) / 2 - camera.y) * zoom + viewport.height / 2;
    drawLabel(
      ctx,
      { text: edge.name, x: mx, y: my, width: 200, height: 14 },
      `500 11px ${sans}`,
      p.fgMuted,
      p.land,
    );
  }
  ctx.globalAlpha = 1;
}
