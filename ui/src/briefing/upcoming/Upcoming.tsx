import type { ReactNode } from 'react';

import type { Change } from '../effective-changes/compare';
import { addDays } from '../time';

interface Props {
  changes: Change[];
  today: string;
  through: string;
  empty: boolean;
  incomplete: boolean;
  uncertain: boolean;
  evidence: (change: Change) => ReactNode;
}

export function Upcoming({
  changes,
  today,
  through,
  empty,
  incomplete,
  uncertain,
  evidence,
}: Props) {
  const row = (change: Change) => (
    <li key={JSON.stringify([change.note, change.line, change.day])} className="mt-1">
      <span className="font-medium tabular-nums">
        {change.active ? 'Starts on' : 'Stops applying on'}{' '}
        <time dateTime={change.day}>{change.day}</time>
      </span>{' '}
      {evidence(change)}
    </li>
  );
  return (
    <section
      aria-labelledby="briefing-upcoming"
      className="mb-4 rounded-lg border border-line bg-surface p-4 text-md text-fg wrap-anywhere"
    >
      <strong id="briefing-upcoming" className="font-medium">
        Upcoming decisions
      </strong>
      <p className="text-sm text-fg-muted">
        Scheduled changes from {addDays(today, 1)} through {through} in today’s records.
      </p>
      {empty ? (
        <p>No notes were listed for this project. Check Coverage below.</p>
      ) : incomplete || uncertain ? (
        <p>
          Incomplete preview. {incomplete ? 'Check Coverage below for gaps.' : null}{' '}
          {uncertain ? 'Some decisions lack dates or supporting records.' : null}
        </p>
      ) : changes.length === 0 ? (
        <p>No scheduled changes to stated decisions in this period.</p>
      ) : null}
      {changes.length > 0 ? <ul>{changes.slice(0, 3).map(row)}</ul> : null}
      {changes.length > 3 ? (
        <details>
          <summary className="mt-2 cursor-pointer">
            {String(changes.length - 3)} more scheduled{' '}
            {changes.length === 4 ? 'change' : 'changes'}
          </summary>
          <ul>{changes.slice(3).map(row)}</ul>
        </details>
      ) : null}
    </section>
  );
}
