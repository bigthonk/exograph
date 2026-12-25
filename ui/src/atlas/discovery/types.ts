// What a journey between two ideas is given (issue 685). All of it is data the host
// already holds and the viewer may read: nothing here calls the server or writes a note.

import type { DriftState } from '../../provenance/model';
import type { Loc, NoteLoc, Provenance } from '../../api/generated';
import type { Camera } from '../camera';
import type { Bounds } from '../layout';
import type { SceneEdgeKind } from '../model';

/** A note a link starts or ends at. A `NoteLoc` with a title is one. */
export interface NotePlace {
  vault: string;
  /** The note's path in its vault. */
  note: string;
  title: string;
}

/** Code a link ends at: a file, or a whole repository when `path` is left out. */
export interface CodePlace {
  repo: string;
  path?: string;
  title: string;
}

export type JourneyPlace = NotePlace | CodePlace;

/** One of the two ideas, with the day the suggestion goes by. */
export interface DatedNote {
  loc: NoteLoc;
  title: string;
  /** The day as the note gives it, `2026-03-14`, and which of a line's dates it is. */
  date: string;
  dateOf: 'written' | 'observed' | 'effective';
  /** The words of the line, when the suggestion is about one line. */
  text?: string;
}

/** Where a claim can be checked. */
export interface EvidenceLocator {
  /** A note's `checksum` is of the version the suggestion was made from. */
  loc: Loc;
  title: string;
  /** The words it rests on. */
  quote?: string;
  /** For code: what became of the anchor since. */
  drift?: DriftState;
}

/** A link of the graph the viewer may see, as the server gave it. */
export interface JourneyEdge {
  kind: SceneEdgeKind;
  /** The relation's type, such as `depends_on`. */
  name?: string;
  from: JourneyPlace;
  to: JourneyPlace;
  /**
   * The provenance of the line that carries the link, null when it has no tag. A link
   * that is only `inferred` or a `hunch` is never drawn as established.
   */
  provenance: Provenance;
  /** Where the link is written down. Without any it is not drawn as established. */
  evidence: readonly EvidenceLocator[];
}

export interface Suggestion {
  /** Names the suggestion in the callbacks. Another id starts another journey. */
  id: string;
  from: DatedNote;
  to: DatedNote;
  /**
   * The links between the two, in order from `from` to `to`. Each may point either way.
   * Where two do not meet, the journey shows a gap. The route ends where it reaches `to`.
   */
  edges?: readonly JourneyEdge[];
  /** Why this was suggested, in plain words. */
  explanation: string;
  uncertainty: { level: 'low' | 'medium' | 'high'; reason: string };
  /** What the explanation rests on beside the links. */
  evidence?: readonly EvidenceLocator[];
}

/** What the viewer may read now. The suggestion may be older. */
export interface Access {
  /** The vaults in reach (`session.vaults.read`). Anything else is left out, unnamed. */
  vaults: ReadonlySet<string>;
  /**
   * The checksum of each note now, by `noteKey(vault, path)`: null when it cannot be read
   * any more, and no entry when nobody has looked.
   */
  checksums?: ReadonlyMap<string, string | null>;
}

/** Where things are on the map, in world units. `mapOf(scene)` makes one from a scene. */
export interface JourneyMapInput {
  bounds: Bounds;
  /** Null for a place the map does not show. */
  locate: (place: JourneyPlace) => WorldPoint | null;
}

export interface WorldPoint {
  x: number;
  y: number;
  r: number;
}

/** The map's camera, which the journey borrows and gives back. */
export interface CameraPort {
  read: () => Camera;
  /** Shows this camera at once: the journey animates by calling it for each frame. */
  move: (camera: Camera) => void;
  /**
   * Calls back with each camera the journey did not ask for: the person panned or zoomed.
   * Returns the call that ends it.
   */
  subscribe: (moved: (camera: Camera) => void) => () => void;
}

export interface JourneyActions {
  /** Open this note or code. */
  onInspect: (loc: Loc) => void;
  /** The person says the suggestion is not useful. The host decides what to keep of that. */
  onDismiss: (id: string) => void;
  /** The person wants to review the suggestion. The journey itself never writes. */
  onReview: (suggestion: Suggestion) => void;
}
