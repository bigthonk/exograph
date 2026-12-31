// The words of the value view: what each value counts and out of what, and why one is
// incomplete, unavailable or left something out.

import { timeOf } from './records';
import type {
  FeedName,
  Gap,
  Miss,
  Reason,
  Role,
  UnclassifiedReason,
  UnresolvedReason,
  Unread,
  ValueId,
} from './types';

interface Words {
  title: string;
  /** What is counted: the event. */
  counts: string;
  /** What it is counted of: the denominator. */
  of: string;
  /** What the number does not say. */
  limit: string;
}

export const WORDS: Record<ValueId, Words> = {
  recalled: {
    title: 'Memories recalled',
    counts: 'Distinct notes opened with read, excluding a session’s own earlier writes on record.',
    of: 'notes that a search showed an agent, or that an agent opened',
    limit: 'Opening a note does not show that it helped.',
  },
  reused: {
    title: 'Reused across sessions',
    counts:
      'Distinct notes another session wrote earlier, cited by a new line and listed in its writer’s read-set. Search results count as served.',
    of: 'notes from other sessions that a writer was served before writing',
    limit: 'A citation can dispute or correct the source.',
  },
  reinforced: {
    title: 'Claims independently reinforced',
    counts:
      'Current claims whose endorsement cites an origin that neither the claim nor an earlier endorsement cites. Citations are followed to their end, so copies of one source are one origin.',
    of: 'current claims endorsed in this window',
    limit: 'Separate recorded origins do not prove that a claim is true, or that nobody copied.',
  },
  settled: {
    title: 'Contradictions resolved',
    counts:
      'Disputed lines whose dispute ended here: a later line replaced the disputed line or the contradiction.',
    of: 'disputed lines whose dispute was open at some time in this window',
    limit: 'A replacement shows that somebody decided, not that they decided well.',
  },
  connected: {
    title: 'New relationships verified',
    counts:
      'Pairs of notes joined by a relation that was not there when the window began, when a write to the linking note is on record and its writer had been served the other note.',
    of: 'pairs of notes joined since the window began',
    limit: 'The record shows that the writer had the other note, not that the relation is right.',
  },
  transferred: {
    title: 'Used by another agent',
    counts: 'Notes one agent wrote that another agent cited, or acted on, in a line of its own.',
    of: 'notes passed between agents, those only read included',
    limit: 'Depends on the transfer records this view was given.',
  },
  avoided: {
    title: 'Explanations avoided',
    counts:
      'An estimate of the times nobody had to explain a memory again. Shown only when people confirmed it, or when a checked comparison supports it.',
    of: '',
    limit: 'Nothing records an explanation that did not happen, so this is never a measurement.',
  },
};

const FEEDS: Record<FeedName, string> = {
  calls: 'tool calls',
  writes: 'agents’ writes',
  lines: 'note lines',
  links: 'links between lines',
  origins: 'citations of the sources',
  relations: 'relations between notes',
  baseline: 'relations at the start of the window',
  crossAgent: 'transfers between agents',
  confirmations: 'confirmations',
};

const GAPS: Record<Gap, string> = {
  more: 'were not read to the end',
  cut: 'were shortened by the server',
  pruned: 'were partly deleted before they could be read',
  failed: 'could not all be read',
};

const UNREAD: Record<Unread['why'], (feed: string) => string> = {
  provenance: () => 'Calls have no provenance tag. Clear the provenance filter to see recall.',
  'not-asked': (feed) => `No ${feed} were read.`,
  unsupported: (feed) => `This server does not give the ${feed}.`,
  failed: (feed) => `The ${feed} could not be read.`,
  empty: (feed) => `The server holds no ${feed}. Older ones may have been deleted.`,
};

const DATE: Intl.DateTimeFormatOptions = { dateStyle: 'medium', timeStyle: 'medium' };

/** A time in the reader's own zone. A day, or what is no time, stays as it is. */
export function timeText(t: string): string {
  const time = timeOf(t);
  return time === undefined ? t : new Date(time).toLocaleString(undefined, DATE);
}

