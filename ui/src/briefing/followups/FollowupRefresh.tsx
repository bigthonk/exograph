import { useId, useState } from 'react';

import { Button } from '../../components/Button';
import { LineText } from '../../provenance';
import { Source } from './Followups';
import { isIncomplete, refKey, type Passage } from './model';
import {
  refreshFollowups,
  type Approval,
  type Reason,
  type Refreshed,
  type RefreshInput,
  type Status,
} from './refresh';

export interface FollowupRefreshProps extends RefreshInput {
  /** The person asks to see the question as open again. */
  onReopen: (item: Refreshed) => void;
  /** The person asks to leave it, whatever changed. */
  onDismiss: (item: Refreshed) => void;
}

const KIND = {
  question: 'Question',
  'paused-proposal': 'Paused proposal',
  'unfinished-decision': 'Unfinished decision',
};

const LABEL: Record<Exclude<Status, 'dismissed'>, string> = {
  unresolved: 'No approved answer',
  replaced: 'Answer replaced',
  inaccessible: 'Could not be checked',
  answered: 'Still answered',
};

/** Lines that replace it hold side by side. Each of them may well be approved. */
const label = ({ status, reason }: Refreshed) =>
  status === 'dismissed'
    ? ''
    : reason === 'competing-replacements'
      ? 'Replacements compete'
      : LABEL[status];

const WHY: Record<Exclude<Reason, 'dismissed' | 'question' | 'stated' | 'endorsed'>, string> = {
  'unapproved-replacement':
    'The cited answer was replaced by a line that is not stated, and this reading has no endorsement of that line by a person. An endorsement of the earlier line does not pass to it.',
  'replacement-approval-withdrawn':
    'The cited answer was replaced by a line that is not stated, and every endorsement of that line by a person has ended or was replaced.',
  'competing-replacements':
    'More than one line replaces the cited answer and holds on this day, and none of them replaces the others. Whether each is approved was not weighed.',
  'not-an-answer':
    'The line that holds is a question, a proposal, a goal, an objection or an endorsement. None of these settles a question, whoever stated it.',
  ended: 'The cited answer no longer holds, and no line in this reading holds in its place.',
  'approval-withdrawn':
    'The cited answer still holds, but every endorsement of it has ended or was replaced.',
  'no-approval':
    'The cited answer still holds, but it is not stated and this reading has no endorsement of it by a person for this day.',
  answer:
    'The cited answer is not among the lines this reading has for that day: it was not read, was cut short, or is not on record or in force by then. That is no finding about the answer.',
  replacement:
    'A replacement could not be checked: it is outside this reading, was cut short, or has no exact day. Whether the answer holds is not known.',
  'question-replacement':
    'A line that replaces the question could not be checked: it is outside this reading, was cut short, or has no exact day. It may answer the question otherwise, so nothing is concluded from the lines below.',
  approval: 'An endorsement could not be checked, so whether the answer is approved is not known.',
  incomplete:
    'No approval was found here, but not every line of the vault was read whole, so one may exist in what was not read.',
};

function why({ status, reason }: Refreshed): string {
  if (reason === 'stated' || reason === 'endorsed') {
    const how = reason === 'stated' ? 'is a stated line' : 'has a person’s endorsement that holds';
    return status === 'answered'
      ? `The cited answer still holds and ${how}.`
      : `The cited answer was replaced, and the line in its place ${how}. Read it: a replacement can also take an answer back.`;
  }
  return reason === 'dismissed' || reason === 'question' ? '' : WHY[reason];
}

const STATE = {
  holds: 'holds on this day',
  replaced: 'replaced',
  ended: 'ended',
  unchecked: 'a replacement could not be checked',
};

function Line({ label, line, asOf }: { label: string; line: Passage; asOf: string }) {
  return (
    <li className="flex min-w-0 flex-col gap-2 border-l-2 border-line pl-3">
      <p className="text-sm text-fg-muted">{label}</p>
      <LineText text={line.words} />
      <Source line={line} asOf={asOf} />
    </li>
  );
}

function endorsement(item: Refreshed, approval: Approval): string {
  const cited = item.answer !== undefined && refKey(approval.of) === refKey(item.answer);
  const of = cited ? 'cited answer' : 'replacement';
  return approval.state === 'holds'
    ? `Endorsement of the ${of} · holds on this day`
    : `Endorsement of the ${of} · ended or replaced`;
}

