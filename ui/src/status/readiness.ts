// Task-specific readiness evaluation for the Status page, scoped strictly to what the
// current connection can observe from Session and StatusResult. Pure, no React.

import { ApiError } from '../api/client';
import type { RepoStatus, Session, StatusResult } from '../api/generated';

export type ReadinessTaskId = 'read-notes' | 'check-code-pins' | 'save-shared-decision';

export type ReadinessState = 'ready' | 'caveats' | 'blocked' | 'unconfirmed';

export type WarningCategory =
  | 'missing-observation'
  | 'stale-data'
  | 'write-reach'
  | 'access-reach'
  | 'not-configured'
  | 'integrity';

export type StatusSectionId =
  | 'status-error'
  | 'status-you'
  | 'status-server'
  | 'status-read-vaults'
  | 'status-write-vaults'
  | 'status-notes'
  | 'status-repositories'
  | 'status-phrase-check';

export type NextCheckLink =
  | { kind: 'section'; target: StatusSectionId; label: string }
  | { kind: 'route'; to: '/setup' | '/review'; label: string };

export interface ReadinessWarning {
  id: string;
  category: WarningCategory;
  /** Underlying status or session field name(s) that triggered this warning. */
  field: string;
  /** Plain explanation of what this connection observed (or could not observe). */
  detail: string;
  /** Read-only / boundary-preserving next step. */
  nextCheck: string;
  /** Links to existing Status sections or app views that carry the underlying evidence. */
  links: NextCheckLink[];
}

export interface ReadinessTask {
  id: ReadinessTaskId;
  title: string;
  state: ReadinessState;
  summary: string;
  scopeFact: string;
  warnings: ReadinessWarning[];
}

export interface ConnectionScope {
  actor: string;
  chain: string[];
  mode: Session['mode'];
  identityTrust: Session['caller']['identity_trust'];
  refreshing: boolean;
  statusState: 'loading' | 'error' | 'ready';
  limitation: string;
}

export interface ReadinessReport {
  scope: ConnectionScope;
  tasks: [ReadinessTask, ReadinessTask, ReadinessTask];
}

export interface ReadinessInput {
  session: Session;
  status: StatusResult | undefined;
  loading: boolean;
  error: ApiError | Error | undefined;
}

const TEAM_VAULT = /^team\/[a-z0-9][a-zA-Z0-9-]*$/;

/** True for a team vault (`team/<name>`, contract 7.2). */
export function isTeamVault(vault: string): boolean {
  return TEAM_VAULT.test(vault);
}

/** True for a shared vault (`org` or `team/<name>`, contract 7.2). */
export function isSharedVault(vault: string): boolean {
  return vault === 'org' || isTeamVault(vault);
}

/** Human-readable lag duration for non-zero lag in seconds. */
export function formatLagDuration(seconds: number): string {
  if (seconds <= 0) return '0 min';
  if (seconds < 60) return `${Math.round(seconds)} s`;
  const minutes = Math.round(seconds / 60);
  return minutes < 60 ? `${minutes} min` : `${Math.round(minutes / 60)} h`;
}

function formatList(items: readonly string[], limit = 3): string {
  if (items.length <= limit) return items.join(', ');
  return `${items.slice(0, limit).join(', ')} +${items.length - limit} more`;
}

function plural(count: number, one: string, many: string): string {
  return `${count.toLocaleString()} ${count === 1 ? one : many}`;
}

function sameSet(a: readonly string[], b: readonly string[]): boolean {
  if (a.length !== b.length) return false;
  const set = new Set(a);
  if (set.size !== b.length) return false;
  return b.every((item) => set.has(item));
}

function sameOrder(a: readonly string[], b: readonly string[]): boolean {
  return a.length === b.length && a.every((item, i) => item === b[i]);
}

function isUnindexedRef(repo: RepoStatus): boolean {
  return !repo.indexed && repo.lag_seconds === null;
}

function isUncheckedRef(repo: RepoStatus): boolean {
  return Boolean(repo.indexed) && repo.lag_seconds === null && !repo.sync_error;
}

function isLaggingRef(repo: RepoStatus): boolean {
  return !repo.sync_error && repo.lag_seconds !== null && repo.lag_seconds > 0;
}

function hasSkippedCode(repo: RepoStatus): boolean {
  const skipped = repo.skipped;
  if (!skipped) return false;
  return skipped.oversize > 0 || skipped.not_utf8 > 0 || (skipped.commits ?? 0) > 0;
}

function uniqueRepos(repos: readonly RepoStatus[]): string[] {
  return [...new Set(repos.map((repo) => repo.repo))];
}

