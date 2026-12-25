// From timed frames to a plan of the movie: which points and lines there are, where each
// sits, and from when to when it is there. The plan holds places and times of the movie
// only. No id, no date and nothing of a frame outside the period is in it.

import { safeCaption } from './captions';
import {
  MovieError,
  type MovieCaption,
  type MovieFrame,
  type MovieInput,
  type MovieLook,
  type MovieNode,
} from './types';

/** What one movie may be made from. More than this cannot be told apart on a picture. */
export const LIMITS = { frames: 1000, nodes: 5000, edges: 10_000, captions: 20 } as const;

/** Movie time in milliseconds: there from `start` until `end`. */
export interface Span {
  /** -Infinity: there when the movie opens. */
  start: number;
  /** Infinity: there when it closes. */
  end: number;
}

/** A point on the picture, in pixels. */
export interface PlannedNode {
  x: number;
  y: number;
  r: number;
  spans: readonly Span[];
}

/** A curve on the picture, in pixels: its two ends and its control point. */
export interface PlannedEdge {
  ax: number;
  ay: number;
  cx: number;
  cy: number;
  bx: number;
  by: number;
  spans: readonly Span[];
}

export interface PlannedCaption extends Span {
  text: string;
}

export interface MoviePlan {
  width: number;
  height: number;
  fps: number;
  /** How many pictures the video has. */
  pictures: number;
  durationMs: number;
  theme: 'light' | 'dark';
  motion: 'full' | 'reduced';
  nodes: readonly PlannedNode[];
  edges: readonly PlannedEdge[];
  captions: readonly PlannedCaption[];
  /** The height kept free under the graph for the captions. */
  captionBand: number;
  /** How long a point or line takes to come or go. */
  settleMs: number;
  opening: { points: number; links: number };
  ending: { points: number; links: number };
}

/** A caption is on screen at least this long, so it can be read and never flickers. */
const CAPTION_MS = 1000;
/** How far a line bows out, as a part of its length. */
const BOW = 0.12;

interface Building {
  spans: Span[];
  /** The number of the last frame that had it. */
  seen: number;
}
interface BuildingNode extends Building {
  x: number;
  y: number;
  r: number | undefined;
}
interface BuildingEdge extends Building {
  from: BuildingNode;
  to: BuildingNode;
}

export function planMovie(input: MovieInput, look: MovieLook = {}): MoviePlan {
  const { width, height, fps, pictures, theme, motion } = checkedLook(look);
  const durationMs = (pictures * 1000) / fps;
  const { shown, from, to } = framesOf(input);

  // The opening picture stands for a moment. The graph then grows until what came last has
  // settled, and stands complete for the last tenth.
  const opens = durationMs * 0.05;
  const settleMs = Math.min(1200, durationMs * 0.1);
  const grown = durationMs * 0.9 - settleMs;
  const movieTime = (at: number) =>
    to === from ? opens : opens + ((at - from) / (to - from)) * (grown - opens);

  const nodes = new Map<string, BuildingNode>();
  const edges = new Map<string, BuildingEdge>();
  const count = { points: 0, links: 0 };
  let opening = count;
  let ending = count;
  shown.forEach((frame, i) => {
    const start = frame.at <= from ? -Infinity : movieTime(frame.at);
    readNodes(frame, i, start, nodes);
    readEdges(frame, i, start, nodes, edges);
    leave(nodes, i, start);
    leave(edges, i, start);
    ending = { points: present(nodes, i), links: present(edges, i) };
    if (start === -Infinity) opening = ending;
  });

  const captions = captionsOf(input.captions ?? [], from, to, movieTime, durationMs);
  const captionBand = captions.length > 0 ? Math.round(Math.min(width, height) * 0.13) : 0;
  return {
    width,
    height,
    fps,
    pictures,
    durationMs,
    theme,
    motion,
    ...placed([...nodes.values()], [...edges.values()], width, height - captionBand),
    captions,
    captionBand,
    settleMs,
    opening,
    ending,
  };
}

function checkedLook(look: MovieLook) {
  const { durationMs = 30_000, fps = 30, width = 1280, height = 720 } = look;
  const { theme = 'light', motion = 'full' } = look;
  const bad = (what: string) => new MovieError('bad-options', what);
  if (!(durationMs >= 5000 && durationMs <= 60_000)) {
    throw bad('A movie lasts from 5 to 60 seconds.');
  }
  if (!(Number.isInteger(fps) && fps >= 10 && fps <= 60)) {
    throw bad('A movie has from 10 to 60 pictures a second.');
  }
  for (const side of [width, height]) {
    if (!(Number.isInteger(side) && side % 2 === 0 && side >= 160 && side <= 1920)) {
      throw bad('Width and height are even numbers from 160 to 1920.');
    }
  }
  // Either way up, or any shape with as many pixels: the codec level asked for covers it.
  if (width * height > 1920 * 1080) {
    throw bad('A picture has at most as many pixels as one of 1920 by 1080.');
  }
  return { width, height, fps, pictures: Math.round((durationMs * fps) / 1000), theme, motion };
}

