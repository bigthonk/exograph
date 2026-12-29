// Task-specific readiness evaluation for the Status page, scoped strictly to what the
// current connection can observe from Session and StatusResult. Pure, no React.

import { ApiError } from '../api/client';
import type { RepoStatus, Session, StatusResult } from '../api/generated';

export type ReadinessTaskId = 'read-notes' | 'check-code-pins' | 'save-shared-decision';

/**
 * `not-set-up` and `no-notes` are neither a fault nor a doubt: an optional part is absent,
 * or the memory is new. A fault in the same task takes the state instead, where the task
 * can be done at all: with no shared vault in reach, saving a shared decision stays
 * `not-set-up` and lists what else was found.
 */
export type ReadinessState =
  'ready' | 'caveats' | 'blocked' | 'unconfirmed' | 'not-set-up' | 'no-notes';

export type WarningCategory =
  | 'identity-conflict'
  | 'missing-observation'
  | 'stale-data'
  | 'write-reach'
  | 'access-reach'
  | 'not-configured'
  | 'optional'
  | 'new-memory'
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
  | { kind: 'route'; to: '/setup' | '/review' | '/atlas'; label: string };

export interface ReadinessWarning {
  id: string;
  category: WarningCategory;
  /**
   * Nothing is wrong: an optional part is not set up, or the memory is new. Only an entry
   * without this makes a task `caveats` or `blocked`.
   */
  neutral?: true;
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
  /** Set when live status disagrees with the cached sign-in session identity or trust. */
  identityConflict?: string;
  missingIdentity?: string;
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
  if (seconds <= 0) return 'up to date';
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

export function sameSet(a: readonly string[], b: readonly string[]): boolean {
  if (a.length !== b.length) return false;
  const set = new Set(a);
  if (set.size !== b.length) return false;
  return b.every((item) => set.has(item));
}

export function sameOrder(a: readonly string[], b: readonly string[]): boolean {
  return a.length === b.length && a.every((item, i) => item === b[i]);
}

function isUnindexedRef(repo: RepoStatus): boolean {
  return !repo.indexed;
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
  return (
    skipped.binary > 0 || skipped.oversize > 0 || skipped.not_utf8 > 0 || (skipped.commits ?? 0) > 0
  );
}

// Detailed status reports file counts once per repository, on its first indexed ref.
export function missingSkipCounts(repos: readonly RepoStatus[]): Set<string> {
  const missing = new Set(repos.filter((row) => row.indexed).map((row) => row.repo));
  for (const row of repos) if (row.skipped) missing.delete(row.repo);
  return missing;
}

/** An entry that says something is wrong or unknown, and not only that a part is absent. */
function isFault(warning: ReadinessWarning): boolean {
  return !warning.neutral;
}

function uniqueRepos(repos: readonly RepoStatus[]): string[] {
  return [...new Set(repos.map((repo) => repo.repo))];
}

function scopeLimitation(session: Session): string {
  const trust =
    session.caller.identity_trust === 'local'
      ? 'Local identities are self-reported.'
      : 'Credential verification covers this connection only.';
  return `${trust} Another assistant can use a different credential, delegation chain, root path, or binary. Ask it to call status with its own access. Setup explains how to connect.`;
}

interface IdentityConflict {
  summary: string;
  warnings: ReadinessWarning[];
}

function detectIdentityConflict(session: Session, status: StatusResult): IdentityConflict | null {
  const warnings: ReadinessWarning[] = [];
  const reasons: string[] = [];

  const statusChain = status.server.chain;
  if (statusChain && statusChain.length > 0) {
    const statusActor = statusChain[statusChain.length - 1];
    const chainDiffers =
      statusActor !== session.caller.actor ||
      !sameOrder(
        session.caller.chain.length ? session.caller.chain : [session.caller.actor],
        statusChain,
      );
    if (chainDiffers) {
      const sessionLabel =
        session.caller.chain.length > 0 ? session.caller.chain.join(' › ') : session.caller.actor;
      const statusLabel = statusChain.join(' › ');
      reasons.push(`session ${sessionLabel} vs status ${statusLabel}`);
      warnings.push({
        id: 'identity-chain-conflict',
        category: 'identity-conflict',
        field: 'server.chain',
        detail: `The caller identity in status (${statusLabel}) conflicts with the sign-in session (${sessionLabel}). Permissions and counts cannot be attributed until both agree.`,
        nextCheck: 'Reload the page and check You to reconcile the active caller identity.',
        links: [{ kind: 'section', target: 'status-you', label: 'You' }],
      });
    }
  }

  if (
    status.server.identity_trust &&
    status.server.identity_trust !== session.caller.identity_trust
  ) {
    reasons.push(
      `session trust ${session.caller.identity_trust} vs status trust ${status.server.identity_trust}`,
    );
    warnings.push({
      id: 'identity-trust-conflict',
      category: 'identity-conflict',
      field: 'server.identity_trust',
      detail: `Identity trust in status (${status.server.identity_trust}) conflicts with the sign-in session (${session.caller.identity_trust}). Readiness is unconfirmed until reconciled.`,
      nextCheck: 'Reload the page and check You to confirm how this connection is authenticated.',
      links: [{ kind: 'section', target: 'status-you', label: 'You' }],
    });
  }

  if (status.author && !status.author.cut) {
    const authorActorDiffers = status.author.actor !== session.caller.actor;
    const authorChainDiffers =
      status.author.chain.length > 0 &&
      !sameOrder(
        session.caller.chain.length ? session.caller.chain : [session.caller.actor],
        status.author.chain,
      );
    const authorTrustDiffers = status.author.identity_trust !== session.caller.identity_trust;
    if (authorActorDiffers || authorChainDiffers || authorTrustDiffers) {
      reasons.push(
        `session caller vs status author (${status.author.chain.join(' › ') || status.author.actor}, ${status.author.identity_trust})`,
      );
      warnings.push({
        id: 'identity-author-conflict',
        category: 'identity-conflict',
        field: 'author',
        detail: `Write attribution in status (${status.author.actor}, trust ${status.author.identity_trust}) conflicts with the sign-in session (${session.caller.actor}, trust ${session.caller.identity_trust}).`,
        nextCheck: 'Reload the page and verify You before relying on permissions or attribution.',
        links: [{ kind: 'section', target: 'status-you', label: 'You' }],
      });
    }
  }

  if (warnings.length === 0) return null;
  return {
    summary: `Identity conflict between sign-in session and live status (${reasons.join('; ')}). Reload to reconcile before relying on permissions.`,
    warnings,
  };
}

function buildScope(
  input: ReadinessInput,
  identityConflict: IdentityConflict | null,
): ConnectionScope {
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
    ...(identityConflict ? { identityConflict: identityConflict.summary } : {}),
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
        'Check the error banner. Ask the server operator to check exograph.toml, then choose Refresh.',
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
  const sessionCut = Boolean(session.cut || session.vaults.cut);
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
          links: [{ kind: 'section', target: 'status-server', label: 'Server' }],
        };

