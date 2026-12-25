// One picture of the movie: a plan and a time in, pixels out. The same plan and time give
// the same picture, so pictures can be drawn in any order and the still is the video's
// last one. It draws on the canvas it is given and reads nothing else.

import type { MoviePlan, PlannedCaption, PlannedEdge, PlannedNode, Span } from './plan';

/** The picture's own colours: it leaves the app, so it does not follow the app's theme. */
const INK = {
  light: { ground: '#ffffff', line: '#9a9a9a', point: '#141414', text: '#3a3a3a' },
  dark: { ground: '#0e0e0e', line: '#6a6a6a', point: '#f0f0f0', text: '#c8c8c8' },
} as const;

const clamp = (v: number) => Math.max(0, Math.min(1, v));
const ease = (v: number) => v * v * (3 - 2 * v);

/**
 * How much of an item is there: 0 is gone, 1 is settled. `age` runs from 0 to 1 while it
 * comes in and stays 1 after. A span that starts at -Infinity or ends at Infinity has no
 * coming or going.
 */
function presence(spans: readonly Span[], ms: number, settleMs: number, delay = 0) {
  let age = 0;
  let left = 1;
  for (const { start, end } of spans) {
    if (ms < start) break;
    age = clamp(((ms - start) / settleMs - delay) / (1 - delay));
    left = ms < end ? 1 : 1 - clamp((ms - end) / (settleMs / 2));
  }
  return { age, left };
}

/** Draws the movie's picture at `ms`. The canvas must be the plan's width and height. */
export function drawMovie(ctx: CanvasRenderingContext2D, plan: MoviePlan, ms: number): void {
  const ink = INK[plan.theme];
  ctx.save();
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.globalAlpha = 1;
  ctx.fillStyle = ink.ground;
  ctx.fillRect(0, 0, plan.width, plan.height);

  ctx.lineCap = 'round';
  ctx.lineWidth = Math.max(1, Math.min(plan.width, plan.height) / 600);
  ctx.strokeStyle = ink.line;
  drawEdges(ctx, plan, ms);
  drawNodes(ctx, plan, ms, ink);
  ctx.globalAlpha = 1;
  ctx.fillStyle = ink.text;
  drawCaption(ctx, plan, ms);
  ctx.restore();
}

function drawEdges(ctx: CanvasRenderingContext2D, plan: MoviePlan, ms: number) {
  const full = plan.motion === 'full';
  for (const edge of plan.edges) {
    // A line sets out once the points it joins have begun to show.
    const { age, left } = presence(edge.spans, ms, plan.settleMs, 0.25);
    if (age === 0 || left === 0) continue;
    ctx.globalAlpha = left * (full ? 1 : age);
    // A path for each line: one path for many lines takes several times as long to draw.
    ctx.beginPath();
    curve(ctx, edge, full ? ease(age) : 1);
    ctx.stroke();
  }
}

/** The first `part` of a line, from its `a` end. */
function curve(ctx: CanvasRenderingContext2D, e: PlannedEdge, part: number) {
  const mix = (a: number, b: number) => a + (b - a) * part;
  const qx = mix(e.ax, e.cx);
  const qy = mix(e.ay, e.cy);
  ctx.moveTo(e.ax, e.ay);
  ctx.quadraticCurveTo(qx, qy, mix(qx, mix(e.cx, e.bx)), mix(qy, mix(e.cy, e.by)));
}

function drawNodes(
  ctx: CanvasRenderingContext2D,
  plan: MoviePlan,
  ms: number,
  ink: { ground: string; point: string },
) {
  const rim = Math.max(1, Math.min(plan.width, plan.height) / 480);
  const settled: PlannedNode[] = [];
  const changing: Array<{ node: PlannedNode; age: number; left: number }> = [];
  for (const node of plan.nodes) {
    const { age, left } = presence(node.spans, ms, plan.settleMs);
    if (age === 0 || left === 0) continue;
    if (age === 1 && left === 1) settled.push(node);
    else changing.push({ node, age, left });
  }
  // A rim of the ground's colour keeps a point apart from the lines that pass under it.
  const passes = [
    { style: ink.ground, extra: rim },
    { style: ink.point, extra: 0 },
  ];
  ctx.globalAlpha = 1;
  for (const { style, extra } of passes) {
    ctx.fillStyle = style;
    for (const { x, y, r } of settled) {
      disc(ctx, x, y, r + extra);
      ctx.fill();
    }
  }
  const full = plan.motion === 'full';
  const reach = Math.min(plan.width, plan.height) * 0.04;
  for (const { node, age, left } of changing) {
    const out = 1 - (1 - age) ** 3;
    ctx.globalAlpha = left * (full ? clamp(age * 4) : age);
    for (const { style, extra } of passes) {
      ctx.fillStyle = style;
      disc(ctx, node.x, node.y, (full ? node.r * out : node.r) + extra);
      ctx.fill();
    }
    if (!full || age === 1) continue;
    // One ring that widens and fades marks a point as new.
    ctx.globalAlpha = left * 0.6 * (1 - age) ** 2;
    ctx.strokeStyle = ink.point;
    disc(ctx, node.x, node.y, node.r + reach * out);
    ctx.stroke();
  }
}

function disc(ctx: CanvasRenderingContext2D, x: number, y: number, r: number) {
  ctx.beginPath();
  ctx.arc(x, y, r, 0, Math.PI * 2);
}

function drawCaption(ctx: CanvasRenderingContext2D, plan: MoviePlan, ms: number) {
  const caption = plan.captions.find((c) => ms >= c.start && ms < c.end);
  if (!caption) return;
  ctx.globalAlpha = clamp(captionAge(caption, ms));
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.direction = 'inherit';
  const room = plan.width * 0.88;
  let size = plan.captionBand * 0.36;
  let lines = wrapped(ctx, caption.text, size, room);
  while (lines === null && size > 5) {
    size *= 0.9;
    lines = wrapped(ctx, caption.text, size, room);
  }
  // At the smallest size the text is pressed into the width: it is never cut off.
  const rows = lines ?? [caption.text];
  const middle = plan.height - plan.captionBand * 0.58;
  rows.forEach((row, i) => {
    const y = middle + (i - (rows.length - 1) / 2) * size * 1.25;
    ctx.fillText(row, plan.width / 2, y, room);
  });
}

/** Half a second to fade in; the opening caption is there from the start. */
const captionAge = (c: PlannedCaption, ms: number) =>
  c.start === -Infinity ? 1 : (ms - c.start) / 500;

/** The text on one or two lines of `room`, or null when it needs a smaller size. */
function wrapped(
  ctx: CanvasRenderingContext2D,
  text: string,
  size: number,
  room: number,
): string[] | null {
  ctx.font = `500 ${size.toFixed(1)}px system-ui, sans-serif`;
  const fits = (row: string) => ctx.measureText(row).width <= room;
  if (fits(text)) return [text];
  const words = text.split(' ');
  for (let n = words.length - 1; n > 0; n--) {
    const first = words.slice(0, n).join(' ');
    if (!fits(first)) continue;
    const second = words.slice(n).join(' ');
    return fits(second) ? [first, second] : null;
  }
  return null;
}
