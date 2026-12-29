// What the milestones are worked out from, and what comes out. Everything that goes in was
// read by the caller with the viewer's own access; nothing here asks the server.

import type { Link, NoteLoc, ObsLine } from '../../api/generated';
import type { Scope } from '../../briefing/scope';

export type { Scope };

/**
 * Some records, and how much of the available history they are. `complete` says that all
 * of it was read: no page, note or answer is missing. `since` is for a record that itself
 * starts late, such as an event log begun last spring: complete, and silent before then.
 */
export interface Feed<T> {
  records: readonly T[];
  complete: boolean;
  /** The first day the records can reach, `YYYY-MM-DD`; absent when nothing bounds them. */
  since?: string;
}

/** A note as `read` gives it at `detailed`. The briefing's `LoadedNote` is one. */
export interface NoteRecord {
  vault: string;
  path: string;
  title: string;
  lines: readonly ObsLine[];
  /** The text of its lines by number in the file, when the caller kept it. */
  text?: ReadonlyMap<number, string>;
}

/** One observation line, by where it is. */
export interface LineRef {
  vault: string;
  note: string;
  line: string;
}

/**
 * One actor using what another wrote, as the caller's detector found it (#677).
 * `read`: the source was served to the receiver. `citation`: the receiver's line cites it.
 * `action`: a later act of the receiver names it as its evidence.
 */
export interface Handoff {
  /** Both as the lines' own authors name them (`Author.actor`). */
  from: string;
  to: string;
  /** When the receiver used it, RFC 3339 to the millisecond: for a citation, the write. */
  at: string;
  evidence: 'read' | 'citation' | 'action';
  source: LineRef;
  destination: LineRef;
}

/** What the caller read. A feed left out was not read, and is reported as such. */
export interface History {
  /** A vault, or a folder of it. */
  scope: Scope;
  /**
   * The notes of the scope, each once. The notes outside it that a link, a handoff or a
   * correction names belong here too: they count for nothing else, and while one of them is
   * missing, what it bears on is reported as not read.
   */
  notes: Feed<NoteRecord>;
  /**
   * The edges of `links`, kind `relation`, for every note given. They say exactly which
   * line or source each pointer means, which its text does not: names can be shared.
   */
  links?: Feed<Link>;
  handoffs?: Feed<Handoff>;
}

export interface Options {
  /** The vaults the viewer reads now (`session.vaults.read`). Anything else is dropped. */
  readable: readonly string[];
  now: Date;
  /** Numbers of notes to mark; none unless the viewer asked for them. */
  sizes?: readonly number[];
}

export const KINDS = ['handoff', 'connection', 'conflict', 'years', 'size'] as const;
export type Kind = (typeof KINDS)[number];

/** A line behind a statement, and the part it plays. */
export interface Evidence extends LineRef {
  role: string;
}

/** Where the disagreement stands at this cutoff, separate from the original settlement. */
export interface ConflictStatus {
  state: 'settled' | 'open' | 'unknown';
  asOf: string;
  evidence: Evidence[];
}

/** One dated thing that happened to this memory. Plain data: it can be kept or compared. */
export interface Milestone {
  /** `handoff`, `connection`, `conflict`, `years:<n>` or `size:<n>`. Holds no date. */
  id: string;
  kind: Kind;
  current?: ConflictStatus;
  /** Years or notes; 0 for a first. */
  level: number;
  /** `YYYY-MM-DD`: the day of a stamp, or the UTC day of an instant. */
  day: string;
  title: string;
  explanation: string;
  /** How far the claim reaches. */
  bounds: string;
  /** Whether all of the available history that bears on it was read. */
  complete: boolean;
  evidence: Evidence[];
}

export interface Report {
  /** Oldest first. */
  milestones: Milestone[];
  /** What could not be told, and why. */
  limits: string[];
}

/** Some notes of one vault under one name. */
export interface Topic {
  id: string;
  label: string;
  vault: string;
  notes: readonly string[];
}

/** One measure of a topic: `value` is null when the records cannot tell. */
export interface Measure {
  value: number | null;
  /** The value in words, such as "3 sources". */
  summary: string;
  explanation: string;
  evidence: LineRef[];
}

/** Three things side by side; they are never added up. */
export interface TopicDepth {
  id: string;
  label: string;
  breadth: Measure;
  continuity: Measure;
  questions: Measure;
}

export function refOf(loc: Pick<NoteLoc, 'vault' | 'note' | 'line_id'>): LineRef | undefined {
  return loc.line_id === undefined
    ? undefined
    : { vault: loc.vault, note: loc.note, line: loc.line_id };
}

export function refKey(ref: LineRef): string {
  return JSON.stringify([ref.vault, ref.note, ref.line]);
}