function scopeLimitation(session: Session): string {
  const trust =
    session.caller.identity_trust === 'local'
      ? 'Local identities are self-reported.'
      : 'Credential verification covers this connection only.';
  return `${trust} Another assistant can use a different credential, delegation chain, root path, or binary; verify it directly with its own status call or Setup.`;
}

function buildScope(input: ReadinessInput): ConnectionScope {
  const { session, status, loading, error } = input;
  const statusState: ConnectionScope['statusState'] = error
    ? 'error'
    : status
      ? 'ready'
      : loading
        ? 'loading'
        : 'error';
  return {
    actor: session.caller.actor,
    chain: session.caller.chain,
    mode: session.mode,
    identityTrust: session.caller.identity_trust,
    refreshing: Boolean(loading && status && !error),
    statusState,
    limitation: scopeLimitation(session),
  };
}

function errorWarning(
  taskId: ReadinessTaskId,
  session: Session,
  error: ApiError | Error,
): ReadinessWarning {
  const code = error instanceof ApiError ? error.code : undefined;
  const configProblem = error instanceof ApiError ? error.configProblem : undefined;
  const links: NextCheckLink[] = [
    { kind: 'section', target: 'status-error', label: 'Error banner' },
  ];

  if (configProblem !== undefined) {
    return {
      id: `${taskId}-status-config-error`,
      category: 'missing-observation',
      field: 'status (error: internal)',
      detail:
        'The latest status refresh failed because the server cannot read exograph.toml. Missing status is not a negative result for notes, repositories, or write access.',
      nextCheck:
        'Inspect the error banner above, correct exograph.toml without restarting, and choose Refresh.',
      links,
    };
  }

  if (code === 'not_indexed') {
    return {
      id: `${taskId}-status-not-indexed`,
      category: 'missing-observation',
      field: 'status (error: not_indexed)',
      detail:
        'The server reported that the index is not ready yet. Missing status is not proof that notes, code, or write access are absent.',
      nextCheck:
        session.mode === 'hosted'
          ? 'Wait for the server to finish indexing, then choose Refresh.'
          : 'Run exograph sync (or wait for indexing to finish), then choose Refresh.',
      links,
    };
  }

  return {
    id: `${taskId}-status-failed`,
    category: 'missing-observation',
    field: code ? `status (error: ${code})` : 'status (failed)',
    detail:
      'The latest status refresh failed, so current index freshness, skipped records, and live server reach are unconfirmed. This is a missing observation, not a negative result.',
    nextCheck:
      'Review the error banner above and choose Refresh once the server answers. Do not rely on earlier status numbers.',
    links,
  };
}

function unconfirmedOnMissingStatus(
  input: ReadinessInput,
): [ReadinessTask, ReadinessTask, ReadinessTask] {
  const { session, loading, error } = input;
  const pending = !error && loading;
  const readCount = session.vaults.read.length;
  const writeCount = session.vaults.write.length;

  const warningFor = (taskId: ReadinessTaskId): ReadinessWarning =>
    error
      ? errorWarning(taskId, session, error)
      : {
          id: `${taskId}-status-loading`,
          category: 'missing-observation',
          field: 'status',
          detail: pending
            ? 'Waiting for status to answer. Readiness on this connection is unconfirmed until live observations arrive.'
            : 'No status snapshot is available for this connection. Missing status is not a negative result.',
          nextCheck: pending
            ? 'Wait for the status request to settle before relying on this server.'
            : 'Choose Refresh to request a fresh status snapshot.',
          links: [],
        };

  return [
    {
      id: 'read-notes',
      title: 'Reading notes',
      state: 'unconfirmed',
      summary: error
        ? 'Unconfirmed: status refresh failed, so note counts and skipped entries cannot be verified.'
        : 'Checking live status for readable vaults and indexed notes.',
      scopeFact: `Sign-in session listed ${plural(readCount, 'readable vault', 'readable vaults')}; live status unconfirmed.`,
      warnings: [warningFor('read-notes')],
    },
    {
      id: 'check-code-pins',
      title: 'Checking code pins',
      state: 'unconfirmed',
      summary: error
        ? 'Unconfirmed: status refresh failed, so repository freshness and anchor drift cannot be verified.'
        : 'Checking live status for configured repositories, lag, and anchor drift.',
      scopeFact:
        'Repository freshness and anchor drift are unconfirmed without a live status answer.',
      warnings: [warningFor('check-code-pins')],
    },
    {
      id: 'save-shared-decision',
      title: 'Saving a shared decision',
      state: 'unconfirmed',
      summary: error
        ? 'Unconfirmed: status refresh failed, so live write reach and vault commit health cannot be verified.'
        : 'Checking live status for writable shared vaults and commit health.',
      scopeFact: `Sign-in session listed ${plural(writeCount, 'writable vault', 'writable vaults')}; live status unconfirmed.`,
      warnings: [warningFor('save-shared-decision')],
    },
  ];
}