/** The frames the period shows: the last one at or before its start, then those inside it. */
function framesOf(input: MovieInput): { shown: MovieFrame[]; from: number; to: number } {
  const { frames, period } = input;
  const first = frames[0];
  const last = frames.at(-1);
  if (!first || !last) throw new MovieError('bad-frames', 'There is no frame to draw.');
  if (frames.length > LIMITS.frames) {
    throw new MovieError('too-many', `A movie is made from at most ${LIMITS.frames} frames.`);
  }
  inOrder(frames, 'bad-frames', 'Frame');
  const from = period?.from ?? first.at;
  const to = period?.to ?? last.at;
  if (!Number.isFinite(from) || !Number.isFinite(to) || (period && from >= to)) {
    throw new MovieError('bad-period', 'The period has no start before its end.');
  }
  const next = frames.findIndex((f) => f.at > from);
  const start = next < 0 ? frames.length - 1 : Math.max(0, next - 1);
  const shown = frames.slice(start).filter((f) => f.at <= to);
  if (shown.length === 0) throw new MovieError('bad-period', 'The period has no frame in it.');
  return { shown, from, to };
}

function inOrder(
  items: ReadonlyArray<{ at: number }>,
  code: 'bad-frames' | 'bad-caption',
  name: string,
) {
  let before = -Infinity;
  items.forEach(({ at }, i) => {
    if (!Number.isFinite(at)) throw new MovieError(code, `${name} ${i + 1} has no time.`);
    if (at <= before) {
      throw new MovieError(code, `${name} ${i + 1} is not later than the one before it.`);
    }
    before = at;
  });
}

function enter<T extends Building>(items: Map<string, T>, key: string, i: number, make: () => T) {
  let item = items.get(key);
  if (!item) {
    item = make();
    items.set(key, item);
  }
  item.seen = i;
  return item;
}

/** Opens a span for what this frame has and the one before had not. */
function open(item: Building, start: number) {
  const last = item.spans.at(-1);
  if (last?.end !== Infinity) item.spans.push({ start, end: Infinity });
}

/** Closes the span of what the frame before had and this one has not. */
function leave(items: ReadonlyMap<string, Building>, i: number, at: number) {
  for (const item of items.values()) {
    const last = item.spans.at(-1);
    if (item.seen !== i && last?.end === Infinity) last.end = at;
  }
}

function present(items: ReadonlyMap<string, Building>, i: number): number {
  let n = 0;
  for (const item of items.values()) if (item.seen === i) n += 1;
  return n;
}

/** Far enough for any layout, and near enough that sums and squares stay finite. */
const inPlane = (v: number) => Number.isFinite(v) && Math.abs(v) <= 1e9;

function readNodes(frame: MovieFrame, i: number, start: number, nodes: Map<string, BuildingNode>) {
  const bad = (n: number, why: string) =>
    new MovieError('bad-frames', `Point ${n + 1} of the period's frame ${i + 1} ${why}.`);
  frame.nodes.forEach(({ id, x, y, r }: MovieNode, n) => {
    if (typeof id !== 'string' || id === '') throw bad(n, 'has no id');
    if (!inPlane(x) || !inPlane(y)) throw bad(n, 'has no place');
    if (r !== undefined && !(inPlane(r) && r >= 0)) throw bad(n, 'has no usable radius');
    if (nodes.get(id)?.seen === i) throw bad(n, 'is there twice');
    const node = enter(nodes, id, i, () => ({ x, y, r, spans: [], seen: i }));
    // One place for the whole movie: that of the last frame that has the point. The frames
    // of a layout that shifts as it grows then still agree on where the graph ends.
    node.x = x;
    node.y = y;
    node.r = r;
    open(node, start);
    if (nodes.size > LIMITS.nodes) {
      throw new MovieError('too-many', `A movie shows at most ${LIMITS.nodes} points.`);
    }
  });
}

function readEdges(
  frame: MovieFrame,
  i: number,
  start: number,
  nodes: ReadonlyMap<string, BuildingNode>,
  edges: Map<string, BuildingEdge>,
) {
  frame.edges.forEach((edge, n) => {
    const from = nodes.get(edge.from);
    const to = nodes.get(edge.to);
    // A line to a point that is not shown would say that something is hidden there.
    if (from?.seen !== i || to?.seen !== i) {
      throw new MovieError(
        'bad-frames',
        `Line ${n + 1} of the period's frame ${i + 1} has an end that is not in the frame.`,
      );
    }
    if (from === to) return;
    const key = JSON.stringify([edge.from, edge.to]);
    open(
      enter(edges, key, i, () => ({ from, to, spans: [], seen: i })),
      start,
    );
    if (edges.size > LIMITS.edges) {
      throw new MovieError('too-many', `A movie shows at most ${LIMITS.edges} lines.`);
    }
  });
}

