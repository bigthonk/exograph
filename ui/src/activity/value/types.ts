// What the value view is given and what it answers. The records are the contract's own
// types: calls of GET /api/trace, writes of GET /api/activity, observation lines of
// `read`, edges of `links` and relations of GET /api/graph. The view fetches nothing.

import type { GraphEdge, Link, ObsLine } from '../../api/generated';
import type { LiveEvent } from '../../live/types';
import type { ActivityWrite } from '../data';

// ---- places ----

/** A memory: one note of one vault. */
export interface NoteRef {
  vault: string;
  note: string;
}

/** A note, or one observation line of it. */
export interface PlaceRef extends NoteRef {
  line_id?: string;
}

// ---- what was read ----

/** What a reading left out. */
export type Gap =
  /** Pages were left unread. */
  | 'more'
  /** The server shortened an answer. */
  | 'cut'
  /** Older records were pruned, or part of the stream was missed. */
  | 'pruned'
  /** A call failed or was refused. */
  | 'failed';

/** A kind of record that was not read at all. */
export interface Unread {
  state: 'unread';
  /**
   * `unsupported`: the server has no such route. `failed`: the call failed or was refused.
   * `empty`: the server holds none, and does not say whether it deleted any.
   */
  why: 'not-asked' | 'unsupported' | 'failed' | 'empty' | 'provenance';
}

/** Records of things that happened, and the time they cover: after `since`, up to `until`. */
export interface Span<T> {
  state: 'read';
  records: readonly T[];
  since: string;
  until: string;
  gaps?: readonly Gap[];
}

/** Records of how things stood when the reading started. */
export interface Snapshot<T> {
  state: 'read';
  records: readonly T[];
  at: string;
  gaps?: readonly Gap[];
}

/** What one cited note itself cites, so two copies of one report count as one origin. */
export interface SourceTrace extends NoteRef {
  cites: readonly NoteRef[];
  /** False when a citation of it does not resolve, or its citations were not read to the end. */
  complete: boolean;
}

/** The relations of an earlier reading, which tell a new relationship from one just loaded. */
export interface Baseline extends Snapshot<GraphEdge> {
  /** The vaults that reading covered. */
  vaults: readonly string[];
}

/** One piece of work that passed between agents, as the caller found it (issue 677). */
export interface CrossAgentRecord {
  /** Who wrote the source, and who received it: `agent:<name>`. */
  from: string;
  to: string;
  t: string;
  source: PlaceRef;
  /** The line that used it. Without one there is no use to cite. */
  destination?: PlaceRef;
  /** `read` alone shows that it was served, not that it was used. */
  strength: 'read' | 'citation' | 'action';
}

/** A person's word that they did not have to explain a memory again in a session. */
export interface Confirmation {
  by: string;
  t: string;
  session: string;
  memory: NoteRef;
}

/** A comparison of sessions with and without the memory. */
export interface Counterfactual {
  name: string;
  /** Sessions compared. */
  sessions: number;
  /** Who checked the comparison, and when; null while nobody has. */
  validated: { by: string; on: string } | null;
  /** The share of reuses that spared an explanation, each from 0 to 1. */
  perReuse: { low: number; high: number };
}

/** One destination write `(vault, note, line_id, write_id)` selected by a snapshot. */
export interface DestinationWriteRef extends Required<PlaceRef> {
  write_id: string;
  /**
   * The log lists this write and the read did not return it. It confirms nothing, and
   * while it can be the first writing of the line it leaves the line's citations unsettled.
   */
  unread?: true;
}