function truncationWarning(taskId: ReadinessTaskId, fields: readonly string[]): ReadinessWarning {
  return {
    id: `${taskId}-truncated`,
    category: 'missing-observation',
    field: fields.join(', '),
    detail:
      'The server shortened part of this response to the byte cap, so counts or vault/repository lists may be incomplete. Treat truncated output as missing data, not a negative result.',
    nextCheck:
      'Choose Refresh or run status on narrower targets (such as specific repositories) before relying on zero counts or missing entries.',
    links: [{ kind: 'section', target: 'status-server', label: 'Server' }],
  };
}

function evaluateReadNotes(
  session: Session,
  status: StatusResult,
  identityDriftWarnings: readonly ReadinessWarning[],
  cutFields: readonly string[],
): ReadinessTask {
  const warnings: ReadinessWarning[] = [...identityDriftWarnings];
  const readVaults = status.server.vaults;
  const hasReadTools = session.tools.includes('read') && session.tools.includes('search');
  const serverCut = Boolean(status.cut || status.server.cut || session.cut || session.vaults.cut);
  const vaultCut = Boolean(status.cut || status.vault.cut || status.vault.skipped.cut);
  const canPhraseCheck = session.vaults.read.length > 0;

  if (!sameSet(session.vaults.read, readVaults)) {
    warnings.push({
      id: 'read-notes-vault-drift',
      category: 'stale-data',
      field: 'server.vaults',
      detail:
        'Readable vaults returned by status differ from the vaults cached when this tab signed in.',
      nextCheck: 'Reload the page so the UI session matches the server’s current read permissions.',
      links: [{ kind: 'section', target: 'status-read-vaults', label: 'Vaults you read' }],
    });
  }

  let blocked = false;
  if (!hasReadTools) {
    blocked = true;
    warnings.push({
      id: 'read-notes-no-tools',
      category: 'access-reach',
      field: 'session.tools',
      detail: 'This connection does not expose both read and search tools for notes.',
      nextCheck: 'Check server capabilities and caller permissions before relying on note lookup.',
      links: [{ kind: 'section', target: 'status-server', label: 'Server' }],
    });
  } else if (readVaults.length === 0 && !serverCut) {
    blocked = true;
    warnings.push({
      id: 'read-notes-no-vaults',
      category: 'access-reach',
      field: 'server.vaults',
      detail:
        'This connection cannot read any vaults (server.vaults is empty; this caller reads code only).',
      nextCheck:
        'Verify the caller’s chain and vault permissions in exograph.toml, or have the other assistant call status with its own credential.',
      links: [
        { kind: 'section', target: 'status-read-vaults', label: 'Vaults you read' },
        { kind: 'route', to: '/setup', label: 'Setup' },
      ],
    });
  } else if (readVaults.length > 0) {
    const { oversize, unreadable } = status.vault.skipped;
    if (unreadable > 0) {
      const links: NextCheckLink[] = [{ kind: 'section', target: 'status-notes', label: 'Notes' }];
      if (canPhraseCheck) {
        links.push({ kind: 'section', target: 'status-phrase-check', label: 'Phrase check' });
      }
      warnings.push({
        id: 'read-notes-unreadable',
        category: 'missing-observation',
        field: 'vault.skipped.unreadable',
        detail: `${plural(unreadable, 'entry', 'entries')} across readable vaults could not be indexed (such as symlinks, unreadable files/folders/write logs, or invalid names). Search and Atlas omit them, and status reports counts only.`,
        nextCheck: canPhraseCheck
          ? 'Review Left out under Notes, inspect vault directories (copy targets instead of symlinks), and test a known path with the phrase check below.'
          : 'Review Left out under Notes and inspect vault directories (copy targets instead of symlinks).',
        links,
      });
    }

    if (oversize > 0) {
      warnings.push({
        id: 'read-notes-oversize',
        category: 'missing-observation',
        field: 'vault.skipped.oversize',
        detail: `${plural(oversize, 'note exceeds', 'notes exceed')} the 8 MiB limit and ${oversize === 1 ? 'is' : 'are'} left out of search and reads.`,
        nextCheck:
          'Review Left out under Notes and split oversized notes or move large files outside vaults.',
        links: [{ kind: 'section', target: 'status-notes', label: 'Notes' }],
      });
    }

    if (status.vault.rejected_authors > 0) {
      warnings.push({
        id: 'read-notes-rejected-authors',
        category: 'integrity',
        field: 'vault.rejected_authors',
        detail: `${plural(status.vault.rejected_authors, 'author record', 'author records')} in readable vaults failed id verification, so provenance on affected lines cannot be trusted.`,
        nextCheck:
          'Check Rejected authors under Notes and inspect .exograph/authors/ before relying on attribution.',
        links: [{ kind: 'section', target: 'status-notes', label: 'Notes' }],
      });
    }

    if (status.vault.defects > 0) {
      warnings.push({
        id: 'read-notes-defects',
        category: 'integrity',
        field: 'vault.defects',
        detail: `${plural(status.vault.defects, 'observation line', 'observation lines')} in readable vaults lack a provenance tag or evidence.`,
        nextCheck:
          'Check Defects under Notes and inspect evidence in Review before relying on those lines.',
        links: [
          { kind: 'section', target: 'status-notes', label: 'Notes' },
          { kind: 'route', to: '/review', label: 'Review' },
        ],
      });
    }

    if (status.vault.notes === 0 && !vaultCut) {
      const links: NextCheckLink[] = [
        { kind: 'section', target: 'status-read-vaults', label: 'Vaults you read' },
        { kind: 'section', target: 'status-notes', label: 'Notes' },
      ];
      if (canPhraseCheck) {
        links.push({ kind: 'section', target: 'status-phrase-check', label: 'Phrase check' });
      }
      warnings.push({
        id: 'read-notes-empty',
        category: 'missing-observation',
        field: 'vault.notes',
        detail:
          '0 indexed notes are visible in readable vaults. This can mean no notes exist yet, indexing has not caught up, or notes live in vaults outside this connection’s read reach.',
        nextCheck:
          'Confirm Vaults you read and Left out, wait for indexing, or run a scoped phrase check for a known path.',
        links,
      });
    }
  }

  if (cutFields.length > 0) {
    warnings.push(truncationWarning('read-notes', cutFields));
  }

  const state: ReadinessState = blocked
    ? 'blocked'
    : cutFields.length > 0
      ? 'unconfirmed'
      : warnings.length > 0
        ? 'caveats'
        : 'ready';

  const summary =
    state === 'ready'
      ? 'Readable vaults are indexed with no skipped records, defects, or rejected authors observed on this connection.'
      : state === 'blocked'
        ? 'Blocked: this connection cannot read notes from any vault.'
        : state === 'unconfirmed'
          ? 'Unconfirmed: status output for notes or vaults was truncated.'
          : 'Notes are readable on this connection, with caveats that can omit or weaken search results.';

  const scopeFact =
    readVaults.length === 0
      ? '0 readable vaults on this connection.'
      : `${plural(readVaults.length, 'readable vault', 'readable vaults')} (${formatList(readVaults)}) · ${plural(status.vault.notes, 'indexed note', 'indexed notes')}`;

  return {
    id: 'read-notes',
    title: 'Reading notes',
    state,
    summary,
    scopeFact,
    warnings,
  };
}