/** One reason, as a sentence. */
export function reasonText(reason: Reason): string {
  switch (reason.kind) {
    case 'window':
      return 'The window needs a start and a later end.';
    case 'unread':
      return UNREAD[reason.why](FEEDS[reason.feed]);
    case 'gap':
      return `The ${FEEDS[reason.feed]} ${GAPS[reason.gap]}.`;
    case 'starts':
      return `The ${FEEDS[reason.feed]} are known only from ${timeText(reason.at)}.`;
    case 'ends':
      return `The ${FEEDS[reason.feed]} are known only up to ${timeText(reason.at)}.`;
    case 'outside':
      return `The ${FEEDS[reason.feed]} that were read are not from this window.`;
    case 'baseline-early':
      return 'The relations to compare with were read before this window began, so a relation may be older than the window.';
    case 'baseline-late':
      return 'The relations to compare with were not read before the others.';
    case 'relations-late':
      return 'The relations were read after this window ended, so a relation may be newer than the window.';
    case 'undecided':
      return 'The records do not settle some cases. They are listed, and not counted.';
    case 'unclassified':
      return 'Some citation destinations could not be classified as decisions or non-decisions.';
    case 'no-basis':
      return 'Nobody confirmed one in this window, and there is no checked comparison to estimate from.';
    case 'not-validated':
      return 'The comparison to estimate from has not been validated.';
    case 'bad-study':
      return 'The comparison to estimate from has no usable numbers.';
  }
}

export const MISSES: Record<Miss, string> = {
  'only-shown': 'Shown in a search. No matching read appears in these calls.',
  'not-named': 'Served to the writer. The checked lines show no matching citation.',
  'same-origin': 'The endorsement cites no origin that was not cited before.',
  'origin-unknown': 'Not every origin of the claim and its endorsements can be traced.',
  open: 'Still disputed when the window ended.',
  'no-write': 'No write on record shows that its writer had been served the other note.',
  'only-read': 'Served to the other agent. No line of theirs uses it.',
  'time-unknown': 'The records do not say precisely enough when it was written.',
  'session-unknown':
    'The session identity of a line is missing, so cross-session reuse cannot be verified.',
  'line-missing': 'One of its lines was not read.',
  'evidence-unplaced':
    'The records do not say which writing of a line was served this or names it: an edge could not be matched to one writing of the line.',
  'not-served': 'A line names it, but no record shows that the writer was served it.',
  'not-in-baseline': 'Its vault was not read when the window began, so it may be older.',
};

export const ROLES: Record<Role, string> = {
  memory: 'Memory',
  'used-in': 'Used in',
  served: 'Served before writing',
  claim: 'Claim',
  endorsement: 'Endorsed by',
  origin: 'New origin',
  disputed: 'Disputed line',
  dispute: 'Disputed by',
  replacement: 'Replaced by',
  from: 'Links from',
  to: 'Links to',
  write: 'Written in',
};

export const UNCLASSIFIED_REASONS: Record<UnclassifiedReason, string> = {
  'missing-category': 'Destination observation line has no category.',
  'cut-destination': 'Destination observation line was shortened by the server.',
};

export const UNRESOLVED_REASONS: Record<UnresolvedReason, string> = {
  'missing-identity':
    'Destination has no visible observation line identity, so read-set, session and timing cannot be verified.',
  'missing-line':
    'Destination observation line was not read, so its current state and category could not be verified.',
  'missing-write':
    'The log lists a write of this line that the read did not return, so which session wrote it first is not settled.',
  'cut-destination':
    'Destination observation line was shortened by the server and lacks confirmed session or timing.',
  'line-missing': 'The cited source line was not read or was shortened by the server.',
  'time-unknown': 'The records do not establish the order or window timing precisely enough.',
  'session-unknown':
    'The session identity of a line is missing, so cross-session reuse cannot be verified.',
  'evidence-unplaced':
    'An edge could not be matched to one writing of this line, so the records do not say which writing the evidence belongs to. The note changed while it was read, an edge or the line gives no version or no lines, or two writes stand at the same lines.',
};

export function citationCountText(count: number): string {
  return `${String(count)} ${count === 1 ? 'citation' : 'citations'}`;
}
