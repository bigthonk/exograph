// What a transfer or a gap says, in a sentence a person can check against the records.

import { identityName } from '../../provenance/model';
import type { Gap, GapReason, Transfer } from './types';

/** True of every result, whatever is in it. Showing them tells nothing about hidden records. */
export const LIMITS: readonly string[] = [
  'Only what you may read is looked at. Work in other vaults is left out, and its amount is not given.',
  'The trace shows calls made for you or by agents you own, from the last 24 hours at most. Reads by other agents cannot be seen.',
  'That a line was sent does not say that it was used. What an agent learned in its chat, or used without citing it, leaves no record.',
];

const ACTION = {
  supersedes: 'replaced',
  endorses: 'endorsed',
  contradicts: 'contradicted',
} as const;

export const REPLACED = {
  none: '',
  before: ' The line had already been replaced by then.',
  after: ' The line has been replaced since.',
  unknown: ' Whether the line had been replaced by then is not known.',
} as const;

/** The trace alone cannot distinguish an agent from a person configured as one. */
export function receiverName({ receiver }: Transfer) {
  return receiver.kind === 'ai' || receiver.kind === 'mixed'
    ? identityName(receiver.actor)
    : undefined;
}

/** One transfer in words: who, whose line, what happened, and what it rests on. */
export function explainTransfer(transfer: Transfer): string {
  const receiver = receiverName(transfer) ?? 'Unknown receiver';
  const source = `a line by ${identityName(transfer.source.author.actor)}`;
  const at = transfer.time.at;
  const on = transfer.time.basis === 'stamp' ? `on ${at}, by the date in its line` : `at ${at}`;
  const what =
    transfer.kind === 'read'
      ? `${receiver} was sent ${source} ${on}. Nothing records whether it was used.`
      : `${receiver} ${transfer.action ? ACTION[transfer.action] : 'cited'} ${source} ${on}.`;
  const rests = {
    sent: '',
    named: ' No earlier read of it by this agent is on record.',
    'named-after-note': ' This agent had been sent the note before, perhaps without this line.',
    'named-after-line': ' This agent had been sent the line before.',
  }[transfer.strength];
  const repeats =
    transfer.repeats === 0
      ? ''
      : ` Recorded ${transfer.repeats === 1 ? 'once' : `${transfer.repeats} times`} more, and counted once.`;
  return `${what}${rests}${REPLACED[transfer.source.replaced]}${repeats}`;
}

const GAPS: Record<GapReason, string> = {
  'trace-missing': 'There is no trace of calls, so no read can be shown.',
  'trace-partial': 'Not all recorded calls were looked at.',
  'writes-partial': 'Not all writes were looked at.',
  'links-partial': 'Some links of the lines looked at were not loaded.',
  'served-not-asked': 'Lines that name no note, not asked what their author had been served',
  'call-limit': 'The limit of calls to the server was reached before everything was looked at.',
  'answer-missing': 'A note that was asked for could not be read, or not all of it.',
  'read-lines-unknown': 'Lines in a note that was read, where the call does not tell which it sent',
  'pointer-unresolved':
    'Lines that point at a line with no link to it at hand, or whose text was cut',
  'line-unknown': 'Lines that a link or a call names, whose record was not found',
  'author-unverified': 'Lines whose author is only a name in the file',
  'time-unclear': 'Lines whose time does not tell what came first',
  'out-of-order': 'Uses recorded as older than the line they use, left out',
  'names-note-only': "Lines that name a note with another agent's lines, and none of the lines",
  'write-names-nothing':
    "Lines written after a note that has another agent's lines was sent, which name no such line: not counted as use",
};

export function explainGap(gap: Gap): string {
  return gap.count === 0 ? GAPS[gap.reason] : `${GAPS[gap.reason]}: ${gap.count}.`;
}
