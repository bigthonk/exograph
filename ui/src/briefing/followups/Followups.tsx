import { useId, useState } from 'react';
import { Link } from 'react-router';

import { Button } from '../../components/Button';
import { inspectHref, LINK, LineText, ProvenanceChip } from '../../provenance';
import { buildFollowups, refKey, type Evidence, type Followup, type FollowupInput } from './model';

export interface FollowupsProps extends FollowupInput {
  onReview: (item: Followup) => void;
  onDismiss: (item: Followup) => void;
  onResume: (item: Followup) => void;
}

const KIND = {
  question: 'Question',
  'paused-proposal': 'Paused proposal',
  'unfinished-decision': 'Unfinished decision',
};

const LABEL = {
  review: 'Needs review',
  open: 'Still open',
  candidate: 'Candidate answer',
  resolution: 'Explicit resolution',
  conflict: 'Conflicting answers',
};

const REASON = {
  review: 'Check the replacement history before relying on an answer.',
  open: 'No current answer is visible in this reading.',
  candidate: 'Later observations may answer this. Check the evidence before deciding.',
  resolution: 'A later statement explicitly resolves this item.',
  conflict: 'The later answers disagree. Review both sides before choosing.',
};

const ROLE = {
  candidate: 'Possible answer',
  resolution: 'Records a resolution',
  withdrawn: 'Ended or replaced. Excluded from the answer.',
  unchecked: 'A replacement could not be verified. Excluded from the answer.',
};

function Source({ line, asOf }: { line: Followup['original']; asOf: string }) {
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-fg-muted">
      <ProvenanceChip provenance={line.provenance} />
      <span>
        Written down <time>{line.written}</time>
      </span>
      <span>{line.from ? `Effective from ${line.from}` : 'Effective date unknown'}</span>
      <Link
        className={`${LINK} break-all`}
        to={inspectHref({
          vault: line.vault,
          note: line.note,
          line: line.line,
          as_of: line.currentNoteOnly ? undefined : (line.from ?? asOf),
        })}
      >
        Inspect {line.note} #{line.line}
        {line.currentNoteOnly ? ' in the current note' : ''}
      </Link>
    </div>
  );
}

function Answer({ answer, asOf }: { answer: Evidence; asOf: string }) {
  return (
    <li className="flex min-w-0 flex-col gap-2 border-l-2 border-line pl-3">
      <p className="text-sm text-fg-muted">
        {answer.daysLater} {answer.daysLater === 1 ? 'day' : 'days'} later · {ROLE[answer.role]}
      </p>
      <LineText text={answer.words} />
      {answer.caution ? <p className="text-sm text-warning">{answer.caution}</p> : null}
      <Source line={answer} asOf={asOf} />
    </li>
  );
}

function Card({
  item,
  onReview,
  onDismiss,
  onResume,
}: Pick<FollowupsProps, 'onReview' | 'onDismiss' | 'onResume'> & { item: Followup }) {
  const heading = useId();
  return (
    <article
      aria-labelledby={heading}
      className="flex min-w-0 flex-col gap-3 rounded-lg border border-line bg-surface p-4 text-fg"
    >
      <p className="text-sm text-fg-muted">
        {KIND[item.kind]} · <strong className="text-fg">{LABEL[item.status]}</strong>
      </p>
      <h3 id={heading}>
        <LineText text={item.original.words} />
      </h3>
      <Source line={item.original} asOf={item.asOf} />
      {item.originalState === 'withdrawn' ? (
        <p>The original ended or was replaced.</p>
      ) : item.originalState === 'unchecked' ? (
        <p>A replacement for the original could not be checked.</p>
      ) : null}
      <p>{REASON[item.status]}</p>
      {item.evidence.length > 0 ? (
        <ol className="flex flex-col gap-3">
          {item.evidence.map((answer) => (
            <Answer key={refKey(answer)} answer={answer} asOf={item.asOf} />
          ))}
        </ol>
      ) : null}
      <div className="flex flex-wrap gap-2">
        <Button aria-describedby={heading} onClick={() => onReview(item)}>
          Review
        </Button>
        <Button aria-describedby={heading} onClick={() => onResume(item)}>
          Resume
        </Button>
        <Button aria-describedby={heading} variant="ghost" onClick={() => onDismiss(item)}>
          Dismiss
        </Button>
      </div>
    </article>
  );
}

export function Followups({ project, asOf, work, onReview, onDismiss, onResume }: FollowupsProps) {
  const [open, setOpen] = useState(false);
  const items = buildFollowups({ project, asOf, work });
  if (!items.length) return null;
  const incomplete = project.gaps.some(
    (gap) =>
      gap.kind !== 'queue' && (gap.kind !== 'cut' || gap.what === 'note' || gap.what === 'listing'),
  );
  return (
    <div>
      <Button aria-expanded={open} onClick={() => setOpen(!open)}>
        Revisit unfinished work
      </Button>
      {open ? (
        <div className="mt-3 flex flex-col gap-3">
          <p className="text-sm text-fg-muted">
            Through {asOf}. Reviewing or dismissing a suggestion leaves the original unchanged. Only
            complete observations written on a known later day are compared.
          </p>
          {incomplete ? (
            <p className="text-sm text-fg">Incomplete reading. Other evidence may be missing.</p>
          ) : null}
          {items.map((item) => (
            <Card
              key={refKey(item.original)}
              item={item}
              onReview={onReview}
              onResume={onResume}
              onDismiss={onDismiss}
            />
          ))}
        </div>
      ) : null}
    </div>
  );
}