function evaluateCodePins(
  session: Session,
  status: StatusResult,
  identityDriftWarnings: readonly ReadinessWarning[],
  cutFields: readonly string[],
): ReadinessTask {
  const warnings: ReadinessWarning[] = [...identityDriftWarnings];
  const hasCodeTools = session.tools.includes('read') && session.tools.includes('links');
  const totalsCut = Boolean(status.cut || status.totals.cut);
  const reposCut = status.repos.some((repo) => Boolean(repo.cut || repo.sync_error?.cut));
  const serverCut = Boolean(status.cut || status.server.cut);
  const { totals, repos } = status;

  const failingRepos = uniqueRepos(repos.filter((repo) => Boolean(repo.sync_error)));
  const unindexedRefs = repos.filter(isUnindexedRef);
  const uncheckedRefs = repos.filter(isUncheckedRef);
  const laggingRefs = repos.filter(isLaggingRef);
  const skippedCodeRepos = uniqueRepos(repos.filter(hasSkippedCode));
  const allRefsUnindexed = totals.repos > 0 && repos.length > 0 && repos.every(isUnindexedRef);

  let blocked = false;
  if (!hasCodeTools) {
    blocked = true;
    warnings.push({
      id: 'code-pins-no-tools',
      category: 'access-reach',
      field: 'session.tools',
      detail: 'This connection does not expose read and links tools needed to check code pins.',
      nextCheck: 'Check server capabilities and caller permissions.',
      links: [{ kind: 'section', target: 'status-server', label: 'Server' }],
    });
  } else if (totals.repos === 0 && !totalsCut) {
    blocked = true;
    warnings.push({
      id: 'code-pins-no-repos',
      category: 'not-configured',
      field: 'totals.repos',
      detail:
        '0 repositories are configured (totals.repos = 0). Code pins (code:// anchors) cannot be verified against indexed source.',
      nextCheck:
        session.mode === 'hosted'
          ? 'Ask the server operator to add a repository with exograph repo add <url>, then choose Refresh.'
          : 'Add a repository with exograph repo add . (or a clone URL) and run exograph sync, then choose Refresh.',
      links: [{ kind: 'section', target: 'status-repositories', label: 'Repositories' }],
    });
  } else if (totals.repos > 0) {
    if (allRefsUnindexed && !totalsCut && !reposCut) {
      blocked = true;
      warnings.push({
        id: 'code-pins-unindexed-all',
        category: 'stale-data',
        field: 'repos[].indexed',
        detail: `None of the ${plural(repos.length, 'configured ref', 'configured refs')} have an indexed commit yet, so code pins cannot be resolved.`,
        nextCheck:
          session.mode === 'hosted'
            ? 'Check Repositories for sync errors, wait for initial indexing, and choose Refresh.'
            : 'Check Repositories for sync errors, run exograph sync, and choose Refresh.',
        links: [{ kind: 'section', target: 'status-repositories', label: 'Repositories' }],
      });
    } else if (unindexedRefs.length > 0) {
      warnings.push({
        id: 'code-pins-unindexed-some',
        category: 'stale-data',
        field: 'repos[].indexed',
        detail: `${plural(unindexedRefs.length, 'configured ref has', 'configured refs have')} no indexed commit yet.`,
        nextCheck:
          session.mode === 'hosted'
            ? 'Check Repositories and wait for unindexed refs to sync before verifying pins targeting them.'
            : 'Check Repositories and run exograph sync before verifying pins targeting those refs.',
        links: [{ kind: 'section', target: 'status-repositories', label: 'Repositories' }],
      });
    }

    if (failingRepos.length > 0) {
      warnings.push({
        id: 'code-pins-sync-error',
        category: 'stale-data',
        field: 'repos[].sync_error',
        detail: `Sync is failing for ${plural(failingRepos.length, 'repository', 'repositories')} (${formatList(failingRepos)}), so indexed code may be stale.`,
        nextCheck:
          'Inspect the error message under Repositories, fix Git credentials or remote access, sync, and choose Refresh.',
        links: [{ kind: 'section', target: 'status-repositories', label: 'Repositories' }],
      });
    }

    if (
      laggingRefs.length > 0 ||
      totals.max_lag_seconds > 0 ||
      (totals.behind > 0 && failingRepos.length === 0 && unindexedRefs.length === 0)
    ) {
      const lagText =
        totals.max_lag_seconds > 0 ? ` (max lag ${formatLagDuration(totals.max_lag_seconds)})` : '';
      const behindCount = totals.behind > 0 ? totals.behind : uniqueRepos(laggingRefs).length;
      const field =
        totals.behind > 0 || totals.max_lag_seconds > 0
          ? 'totals.behind, totals.max_lag_seconds'
          : 'repos[].lag_seconds';
      warnings.push({
        id: 'code-pins-lagging',
        category: 'stale-data',
        field,
        detail: `${behindCount.toLocaleString()} of ${plural(totals.repos, 'repository is', 'repositories are')} behind${lagText}. Code pins may resolve against an older commit.`,
        nextCheck:
          session.mode === 'hosted'
            ? 'Check Repositories for lagging refs, wait for the indexer to catch up, and choose Refresh.'
            : 'Check Repositories for lagging refs, run exograph sync, and choose Refresh before relying on current code pins.',
        links: [{ kind: 'section', target: 'status-repositories', label: 'Repositories' }],
      });
    }

    if (uncheckedRefs.length > 0) {
      warnings.push({
        id: 'code-pins-unchecked',
        category: 'missing-observation',
        field: 'repos[].lag_seconds',
        detail: `${plural(uncheckedRefs.length, 'indexed ref has', 'indexed refs have')} not been checked against its remote yet (lag_seconds is null), so freshness against upstream is unconfirmed.`,
        nextCheck:
          session.mode === 'hosted'
            ? 'Wait for the next remote check and choose Refresh.'
            : 'Run exograph sync to check remotes and choose Refresh.',
        links: [{ kind: 'section', target: 'status-repositories', label: 'Repositories' }],
      });
    }

    if (repos.length === 0 && totals.behind > 0) {
      warnings.push({
        id: 'code-pins-missing-rows',
        category: 'missing-observation',
        field: 'repos',
        detail: `totals.behind reports ${plural(totals.behind, 'behind repository', 'behind repositories')}, but no per-ref rows were returned.`,
        nextCheck: 'Choose Refresh or run status with verbosity: detailed to inspect each ref.',
        links: [{ kind: 'section', target: 'status-repositories', label: 'Repositories' }],
      });
    }

    if (skippedCodeRepos.length > 0) {
      warnings.push({
        id: 'code-pins-skipped-files',
        category: 'missing-observation',
        field: 'repos[].skipped',
        detail: `Oversized, non-UTF-8 files, or commits were skipped in ${plural(skippedCodeRepos.length, 'repository', 'repositories')} (${formatList(skippedCodeRepos)}).`,
        nextCheck:
          'Verify whether target code pins point to large or non-UTF-8 files by reading the file directly.',
        links: [{ kind: 'section', target: 'status-repositories', label: 'Repositories' }],
      });
    }
  }

  if (status.vault.drifted > 0) {
    warnings.push({
      id: 'code-pins-drifted',
      category: 'stale-data',
      field: 'vault.drifted',
      detail: `${plural(status.vault.drifted, 'code anchor has', 'code anchors have')} drifted across readable vaults because the pinned code changed or moved.`,
      nextCheck:
        'Check Drifted anchors under Notes and compare affected code:// pins in Review or Inspector before citing them.',
      links: [
        { kind: 'section', target: 'status-notes', label: 'Notes' },
        { kind: 'route', to: '/review', label: 'Review' },
      ],
    });
  }

  if (totals.repos > 0 && status.server.vaults.length === 0 && !serverCut) {
    warnings.push({
      id: 'code-pins-no-vault-drift-view',
      category: 'missing-observation',
      field: 'server.vaults',
      detail:
        'This connection reads no vaults, so vault.drifted covers zero vaults and cannot observe note-side anchor drift.',
      nextCheck:
        'Read code directly here, or check note anchor drift from a connection that reads the target vaults.',
      links: [{ kind: 'section', target: 'status-read-vaults', label: 'Vaults you read' }],
    });
  }

  if (cutFields.length > 0) {
    warnings.push(truncationWarning('check-code-pins', cutFields));
  }

  const state: ReadinessState = blocked
    ? 'blocked'
    : cutFields.length > 0
      ? 'unconfirmed'
      : warnings.length > 0
        ? 'caveats'
        : 'ready';

  const summary =
    state === 'ready'
      ? 'Configured repositories are up to date with no drifted code anchors observed in readable vaults.'
      : state === 'blocked'
        ? 'Blocked: no indexed repository is available to verify code pins on this server.'
        : state === 'unconfirmed'
          ? 'Unconfirmed: repository or anchor status output was truncated.'
          : 'Code pins can be read on this connection, with freshness, drift, or coverage caveats.';

  const scopeFact =
    totals.repos === 0
      ? '0 configured repositories.'
      : `${plural(totals.repos, 'configured repository', 'configured repositories')} · ${totals.behind.toLocaleString()} behind · ${plural(status.vault.drifted, 'drifted anchor', 'drifted anchors')} in readable vaults`;

  return {
    id: 'check-code-pins',
    title: 'Checking code pins',
    state,
    summary,
    scopeFact,
    warnings,
  };
}

