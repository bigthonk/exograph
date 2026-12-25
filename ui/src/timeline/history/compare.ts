// What changed between two frames, of one history or of two: a before and after pair, or
// one step of a timelapse. A note that is in one frame only has come or gone only when the
// other frame can say so. When it cannot, the note is `unknown`, with the reason.

import { noteKey } from '../../atlas/layout';
import { isSource } from '../../provenance';
import { covers, farEnd } from './frame';
import type { Absence, Gap, HistoryEdge, HistoryFrame, HistoryNode } from './types';

/** `scope`: the other frame is not about that note, or not about the vault a link goes to. `undated`: nothing dates the link there. */
export type Doubt = Gap | 'unplaced' | 'scope' | 'undated';

export interface Unknown {
  id: string;
  /** The frame that cannot say. */
  side: 'before' | 'after';
  why: Doubt;
}

export interface Changes<T> {
  /** Not in the frame before, and now there. */
  entered: T[];
  /** Still in the vault, with nothing left that counts on the later day. */
  ended: T[];
  /** No longer in the vault. */
  removed: T[];
  /** In one frame, and the other cannot say. */
  unknown: Unknown[];
}

export interface FrameChanges {
  before: string;
  after: string;
  nodes: Changes<HistoryNode> & {
    /** In both, with other counts. */
    changed: Array<{ before: HistoryNode; after: HistoryNode }>;
  };
  edges: Changes<HistoryEdge>;
}

type Fate = 'ended' | 'removed' | Doubt;

/** Compares two frames of the same reading of time. */
export function compareFrames(before: HistoryFrame, after: HistoryFrame): FrameChanges {
  const changed: FrameChanges['nodes']['changed'] = [];
  const later = new Map(after.nodes.map((n) => [n.id, n]));
  for (const node of before.nodes) {
    const other = later.get(node.id);
    if (other && JSON.stringify(node) !== JSON.stringify(other)) {
      changed.push({ before: node, after: other });
    }
  }
  const [early, late] = [sideOf(before), sideOf(after)];
  return {
    before: before.day,
    after: after.day,
    nodes: {
      ...split(
        early,
        late,
        (f) => f.nodes,
        (n, side) => noteFate(n.vault, n.path, side),
      ),
      changed,
    },
    edges: split(early, late, (f) => f.edges, edgeFate),
  };
}

/** A frame, with its notes and undated links ready to be looked up. */
interface Side {
  frame: HistoryFrame;
  shown: ReadonlySet<string>;
  undated: ReadonlySet<string>;
}

function sideOf(frame: HistoryFrame): Side {
  return {
    frame,
    shown: new Set(frame.nodes.map((n) => n.id)),
    undated: new Set(frame.undatedEdges.map((e) => e.id)),
  };
}

function split<T extends { id: string }>(
  before: Side,
  after: Side,
  itemsOf: (frame: HistoryFrame) => readonly T[],
  fateOf: (item: T, side: Side) => Fate,
): Changes<T> {
  const out: Changes<T> = { entered: [], ended: [], removed: [], unknown: [] };
  const early = new Set(itemsOf(before.frame).map((item) => item.id));
  const late = new Set(itemsOf(after.frame).map((item) => item.id));
  for (const item of itemsOf(after.frame)) {
    if (early.has(item.id)) continue;
    const why = fateOf(item, before);
    if (why === 'ended' || why === 'removed') out.entered.push(item);
    else out.unknown.push({ id: item.id, side: 'before', why });
  }
  for (const item of itemsOf(before.frame)) {
    if (late.has(item.id)) continue;
    const why = fateOf(item, after);
    if (why === 'ended' || why === 'removed') out[why].push(item);
    else out.unknown.push({ id: item.id, side: 'after', why });
  }
  return out;
}

/** Why a note that is not in a frame is not in it. */
function noteFate(vault: string, path: string, { frame }: Side): Fate {
  const told: Absence | undefined = frame.absent.get(noteKey(vault, path));
  if (told !== undefined) return told === 'no-evidence' ? 'ended' : told;
  const about = frame.coverage.find((c) => covers(c, vault, path));
  if (!about) return 'scope';
  const [gap] = about.gaps;
  if (about.state === 'none') return gap ?? 'failed';
  // Not listed at all: past the notes the load listed, or not in the vault.
  return about.listed === about.total ? 'removed' : (gap ?? 'pages');
}

/** Why a link that is not in a frame is not in it. */
function edgeFate(edge: HistoryEdge, side: Side): Fate {
  const { from, to } = edge;
  const near = noteKey(from.vault, from.note);
  if (!side.shown.has(near)) return noteFate(from.vault, from.note, side);
  if (side.undated.has(edge.id)) return 'undated';
  if (to.note !== undefined && to.vault !== undefined && to.vault !== from.vault) {
    // The server leaves out a link into a vault that closed, and a frame one into a vault it
    // says nothing of. So only a frame about that vault can tell that the link ended.
    const about = side.frame.coverage.find((c) => c.vault === to.vault);
    if (!about) return 'scope';
    if (about.state === 'none') return about.gaps[0] ?? 'failed';
  }
  // Whether the far end is of the scope is for this frame to say, not for the other one.
  const { note, vault = from.vault } = to;
  const isNote = note !== undefined && !isSource(note);
  const within = isNote && side.frame.coverage.some((c) => covers(c, vault, note));
  if (within && !side.shown.has(farEnd(edge))) return noteFate(vault, note, side);
  return side.frame.linksUnread.get(near) ?? 'ended';
}