function captionsOf(
  captions: readonly MovieCaption[],
  from: number,
  to: number,
  movieTime: (at: number) => number,
  durationMs: number,
): PlannedCaption[] {
  if (captions.length > LIMITS.captions) {
    throw new MovieError('too-many', `A movie has at most ${LIMITS.captions} captions.`);
  }
  inOrder(captions, 'bad-caption', 'Caption');
  const planned: PlannedCaption[] = [];
  captions.forEach(({ at, text }, i) => {
    // Every caption is checked, also one outside the period: it was meant to be shown.
    const line = safeCaption(text, i);
    if (at > to) return;
    const start = at <= from ? -Infinity : movieTime(at);
    const before = planned.at(-1);
    // As with frames, the last one at or before the start still stands when the movie opens.
    if (start === -Infinity) planned.length = 0;
    else if (before) before.end = start;
    planned.push({ text: line, start, end: Infinity });
  });
  for (const c of planned) {
    if (Math.min(c.end, durationMs) - Math.max(c.start, 0) < CAPTION_MS) {
      throw new MovieError('bad-caption', 'A caption would be shown for less than a second.');
    }
  }
  return planned;
}

/** Fits everything the movie will show into the picture, once: the view never moves. */
function placed(
  nodes: readonly BuildingNode[],
  edges: readonly BuildingEdge[],
  width: number,
  height: number,
): { nodes: PlannedNode[]; edges: PlannedEdge[] } {
  let [minX, minY, maxX, maxY] = [Infinity, Infinity, -Infinity, -Infinity];
  const hold = (x: number, y: number) => {
    minX = Math.min(minX, x);
    minY = Math.min(minY, y);
    maxX = Math.max(maxX, x);
    maxY = Math.max(maxY, y);
  };
  for (const n of nodes) hold(n.x, n.y);
  const curves = edges.map((e) => {
    const { x: ax, y: ay } = e.from;
    const { x: bx, y: by } = e.to;
    const cx = (ax + bx) / 2 - (by - ay) * BOW;
    const cy = (ay + by) / 2 + (bx - ax) * BOW;
    hold(outermost(ax, cx, bx), ay);
    hold(ax, outermost(ay, cy, by));
    return { ax, ay, cx, cy, bx, by, spans: e.spans };
  });

  const side = Math.min(width, height);
  const margin = side * 0.09;
  // A graph of one point, or on one line, has no width or no height to fit.
  const fit = Math.min(
    (width - 2 * margin) / Math.max(maxX - minX, 1e-9),
    (height - 2 * margin) / Math.max(maxY - minY, 1e-9),
  );
  const px = (x: number) => width / 2 + (x - minX / 2 - maxX / 2) * fit;
  const py = (y: number) => height / 2 + (y - minY / 2 - maxY / 2) * fit;
  return {
    nodes: nodes.map((n) => ({
      x: px(n.x),
      y: py(n.y),
      r:
        n.r === undefined
          ? side * 0.009
          : Math.min(side * 0.028, Math.max(side * 0.004, n.r * fit)),
      spans: n.spans,
    })),
    edges: curves.map((c) => ({
      ax: px(c.ax),
      ay: py(c.ay),
      cx: px(c.cx),
      cy: py(c.cy),
      bx: px(c.bx),
      by: py(c.by),
      spans: c.spans,
    })),
  };
}

/** The furthest a quadratic curve gets on one axis between its ends, or one of the ends. */
function outermost(a: number, c: number, b: number): number {
  const t = (a - c) / (a - 2 * c + b);
  if (!(t > 0 && t < 1)) return a;
  return (1 - t) ** 2 * a + 2 * t * (1 - t) * c + t ** 2 * b;
}

/** What the movie shows, in words. */
export function describePlan(plan: MoviePlan, kind: 'video' | 'still'): string {
  const size = ({ points, links }: MoviePlan['ending']) =>
    `${points} ${points === 1 ? 'point' : 'points'} and ${links} ${links === 1 ? 'link' : 'links'}`;
  if (kind === 'still') return `Picture of a graph with ${size(plan.ending)}.`;
  const seconds = Math.round(plan.durationMs / 100) / 10;
  return (
    `Silent video, ${seconds} seconds. A graph goes from ${size(plan.opening)}` +
    ` to ${size(plan.ending)}, and every point keeps its place.`
  );
}
