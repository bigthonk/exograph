// A history as the shared player draws it: what each step brings, and the picture at any
// moment of it. The recap's own frames hold additions with an exact time. A history has days,
// and notes that go again, so its steps are laid out here and handed to the player's clock and
// painter (src/recap/player). Pure: any moment is drawn from the stage alone, so playing,
// stepping back and starting again show the same.

import { easeInOut } from '../../atlas/camera';
import { noteKey, type Bounds } from '../../atlas/layout';
import type { FrameNote, RecapFrame, Tone } from '../../recap/player/frame';
import {
  compareFrames,
  type FrameChanges,
  type GraphHistory,
  type HistoryEdge,
  type HistoryFrame,
  type HistoryNode,
  type TimeMeaning,
} from '../history';

/** How long a day stays up, and how much of that its changes take to land. */
export const STEP_MS = 1_600;
export const LAND_MS = 900;

interface Point {
  x: number;
  y: number;
}

type Way = 'stays' | 'comes' | 'goes';

interface StageNote extends Point {
  id: string;
  lines: number;
  tone: Tone;
  way: Way;
  /** A ring opens on it: something of it changed in this step. */
  ring: boolean;
}

interface StageEdge {
  id: string;
  from: Point;
  to: Point;
  control: Point;
  tone: Tone;
  way: Way;
}

/**
 * How much is known of what lies between two days. `counts`: both are whole, but by effect a
 * day has only counts, so a line may have given way to another like it.
 */
export type Sure = 'whole' | 'counts' | 'part' | 'missing';

export function sureOf(before: HistoryFrame, after: HistoryFrame, time: TimeMeaning): Sure {
  const states = [before.state, after.state];
  if (states.includes('missing')) return 'missing';
  if (states.includes('part')) return 'part';
  return time === 'effective' ? 'counts' : 'whole';
}

export interface Step {
  frame: HistoryFrame;
  /** Since the step before; null for the first. */
  changes: FrameChanges | null;
  /** When it is not whole, a change that was not found may still be there. */
  sure: Sure;
  notes: readonly StageNote[];
  edges: readonly StageEdge[];
  /** Links that nothing dates: they may be younger than the day. */
  undated: ReadonlyArray<{ from: Point; to: Point; comes: boolean }>;
  /**
   * What each note is called, by id: those of this day and of earlier ones. Two of one title
   * are told apart by their vault and path.
   */
  names: ReadonlyMap<string, string>;
  /** Notes of the day that the map has no place for. */
  unplaced: number;
}

export interface Stage {
  steps: readonly Step[];
  duration: number;
  /** Everything the timelapse will draw, so that the view of it never moves. */
  bounds: Bounds;
}

/** What the map shows at one moment. */
export interface Picture {
  frame: RecapFrame;
  undated: ReadonlyArray<{ from: Point; to: Point }>;
}

/** The bend of a link, as the Atlas and the recap draw one: to the right of its direction. */
function bend(a: Point, b: Point): Point {
  return {
    x: (a.x + b.x) / 2 - (b.y - a.y) * 0.12,
    y: (a.y + b.y) / 2 + (b.x - a.x) * 0.12,
  };
}