  return [
    {
      id: 'read-notes',
      title: 'Reading notes',
      state: 'unconfirmed',
      summary: error
        ? 'Unconfirmed: status refresh failed, so note counts and skipped entries cannot be verified.'
        : 'Checking live status for readable vaults and indexed notes.',
      scopeFact: sessionCut
        ? 'Session vault reach was truncated; live status unconfirmed.'
        : `Sign-in session listed ${plural(readCount, 'readable vault', 'readable vaults')}; live status unconfirmed.`,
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
      scopeFact: sessionCut
        ? 'Session write reach was truncated; live status unconfirmed.'
        : `Sign-in session listed ${plural(writeCount, 'writable vault', 'writable vaults')}; live status unconfirmed.`,
      warnings: [warningFor('save-shared-decision')],
    },
  ];
}

function unconfirmedCaller(warnings: ReadinessWarning[], fact: string): ReadinessReport['tasks'] {
  const task = (id: ReadinessTaskId, title: string): ReadinessTask => ({
    id,
    title,
    state: 'unconfirmed',
    summary: 'Check the active caller before relying on this connection.',
    scopeFact: fact,
    warnings,
  });
  return [
    task('read-notes', 'Reading notes'),
    task('check-code-pins', 'Checking code pins'),
    task('save-shared-decision', 'Saving a shared decision'),
  ];
}