export interface ValueInput {
  /** After `since`, up to and including `until`: RFC 3339 times. */
  window: { since: string; until: string };
  /** The vaults the viewer reads now (`session.vaults.read`). Nothing else is counted. */
  readable: readonly string[];
  /** The viewer's chain, to leave out the calls this page made. */
  viewer?: readonly string[];
  /** Tool calls: GET /api/trace. */
  calls: Span<LiveEvent> | Unread;
  /** Agents' writes, for their exact times: GET /api/activity. */
  writes: Span<ActivityWrite> | Unread;
  /** Observation lines: `read` at detailed. */
  lines: Snapshot<ObsLine> | Unread;
  /** Relation, anchor and evidence edges out of those lines: `links`. */
  links: Snapshot<Link> | Unread;
  /** Optional: the destination writes selected by the write-log snapshot, verified by the read unless marked `unread`, kept separate from full source history. */
  destinationWrites?: readonly DestinationWriteRef[];
  /** What each cited note cites in turn. */
  origins: Snapshot<SourceTrace> | Unread;
  /** Relations between notes now: GET /api/graph. */
  relations: Snapshot<GraphEdge> | Unread;
  /** The same, read when the window starts. */
  baseline: Baseline | Unread;
  /** Optional: transfers between agents. */
  crossAgent?: Span<CrossAgentRecord> | Unread;
  /** Optional: what can support an estimate of explanations avoided. */
  confirmations?: Span<Confirmation> | Unread;
  counterfactual?: Counterfactual;
}

export type FeedName =
  | 'calls'
  | 'writes'
  | 'lines'
  | 'links'
  | 'origins'
  | 'relations'
  | 'baseline'
  | 'crossAgent'
  | 'confirmations';

// ---- what is answered ----

export type ValueId =
  'recalled' | 'reused' | 'reinforced' | 'settled' | 'connected' | 'transferred' | 'avoided';

/** Why a value is incomplete or unavailable. */
export type Reason =
  | { kind: 'window' }
  | { kind: 'unread'; feed: FeedName; why: Unread['why'] }
  | { kind: 'gap'; feed: FeedName; gap: Gap }
  /** The records start after the window does, or end before it. */
  | { kind: 'starts'; feed: FeedName; at: string }
  | { kind: 'ends'; feed: FeedName; at: string }
  /** The records and the window do not meet, or a time of the reading is not a time. */
  | { kind: 'outside'; feed: FeedName }
  /** The two readings of the relations do not bound the window. */
  | { kind: 'baseline-early' }
  | { kind: 'baseline-late' }
  | { kind: 'relations-late' }
  /** Something in the window could not be decided; `undecided` lists it. */
  | { kind: 'undecided' }
  /** Some citation destinations could not be classified as decisions or non-decisions. */
  | { kind: 'unclassified' }
  | { kind: 'no-basis' }
  | { kind: 'not-validated' }
  | { kind: 'bad-study' };

/** Why something is in the denominator and not counted, or could not be decided. */
export type Miss =
  | 'only-shown'
  | 'not-named'
  | 'same-origin'
  | 'origin-unknown'
  | 'open'
  | 'no-write'
  | 'only-read'
  | 'time-unknown'
  | 'session-unknown'
  | 'line-missing'
  | 'not-served'
  | 'not-in-baseline';

/** One record behind a result. */
export type Cited =
  | { kind: 'call'; seq: number; session: string; tool: string; t: string }
  | ({ kind: 'place'; role: Role; t?: string; write_id?: string } & PlaceRef)
  | { kind: 'code'; repo: string; path?: string; commit?: string }
  | { kind: 'confirmation'; by: string; session: string; t: string };

export type Role =
  | 'memory'
  | 'used-in'
  | 'served'
  | 'claim'
  | 'endorsement'
  | 'origin'
  | 'disputed'
  | 'dispute'
  | 'replacement'
  | 'from'
  | 'to'
  | 'write';

/** One thing counted, missed or undecided, with the records that say so. */
export interface Item {
  key: string;
  /** What the item is about. A relationship has its other note too. */
  place: PlaceRef;
  other?: PlaceRef;
  miss?: Miss;
  cited: readonly Cited[];
}

/** Why a confirmed cross-session citation's destination could not be classified. */
export type UnclassifiedReason = 'missing-category' | 'cut-destination';