function evaluateSaveSharedDecision(
  session: Session,
  status: StatusResult,
  identityDriftWarnings: readonly ReadinessWarning[],
  cutFields: readonly string[],
): ReadinessTask {
  const warnings: ReadinessWarning[] = [...identityDriftWarnings];
  const readVaults = status.server.vaults;
  const writeVaults = status.server.write_vaults;
  const hasWriteTool = session.tools.includes('note_append');
  const serverCut = Boolean(status.cut || status.server.cut || session.cut || session.vaults.cut);

  const writableTeamVaults = writeVaults.filter(isTeamVault);
  const writableOrg = writeVaults.includes('org');
  const readableTeamVaults = readVaults.filter(isTeamVault);
  const readOnlyTeamVaults = readableTeamVaults.filter((v) => !writeVaults.includes(v));
  const blindWriteTeamVaults = writableTeamVaults.filter((v) => !readVaults.includes(v));
  const blindWriteOrg = writableOrg && !readVaults.includes('org');
  const defaultWriteVault = writeVaults[0];

  if (!sameOrder(session.vaults.write, writeVaults)) {
    warnings.push({
      id: 'save-shared-write-drift',
      category: 'stale-data',
      field: 'server.write_vaults',
      detail:
        'Writable vaults returned by status differ from the vaults cached when this tab signed in.',
      nextCheck: 'Reload the page so the UI session matches the server’s current write reach.',
      links: [{ kind: 'section', target: 'status-write-vaults', label: 'Vaults you write to' }],
    });
  }

  let blocked = false;
  if (!hasWriteTool) {
    blocked = true;
    warnings.push({
      id: 'save-shared-no-tool',
      category: 'write-reach',
      field: 'session.tools',
      detail: 'This connection does not expose note_append, so decisions cannot be saved here.',
      nextCheck: 'Check server permissions or verify the target assistant’s own MCP tools.',
      links: [{ kind: 'section', target: 'status-server', label: 'Server' }],
    });
  } else if (writeVaults.length === 0 && !serverCut) {
    blocked = true;
    const roNote =
      readOnlyTeamVaults.length > 0
        ? ` Readable team vaults (${formatList(readOnlyTeamVaults)}) are read-only on this connection.`
        : '';
    warnings.push({
      id: 'save-shared-no-write',
      category: 'write-reach',
      field: 'server.write_vaults',
      detail: `This connection has no write access (server.write_vaults is empty).${roNote}`,
      nextCheck:
        'Check Vaults you write to and caller permissions in exograph.toml, or have the target assistant call status to inspect its own server.write_vaults.',
      links: [
        { kind: 'section', target: 'status-write-vaults', label: 'Vaults you write to' },
        { kind: 'route', to: '/setup', label: 'Setup' },
      ],
    });
  } else if (writableTeamVaults.length === 0 && !writableOrg && !serverCut) {
    blocked = true;
    const roNote =
      readOnlyTeamVaults.length > 0
        ? ` Readable team vaults (${formatList(readOnlyTeamVaults)}) are read-only here.`
        : '';
    warnings.push({
      id: 'save-shared-no-team-or-org',
      category: 'write-reach',
      field: 'server.write_vaults',
      detail: `No writable team or org vault on this connection. Actual write reach is limited to ${formatList(writeVaults)}.${roNote}`,
      nextCheck:
        'Keep personal or agent notes private; verify team membership or agent ceiling in exograph.toml, and have the other assistant call status to check its own server.write_vaults.',
      links: [
        { kind: 'section', target: 'status-write-vaults', label: 'Vaults you write to' },
        { kind: 'route', to: '/setup', label: 'Setup' },
      ],
    });
  } else if (writableTeamVaults.length === 0 && writableOrg) {
    const roNote =
      readOnlyTeamVaults.length > 0
        ? ` Readable team vaults (${formatList(readOnlyTeamVaults)}) are read-only here.`
        : '';
    warnings.push({
      id: 'save-shared-org-only',
      category: 'write-reach',
      field: 'server.write_vaults',
      detail: `No writable team vault on this connection. Only org is writable as a shared vault (visible to the whole organisation).${roNote}`,
      nextCheck:
        'Confirm whether the decision belongs in org or needs a team/<name> vault, and check the assistant’s own server.write_vaults via Setup or status.',
      links: [
        { kind: 'section', target: 'status-write-vaults', label: 'Vaults you write to' },
        { kind: 'route', to: '/setup', label: 'Setup' },
      ],
    });
  }

  if (blindWriteTeamVaults.length > 0 || blindWriteOrg) {
    const blind = [...blindWriteTeamVaults, ...(blindWriteOrg ? ['org'] : [])];
    warnings.push({
      id: 'save-shared-blind-write',
      category: 'access-reach',
      field: 'server.vaults, server.write_vaults',
      detail: `Shared vault reach ${formatList(blind)} is writable but not readable on this connection, so saved decisions cannot be read back here.`,
      nextCheck:
        'Compare Vaults you read and Vaults you write to before expecting read-back verification on this connection.',
      links: [
        { kind: 'section', target: 'status-read-vaults', label: 'Vaults you read' },
        { kind: 'section', target: 'status-write-vaults', label: 'Vaults you write to' },
      ],
    });
  }

  if ((status.vault.failed_commits ?? 0) > 0) {
    const failed = status.vault.failed_commits ?? 0;
    warnings.push({
      id: 'save-shared-failed-commits',
      category: 'stale-data',
      field: 'vault.failed_commits',
      detail: `${plural(failed, 'consecutive vault commit tick', 'consecutive vault commit ticks')} failed on the server, so newly saved decisions may not yet be committed cleanly to vault history.`,
      nextCheck:
        'Check server logs for vault git commit errors and choose Refresh before relying on new shared writes.',
      links: [{ kind: 'section', target: 'status-notes', label: 'Notes' }],
    });
  }

  if (status.vault.rejected_authors > 0) {
    warnings.push({
      id: 'save-shared-rejected-authors',
      category: 'integrity',
      field: 'vault.rejected_authors',
      detail: `${plural(status.vault.rejected_authors, 'author record', 'author records')} in readable vaults failed id verification.`,
      nextCheck:
        'Check Rejected authors under Notes and inspect .exograph/authors/ before relying on shared decision attribution.',
      links: [{ kind: 'section', target: 'status-notes', label: 'Notes' }],
    });
  }

  if (cutFields.length > 0) {
    warnings.push(truncationWarning('save-shared-decision', cutFields));
  }

  const state: ReadinessState = blocked
    ? 'blocked'
    : cutFields.length > 0
      ? 'unconfirmed'
      : warnings.length > 0
        ? 'caveats'
        : 'ready';

  const summary =
    state === 'ready'
      ? 'At least one team vault is readable and writable on this connection with no commit or author failures observed.'
      : state === 'blocked'
        ? 'Blocked: this connection cannot write to any team or org vault.'
        : state === 'unconfirmed'
          ? 'Unconfirmed: status output for write reach or attribution was truncated.'
          : 'Shared write access exists on this connection, with scope or persistence caveats.';

  const defaultNote =
    defaultWriteVault && !isSharedVault(defaultWriteVault)
      ? ` · default write vault: ${defaultWriteVault} (pass shared vault explicitly)`
      : '';

  const scopeFact =
    writableTeamVaults.length > 0
      ? `Writable team vaults: ${formatList(writableTeamVaults)}${writableOrg ? ' (+ org)' : ''}${defaultNote}`
      : writableOrg
        ? `Writable shared vault: org only (no team/* vault)${defaultNote}`
        : writeVaults.length > 0
          ? `Actual write reach: ${formatList(writeVaults)} (no team/* or org vault)`
          : 'Actual write reach: none (read-only on this connection)';

  return {
    id: 'save-shared-decision',
    title: 'Saving a shared decision',
    state,
    summary,
    scopeFact,
    warnings,
  };
}