// A cut can remove entries from any list. Do not interpret partial lists as denials.
function truncatedTask(id: ReadinessTaskId, title: string, fields: string[]): ReadinessTask {
  return {
    id,
    title,
    state: 'unconfirmed',
    summary: 'The response was truncated.',
    scopeFact: 'Coverage is unconfirmed for this connection.',
    warnings: [
      {
        id: id + '-truncated',
        category: 'missing-observation',
        field: fields.join(', '),
        detail: 'The server shortened this answer. Entries may be missing.',
        nextCheck:
          'Check the fields marked under Server and choose Refresh. If the answer stays incomplete, ask the operator to check those fields.',
        links: [{ kind: 'section', target: 'status-server', label: 'Server' }],
      },
    ],
  };
}

function evaluateReadNotes(
  session: Session,
  status: StatusResult,
  cutFields: string[],
): ReadinessTask {
  if (cutFields.length) return truncatedTask('read-notes', 'Reading notes', cutFields);
  const warnings: ReadinessWarning[] = [];
  const readVaults = status.server.vaults;
  const missingReadTools = ['read', 'search'].filter((tool) => !session.tools.includes(tool));
  // A first note goes to the first vault the caller writes, unless the write names another.
  // It shows here only if this connection reads that vault too.
  const firstPlace = status.server.write_vaults[0];
  const canSave =
    session.tools.includes('note_append') &&
    firstPlace !== undefined &&
    readVaults.includes(firstPlace);
  const canPhraseCheck = session.vaults.read.some((vault) => readVaults.includes(vault));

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

  let blockReason: 'tools' | 'no-vaults' | null = null;
  if (missingReadTools.length > 0) {
    blockReason = 'tools';
    warnings.push({
      id: 'read-notes-no-tools',
      category: 'access-reach',
      field: 'session.tools',
      detail: `This connection does not expose ${missingReadTools.join(' and ')} needed to look up and read notes.`,
      nextCheck: 'Check server capabilities and caller permissions before relying on note lookup.',
      links: [{ kind: 'section', target: 'status-server', label: 'Server' }],
    });
  } else if (readVaults.length === 0) {
    blockReason = 'no-vaults';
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
        nextCheck:
          session.mode === 'hosted'
            ? 'Review Left out under Notes. Ask the vault owner to verify ownership and intended audience before copying any symlink target. Keep private files private.'
            : 'Review Left out under Notes. If you have access to the local root, verify ownership and intended audience before copying any symlink target.',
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
          session.mode === 'hosted'
            ? 'Check Left out under Notes. Ask the vault owner to confirm the file size and intended audience.'
            : 'Check Left out under Notes. If you have access to the local vault, compare the note size with the 8 MiB limit.',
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
          'Check Rejected authors under Notes. Ask the vault owner to verify the affected records.',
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

    // No note, no source and nothing left out: what the Atlas takes for a memory without a
    // first note (`countsOf`). With an entry left out, the count of 0 may hide a note. The
    // counts are the index's: a note saved a moment ago may not be in them yet.
    if (status.vault.notes === 0 && unreadable + oversize === 0) {
      warnings.push({
        id: 'read-notes-none-yet',
        category: 'new-memory',
        neutral: true,
        field: 'vault.notes',
        detail:
          'The index holds 0 notes for the vaults this connection reads, and reports no entry left out. A new memory looks like this. A note saved a moment ago may not be indexed yet, and one in a vault outside this connection’s reach is not counted here.',
        nextCheck: canSave
          ? 'Ask an assistant to save a first note: the Atlas has a prompt to copy. If one was saved just now, choose Refresh.'
          : 'A note shows here once it is indexed in a vault this connection reads. If one was saved just now, choose Refresh.',
        links: canSave
          ? [{ kind: 'route', to: '/atlas', label: 'Atlas' }]
          : [{ kind: 'section', target: 'status-read-vaults', label: 'Vaults you read' }],
      });
    } else if (status.vault.notes === 0) {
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
        nextCheck: 'Check Vaults you read and Left out, then refresh after indexing completes.',
        links,
      });
    }
  }

  const state: ReadinessState = blockReason
    ? 'blocked'
    : warnings.some(isFault)
      ? 'caveats'
      : warnings.length
        ? 'no-notes'
        : 'ready';

  const summary =
    state === 'ready'
      ? 'Readable vaults are indexed with no skipped records, defects, or rejected authors observed on this connection.'
      : state === 'no-notes'
        ? 'No notes are indexed yet for the vaults this connection reads, and no entry is reported as left out.'
        : blockReason === 'tools'
          ? `Blocked: this connection does not expose ${missingReadTools.join(' and ')} needed to look up and read notes.`
          : blockReason === 'no-vaults'
            ? 'Blocked: this connection cannot read notes from any vault.'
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
  cutFields: string[],
): ReadinessTask {
  if (cutFields.length) return truncatedTask('check-code-pins', 'Checking code pins', cutFields);
  const warnings: ReadinessWarning[] = [];
  const missingCodeTools = ['read', 'links'].filter((tool) => !session.tools.includes(tool));
  const { totals, repos } = status;

  const failingRepos = uniqueRepos(repos.filter((repo) => Boolean(repo.sync_error)));
  const unindexedRefs = repos.filter(isUnindexedRef);
  const uncheckedRefs = repos.filter(isUncheckedRef);
  const laggingRefs = repos.filter(isLaggingRef);
  const skippedCodeRepos = uniqueRepos(repos.filter(hasSkippedCode));
  const missingSkips = missingSkipCounts(repos);
  const missingRows = uniqueRepos(repos).length < totals.repos;
  const noRepository = totals.repos === 0 && repos.length === 0;
  const allRefsUnindexed = !missingRows && repos.length > 0 && repos.every(isUnindexedRef);
  const explainedBehindRepos = new Set([...failingRepos, ...uniqueRepos(unindexedRefs)]).size;

  let blockReason: 'tools' | 'no-repos' | 'unindexed' | null = null;
  if (missingCodeTools.length > 0) {
    blockReason = 'tools';
    warnings.push({
      id: 'code-pins-no-tools',
      category: 'access-reach',
      field: 'session.tools',
      detail: `This connection does not expose ${missingCodeTools.join(' and ')} needed to check code pins.`,
      nextCheck: 'Check server capabilities and caller permissions.',
      links: [{ kind: 'section', target: 'status-server', label: 'Server' }],
    });
  } else if (noRepository && status.vault.drifted === 0) {
    // An anchor into a repository that is not configured counts as drifted (`unresolved`),
    // so none of the notes in reach has a code pin: there is nothing here to check.
    warnings.push({
      id: 'code-pins-not-set-up',
      category: 'optional',
      neutral: true,
      field: 'totals.repos',
      detail:
        'No repository is added to this memory, and no note this connection reads has a code pin (code:// anchor). A repository is optional: notes are saved and read without one.',
      nextCheck:
        session.mode === 'hosted'
          ? 'To use code pins, ask whoever runs this server to add a repository.'
          : 'To use code pins, add a repository with the command under Repositories.',
      links: [{ kind: 'section', target: 'status-repositories', label: 'Repositories' }],
    });
  } else if (totals.repos === 0) {
    blockReason = 'no-repos';
    warnings.push({
      id: 'code-pins-no-repos',
      category: 'not-configured',
      field: 'totals.repos',
      detail:
        '0 repositories are configured (totals.repos = 0). Code pins (code:// anchors) cannot be verified against indexed source.',
      nextCheck:
        session.mode === 'hosted'
          ? 'Confirm the intended server and repository with the server operator, then choose Refresh.'
          : 'Check the root and repository before using exograph repo add . and exograph sync. Then choose Refresh.',
      links: [{ kind: 'section', target: 'status-repositories', label: 'Repositories' }],
    });
  } else if (totals.repos > 0) {
    if (allRefsUnindexed) {
      blockReason = 'unindexed';
      warnings.push({
        id: 'code-pins-unindexed-all',
        category: 'stale-data',
        field: 'repos[].indexed',
        detail: `None of the ${plural(repos.length, 'configured ref', 'configured refs')} have an indexed commit yet, so code pins cannot be resolved.`,
        nextCheck:
          session.mode === 'hosted'
            ? 'Check Repositories for sync errors, wait for initial indexing, and choose Refresh.'
            : 'Check Repositories for sync errors. Confirm the root before running exograph sync and refreshing.',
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
          'Inspect the error under Repositories. Ask the operator to check sync, then choose Refresh.',
        links: [{ kind: 'section', target: 'status-repositories', label: 'Repositories' }],
      });
    }

    // A failed sync raises the aggregate lag to at least the duration of the failure.
    // When failures coexist with ordinary lag, use the non-failing refs for both figures.
    const useTotals = failingRepos.length === 0 && explainedBehindRepos === 0;
    const lagSeconds = useTotals
      ? totals.max_lag_seconds
      : laggingRefs.reduce((max, row) => Math.max(max, row.lag_seconds ?? 0), 0);
    const behindCount = useTotals ? totals.behind : uniqueRepos(laggingRefs).length;
    if (laggingRefs.length || lagSeconds > 0 || totals.behind > explainedBehindRepos) {
      const lagText = lagSeconds > 0 ? ` (max lag ${formatLagDuration(lagSeconds)})` : '';
      const field = useTotals
        ? 'totals.behind, totals.max_lag_seconds'
        : 'repos[].lag_seconds, totals.behind';
      const detail =
        behindCount > 0
          ? `${plural(behindCount, 'repository is', 'repositories are')} behind${lagText}. Code pins may resolve against an older commit.`
          : 'Status reports additional lag without a matching ref. Check the repository details before relying on code pins.';
      warnings.push({
        id: 'code-pins-lagging',
        category: 'stale-data',
        field,
        detail,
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

    if (missingRows) {
      warnings.push({
        id: 'code-pins-missing-rows',
        category: 'missing-observation',
        field: 'repos',
        detail:
          'Detailed status did not include refs for every configured repository. Index coverage is unknown.',
        nextCheck: 'Choose Refresh or run status with verbosity: detailed to inspect each ref.',
        links: [{ kind: 'section', target: 'status-repositories', label: 'Repositories' }],
      });
    }

    if (missingSkips.size) {
      warnings.push({
        id: 'code-pins-missing-skips',
        category: 'missing-observation',
        field: 'repos[].skipped',
        detail: `Skip counts are unavailable for ${formatList([...missingSkips])}. File coverage is unknown.`,
        nextCheck:
          'Check Repositories and refresh. Verify the pinned file directly if you have access.',
        links: [{ kind: 'section', target: 'status-repositories', label: 'Repositories' }],
      });
    }

    if (skippedCodeRepos.length > 0) {
      warnings.push({
        id: 'code-pins-skipped-files',
        category: 'missing-observation',
        field: 'repos[].skipped',
        detail: `The code index skipped binary, oversized or non-UTF-8 files or over-budget commits in ${plural(skippedCodeRepos.length, 'repository', 'repositories')} (${formatList(skippedCodeRepos)}).`,
        nextCheck:
          'Check skipped counts under Repositories. Compare the pin with the source at its commit if you have access.',
        links: [{ kind: 'section', target: 'status-repositories', label: 'Repositories' }],
      });
    }
  }

  if (status.vault.drifted > 0) {
    warnings.push({
      id: 'code-pins-drifted',
      category: 'stale-data',
      field: 'vault.drifted',
      // `drifted` counts every anchor whose drift is not `none`: changed, gone or unresolved.
      // With no repository, none of them can be resolved.
      detail: noRepository
        ? `${plural(status.vault.drifted, 'code anchor', 'code anchors')} in readable vaults cannot be resolved, because no repository is configured to check ${status.vault.drifted === 1 ? 'it' : 'them'} against.`
        : `${plural(status.vault.drifted, 'code anchor has', 'code anchors have')} drifted across readable vaults: the pinned code changed, is gone, or could not be resolved.`,
      nextCheck: noRepository
        ? 'Check Drifted anchors under Notes and find the affected code:// pins in Review. Once the repository of a pin is added and synced, check whether the pinned commit is available.'
        : 'Check Drifted anchors under Notes and compare affected code:// pins in Review or Inspector before citing them.',
      links: [
        { kind: 'section', target: 'status-notes', label: 'Notes' },
        { kind: 'route', to: '/review', label: 'Review' },
      ],
    });
  }

  if (totals.repos > 0 && status.server.vaults.length === 0) {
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

  const state: ReadinessState = blockReason
    ? 'blocked'
    : missingRows
      ? 'unconfirmed'
      : warnings.some(isFault)
        ? 'caveats'
        : warnings.length
          ? 'not-set-up'
          : 'ready';

  const summary =
    state === 'ready'
      ? 'Configured repositories are up to date with no drifted code anchors observed in readable vaults.'
      : state === 'not-set-up'
        ? 'No repository is added, which is optional. The notes this connection reads have no code pin to check.'
        : blockReason === 'tools'
          ? `Blocked: this connection does not expose ${missingCodeTools.join(' and ')} needed to check code pins.`
          : blockReason === 'no-repos'
            ? 'Blocked: 0 repositories are configured on this server to check code pins against.'
            : blockReason === 'unindexed'
              ? 'Blocked: configured repositories have no indexed commits yet to check code pins against.'
              : missingRows
                ? 'Some repositories lack the ref details needed to check code pins.'
                : 'Check freshness, drift and coverage before relying on individual code pins.';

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
  cutFields: string[],
): ReadinessTask {
  if (cutFields.length)
    return truncatedTask('save-shared-decision', 'Saving a shared decision', cutFields);
  const warnings: ReadinessWarning[] = [];
  const readVaults = status.server.vaults;
  const writeVaults = status.server.write_vaults;
  const hasWriteTool = session.tools.includes('note_append');

  const writableTeamVaults = writeVaults.filter(isTeamVault);
  const writableOrg = writeVaults.includes('org');
  const readableTeamVaults = readVaults.filter(isTeamVault);
  const readOnlyTeamVaults = readableTeamVaults.filter((v) => !writeVaults.includes(v));
  const blindWriteTeamVaults = writableTeamVaults.filter((v) => !readVaults.includes(v));
  const blindWriteOrg = writableOrg && !readVaults.includes('org');
  const defaultWriteVault = writeVaults[0];
  // A shared vault that is read and cannot be written is one this connection has and cannot
  // use. With none in reach, nothing shows that one was ever meant for it.
  const readOnlyShared = readVaults.filter((v) => isSharedVault(v) && !writeVaults.includes(v));
  const teamNextStep =
    session.mode === 'hosted'
      ? 'If you expected a team vault here, ask whoever runs this server to check your teams.'
      : 'To share with a team, give its people a team in exograph.toml (teams under [people.<name>]), then reload the page.';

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

  let blockReason: 'tool' | 'no-write' | 'no-shared-write' | null = null;
  let notSetUp: 'no-shared-vault' | 'no-team-vault' | null = null;
  if (!hasWriteTool) {
    blockReason = 'tool';
    warnings.push({
      id: 'save-shared-no-tool',
      category: 'write-reach',
      field: 'session.tools',
      detail: 'This connection does not expose note_append, so decisions cannot be saved here.',
      nextCheck: 'Check server permissions or verify the target assistant’s own MCP tools.',
      links: [{ kind: 'section', target: 'status-server', label: 'Server' }],
    });
  } else if (writeVaults.length === 0) {
    blockReason = 'no-write';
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
  } else if (writableTeamVaults.length === 0 && !writableOrg && readOnlyShared.length === 0) {
    notSetUp = 'no-shared-vault';
    warnings.push({
      id: 'save-shared-none-in-reach',
      category: 'optional',
      neutral: true,
      field: 'server.vaults, server.write_vaults',
      detail: `No team or org vault is in this connection’s reach, so what it saves stays in ${formatList(writeVaults)}. A shared vault is optional.`,
      nextCheck: teamNextStep,
      links: [
        { kind: 'section', target: 'status-write-vaults', label: 'Vaults you write to' },
        { kind: 'route', to: '/setup', label: 'Setup' },
      ],
    });
  } else if (writableTeamVaults.length === 0 && !writableOrg) {
    blockReason = 'no-shared-write';
    const roNote = ` Readable shared vaults (${formatList(readOnlyShared)}) are read-only here.`;
    warnings.push({
      id: 'save-shared-no-team-or-org',
      category: 'write-reach',
      field: 'server.write_vaults',
      detail: `No writable team or org vault on this connection. Actual write reach is limited to ${formatList(writeVaults)}.${roNote}`,
      nextCheck:
        'Keep personal or agent notes private. Verify team membership or agent ceiling in exograph.toml, and have the other assistant call status to check its own server.write_vaults.',
      links: [
        { kind: 'section', target: 'status-write-vaults', label: 'Vaults you write to' },
        { kind: 'route', to: '/setup', label: 'Setup' },
      ],
    });
  } else if (writableTeamVaults.length === 0 && writableOrg && readOnlyTeamVaults.length === 0) {
    notSetUp = 'no-team-vault';
    warnings.push({
      id: 'save-shared-no-team-vault',
      category: 'optional',
      neutral: true,
      field: 'server.vaults, server.write_vaults',
      detail:
        'No team vault is in this connection’s reach. A team vault is optional: a decision meant for others can be saved to org, which the whole organisation can read.',
      nextCheck: teamNextStep,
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
        'Confirm whether the decision belongs in org or needs a team/<name> vault, and ask the assistant to check its own server.write_vaults with status.',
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
      detail: `${plural(failed, 'consecutive vault commit tick', 'consecutive vault commit ticks')} failed in readable vaults. Check that recent decisions reached vault history.`,
      nextCheck:
        'Check the count under Notes and ask the server operator to verify vault history before relying on new shared writes.',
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
        'Check Rejected authors under Notes. Ask the vault owner to verify the affected records.',
      links: [{ kind: 'section', target: 'status-notes', label: 'Notes' }],
    });
  }

  // With no shared vault in reach there is nowhere to save a shared decision: "ready with
  // caveats" would claim the task. What else was found is listed, and each entry says what
  // it is about: a failed commit, or a write reach that changed since sign-in.
  const listedFaults = notSetUp === 'no-shared-vault' && warnings.some(isFault);
  const state: ReadinessState = blockReason
    ? 'blocked'
    : notSetUp === 'no-shared-vault'
      ? 'not-set-up'
      : warnings.some(isFault)
        ? 'caveats'
        : warnings.length
          ? 'not-set-up'
          : 'ready';

  const summary =
    state === 'ready'
      ? 'At least one team vault is readable and writable on this connection with no commit or author failures observed.'
      : state === 'not-set-up' && notSetUp === 'no-team-vault'
        ? 'No team vault is in this connection’s reach, which is optional. It can save a shared decision to org.'
        : listedFaults
          ? 'No shared vault is in this connection’s reach, so it has nowhere to save a shared decision. The warnings below still apply.'
          : state === 'not-set-up'
            ? 'No shared vault is in this connection’s reach, which is optional. What it saves stays in its own vaults.'
            : blockReason === 'tool'
              ? 'Blocked: this connection does not expose note_append to save decisions.'
              : blockReason === 'no-write'
                ? 'Blocked: this connection has no write access to any vault.'
                : blockReason === 'no-shared-write'
                  ? 'Blocked: this connection cannot write to any team or org vault.'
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
          : `Actual write reach: none (read-only on this connection)`;

  return {
    id: 'save-shared-decision',
    title: 'Saving a shared decision',
    state,
    summary,
    scopeFact,
    warnings,
  };
}

export function cutFields(session: Session, status: StatusResult) {
  const common: string[] = [];
  if (session.cut) common.push('session.cut');
  if (session.caller.cut) common.push('session.caller.cut');
  if (session.vaults.cut) common.push('session.vaults.cut');
  if (status.cut) common.push('status.cut');
  if (status.server.cut) common.push('status.server.cut');
  if (status.vault.cut) common.push('status.vault.cut');
  const notes = [...common];
  const code = [...common];
  const write = [...common];
  if (status.vault.skipped.cut) notes.push('status.vault.skipped.cut');
  if (status.author?.cut) write.push('status.author.cut');
  if (status.totals.cut) code.push('status.totals.cut');
  if (status.repos.some((r) => r.cut)) code.push('repos[].cut');
  if (status.repos.some((r) => r.sync_error?.cut)) code.push('repos[].sync_error.cut');
  if (status.repos.some((r) => r.skipped?.cut)) code.push('repos[].skipped.cut');
  return { notes, code, write };
}

/**
 * Evaluates task-specific readiness for reading notes, checking code pins, and saving a
 * shared decision, strictly scoped to what this connection can establish.
 */
export function evaluateReadiness(input: ReadinessInput): ReadinessReport {
  if (input.error || !input.status) {
    return {
      scope: buildScope(input, null),
      tasks: unconfirmedOnMissingStatus(input),
    };
  }

  const { session, status } = input;
  const cuts = cutFields(session, status);
  const identityCut = session.cut || session.caller.cut || status.cut || status.server.cut;
  const identityConflict = identityCut ? null : detectIdentityConflict(session, status);
  const scope = buildScope(input, identityConflict);
  if (identityConflict) {
    return {
      scope,
      tasks: unconfirmedCaller(
        identityConflict.warnings,
        'Caller identity conflicts with the sign-in session.',
      ),
    };
  }

  if (identityCut) {
    scope.missingIdentity =
      'The caller details may be incomplete because the response was truncated.';
  }
  const missing: string[] = [];
  if (!status.server.chain?.length) missing.push('server.chain');
  if (!status.server.identity_trust) missing.push('server.identity_trust');
  if (missing.length && !identityCut) {
    const field = missing.join(', ');
    const detail = `Status did not report ${field}. The sign-in identity is unconfirmed for this answer.`;
    return {
      scope: { ...scope, missingIdentity: detail },
      tasks: unconfirmedCaller(
        [
          {
            id: 'missing-identity',
            category: 'missing-observation',
            field,
            detail,
            nextCheck:
              'Compare the sign-in details under You and choose Refresh. Ask the operator if the caller is still missing.',
            links: [{ kind: 'section', target: 'status-you', label: 'You' }],
          },
        ],
        'The counts cannot be attributed to the signed-in caller.',
      ),
    };
  }

  return {
    scope,
    tasks: [
      evaluateReadNotes(session, status, cuts.notes),
      evaluateCodePins(session, status, cuts.code),
      evaluateSaveSharedDecision(session, status, cuts.write),
    ],
  };
}
