import { useState, type ReactNode } from 'react';

import type { RepoStatus, StatusResult } from '../api/generated';
import { useToolQuery } from '../api/hooks';
import { NoRepository } from '../app/NoRepository';
import { useReadySession } from '../app/session-context';
import { Button } from '../components/Button';
import { Page } from '../components/Page';
import { ErrorState, LoadingState } from '../components/states';
import { useMemoryRefresh } from '../live/useMemoryRefresh';
import { NoteSearchCheck } from './NoteSearchCheck';
import {
  cutFields,
  evaluateReadiness,
  formatLagDuration,
  missingSkipCounts,
  sameOrder,
  sameSet,
} from './readiness';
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
  const { mode } = useReadySession();
  const { oversize, unreadable } = skipped;
  if (oversize + unreadable === 0) return null;
  return (
    <div className="mt-4 max-w-prose text-sm text-fg-muted">
      {unreadable > 0 ? (
        <p>
          {mode === 'hosted'
            ? 'Ask the vault owner to check these entries. The file instructions below are for the owner.'
            : 'Only inspect files you have permission to open.'}{' '}
          Check ownership and the intended audience before copying anything. Keep private files
          private.
        </p>
      ) : null}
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

function VaultReach({
  cached,
  live,
  empty,
  ordered,
}: {
  cached: readonly string[];
  live: readonly string[] | undefined;
  empty: string;
  ordered: boolean;
}) {
  if (!live)
    return (
      <p className="text-sm text-fg-muted">Current access is unconfirmed. Check status again.</p>
    );
  const same = ordered ? sameOrder(cached, live) : sameSet(cached, live);
  if (same) return <VaultChips vaults={live} empty={empty} />;
  return (
    <div className="space-y-2">
      <VaultChips vaults={live} empty={empty} />
      <p className="text-xs text-warning">
        Live status differs from sign-in session ({cached.length ? cached.join(', ') : 'none'}).
        Reload the page to refresh tab permissions.
      </p>
    </div>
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
  return `${formatLagDuration(repo.lag_seconds)} behind`;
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

function SkippedCode({ skipped }: { skipped: NonNullable<RepoStatus['skipped']> }) {
  const parts: string[] = [];
  if (skipped.binary > 0) parts.push(`${skipped.binary.toLocaleString()} binary`);
  if (skipped.oversize > 0) {
    parts.push(`${skipped.oversize.toLocaleString()} oversize`);
  }
  if (skipped.not_utf8 > 0) {
    parts.push(`${skipped.not_utf8.toLocaleString()} non-UTF-8`);
  }
  if ((skipped.commits ?? 0) > 0) {
    parts.push(`${(skipped.commits ?? 0).toLocaleString()} commits`);
  }
  if (parts.length === 0) return null;
  return (
    <p className="mt-1 max-w-prose text-xs text-fg-muted">
      Skipped from code index: {parts.join(', ')}
    </p>
  );
}

function Repositories({ status }: { status: StatusResult }) {
  if (
    status.cut ||
    status.totals.cut ||
    status.repos.some((r) => r.cut || r.skipped?.cut || r.sync_error?.cut)
  ) {
    return (
      <p className="text-sm text-warning">
        Repository details are incomplete. Refresh to check again.
      </p>
    );
  }
  const missingSkips = missingSkipCounts(status.repos);
  const syncFailed = status.repos.some((row) => row.sync_error);
  if (status.repos.length === 0) {
    return (
      <p className="text-md text-fg-muted">
        {status.totals.repos === 0 ? (
          <NoRepository />
        ) : (
          'Detailed status returned no refs for the configured repositories.'
        )}
      </p>
    );
  }
  return (
    <div className="-mx-4 overflow-x-auto">
      <table className="w-full text-left text-md">
        <caption className="px-4 pb-2 text-left text-sm text-fg-muted">
          {status.totals.repos} configured · {status.totals.behind} behind
          {!syncFailed && status.totals.max_lag_seconds > 0
            ? ` · maximum lag ${formatLagDuration(status.totals.max_lag_seconds)}`
            : null}
          {new Set(status.repos.map((row) => row.repo)).size < status.totals.repos
            ? ' · missing repository details'
            : null}
        </caption>
        <thead className="text-xs text-fg-subtle">
          <tr className="border-b border-line">
            <th className="px-4 py-2">Repository</th>
            <th className="px-3 py-2">Ref</th>
            <th className="px-3 py-2">Indexed</th>
            <th className="px-4 py-2 text-right">Freshness</th>
          </tr>
        </thead>
        <tbody>
          {status.repos.map((repo, at) => {
            const firstOfRepo = status.repos[at - 1]?.repo !== repo.repo;
            return (
              <tr
                key={`${repo.repo} ${repo.ref}`}
                className="border-b border-line align-top last:border-0"
              >
                <td className="px-4 py-2">
                  <span className="font-mono text-mono text-fg">{repo.repo}</span>
                  {/* The failure is the repository's: said once, on its first ref. */}
                  {repo.sync_error && firstOfRepo ? <SyncFailure error={repo.sync_error} /> : null}
                  {repo.skipped ? <SkippedCode skipped={repo.skipped} /> : null}
                  {firstOfRepo && missingSkips.has(repo.repo) ? (
                    <p className="mt-1 text-xs text-fg-muted">Skip counts unavailable</p>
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
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export default function StatusPage() {
  const session = useReadySession();
  const status = useToolQuery('status', { verbosity: 'detailed' });
  // Quiet refresh keeps old verdicts after errors. Surface failures for both refresh paths.
  useMemoryRefresh(() => {
    if (!status.loading && !status.error) status.reload();
  });
  const readiness = evaluateReadiness({
    session,
    status: status.data,
    loading: status.loading,
    error: status.error,
  });
  const conflict = readiness.scope.identityConflict;
  const attribution = conflict ?? readiness.scope.missingIdentity;
  const author = attribution || status.data?.author?.cut ? undefined : status.data?.author;
  const cuts = status.data
    ? [...new Set(Object.values(cutFields(session, status.data)).flat())]
    : [];
  const liveVaults =
    status.data &&
    !status.data.cut &&
    !status.data.server.cut &&
    !conflict &&
    !session.cut &&
    !session.caller.cut &&
    !session.vaults.cut
      ? status.data.server
      : undefined;
  // A revoked vault must not retain an earlier diagnostic result or remain selectable.
  // The original diagnostic can start from sign-in while the first request is pending.
  // Never fall back to sign-in reach after a status response, even during a retry.
  const [retried, setRetried] = useState(false);
  function retry() {
    setRetried(true);
    status.reload();
  }
  const phraseVaults = liveVaults
    ? session.vaults.read.filter((vault) => liveVaults.vaults.includes(vault))
    : !retried &&
        !status.data &&
        status.loading &&
        !session.cut &&
        !session.vaults.cut &&
        !session.caller.cut
      ? session.vaults.read
      : [];
  const failedCommits = status.data?.vault.failed_commits ?? 0;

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
            if (!status.loading) retry();
          }}
        >
          Refresh
        </Button>
      }
    >
      {status.error ? (
        <div id="status-error" className="mb-4">
          <ErrorState error={status.error} onRetry={retry} />
        </div>
      ) : null}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <Card title="Readiness for this connection" className="md:col-span-2">
          <ReadinessSummary report={readiness} />
        </Card>
        <Card id="status-you" title="You">
          {attribution ? <p className="text-sm text-warning">{attribution}</p> : null}
          <p className="font-mono text-mono text-fg">
            {attribution ? 'Signed in as ' : null}
            {session.caller.actor}
          </p>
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
              <dt className="text-fg-muted">Session tools</dt>
              <dd className="break-words text-fg">
                {session.cut ? 'Unconfirmed' : session.tools.join(', ') || 'None'}
              </dd>
              {cuts.length ? (
                <>
                  <dt className="text-warning">Truncated fields</dt>
                  <dd className="break-all text-warning">{cuts.join(', ')}</dd>
                </>
              ) : null}
            </dl>
          ) : status.error ? null : (
            <LoadingState lines={3} />
          )}
        </Card>
        <Card id="status-read-vaults" title="Vaults you read">
          <VaultReach
            cached={session.vaults.read}
            live={attribution ? undefined : liveVaults?.vaults}
            empty="None: this caller reads code only."
            ordered={false}
          />
        </Card>
        <Card id="status-write-vaults" title="Vaults you write to">
          <VaultReach
            cached={session.vaults.write}
            live={attribution ? undefined : liveVaults?.write_vaults}
            empty="None: this caller cannot write."
            ordered
          />
        </Card>
        {status.data && !conflict ? (
          <>
            <Card id="status-notes" title="Notes" className="md:col-span-2">
              {attribution ? (
                <p className="text-sm text-warning">Caller unconfirmed for these counts.</p>
              ) : null}
              {status.data.cut || status.data.vault.cut ? (
                <p className="mb-3 text-sm text-warning">
                  Note counts are incomplete. Refresh to check again.
                </p>
              ) : (
                <>
                  <dl className="grid grid-cols-2 gap-4 sm:grid-cols-3 xl:grid-cols-6">
                    <Stat label="Notes" value={status.data.vault.notes} />
                    <Stat label="Lines" value={status.data.vault.lines} />
                    <Stat label="Defects" value={status.data.vault.defects} tone="warning" />
                    <Stat
                      label="Drifted anchors"
                      value={status.data.vault.drifted}
                      tone="warning"
                    />
                    <Stat
                      label="Rejected authors"
                      value={status.data.vault.rejected_authors}
                      tone="danger"
                    />
                    {status.data.vault.skipped.cut ? (
                      <div>
                        <dt>Left out</dt>
                        <dd>Unconfirmed</dd>
                      </div>
                    ) : (
                      <Stat
                        label="Left out"
                        value={
                          status.data.vault.skipped.oversize + status.data.vault.skipped.unreadable
                        }
                        tone="warning"
                      />
                    )}
                  </dl>
                  {status.data.vault.skipped.cut ? null : (
                    <LeftOut skipped={status.data.vault.skipped} />
                  )}
                  {failedCommits > 0 ? (
                    <p className="mt-4 max-w-prose text-sm text-warning">
                      {failedCommits === 1
                        ? '1 consecutive vault commit tick failed'
                        : `${failedCommits.toLocaleString()} consecutive vault commit ticks failed`}{' '}
                      in readable vaults (<code>vault.failed_commits</code>). Recent writes may not
                      be committed cleanly to vault history yet.
                    </p>
                  ) : null}
                </>
              )}
            </Card>
            <Card id="status-repositories" title="Repositories" className="md:col-span-2">
              <Repositories status={status.data} />
            </Card>
          </>
        ) : null}
        {!conflict && phraseVaults.length ? (
          <Card
            id="status-phrase-check"
            title="Why is a paragraph missing from search?"
            className="md:col-span-2"
          >
            {readiness.scope.missingIdentity ? (
              <p className="mb-2 text-sm text-warning">
                Caller unconfirmed. This check uses the access granted to each read and search
                request.
              </p>
            ) : null}
            <NoteSearchCheck key={JSON.stringify(phraseVaults)} vaults={phraseVaults} />
          </Card>
        ) : null}
      </div>
    </Page>
  );
}
