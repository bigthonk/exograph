import type { ReactNode } from 'react';

import type { RepoStatus, StatusResult } from '../api/generated';
import { useToolQuery } from '../api/hooks';
import { useReadySession } from '../app/session-context';
import { Button } from '../components/Button';
import { Page } from '../components/Page';
import { ErrorState, LoadingState } from '../components/states';
import { useMemoryRefresh } from '../live/useMemoryRefresh';

function Card({
  title,
  children,
  className = '',
}: {
  title: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section
      className={`min-w-0 rounded-lg border border-line bg-surface p-4 shadow-sm ${className}`}
    >
      <h2 className="mb-3 text-sm font-semibold text-fg-muted">{title}</h2>
      {children}
    </section>
  );
}

function Stat({
  label,
  value,
  tone,
}: {
  label: string;
  value: number;
  tone?: 'warning' | 'danger';
}) {
  const color =
    tone && value > 0 ? (tone === 'danger' ? 'text-danger' : 'text-warning') : 'text-fg';
  return (
    <div>
      <dt className="text-sm text-fg-muted">{label}</dt>
      <dd className={`mt-1 text-2xl tabular-nums ${color}`}>{value.toLocaleString()}</dd>
    </div>
  );
}

function VaultChips({ vaults, empty }: { vaults: readonly string[]; empty: string }) {
  if (vaults.length === 0) return <p className="text-md text-fg-muted">{empty}</p>;
  return (
    <ul className="flex flex-wrap gap-2">
      {vaults.map((vault) => (
        <li
          key={vault}
          className="rounded-sm border border-line bg-surface-2 px-2 py-1 font-mono text-mono text-fg"
        >
          {vault}
        </li>
      ))}
    </ul>
  );
}

function lag(repo: RepoStatus): string {
  if (repo.lag_seconds === null) return 'not checked yet';
  if (repo.lag_seconds === 0) return 'up to date';
  const minutes = Math.round(repo.lag_seconds / 60);
  return minutes < 60 ? `${minutes} min behind` : `${Math.round(minutes / 60)} h behind`;
}

function Repositories({ status }: { status: StatusResult }) {
  if (status.repos.length === 0) {
    return (
      <p className="text-md text-fg-muted">
        {status.totals.repos === 0
          ? 'No repository is configured. Add a [[repo]] table to exograph.toml.'
          : `All ${status.totals.repos} repositories are up to date.`}
      </p>
    );
  }
  return (
    <div className="-mx-4 overflow-x-auto">
      <table className="w-full text-left text-md">
        <thead className="text-xs text-fg-subtle">
          <tr className="border-b border-line">
            <th className="px-4 py-2">Repository</th>
            <th className="px-3 py-2">Ref</th>
            <th className="px-3 py-2">Indexed</th>
            <th className="px-4 py-2 text-right">Freshness</th>
          </tr>
        </thead>
        <tbody>
          {status.repos.map((repo) => (
            <tr key={`${repo.repo} ${repo.ref}`} className="border-b border-line last:border-0">
              <td className="px-4 py-2 font-mono text-mono text-fg">{repo.repo}</td>
              <td className="px-3 py-2 font-mono text-mono text-fg-muted">{repo.ref}</td>
              <td className="px-3 py-2 font-mono text-mono text-fg-muted">
                {repo.indexed ? repo.indexed.slice(0, 10) : '—'}
              </td>
              <td className="px-4 py-2 text-right text-fg-muted tabular-nums">{lag(repo)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function StatusPage() {
  const session = useReadySession();
  const status = useToolQuery('status', { verbosity: 'detailed' });
  // The counts follow a write made elsewhere while the page is open.
  useMemoryRefresh(status.refresh);
  const author = status.data?.author;
  return (
    <Page
      title="Status"
      description="Who you are on this server, the vaults you reach, and how current the index is."
      actions={
        <Button onClick={status.reload} disabled={status.loading}>
          Refresh
        </Button>
      }
    >
      {status.error ? (
        <div className="mb-4">
          <ErrorState error={status.error} onRetry={status.reload} />
        </div>
      ) : null}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <Card title="You">
          <p className="font-mono text-mono text-fg">{session.caller.actor}</p>
          {session.caller.chain.length > 1 ? (
            <p className="mt-1 text-sm text-fg-muted">
              acting for {session.caller.chain.slice(0, -1).join(' › ')}
            </p>
          ) : null}
          <div className="mt-3 flex flex-wrap gap-2 text-xs">
            <span className="rounded-full bg-accent-soft px-2 py-1 text-accent-soft-fg">
              {session.mode === 'local' ? 'Local, on this machine' : 'Hosted'}
            </span>
            <span className="rounded-full bg-surface-2 px-2 py-1 text-fg-muted">
              identity: {session.caller.identity_trust}
            </span>
            {author ? (
              <span
                className={`rounded-full bg-surface-2 px-2 py-1 ${author.kind === 'human' ? 'text-author-human' : 'text-author-ai'}`}
              >
                writes as {author.kind}
              </span>
            ) : null}
          </div>
        </Card>
        <Card title="Server">
          {status.data ? (
            <dl className="grid grid-cols-2 gap-x-6 gap-y-2 text-md">
              <dt className="text-fg-muted">Version</dt>
              <dd className="font-mono text-fg">{status.data.server.version}</dd>
              <dt className="text-fg-muted">Role</dt>
              <dd className="text-fg">{status.data.server.role}</dd>
              <dt className="text-fg-muted">Organisation</dt>
              <dd className="text-fg">{status.data.server.principal}</dd>
              <dt className="text-fg-muted">Schema</dt>
              <dd className="font-mono text-fg">{status.data.server.schema}</dd>
              <dt className="text-fg-muted">API</dt>
              <dd className="font-mono text-fg">v{session.api}</dd>
            </dl>
          ) : status.error ? null : (
            <LoadingState lines={3} />
          )}
        </Card>
        <Card title="Vaults you read">
          <VaultChips vaults={session.vaults.read} empty="None: this caller reads code only." />
        </Card>
        <Card title="Vaults you write to">
          <VaultChips vaults={session.vaults.write} empty="None: this caller cannot write." />
        </Card>
        {status.data ? (
          <>
            <Card title="Notes" className="md:col-span-2">
              <dl className="grid grid-cols-2 gap-4 sm:grid-cols-5">
                <Stat label="Notes" value={status.data.vault.notes} />
                <Stat label="Lines" value={status.data.vault.lines} />
                <Stat label="Defects" value={status.data.vault.defects} tone="warning" />
                <Stat label="Drifted anchors" value={status.data.vault.drifted} tone="warning" />
                <Stat
                  label="Rejected authors"
                  value={status.data.vault.rejected_authors}
                  tone="danger"
                />
              </dl>
            </Card>
            <Card title="Repositories" className="md:col-span-2">
              <Repositories status={status.data} />
            </Card>
          </>
        ) : null}
      </div>
    </Page>
  );
}