function collectCutFields(
  session: Session,
  status: StatusResult,
  section: 'notes' | 'code' | 'write',
): string[] {
  const fields: string[] = [];
  if (status.cut) fields.push('status.cut');
  if (session.cut) fields.push('session.cut');
  if (section === 'notes') {
    if (session.caller.cut) fields.push('session.caller.cut');
    if (session.vaults.cut) fields.push('session.vaults.cut');
    if (status.server.cut) fields.push('status.server.cut');
    if (status.vault.cut) fields.push('status.vault.cut');
    if (status.vault.skipped.cut) fields.push('status.vault.skipped.cut');
  } else if (section === 'code') {
    if (status.totals.cut) fields.push('status.totals.cut');
    if (status.repos.some((r) => Boolean(r.cut || r.sync_error?.cut))) {
      fields.push('repos[].cut');
    }
    if (status.vault.cut) fields.push('status.vault.cut');
  } else {
    if (session.caller.cut) fields.push('session.caller.cut');
    if (session.vaults.cut) fields.push('session.vaults.cut');
    if (status.server.cut) fields.push('status.server.cut');
    if (status.vault.cut) fields.push('status.vault.cut');
    if (status.author?.cut) fields.push('status.author.cut');
  }
  return fields;
}

function collectIdentityDrift(session: Session, status: StatusResult): ReadinessWarning[] {
  const warnings: ReadinessWarning[] = [];
  if (
    status.server.chain &&
    status.server.chain.length > 0 &&
    session.caller.chain.length > 0 &&
    !sameOrder(session.caller.chain, status.server.chain)
  ) {
    warnings.push({
      id: 'identity-chain-drift',
      category: 'stale-data',
      field: 'server.chain',
      detail: 'The delegation chain returned by status differs from the sign-in session.',
      nextCheck: 'Reload the page and check You to confirm the active caller identity.',
      links: [{ kind: 'section', target: 'status-you', label: 'You' }],
    });
  }
  if (
    status.server.identity_trust &&
    status.server.identity_trust !== session.caller.identity_trust
  ) {
    warnings.push({
      id: 'identity-trust-drift',
      category: 'stale-data',
      field: 'server.identity_trust',
      detail: 'Identity trust reported by status differs from the sign-in session.',
      nextCheck: 'Reload the page and check You to confirm how this connection was authenticated.',
      links: [{ kind: 'section', target: 'status-you', label: 'You' }],
    });
  }
  return warnings;
}

/**
 * Evaluates task-specific readiness for reading notes, checking code pins, and saving a
 * shared decision, strictly scoped to what this connection can establish.
 */
export function evaluateReadiness(input: ReadinessInput): ReadinessReport {
  const scope = buildScope(input);
  if (input.error || !input.status) {
    return {
      scope,
      tasks: unconfirmedOnMissingStatus(input),
    };
  }

  const { session, status } = input;
  const identityDrift = collectIdentityDrift(session, status);
  return {
    scope,
    tasks: [
      evaluateReadNotes(session, status, identityDrift, collectCutFields(session, status, 'notes')),
      evaluateCodePins(session, status, identityDrift, collectCutFields(session, status, 'code')),
      evaluateSaveSharedDecision(
        session,
        status,
        identityDrift,
        collectCutFields(session, status, 'write'),
      ),
    ],
  };
}
