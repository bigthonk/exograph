// What the detector takes and gives. The inputs are answers of the public contract as they
// arrive (docs/contract/api-v1.json), so a caller hands over what it already has.

import type {
  ActivityWrite,
  Author,
  AuthorKind,
  Event,
  Link,
  NoteLoc,
  Pointer,
  ReadResult,
} from '../../api/generated';

/** One observation line. A line id is unique within a note, not within a vault. */
export type LineRef = Pick<NoteLoc, 'vault' | 'note'> & { line_id: string };

export type NoteRef = Pick<NoteLoc, 'vault' | 'note'>;

/** The fields of a recorded call that are read; an event of `GET /api/events` has them too. */
export type RecordedCall = Pick<Event, 'seq' | 't' | 'session' | 'tool' | 'ok' | 'ms'> & {
  chain?: Event['chain'] | undefined;
  counts?: Event['counts'] | undefined;
  subject?: { kind: string; vault?: string; note?: string } | undefined;
  touched?: ReadonlyArray<{ kind: string; vault?: string; note?: string; line_id?: string }>;
  write?: { vault: string; note: string; line_ids: readonly string[] };
};

export interface TransferInput {
  /** The vaults the viewer reads now: `vaults.read` of `GET /api/session`. */
  readable: readonly string[];
  /** `GET /api/activity`: who wrote which lines, and when to the second. */
  writes?: readonly ActivityWrite[] | undefined;
  /**
   * `read` of notes at `detailed`. A long note may come in several spans. Read them after
   * `calls` was answered: what a call sent is told from how long the note is, and a note that
   * grew before the call and after its reading here would look too short.
   */
  reads?: readonly ReadResult[] | undefined;
  /** `links` of kind `relation` and `evidence`. */
  links?: readonly Link[] | undefined;
  /** `GET /api/trace` or `GET /api/events`. Undefined: no trace was available. */
  calls?: readonly RecordedCall[] | undefined;
  /** Lines for which `links` was not asked, so that no evidence edge of theirs is there. */
  notAsked?: readonly LineRef[] | undefined;
  /**
   * What whoever collected the input knows to be missing from it. It is said of the input, so
   * it holds whatever the cutoff.
   */
  missing?: readonly GapReason[] | undefined;
}

export interface TransferOptions {
  /** A day (YYYY-MM-DD, UTC) or an RFC 3339 time. Nothing later is taken into account. */
  asOf?: string | undefined;
  /**
   * Other names of one agent, `{ 'agent:old-name': 'agent:name' }`. The contract has no
   * aliases, so none is guessed.
   */
  aliases?: Readonly<Record<string, string>> | undefined;
}

/**
 * - `read`: the server sent the line in answer to the receiver's `read`.
 * - `citation`: a line of the receiver names the line (`[[Note#^id]]`).
 * - `action`: a line of the receiver replaces, endorses or contradicts the line.
 */
export type TransferKind = 'read' | 'citation' | 'action';

/** From weakest to strongest. */
export const STRENGTHS = [
  /** The line was sent. Nothing says that it was used. */
  'sent',
  /** The receiver's line names it. No earlier delivery to the receiver was found. */
  'named',
  /** The same, and the receiver had been sent the note before, perhaps without this line. */
  'named-after-note',
  /** The same, and a recorded read had sent the receiver this very line before. */
  'named-after-line',
] as const;
export type Strength = (typeof STRENGTHS)[number];

/** What a transfer rests on. */
export type Support =
  /** The pointer from the receiver's line, by its relation name. */
  | { kind: 'link'; name: string; from: LineRef }
  /**
   * A recorded `read`. `shown` says how it is known to hold the line: the call names it,
   * the number of lines sent leaves no other possibility, or it is known only to be a
   * read of the note.
   */
  | { kind: 'read'; t: string; session: string; seq: number; shown: 'named' | 'counted' | 'note' }
  /** The write log says the note was served to the session before it wrote (evidence edge). */
  | { kind: 'read-set'; note: NoteRef; checksum: string };

/**
 * Whether a later line had replaced the source line when it was used, by when the lines
 * were written, not by their dates of effect. `none`: no replacement the viewer can read.
 * The receiver's own replacement does not count: that is the action itself.
 */
export type Replaced = 'none' | 'before' | 'after' | 'unknown';

export interface TransferTime {
  /** RFC 3339, or the day of the line's stamp when that is all there is. */
  at: string;
  basis: 'trace' | 'write-log' | 'stamp';
}

export interface Transfer {
  /** The same for the same transfer in every run over the same records. */
  id: string;
  kind: TransferKind;
  /** For an action: what the receiver's line does to the source line. */
  action?: Pointer['type'];
  /**
   * `countAs` stands for all lines of the note in which this author said the same: the highest
   * in the file or, where the note was not read, the earliest written. Count lines by it.
   */
  source: LineRef & { countAs: LineRef; author: Author; replaced: Replaced };
  /**
   * `actor` after aliases; `chain` as recorded, first the identity the work was for. The trace
   * does not give the kind of its caller, and the config may have a person under `agent:`. So
   * `kind` is there only when the record of a line by the receiver gave it.
   */
  receiver: { actor: string; chain: readonly string[]; kind?: AuthorKind };
  /** The receiver's line. A read has none: a later write is not its result. */
  destination?: LineRef;
  /** When the line was read or, for the others, when the receiver's line was written. */
  time: TransferTime;
  strength: Strength;
  support: readonly Support[];
  /** Further records of the same transfer: repeated reads, or the same words written again. */
  repeats: number;
}

export type GapReason =
  /** No trace was given, so no read can be shown. */
  | 'trace-missing'
  /** Not all calls, writes or links were looked at. */
  | 'trace-partial'
  | 'writes-partial'
  | 'links-partial'
  /** Lines that name no note were not asked what their author had been served. */
  | 'served-not-asked'
  /** The adapter reached its limit of calls. */
  | 'call-limit'
  /** The server gave no answer for a place that was asked for, or not all of it. */
  | 'answer-missing'
  /** A read of a note that does not tell which of its lines were sent. */
  | 'read-lines-unknown'
  /** A line that points at a line, for which the input has no link, or whose text was cut. */
  | 'pointer-unresolved'
  /** A line that is part of a link or a read, but whose record was not found. */
  | 'line-unknown'
  /** A line whose author has no record: a name typed in the file proves nothing. */
  | 'author-unverified'
  /** The records do not tell which of two things came first. */
  | 'time-unclear'
  /** The source is recorded as written after its use. */
  | 'out-of-order'
  /** A line that names a note with another agent's lines, and none of the lines. */
  | 'names-note-only'
  /**
   * A line written after its author was sent a note that has another agent's lines, which names
   * none of them. The note may have been sent before those lines were in it.
   */
  | 'write-names-nothing';

/** Something the records leave open. It counts only what the viewer may read. */
export interface Gap {
  reason: GapReason;
  /** How many places are meant; 0 when the gap is about the history as a whole. */
  count: number;
  /** At most `GAP_EXAMPLES` of the places meant. */
  examples: ReadonlyArray<NoteRef & { line_id?: string }>;
}
export const GAP_EXAMPLES = 3;

export interface TransferResult {
  /** Oldest first. */
  transfers: Transfer[];
  gaps: Gap[];
}
