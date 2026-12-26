import type { ReactNode } from 'react';

import type { RepoStatus, StatusResult } from '../api/generated';
import { useToolQuery } from '../api/hooks';
import { NoRepository } from '../app/NoRepository';
import { useReadySession } from '../app/session-context';
import { Button } from '../components/Button';
import { Page } from '../components/Page';
import { ErrorState, LoadingState } from '../components/states';
import { useMemoryRefresh } from '../live/useMemoryRefresh';
import { NoteSearchCheck } from './NoteSearchCheck';
import { evaluateReadiness } from './readiness';
import { ReadinessSummary } from './ReadinessSummary';

function Card({
  id,
  title,
  children,
  className = '',
}: {
  id?: string;
  title: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section
      id={id}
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

/**
 * What the index leaves out of the vaults the caller reads, by reason (contract 3.2,
 * `vault.skipped`), so that a note missing from Search has an explanation. The server
 * gives counts and no names. `unreadable` can include symbolic links, folders and
 * write log files as well as notes.
 */
function LeftOut({ skipped }: { skipped: StatusResult['vault']['skipped'] }) {
  const { oversize, unreadable } = skipped;
  if (oversize + unreadable === 0) return null;
  return (
    <div className="mt-4 max-w-prose text-sm text-fg-muted">
      <p>Search and the Atlas do not show what is left out:</p>
      <ul className="mt-1 list-disc space-y-1 pl-5">
        {oversize > 0 ? (
          <li>
            {oversize === 1 ? '1 note is' : `${oversize.toLocaleString()} notes are`} larger than 8
            MiB, the most the server reads.
          </li>
        ) : null}
        {unreadable > 0 ? (
          <li>
            {unreadable === 1 ? '1 entry' : `${unreadable.toLocaleString()} entries`} could not be
            indexed. Exograph skips symbolic links, even broken ones. Copy the actual notes or
            folders into <code>sources/</code> in the vault. Also check for unreadable notes,
            folders or write log files and for names with a backslash or invalid UTF-8. A folder
            counts once, whatever it holds.
          </li>
        ) : null}
      </ul>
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

/**
 * How current a ref is. A repository whose last sync failed says so whatever its lag
 * is: the lag of an indexed ref is then at least the time since the failure (longer
 * if the ref was behind before), and a ref that was never indexed has none. "Not
 * checked yet" is a ref with no lag and no failure on record.
 */
function lag(repo: RepoStatus): string {
  if (repo.sync_error) return 'sync failing';
  if (repo.lag_seconds === null) return 'not checked yet';
  if (repo.lag_seconds === 0) return 'up to date';
  const minutes = Math.round(repo.lag_seconds / 60);
  return minutes < 60 ? `${minutes} min behind` : `${Math.round(minutes / 60)} h behind`;
}

/** Why a repository's last sync failed, and since when, under its name. */
function SyncFailure({ error }: { error: NonNullable<RepoStatus['sync_error']> }) {
  const since = new Date(error.since);
  const valid = !Number.isNaN(since.getTime());
  return (
    <div className="mt-1 max-w-prose text-sm break-words text-fg-muted">
      {error.message ? <p>{error.message}</p> : null}
      <p>
        Failing since{' '}
        <time dateTime={error.since}>{valid ? since.toLocaleString() : error.since}</time>
      </p>
    </div>
  );
}

function Repositories({ status }: { status: StatusResult }) {
  if (status.repos.length === 0) {
    return (
      <p className="text-md text-fg-muted">
        {status.totals.repos === 0 ? (
          <NoRepository />
        ) : (
          `All ${status.totals.repos} repositories are up to date.`
        )}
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
          {status.repos.map((repo, at) => (
            <tr
              key={`${repo.repo} ${repo.ref}`}
              className="border-b border-line align-top last:border-0"
            >
              <td className="px-4 py-2">
                <span className="font-mono text-mono text-fg">{repo.repo}</span>
                {/* The failure is the repository's: said once, on its first ref. */}
                {repo.sync_error && status.repos[at - 1]?.repo !== repo.repo ? (
                  <SyncFailure error={repo.sync_error} />
                ) : null}
              </td>
              <td className="px-3 py-2 font-mono text-mono text-fg-muted">{repo.ref}</td>
              <td className="px-3 py-2 font-mono text-mono text-fg-muted">
                {repo.indexed ? repo.indexed.slice(0, 10) : '—'}
              </td>
              <td
                className={`px-4 py-2 text-right whitespace-nowrap tabular-nums ${repo.sync_error ? 'text-warning' : 'text-fg-muted'}`}
              >
                {lag(repo)}
              </td>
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
  const readiness = evaluateReadiness({
    session,
    status: status.data,
    loading: status.loading,
    error: status.error,
  });
  return (
    <Page
      title="Status"
      description="Who you are on this server, the vaults you reach, and how current the index is."
      actions={
        // Keep the first control in reach of the skip link and preserve focus on refresh.
        <Button
          aria-disabled={status.loading || undefined}
          className="aria-disabled:cursor-not-allowed aria-disabled:border-line-control aria-disabled:bg-surface-2 aria-disabled:text-fg-subtle"
          onClick={() => {
            if (!status.loading) status.reload();
          }}
        >
          Refresh
        </Button>
      }
    >
      {status.error ? (
        <div id="status-error" className="mb-4">
          <ErrorState error={status.error} onRetry={status.reload} />
        </div>
      ) : null}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <Card title="Readiness for this connection" className="md:col-span-2">
          <ReadinessSummary report={readiness} />
        </Card>
        <Card id="status-you" title="You">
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
        <Card id="status-server" title="Server">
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
        <Card id="status-read-vaults" title="Vaults you read">
          <VaultChips vaults={session.vaults.read} empty="None: this caller reads code only." />
        </Card>
        <Card id="status-write-vaults" title="Vaults you write to">
          <VaultChips vaults={session.vaults.write} empty="None: this caller cannot write." />
        </Card>
        {status.data ? (
          <>
            <Card id="status-notes" title="Notes" className="md:col-span-2">
              <dl className="grid grid-cols-2 gap-4 sm:grid-cols-3 xl:grid-cols-6">
                <Stat label="Notes" value={status.data.vault.notes} />
                <Stat label="Lines" value={status.data.vault.lines} />
                <Stat label="Defects" value={status.data.vault.defects} tone="warning" />
                <Stat label="Drifted anchors" value={status.data.vault.drifted} tone="warning" />
                <Stat
                  label="Rejected authors"
                  value={status.data.vault.rejected_authors}
                  tone="danger"
                />
                <Stat
                  label="Left out"
                  value={status.data.vault.skipped.oversize + status.data.vault.skipped.unreadable}
                  tone="warning"
                />
              </dl>
              <LeftOut skipped={status.data.vault.skipped} />
            </Card>
            <Card id="status-repositories" title="Repositories" className="md:col-span-2">
              <Repositories status={status.data} />
            </Card>
          </>
        ) : null}
        {session.vaults.read.length ? (
          <Card
            id="status-phrase-check"
            title="Why is a paragraph missing from search?"
            className="md:col-span-2"
          >
            <NoteSearchCheck vaults={session.vaults.read} />
          </Card>
        ) : null}
      </div>
    </Page>
  );
}
