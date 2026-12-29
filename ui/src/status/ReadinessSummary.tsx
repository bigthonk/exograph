import { Link } from 'react-router';

import type {
  NextCheckLink,
  ReadinessReport,
  ReadinessState,
  ReadinessTask,
  ReadinessWarning,
  WarningCategory,
} from './readiness';

const STATE_LABEL: Record<ReadinessState, string> = {
  ready: 'Ready on this connection',
  caveats: 'Ready with caveats',
  blocked: 'Blocked on this connection',
  unconfirmed: 'Unconfirmed',
  'not-set-up': 'Not set up',
  'no-notes': 'No notes yet',
};

const STATE_TONE: Record<ReadinessState, string> = {
  ready: 'bg-success-soft text-success',
  caveats: 'bg-warning-soft text-warning',
  blocked: 'bg-danger-soft text-danger',
  unconfirmed: 'bg-surface-2 text-fg-muted',
  // Neither green nor a warning: nothing was checked, and nothing is wrong.
  'not-set-up': 'bg-surface-2 text-fg-muted',
  'no-notes': 'bg-surface-2 text-fg-muted',
};

const CATEGORY_LABEL: Record<WarningCategory, string> = {
  'identity-conflict': 'Identity conflict',
  'missing-observation': 'Missing observation',
  'stale-data': 'Stale data',
  'write-reach': 'Write reach',
  'access-reach': 'Access reach',
  'not-configured': 'Not configured',
  optional: 'Optional',
  'new-memory': 'New memory',
  integrity: 'Integrity',
};

const LINK_CLASS = 'font-medium text-accent underline underline-offset-2';

function CheckLink({ link }: { link: NextCheckLink }) {
  if (link.kind === 'route') {
    return (
      <Link to={link.to} className={LINK_CLASS}>
        {link.label}
      </Link>
    );
  }
  return (
    <a href={`#${link.target}`} className={LINK_CLASS}>
      {link.label}
    </a>
  );
}

function WarningItem({ warning }: { warning: ReadinessWarning }) {
  return (
    <li className="space-y-1 rounded-sm border border-line bg-surface p-2 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <span className="rounded-sm bg-surface-2 px-2 py-0 font-medium text-fg-muted">
          {CATEGORY_LABEL[warning.category]}
        </span>
        <code className="font-mono text-mono break-all text-fg">{warning.field}</code>
      </div>
      <p className="break-words text-fg">{warning.detail}</p>
      <p className="break-words text-fg-muted">
        <span className="font-medium text-fg">
          {warning.neutral ? 'Next step:' : 'Next check:'}
        </span>{' '}
        {warning.nextCheck}
        {warning.links.length > 0 ? (
          <>
            {' '}
            {warning.links.map((link, index) => (
              <span key={`${link.kind}-${link.label}`}>
                {index > 0 ? ' · ' : null}
                <CheckLink link={link} />
              </span>
            ))}
          </>
        ) : null}
      </p>
    </li>
  );
}

function TaskCard({ task }: { task: ReadinessTask }) {
  return (
    <article
      aria-label={task.title}
      className="flex min-w-0 flex-col rounded-md border border-line bg-bg p-3"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <h3 className="text-sm font-semibold text-fg">{task.title}</h3>
        <span className={`rounded-full px-2 py-1 text-xs font-medium ${STATE_TONE[task.state]}`}>
          {STATE_LABEL[task.state]}
        </span>
      </div>
      <p className="mt-2 text-sm break-words text-fg">{task.summary}</p>
      <p className="mt-1 text-xs break-words text-fg-muted">{task.scopeFact}</p>
      {task.warnings.length > 0 ? (
        <ul className="mt-3 space-y-2">
          {task.warnings.map((warning) => (
            <WarningItem key={warning.id} warning={warning} />
          ))}
        </ul>
      ) : null}
    </article>
  );
}

export function ReadinessSummary({ report }: { report: ReadinessReport }) {
  const { scope, tasks } = report;
  return (
    <div className="space-y-4">
      <div className="space-y-1 text-sm">
        <div className="flex flex-wrap items-center gap-2 text-fg">
          <span>
            {scope.identityConflict || scope.missingIdentity ? (
              'Caller identity unconfirmed on this connection'
            ) : (
              <>
                {scope.statusState === 'ready'
                  ? 'Observed on this connection as '
                  : 'Signed in as '}
                <code className="font-mono text-mono text-fg">{scope.actor}</code>
                {scope.chain.length > 1
                  ? ` (acting for ${scope.chain.slice(0, -1).join(' › ')})`
                  : ''}
              </>
            )}
          </span>
          <span className="rounded-full bg-surface-2 px-2 py-0 text-xs text-fg-muted">
            {scope.mode === 'local' ? 'local' : 'hosted'} · sign-in identity: {scope.identityTrust}
          </span>
          {scope.refreshing ? (
            <span role="status" className="text-xs text-fg-muted">
              Refreshing status…
            </span>
          ) : null}
        </div>
        {scope.identityConflict ? (
          <p className="max-w-prose text-warning">{scope.identityConflict}</p>
        ) : null}
        <p className="max-w-prose text-fg-muted">
          {scope.limitation}{' '}
          <Link to="/setup" className={LINK_CLASS}>
            Open Setup
          </Link>
        </p>
      </div>
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-3">
        {tasks.map((task) => (
          <TaskCard key={task.id} task={task} />
        ))}
      </div>
    </div>
  );
}
