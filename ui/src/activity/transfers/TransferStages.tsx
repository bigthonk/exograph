import { identityName } from '../../provenance';
import { receiverName, REPLACED } from './explain';
import type { Transfer } from './types';

// Only for callers with explicit, already visible evidence for this record.
// Activity has neither field. In particular, a linked edit is not a use report.
interface FollowUp {
  transferId: string;
  reportedUse?: string;
  independentCheck?: { criterion: string; passed: boolean };
}

export function TransferStages({
  transfer,
  followUp,
}: {
  transfer: Transfer;
  followUp?: FollowUp;
}) {
  const { source, strength, destination, action } = transfer;
  const receiver = receiverName(transfer);
  const evidence = receiver && followUp?.transferId === transfer.id ? followUp : undefined;
  const report = evidence?.reportedUse?.trim();
  const check = evidence?.independentCheck;
  const criterion = check?.criterion.trim();
  const strongest = criterion
    ? 'Independently checked outcome'
    : report
      ? 'Reported use'
      : destination
        ? 'Explicit citation'
        : 'Delivery';
  const delivery = {
    sent: 'The trace shows that the receiver was sent this line.',
    'named-after-line': 'The receiver was sent this line before citing it.',
    'named-after-note': 'Unavailable for this line. Only the note is confirmed.',
    named: 'Unavailable. No earlier delivery is on record.',
  }[strength];

  return (
    <section aria-label="Transfer stages" className="space-y-2 rounded-lg bg-bg p-3 text-sm">
      <h4 className="font-semibold">Strongest evidence · {strongest}</h4>
      <p>
        {identityName(source.author.actor)} → {receiver ?? 'Unknown receiver'} · {source.vault}/
        {source.note} · {source.line_id}
      </p>
      {source.replaced !== 'none' && <p>{REPLACED[source.replaced].trim()}</p>}
      <dl className="grid gap-x-3 gap-y-1 sm:grid-cols-[auto_1fr]">
        <dt className="font-medium">Delivery</dt> <dd>{delivery}</dd>
        <dt className="font-medium">Explicit citation</dt>{' '}
        <dd>
          {destination
            ? `The destination line ${action ?? 'names'} this line. This link alone cannot show whether the advice was followed.`
            : 'Unavailable. This read contains no citation.'}
        </dd>
        <dt className="font-medium">Reported use</dt>{' '}
        <dd>{report || 'Unavailable. Activity has no separate record of applying the advice.'}</dd>
        <dt className="font-medium">Independent check</dt>{' '}
        <dd>
          {check && criterion
            ? `${check.passed ? 'Passed' : 'Failed'} · ${criterion}`
            : 'Unavailable. Activity has no independent result for this record.'}
        </dd>
      </dl>
    </section>
  );
}
