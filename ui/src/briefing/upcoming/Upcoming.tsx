import { useMemo, type ReactNode } from 'react';
import { Link } from 'react-router';

import { LINK } from '../../provenance';
import type { Change } from '../effective-changes/compare';
import { evidenceHref } from '../links';
import type { Loaded } from '../load';
import { daysBetween } from '../rediscovery/day';
import { addDays } from '../time';
import { approvalChecks, type Check } from './approval';

interface Props {
  project: Loaded;
  changes: Change[];
  today: string;
  through: string;
  empty: boolean;
  incomplete: boolean;
  uncertain: boolean;
  evidence: (change: Change) => ReactNode;
}

function Approval({ check, vault, day }: { check: Check; vault: string; day: string }) {
  const source = (entry: NonNullable<Check['approval']>) => (
    <Link className={LINK} to={evidenceHref({ vault, note: entry.note, line: entry.line })}>
      {entry.title} #{entry.line}
    </Link>
  );
  if (check.status === 'unknown')
    return (
      <p>
        Approval coverage unknown.{' '}
        {check.approval ? <>Check {source(check.approval)}.</> : 'Check the records.'}
        {check.withdrawal ? <> Check the withdrawal in {source(check.withdrawal)}.</> : null}
      </p>
    );
  const link = source(check.approval);
  switch (check.status) {
    case 'confirm':
      if (check.dismissed)
        return (
          <p>
            Confirmation needed. {link} starts with “Dismissed”. Check whether it approves this
            decision or sets a review finding aside.
          </p>
        );
      return (
        <p>
          Confirmation needed. Check the approval in {link}.
          {check.withdrawal ? <> Check the withdrawal in {source(check.withdrawal)}.</> : null}
        </p>
      );
    case 'covered':
      return (
        <p>
          Recorded approval on {day} · {link}
        </p>
      );
    case 'late': {
      const days = daysBetween(day, check.from);
      return (
        <p>
          <strong>Approval gap.</strong> The recorded period in {link} starts on {check.from},{' '}
          {String(days)} {days === 1 ? 'day' : 'days'} after the start.
        </p>
      );
    }
    case 'gap': {
      const days = daysBetween(check.end, day);
      return (
        <p>
          <strong>Approval gap.</strong> {link} {check.withdrawal ? 'is withdrawn' : 'ends'} on{' '}
          {check.end},{' '}
          {days === 0
            ? 'the start day'
            : `${String(days)} ${days === 1 ? 'day' : 'days'} before the start`}
          .{check.withdrawal ? <> Withdrawal · {source(check.withdrawal)}</> : null}
        </p>
      );
    }
  }
}

export function Upcoming({
  project,
  changes,
  today,
  through,
  empty,
  incomplete,
  uncertain,
  evidence,
}: Props) {
  const checks = useMemo(() => approvalChecks(project, changes, today), [project, changes, today]);
  const row = (change: Change) => {
    const check = checks.get(change);
    return (
      <li key={JSON.stringify([change.note, change.line, change.day])} className="mt-1">
        <span className="font-medium tabular-nums">
          {change.active ? 'Starts on' : 'Stops applying on'}{' '}
          <time dateTime={change.day}>{change.day}</time>
        </span>{' '}
        {evidence(change)}
        {check ? <Approval check={check} vault={project.scope.vault} day={change.day} /> : null}
      </li>
    );
  };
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