/** Why a candidate citation could not be confirmed as a cross-session citation in this window. */
export type UnresolvedReason =
  | 'missing-identity'
  | 'missing-line'
  | 'missing-write'
  | 'cut-destination'
  | 'line-missing'
  | 'time-unknown'
  | 'session-unknown';

/** One underlying cross-session citation link from a downstream observation. */
export interface DownstreamCitation {
  /** The relation name on the outgoing edge (e.g. `mentions`, `depends_on`, `endorses`). */
  relation: string;
  /** The cited earlier source note or observation line. */
  target: PlaceRef;
  /** True when the cited source line has a visible replacement. */
  replaced?: boolean;
  /** Write id of the cited source line, when the target is a read line. */
  write_id?: string;
  /** Exact RFC 3339 write time or stamp day of the cited source line, when known. */
  t?: string;
  /** Set on citations inside `unresolved` groups to explain why this citation is not settled. */
  unresolvedReason?: UnresolvedReason;
}

/** One distinct downstream observation (or unclassified/unresolved destination) with its citations. */
export interface DownstreamGroup {
  /** Keyed by visible observation identity (`vault\0note\0line_id`), or destination fallback when absent. */
  key: string;
  /** The downstream observation line, or its note when observation identity is absent. */
  place: PlaceRef;
  /** The observation category when classified (e.g. `decision`, `fact`, `endorsed`, `supersedes`). */
  category?: string;
  /** Set only for unclassified destinations with confirmed cross-session citations. */
  unclassifiedReason?: UnclassifiedReason;
  /** Set only for unresolved destinations: distinct reasons across its unresolved citations. */
  unresolvedReasons?: readonly UnresolvedReason[];
  /** True when the downstream observation has a visible replacement. */
  replaced?: boolean;
  write_id?: string;
  t?: string;
  /** Every distinct citation link out of this destination in this bucket. */
  citations: readonly DownstreamCitation[];
}

/**
 * Downstream decision breakdown alongside cross-session citation counts.
 * Separates repeated citations in one observation from distinct downstream decisions,
 * non-decision lines, unclassified destinations, and unresolved citation candidates.
 */
export interface DownstreamBreakdown {
  /** Total confirmed distinct cross-session citation links across classified and unclassified groups. */
  citations: number;
  /** Distinct downstream observations with exact category `decision`. */
  decisions: readonly DownstreamGroup[];
  /** Confirmed citations originating from `decisions`. */
  decisionCitations: number;
  /** Distinct downstream observations with a known non-decision category. */
  nonDecisions: readonly DownstreamGroup[];
  /** Confirmed citations originating from `nonDecisions`. */
  nonDecisionCitations: number;
  /** Confirmed cross-session citations whose destination observation could not be classified. */
  unclassified: readonly DownstreamGroup[];
  /** Confirmed citations originating from `unclassified`. */
  unclassifiedCitations: number;
  /** Candidate records whose cross-session citation eligibility could not be settled; never in `citations`. */
  unresolved: readonly DownstreamGroup[];
}

export type Value =
  | { id: ValueId; state: 'unavailable'; reasons: readonly Reason[] }
  | {
      id: Exclude<ValueId, 'avoided'>;
      state: 'complete' | 'partial';
      /** `counted.length` of `counted.length + missed.length`. */
      count: number;
      of: number;
      counted: readonly Item[];
      missed: readonly Item[];
      /** In neither number: the records do not say. */
      undecided: readonly Item[];
      reasons: readonly Reason[];
      /** Present on `reused`: separates raw citation counts from distinct downstream decisions. */
      breakdown?: DownstreamBreakdown;
    }
  | {
      id: 'avoided';
      state: 'estimate';
      basis: 'confirmed' | 'counterfactual';
      low: number;
      high: number;
      counted: readonly Item[];
      study?: Counterfactual;
      reasons: readonly Reason[];
    };

export interface ValueReport {
  window: { since: string; until: string };
  values: readonly Value[];
}
