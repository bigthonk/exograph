import { worldToScreen, type Camera, type Viewport } from './camera';
import type { EngineInputs } from './engine';
import { edgeEnd } from './lod';
import { edgeValidOn, passes, type SceneEdge } from './model';
import type { PlacedNote } from './layout';
import type { Palette } from './render';

type Point = { x: number; y: number };
type MapState = Pick<
  EngineInputs,
  'scene' | 'asOf' | 'completeVaults' | 'filters' | 'focusedVault'
>;
function id(e: SceneEdge) {
  return JSON.stringify([
    e.from.key,
    e.kind,
    e.name,
    e.toNote?.key,
    e.toShelf?.vault,
    e.toShelf?.path,
    e.toReef?.repo,
  ]);
}

function eligible(s: MapState, e: SceneEdge) {
  return (
    passes(s.filters, e.from, s.focusedVault) &&
    (!e.toNote || passes(s.filters, e.toNote, s.focusedVault)) &&
    edgeValidOn(e, s.asOf) &&
    edgeEnd(e)
  );
}

// Only compare complete listings that were already on screen at Now.
export function additions(before: MapState, next: MapState) {
  const notes: PlacedNote[] = [],
    edges: SceneEdge[] = [];
  if (before.asOf !== null || next.asOf !== null || before.scene === next.scene)
    return { notes, edges };
  const ready = (v: string) =>
    before.completeVaults.has(v) &&
    next.completeVaults.has(v) &&
    before.scene.vaults.has(v) &&
    next.scene.vaults.has(v);
  for (const n of next.scene.notes.values()) {
    if (
      ready(n.note.vault) &&
      !before.scene.notes.has(n.key) &&
      passes(next.filters, n, next.focusedVault)
    )
      notes.push(n);
  }
  const seen = new Set(before.scene.edges.map(id));
  for (const e of next.scene.edges) {
    if (
      !ready(e.from.note.vault) ||
      (e.toNote && !ready(e.toNote.note.vault)) ||
      (e.toShelf && !ready(e.toShelf.vault)) ||
      (e.toReef && !before.scene.world.reefs.some((r) => r.repo === e.toReef?.repo))
    )
      continue;
    const key = id(e);
    if (!seen.has(key) && eligible(next, e)) {
      edges.push(e);
      seen.add(key);
    }
  }
  return { notes, edges };
}

export type Additions = ReturnType<typeof additions>;
/** How many new links, and how many new notes, are drawn. The label counts them all. */
export const GROWN_AT_ONCE = 8;
export type Growth = Additions & {
  start: number;
  author?: string;
  /** Links that Live has drawn already (liveOverlay/): counted, and not drawn again. */
  told?: ReadonlySet<SceneEdge> | undefined;
};
const clamp = (v: number) => Math.max(0, Math.min(1, v));
const ease = (v: number) => v * v * (3 - 2 * v);
export function drawGrowth(
  ctx: CanvasRenderingContext2D,
  g: Growth,
  c: Camera,
  v: Viewport,
  dpr: number,
  { fg: ink, sea: paper, textScale }: Pick<Palette, 'fg' | 'sea' | 'textScale'>,
  now: number,
  still: boolean,
  topOffset = 14,
) {
  const elapsed = now - g.start;
  const screen = (p: Point) => worldToScreen(c, v, p.x, p.y);
  ctx.save();
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const fade = still ? 1 : clamp((3000 - elapsed) / 650);
  ctx.globalAlpha = fade;
  const dot = (p: Point, r: number, color: string) => {
    ctx.beginPath();
    ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
    ctx.fillStyle = color;
    ctx.fill();
  };
  function bloom(p: Point, delay: number) {
    const t = still ? 0.36 : clamp((elapsed - delay) / 1050);
    if (t <= 0 || t >= 1) return;
    const u = 1 - (1 - t) ** 3;
    ctx.save();
    ctx.strokeStyle = ink;
    ctx.globalAlpha = fade * (1 - t) ** 2;
    ctx.lineWidth = 1.3;
    ctx.beginPath();
    ctx.arc(p.x, p.y, 7 + 27 * u, 0, Math.PI * 2);
    ctx.stroke();
    if (!still)
      for (let i = 0; i < 9; i++) {
        const angle = (i * Math.PI * 2) / 9;
        const r = 5 + (i % 2 ? 19 : 33) * u;
        dot({ x: p.x + r * Math.cos(angle), y: p.y + r * Math.sin(angle) }, 1.35 * (1 - t), ink);
      }
    ctx.globalAlpha = fade * clamp((1 - t) * 4);
    const radius = still ? 5 : 4 + 4 * Math.sin(Math.PI * u);
    dot(p, radius + 2, paper);
    dot(p, radius, ink);
    ctx.restore();
  }
  const links = g.edges.filter((e) => !g.told?.has(e)).slice(0, GROWN_AT_ONCE);
  for (const [i, e] of links.entries()) {
    const end = edgeEnd(e);
    if (!end) continue;
    const a = screen(e.from),
      b = screen(end);
    const delay = 120 + i * 105;
    const t = still ? 1 : ease(clamp((elapsed - delay) / 720));
    if (!t) continue;
    const control = {
      x: (a.x + b.x) / 2 - (b.y - a.y) * 0.12,
      y: (a.y + b.y) / 2 + (b.x - a.x) * 0.12,
    };
    const mix = (x: Point, y: Point) => ({ x: x.x + (y.x - x.x) * t, y: x.y + (y.y - x.y) * t });
    const q = mix(a, control),
      head = mix(q, mix(control, b));
    ctx.beginPath();
    ctx.moveTo(a.x, a.y);
    ctx.quadraticCurveTo(q.x, q.y, head.x, head.y);
    ctx.strokeStyle = paper;
    ctx.lineWidth = 3.7;
    ctx.stroke();
    ctx.strokeStyle = ink;
    ctx.lineWidth = 1.2;
    ctx.stroke();
    if (t < 1) {
      dot(head, 5, paper);
      dot(head, 3, ink);
    }
    bloom(b, delay + 665);
  }
  for (const [i, n] of g.notes.slice(0, GROWN_AT_ONCE).entries()) bloom(screen(n), i * 85);
  const counts = [
    g.notes.length ? `+${g.notes.length} ${g.notes.length === 1 ? 'note' : 'notes'}` : '',
    g.edges.length ? `+${g.edges.length} ${g.edges.length === 1 ? 'link' : 'links'}` : '',
  ]
    .filter(Boolean)
    .join('   ');
  const summary = [g.author, counts].filter(Boolean).join('   ·   ');
  const scale = textScale ?? 1;
  ctx.font = `500 ${+(12 * scale).toFixed(2)}px system-ui`;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  const pillH = Math.round(31 * scale);
  const w = Math.min(v.width - 16, ctx.measureText(summary).width + Math.round(34 * scale));
  const y = topOffset + (still ? 0 : 9 * (1 - ease(clamp(elapsed / 300))));
  ctx.fillStyle = ink;
  ctx.beginPath();
  ctx.roundRect(14, y, w, pillH, Math.round(pillH / 2));
  ctx.fill();
  ctx.fillStyle = paper;
  ctx.fillText(summary, 14 + w / 2, y + pillH / 2, Math.max(1, w - 18));
  ctx.restore();
}
