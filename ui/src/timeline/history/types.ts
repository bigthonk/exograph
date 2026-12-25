// What the history reader takes and gives (README.md says what each part claims).

import type { GraphEdge, GraphNote } from '../../api/generated';
import type { WorldLayout } from '../../atlas/layout';

/**
 * How a frame reads its day.
 *
 * - `effective`: the lines that apply on the day, as the vault records it now. A line
 *   written later counts on the days it says it applied.
 * - `knowledge`: the lines whose stamp is of the day or before. A stamp is what the line
 *   says about when it was written down, not proof of when the vault first held it.
 */
export type TimeMeaning = 'effective' | 'knowledge';

/** The notes a history is about: whole vaults, or one folder of one vault. */
export interface HistoryScope {
  vaults: readonly string[];
  /** A folder, as a clean path in the vault. Only with one vault. */
  folder?: string;
}

export interface HistoryRequest {
  scope: HistoryScope;
  /** Days (YYYY-MM-DD), both included. The first and the last frame are of these days. */
  from: string;
  to: string;
  time: TimeMeaning;
  /** The most frames wanted. Fewer come when less changed, or when requests run short. */
  maxFrames?: number;
  /** The most requests this load may send, whatever the range and the vaults hold. */
  maxRequests?: number;
  /** The map to place the notes on, when one is on screen already. */
  world?: WorldLayout;
}

/**
 * Why part of a frame is not known. None of these says that a note was not there.
 *
 * - `access`: the viewer cannot read the vault, or no longer can.
 * - `pages`: the vault holds more notes than the reader lists.
 * - `budget`: the request ceiling was reached.
 * - `busy`: the server asked for time.
 * - `failed`: a call failed, or its answer was not the one asked for.
 * - `changed`: the vault changed while it was read.
 * - `cut`: the server shortened an answer, so links or dates can be missing.
 * - `future`: the day has not come, so nothing can be stamped by it yet.
 */
export type Gap = 'access' | 'pages' | 'budget' | 'busy' | 'failed' | 'changed' | 'cut' | 'future';

/** What a frame knows of one vault of the scope. */
export interface VaultCoverage {
  vault: string;
  folder: string | null;
  /**
   * `whole`: the server answered for every note. `part`: for some of them. `none`: for
   * none of them, so this frame says nothing of the vault.
   */
  state: 'whole' | 'part' | 'none';
  /** Why it is not whole. */
  gaps: readonly Gap[];
  /** Notes in the scope as the server counts them now; null when it did not say. */
  total: number | null;
  /** Notes listed at the start of the load. Fewer than `total` when some were left out. */
  listed: number;
  /** Notes this frame has an answer for, shown or not. */
  answered: number;
  /**
   * Knowledge frames: lines read whose stamp is missing, or is a month or a year that does
   * not say. They are in no count. Null in effective frames: a listing does not say how
   * many lines have no date.
   */
  unplacedLines: number | null;
}

/**
 * Why a note of the scope is not in a frame.
 *
 * - `no-evidence`: it was read, and none of its lines counts on this day.
 * - `unplaced`: it was read, and only lines that cannot be placed could count.
 * - `removed`: it left the vault while the history was read.
 * - a `Gap`: nothing is known of it here.
 */
export type Absence = 'no-evidence' | 'unplaced' | 'removed' | Gap;

/** A note with at least one line that counts on the frame's day. */
export interface HistoryNode extends Pick<
  GraphNote,
  'vault' | 'path' | 'title' | 'prov' | 'kinds' | 'categories'
> {
  /** The same in every frame, and the Atlas's own key (`noteKey`). */
  id: string;
  /** Lines that count on the day. */
  lines: number;
  /** Those of them that apply on the day. In effective frames, all of them. */
  applies: number;
  /**
   * Knowledge frames: those of them whose end came from a replacement that cannot be
   * placed, so whether they still applied is not known. 0 in effective frames.
   */
  unclear: number;
  /**
   * Knowledge frames: the ids of the lines that apply on the day, in note order, to find
   * them in a `read` of the note. Null in effective frames: a listing does not name them.
   */
  applyingIds: readonly string[] | null;
  /**
   * Knowledge frames: the days its lines were stamped, oldest first. Null in effective
   * frames: a listing dates the scope (`HistoryFrame.sourceDates`), not each note.
   */
  stamps: readonly string[] | null;
}

export interface HistoryEdge extends GraphEdge {
  /** The same in every frame. */
  id: string;
  /** The other end is a note outside the scope: it is not among the nodes. */
  outside?: true;
  /** Knowledge frames: the oldest stamp of a line that carries the link. */
  since?: string;
}

export interface HistoryFrame {
  day: string;
  /** `missing`: nothing is known of this day. It never holds another day's data. */
  state: 'whole' | 'part' | 'missing';
  /** By id. */
  nodes: readonly HistoryNode[];
  /** Links carried by a line that counts on the day, by id. */
  edges: readonly HistoryEdge[];
  /**
   * Links between notes of the frame that nothing dates: they may be younger than the day.
   * Draw them as such, or leave them out.
   */
  undatedEdges: readonly HistoryEdge[];
  coverage: readonly VaultCoverage[];
  /**
   * Oldest first and none after its day. In knowledge frames, the stamps on the lines of its
   * notes. In effective frames, the starts and ends of effect of all lines of the scope that
   * apply on the day: the server gives them for the scope, so a date can come from a note that
   * was not listed (`pages`, say) and is not in the frame.
   */
  sourceDates: readonly string[];
  /**
   * Days of change (see `GraphHistory.changes`) since the frame before, left out to keep to
   * the budget. In effective frames, days on which something may have changed.
   */
  skipped: number;
  /**
   * Notes of the scope that are not in the frame, by id, and why. For comparing frames:
   * a note here may be younger than the day, so do not show its name.
   */
  absent: ReadonlyMap<string, Absence>;
  /** Notes in the frame whose links were not all read, by id, and why. */
  linksUnread: ReadonlyMap<string, Gap>;
  /**
   * The ids of the links that each note of the scope has in the vault now, on whatever day,
   * by the note's id. A note is not here when they are not all known. For comparing frames,
   * to tell a deleted link from one that ended: as with `absent`, do not show them.
   */
  listedLinks?: ReadonlyMap<string, ReadonlySet<string>>;
}

export interface GraphHistory {
  time: TimeMeaning;
  /** Oldest first. */
  frames: readonly HistoryFrame[];
  /**
   * Where each listed note sits, by id: one place for the whole history, so a note that
   * does not change does not move. It names notes that no frame shows yet, too.
   * When the request gives a `world` without one of the vaults, that vault's notes have none.
   */
  places: ReadonlyMap<string, { x: number; y: number }>;
  /**
   * How many days of change the range has; `known` is false if some may be missing. In a
   * knowledge history, what counts or applies changes on each. In an effective one they are
   * candidates: each start and end of effect that the server lists. Nothing need change on
   * one, as when a line was replaced from a day before its own start.
   */
  changes: { days: number; known: boolean };
  requests: { sent: number; max: number };
  /** The server asked for time: seconds until a load may ask again. */
  retryAfter?: number;
}