export function stageOf({ frames, places, time }: GraphHistory): Stage {
  /** What came or changed in an earlier step. */
  const touched = new Set<string>();
  const drawn: Point[] = [];
  const titled = new Map<string, HistoryNode>();
  const steps = frames.map((frame, i): Step => {
    const before = frames[i - 1];
    const changes = before ? compareFrames(before, frame) : null;
    const came = new Set<string>();
    const changed = new Set<string>();
    if (changes) {
      for (const { id } of changes.nodes.entered) came.add(id);
      for (const { id } of changes.edges.entered) came.add(id);
      for (const { after } of changes.nodes.changed) changed.add(after.id);
    }
    const toneOf = (id: string): Tone =>
      came.has(id) || changed.has(id) ? 'now' : touched.has(id) ? 'changed' : 'before';
    const wayOf = (id: string): Way => (came.has(id) ? 'comes' : 'stays');

    const at = new Map<string, Point>();
    const notes: StageNote[] = [];
    let unplaced = 0;
    for (const { id, lines } of frame.nodes) {
      const place = places.get(id);
      if (!place) {
        unplaced += 1;
        continue;
      }
      at.set(id, place);
      drawn.push(place);
      const ring = came.has(id) || changed.has(id);
      notes.push({ ...place, id, lines, tone: toneOf(id), way: wayOf(id), ring });
    }
    // Only what is known to have gone goes in view. A note that this day says nothing of is
    // left out at once: showing it leave would say that it ended.
    const gone = changes ? [...changes.nodes.ended, ...changes.nodes.removed] : [];
    const went = new Map<string, Point>();
    for (const { id, lines } of gone) {
      const place = places.get(id);
      if (!place) continue;
      went.set(id, place);
      notes.push({ ...place, id, lines, tone: 'before', way: 'goes', ring: false });
    }

    const ends = (edge: HistoryEdge, among: (id: string) => Point | undefined) => {
      const { note, vault = edge.from.vault } = edge.to;
      const from = among(noteKey(edge.from.vault, edge.from.note));
      const to = note === undefined ? undefined : among(noteKey(vault, note));
      return from && to ? { from, to } : null;
    };
    const here = (id: string) => at.get(id);
    const edges = frame.edges.flatMap((edge): StageEdge[] => {
      const pair = ends(edge, here);
      if (!pair) return [];
      const { id } = edge;
      return [{ id, ...pair, control: bend(pair.from, pair.to), tone: toneOf(id), way: wayOf(id) }];
    });
    for (const edge of changes ? [...changes.edges.ended, ...changes.edges.removed] : []) {
      const pair = ends(edge, (id) => at.get(id) ?? went.get(id));
      if (!pair) continue;
      const control = bend(pair.from, pair.to);
      edges.push({ id: edge.id, ...pair, control, tone: 'before', way: 'goes' });
    }
    const undated = frame.undatedEdges.flatMap((edge) => {
      const pair = ends(edge, here);
      const { note, vault = edge.from.vault } = edge.to;
      const comes =
        came.has(noteKey(edge.from.vault, edge.from.note)) ||
        (note !== undefined && came.has(noteKey(vault, note)));
      return pair ? [{ ...pair, comes }] : [];
    });
    for (const node of frame.nodes) titled.set(node.id, node);
    for (const id of [...came, ...changed]) touched.add(id);
    const sure = before ? sureOf(before, frame, time) : 'whole';
    return { frame, changes, sure, notes, edges, undated, unplaced, names: namesOf(titled) };
  });
  return {
    steps,
    duration: steps.length > 1 ? (steps.length - 1) * STEP_MS + LAND_MS : 0,
    bounds: boundsOf(drawn),
  };
}

function namesOf(nodes: ReadonlyMap<string, HistoryNode>): ReadonlyMap<string, string> {
  const times = new Map<string, number>();
  for (const { title } of nodes.values()) times.set(title, (times.get(title) ?? 0) + 1);
  return new Map(
    [...nodes].map(([id, { title, vault, path }]) => [
      id,
      (times.get(title) ?? 0) > 1 ? `${title} (${vault}, ${path})` : title,
    ]),
  );
}

function boundsOf(points: readonly Point[]): Bounds {
  const [first] = points;
  if (!first) return { minX: 0, minY: 0, maxX: 0, maxY: 0 };
  const bounds = { minX: first.x, minY: first.y, maxX: first.x, maxY: first.y };
  for (const { x, y } of points) {
    bounds.minX = Math.min(bounds.minX, x);
    bounds.minY = Math.min(bounds.minY, y);
    bounds.maxX = Math.max(bounds.maxX, x);
    bounds.maxY = Math.max(bounds.maxY, y);
  }
  return bounds;
}

/** The step that is up at `ms`. */
export function stepAt(stage: Stage, ms: number): number {
  return Math.max(0, Math.min(stage.steps.length - 1, Math.floor(ms / STEP_MS)));
}

/** When everything that a step brings has landed. */
export function landedAt(step: number): number {
  return step <= 0 ? 0 : step * STEP_MS + LAND_MS;
}

/** The picture at `ms`; with `still` (reduced motion) a step is shown whole at once. */
export function pictureAt(stage: Stage, ms: number, still: boolean): Picture {
  const index = stepAt(stage, ms);
  const step = stage.steps[index];
  if (!step) return { frame: { burst: null, notes: [], edges: [], rings: [] }, undated: [] };
  const passed = (ms - index * STEP_MS) / LAND_MS;
  const landed = still || index === 0 ? 1 : Math.min(1, Math.max(0, passed));
  const eased = easeInOut(landed);
  const shown: Record<Way, number> = { stays: 1, comes: eased, goes: 1 - eased };
  return {
    frame: {
      burst: index,
      notes: step.notes.flatMap(({ id, x, y, lines, tone, way }): FrameNote[] =>
        shown[way] === 0 ? [] : [{ id, x, y, lines, tone, grown: shown[way] }],
      ),
      edges: step.edges.flatMap(({ way, ...edge }) =>
        shown[way] === 0 ? [] : [{ ...edge, drawn: shown[way] }],
      ),
      rings:
        landed === 0 || landed === 1
          ? []
          : step.notes.flatMap(({ x, y, ring }) => (ring ? [{ x, y, progress: landed }] : [])),
    },
    // Not before both of its notes are there.
    undated: step.undated.filter(({ comes }) => landed === 1 || !comes),
  };
}
