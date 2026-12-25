// What the ambient display takes. A frame carries places and links and nothing else: it
// has no field for a title, a path to show, an author or a date, so none can reach the
// screen by mistake.

import type { StreamStatus } from '../../live/types';
import type { PulseKind } from '../firing';

/** One note as a dot, in world units. */
export interface DisplayNode {
  /** Matches links and activity to the dot. Never drawn, spoken or saved. */
  id: string;
  x: number;
  y: number;
  r: number;
}

/** A link the graph really has, between two nodes of the same frame. */
export interface DisplayLink {
  from: string;
  to: string;
}

/**
 * The whole picture at one moment. Each frame replaces the one before it. It is read a little
 * later, or on Resume, so it must not change after it was sent.
 */
export interface DisplayFrame {
  nodes: readonly DisplayNode[];
  links: readonly DisplayLink[];
}

/**
 * One call an agent made just now, as the viewer may see it. Ids the frame lacks are left
 * out. A refusal has no kind here: it names no note.
 */
export interface DisplayActivity {
  kind: Exclude<PulseKind, 'refused'>;
  nodes: readonly string[];
  /** Where a traversal or a trail of evidence starts. */
  from?: string;
}

/** Where a private source puts what it reads. Calls after its signal aborts do nothing. */
export interface DisplaySink {
  frame: (frame: DisplayFrame) => void;
  activity: (activity: DisplayActivity) => void;
  /** `denied` means the session is over: the display drops the graph at once. */
  status: (status: Exclude<StreamStatus, 'idle'>) => void;
}

/** The viewer's own graph. Handing it over reads nothing. */
export interface PrivateSource {
  /** Who is signed in. A change of viewer closes the private view. */
  viewer: string;
  /** Atlas can show only the notes loaded under the current filters. */
  loadedOnly?: boolean;
  /**
   * Called when the person asks for their graph, and again each time they do. If it throws or
   * rejects, the private view closes.
   */
  open: (sink: DisplaySink, signal: AbortSignal) => void | Promise<void>;
}

/** Quiet sounds for real activity. The display never makes one unless it was asked to. */
export interface DisplaySound {
  /** Called from the press that turns sound on, so a browser lets audio start. */
  start: (event?: MouseEvent) => void | Promise<void>;
  /** One short sound. Called at most three times a second. */
  play: (kind: DisplayActivity['kind']) => void;
  /** Silence now. The person has turned sound off, paused, or left their graph. */
  stop: () => void;
}