function Card({
  item,
  onReopen,
  onDismiss,
}: Pick<FollowupRefreshProps, 'onReopen' | 'onDismiss'> & { item: Refreshed }) {
  const heading = useId();
  const { original, answer, asOf } = item;
  if (!original || item.status === 'dismissed') return null;
  // Nothing is due while the answer stands. Whatever else was found is the person's to weigh.
  const acts = item.status !== 'answered';
  return (
    <article
      aria-labelledby={heading}
      className="flex min-w-0 flex-col gap-3 rounded-lg border border-line bg-surface p-4 text-fg"
    >
      <p className="text-sm text-fg-muted">
        {KIND[item.kind]} · <strong className="text-fg">{label(item)}</strong>
      </p>
      <h3 id={heading}>
        <LineText text={original.words} />
      </h3>
      <Source line={original} asOf={asOf} />
      <p>{why(item)}</p>
      <ul className="flex flex-col gap-3">
        {answer ? (
          <Line label={`Cited answer · ${STATE[answer.state]}`} line={answer} asOf={asOf} />
        ) : null}
        {item.replacements.map((line) => (
          <Line
            key={refKey(line)}
            label={`Replacement · ${STATE[line.state]}`}
            line={line}
            asOf={asOf}
          />
        ))}
        {item.approvals.flatMap((approval) => [
          <Line
            key={`${refKey(approval)} ${refKey(approval.of)}`}
            label={endorsement(item, approval)}
            line={approval}
            asOf={asOf}
          />,
          ...approval.by.map((line) => (
            <Line
              key={`${refKey(approval)} ${refKey(approval.of)} ${refKey(line)}`}
              label="Replaces that endorsement"
              line={line}
              asOf={asOf}
            />
          )),
        ])}
      </ul>
      {acts ? (
        <div className="flex flex-wrap gap-2">
          <Button aria-describedby={heading} onClick={() => onReopen(item)}>
            Reopen
          </Button>
          <Button aria-describedby={heading} variant="ghost" onClick={() => onDismiss(item)}>
            Dismiss
          </Button>
        </div>
      ) : null}
    </article>
  );
}

const ORDER: Status[] = ['unresolved', 'replaced', 'inaccessible', 'answered'];

/** The two lines when both were read. Else the first place of its records, which no other has. */
const cardKey = ({ original, answer, records }: Refreshed) =>
  original && answer ? `${refKey(original)} ${refKey(answer)}` : `record ${String(records[0])}`;

export function FollowupRefresh({ onReopen, onDismiss, ...input }: FollowupRefreshProps) {
  const [open, setOpen] = useState(false);
  const items = refreshFollowups(input);
  if (!items.length) return null;
  const { asOf, recorded = asOf } = input;
  const shown = ORDER.flatMap((status) =>
    items.filter((item) => item.status === status && item.original),
  );
  // Counted by question: one dismissal of a follow-up makes a record for each line it showed.
  const questions = (of: (item: Refreshed) => boolean) =>
    new Set(
      items.filter(of).flatMap(({ records }) =>
        records.flatMap((at) => {
          const one = input.kept[at];
          return one ? [refKey(one.original)] : [];
        }),
      ),
    ).size;
  const dismissed = questions((item) => item.status === 'dismissed');
  const unread = questions((item) => item.reason === 'question');
  return (
    <div>
      <Button aria-expanded={open} onClick={() => setOpen(!open)}>
        Recheck answers set aside
      </Button>
      {open ? (
        <div className="mt-3 flex flex-col gap-3">
          <p className="text-sm text-fg-muted">
            For {asOf}, from what was written down by {recorded}. Reopening or dismissing here
            changes no note.
          </p>
          {isIncomplete(input.project.gaps) ? (
            <p className="text-sm text-fg">Incomplete reading. Other evidence may be missing.</p>
          ) : null}
          {shown.map((item) => (
            <Card key={cardKey(item)} item={item} onReopen={onReopen} onDismiss={onDismiss} />
          ))}
          {unread > 0 ? (
            <p className="text-sm text-fg">
              {unread === 1
                ? '1 follow-up has a question that is not among the lines this reading has for that day. That is no finding, and nothing about it was changed.'
                : `${String(unread)} follow-ups have a question that is not among the lines this reading has for that day. That is no finding, and nothing about them was changed.`}
            </p>
          ) : null}
          {dismissed > 0 ? (
            <p className="text-sm text-fg-muted">
              {dismissed === 1
                ? '1 dismissed follow-up stays dismissed and was not checked.'
                : `${String(dismissed)} dismissed follow-ups stay dismissed and were not checked.`}
            </p>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
