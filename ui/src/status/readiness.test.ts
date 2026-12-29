import { describe, expect, it } from 'vitest';

import { ApiError } from '../api/client';
import type { Session, StatusResult } from '../api/generated';
import { TOOLS } from '../api/generated';
import {
  evaluateReadiness,
  formatLagDuration,
  isSharedVault,
  isTeamVault,
  type ReadinessTask,
} from './readiness';

const READY_SESSION: Session = {
  api: 1,
  server: { name: 'exograph', version: '0.2.0-test' },
  mode: 'hosted',
  caller: {
    actor: 'person:alice',
    chain: ['person:alice'],
    identity_trust: 'credential',
  },
  vaults: {
    read: ['person/alice', 'team/platform', 'org'],
    write: ['person/alice', 'team/platform', 'org'],
  },
  tools: [...TOOLS],
};

const READY_STATUS: StatusResult = {
  server: {
    version: '0.2.0-test',
    schema: 2,
    role: 'indexer',
    principal: 'acme',
    chain: ['person:alice'],
    identity_trust: 'credential',
    vaults: ['person/alice', 'team/platform', 'org'],
    write_vaults: ['person/alice', 'team/platform', 'org'],
  },
  totals: { repos: 1, behind: 0, max_lag_seconds: 0 },
  repos: [
    {
      repo: 'acme/payments',
      ref: 'main',
      indexed: 'a'.repeat(40),
      lag_seconds: 0,
      blobs: 20,
      symbols: 50,
      commits: 10,
      skipped: { binary: 0, oversize: 0, not_utf8: 0 },
    },
  ],
  vault: {
    notes: 12,
    lines: 180,
    defects: 0,
    drifted: 0,
    rejected_authors: 0,
    skipped: { oversize: 0, unreadable: 0 },
  },
};

function taskById(tasks: readonly ReadinessTask[], id: ReadinessTask['id']): ReadinessTask {
  const found = tasks.find((task) => task.id === id);
  if (!found) throw new Error(`missing task ${id}`);
  return found;
}

describe('readiness helpers', () => {
  it('classifies team and shared vault ids per contract 7.2', () => {
    expect(isTeamVault('team/platform')).toBe(true);
    expect(isTeamVault('team/core-2')).toBe(true);
    expect(isTeamVault('team/')).toBe(false);
    expect(isTeamVault('team/a/b')).toBe(false);
    expect(isTeamVault('org')).toBe(false);
    expect(isTeamVault('person/alice')).toBe(false);

    expect(isSharedVault('org')).toBe(true);
    expect(isSharedVault('team/platform')).toBe(true);
    expect(isSharedVault('person/alice')).toBe(false);
    expect(isSharedVault('agent/codex')).toBe(false);
  });

  it('formats lag durations without rounding sub-minute lag to zero', () => {
    expect(formatLagDuration(0)).toBe('up to date');
    expect(formatLagDuration(15)).toBe('15 s');
    expect(formatLagDuration(59)).toBe('59 s');
    expect(formatLagDuration(60)).toBe('1 min');
    expect(formatLagDuration(1500)).toBe('25 min');
    expect(formatLagDuration(7200)).toBe('2 h');
  });

  it('reports all three tasks ready on a healthy connection and keeps the scope explicit', () => {
    const report = evaluateReadiness({
      session: READY_SESSION,
      status: READY_STATUS,
      loading: false,
      error: undefined,
    });
    expect(report.scope.statusState).toBe('ready');
    expect(report.scope.refreshing).toBe(false);
    expect(report.scope.identityConflict).toBeUndefined();
    expect(report.scope.limitation).toMatch(/Another assistant/);
    expect(report.tasks.map((t) => [t.id, t.state, t.warnings.length])).toEqual([
      ['read-notes', 'ready', 0],
      ['check-code-pins', 'ready', 0],
      ['save-shared-decision', 'ready', 0],
    ]);
    expect(taskById(report.tasks, 'save-shared-decision').scopeFact).toContain(
      'Writable team vaults: team/platform (+ org)',
    );
    expect(taskById(report.tasks, 'save-shared-decision').scopeFact).toContain(
      'default write vault: person/alice',
    );
  });

  it('exercises no repos: code pins are not set up while notes and shared writes remain ready', () => {
    const noRepos: StatusResult = {
      ...READY_STATUS,
      totals: { repos: 0, behind: 0, max_lag_seconds: 0 },
      repos: [],
    };
    const localReport = evaluateReadiness({
      session: {
        ...READY_SESSION,
        mode: 'local',
        caller: { ...READY_SESSION.caller, identity_trust: 'local' },
      },
      status: {
        ...noRepos,
        server: { ...noRepos.server, identity_trust: 'local' },
      },
      loading: false,
      error: undefined,
    });
    expect(taskById(localReport.tasks, 'read-notes').state).toBe('ready');
    expect(taskById(localReport.tasks, 'save-shared-decision').state).toBe('ready');
    const pins = taskById(localReport.tasks, 'check-code-pins');
    expect(pins.state).toBe('not-set-up');
    expect(pins.summary).toBe(
      'No repository is added, which is optional. The notes this connection reads have no code pin to check.',
    );
    expect(pins.scopeFact).toBe('0 configured repositories.');
    expect(pins.warnings).toEqual([
      {
        id: 'code-pins-not-set-up',
        category: 'optional',
        neutral: true,
        field: 'totals.repos',
        detail:
          'No repository is added to this memory, and no note this connection reads has a code pin (code:// anchor). A repository is optional: notes are saved and read without one.',
        nextCheck: 'To use code pins, add a repository with the command under Repositories.',
        links: [{ kind: 'section', target: 'status-repositories', label: 'Repositories' }],
      },
    ]);
    // The Repositories card has these words. Said twice, the page's own tests could not tell them apart.
    expect(pins.warnings[0]?.detail).not.toContain('No repository is configured');
    expect(localReport.scope.limitation).toContain('Local identities are self-reported');

    const hostedReport = evaluateReadiness({
      session: READY_SESSION,
      status: noRepos,
      loading: false,
      error: undefined,
    });
    const hostedPins = taskById(hostedReport.tasks, 'check-code-pins');
    expect(hostedPins.state).toBe('not-set-up');
    expect(hostedPins.warnings[0]?.nextCheck).toBe(
      'To use code pins, ask whoever runs this server to add a repository.',
    );
    expect(hostedPins.warnings[0]?.nextCheck).not.toContain('exograph repo add');
  });

  it('keeps no repos blocked when notes hold code pins, or when status lists refs all the same', () => {
    const noRepos: StatusResult = {
      ...READY_STATUS,
      totals: { repos: 0, behind: 0, max_lag_seconds: 0 },
      repos: [],
    };
    // An anchor into a repository that is not configured is `unresolved`, which `drifted` counts.
    const pinned = taskById(
      evaluateReadiness({
        session: READY_SESSION,
        status: { ...noRepos, vault: { ...noRepos.vault, drifted: 2 } },
        loading: false,
        error: undefined,
      }).tasks,
      'check-code-pins',
    );
    expect(pinned.state).toBe('blocked');
    expect(pinned.summary).toContain('0 repositories are configured');
    expect(pinned.warnings.map((w) => [w.id, w.category, w.neutral])).toEqual([
      ['code-pins-no-repos', 'not-configured', undefined],
      ['code-pins-drifted', 'stale-data', undefined],
    ]);
    expect(pinned.warnings[0]?.nextCheck).toContain('server operator');
    // Nothing shows that the code changed: the anchors cannot be resolved at all.
    expect(pinned.warnings[1]?.detail).toBe(
      '2 code anchors in readable vaults cannot be resolved, because no repository is configured to check them against.',
    );
    expect(pinned.warnings[1]?.nextCheck).toBe(
      'Check Drifted anchors under Notes and find the affected code:// pins in Review. Once the repository of a pin is added and synced, check whether the pinned commit is available.',
    );
    // With a repository, the count does not say which of the three it is.
    const drifted = taskById(
      evaluateReadiness({
        session: READY_SESSION,
        status: { ...READY_STATUS, vault: { ...READY_STATUS.vault, drifted: 1 } },
        loading: false,
        error: undefined,
      }).tasks,
      'check-code-pins',
    );
    expect(drifted.state).toBe('caveats');
    expect(drifted.warnings.map((w) => w.detail)).toEqual([
      '1 code anchor has drifted across readable vaults: the pinned code changed, is gone, or could not be resolved.',
    ]);

    // A count of 0 beside rows is no ground for "not set up".
    const rows = taskById(
      evaluateReadiness({
        session: READY_SESSION,
        status: { ...READY_STATUS, totals: { repos: 0, behind: 0, max_lag_seconds: 0 } },
        loading: false,
        error: undefined,
      }).tasks,
      'check-code-pins',
    );
    expect(rows.state).toBe('blocked');
    expect(rows.warnings.map((w) => w.id)).toEqual(['code-pins-no-repos']);

    // A missing tool is the reason given, whatever is configured.
    const noTool = taskById(
      evaluateReadiness({
        session: { ...READY_SESSION, tools: READY_SESSION.tools.filter((t) => t !== 'links') },
        status: noRepos,
        loading: false,
        error: undefined,
      }).tasks,
      'check-code-pins',
    );
    expect(noTool.state).toBe('blocked');
    expect(noTool.warnings.map((w) => w.id)).toEqual(['code-pins-no-tools']);
  });

  it('exercises fresh notes with lagging code: keeps reading notes ready while flagging stale code', () => {
    const lagging: StatusResult = {
      ...READY_STATUS,
      totals: { repos: 2, behind: 1, max_lag_seconds: 1500 },
      repos: [
        { repo: 'acme/payments', ref: 'main', indexed: 'a'.repeat(40), lag_seconds: 0 },
        { repo: 'acme/web', ref: 'main', indexed: 'b'.repeat(40), lag_seconds: 1500 },
      ],
    };
    const report = evaluateReadiness({
      session: READY_SESSION,
      status: lagging,
      loading: false,
      error: undefined,
    });
    expect(taskById(report.tasks, 'read-notes').state).toBe('ready');
    expect(taskById(report.tasks, 'save-shared-decision').state).toBe('ready');
    const pins = taskById(report.tasks, 'check-code-pins');
    expect(pins.state).toBe('caveats');
    expect(pins.warnings[0]).toMatchObject({
      category: 'stale-data',
      field: 'totals.behind, totals.max_lag_seconds',
    });
    expect(pins.warnings[0]?.detail).toContain('25 min');
  });

  it('separates lag from time spent failing to sync', () => {
    const failed = READY_STATUS.repos.map((row) => ({
      ...row,
      lag_seconds: 1500,
      sync_error: { message: 'unavailable', since: '2026-12-26T00:00:00Z' },
    }));
    const status = {
      ...READY_STATUS,
      repos: failed,
      totals: { repos: 1, behind: 1, max_lag_seconds: 1500 },
    };
    const check = (value: StatusResult) =>
      evaluateReadiness({ status: value, session: READY_SESSION, loading: false, error: undefined })
        .tasks[1];
    expect(check(status).warnings.map((w) => w.field)).toEqual(['repos[].sync_error']);
    const mixed = check({
      ...status,
      repos: [
        ...failed,
        ...READY_STATUS.repos.map((row) => ({ ...row, repo: 'acme/second', lag_seconds: 15 })),
      ],
      totals: { repos: 2, behind: 2, max_lag_seconds: 1500 },
    });
    expect(mixed.warnings).toHaveLength(2);
    expect(mixed.warnings[1]?.detail).toContain('15 s');
    expect(mixed.warnings[1]?.detail).not.toContain('25 min');
  });

  it('requires skip counts once per indexed repository, not once per ref', () => {
    const other = { repo: 'acme/payments', ref: 'dev', indexed: 'b'.repeat(40), lag_seconds: 0 };
    const check = (repos: StatusResult['repos']) =>
      evaluateReadiness({
        status: { ...READY_STATUS, repos },
        session: READY_SESSION,
        loading: false,
        error: undefined,
      }).tasks[1];
    expect(check([...READY_STATUS.repos, other]).state).toBe('ready');
    const partial = check([other]);
    expect(partial.state).toBe('caveats');
    expect(partial.warnings[0]).toMatchObject({
      field: 'repos[].skipped',
      category: 'missing-observation',
    });
    expect(partial.warnings[0]?.detail).toContain('unavailable');
  });

  it('flags sync errors, unindexed refs, unchecked remotes, drifted anchors, and skipped code', () => {
    const allUnindexed: StatusResult = {
      ...READY_STATUS,
      totals: { repos: 1, behind: 1, max_lag_seconds: 0 },
      repos: [
        {
          repo: 'acme/new',
          ref: 'main',
          lag_seconds: null,
          sync_error: { message: 'auth failed', since: '2026-12-26T00:00:00Z' },
        },
      ],
    };
    const blockedPins = taskById(
      evaluateReadiness({
        session: READY_SESSION,
        status: allUnindexed,
        loading: false,
        error: undefined,
      }).tasks,
      'check-code-pins',
    );
    expect(blockedPins.state).toBe('blocked');
    expect(blockedPins.summary).toContain('no indexed commits yet');
    expect(blockedPins.warnings.map((w) => w.field)).toEqual([
      'repos[].indexed',
      'repos[].sync_error',
    ]);

    const mixed: StatusResult = {
      ...READY_STATUS,
      totals: { repos: 2, behind: 0, max_lag_seconds: 0 },
      repos: [
        {
          repo: 'acme/payments',
          ref: 'main',
          indexed: 'a'.repeat(40),
          lag_seconds: null,
          skipped: { binary: 3, oversize: 1, not_utf8: 0 },
        },
      ],
      vault: { ...READY_STATUS.vault, drifted: 2 },
    };
    const caveatPins = taskById(
      evaluateReadiness({
        session: READY_SESSION,
        status: mixed,
        loading: false,
        error: undefined,
      }).tasks,
      'check-code-pins',
    );
    expect(caveatPins.state).toBe('unconfirmed');
    expect(caveatPins.warnings.map((w) => [w.category, w.field])).toEqual([
      ['missing-observation', 'repos[].lag_seconds'],
      ['missing-observation', 'repos'],
      ['missing-observation', 'repos[].skipped'],
      ['stale-data', 'vault.drifted'],
    ]);
  });

  it('exercises unreadable records, oversize notes, defects, rejected authors, and empty vaults', () => {
    const withProblems: StatusResult = {
      ...READY_STATUS,
      vault: {
        notes: 0,
        lines: 0,
        defects: 2,
        drifted: 0,
        rejected_authors: 1,
        skipped: { oversize: 1, unreadable: 3 },
      },
    };
    const report = evaluateReadiness({
      session: READY_SESSION,
      status: withProblems,
      loading: false,
      error: undefined,
    });
    const notes = taskById(report.tasks, 'read-notes');
    expect(notes.state).toBe('caveats');
    expect(notes.warnings.map((w) => [w.category, w.field])).toEqual([
      ['missing-observation', 'vault.skipped.unreadable'],
      ['missing-observation', 'vault.skipped.oversize'],
      ['integrity', 'vault.rejected_authors'],
      ['integrity', 'vault.defects'],
      ['missing-observation', 'vault.notes'],
    ]);
    // Boundary-preserving symlink guidance checks ownership and audience before copying.
    expect(notes.warnings[0]?.nextCheck).toContain(
      'verify ownership and intended audience before copying any symlink target',
    );
    expect(notes.warnings[0]?.links).toEqual([
      { kind: 'section', target: 'status-notes', label: 'Notes' },
      { kind: 'section', target: 'status-phrase-check', label: 'Phrase check' },
    ]);
    expect(
      taskById(report.tasks, 'save-shared-decision').warnings.some(
        (w) => w.field === 'vault.rejected_authors',
      ),
    ).toBe(true);
  });

  it('exercises no writable team vault across personal-only, org-only, read-only, and blind-write reach', () => {
    const personalSession: Session = {
      ...READY_SESSION,
      vaults: { read: ['person/alice', 'team/platform'], write: ['person/alice'] },
    };
    const personalStatus: StatusResult = {
      ...READY_STATUS,
      server: {
        ...READY_STATUS.server,
        vaults: ['person/alice', 'team/platform'],
        write_vaults: ['person/alice'],
      },
    };
    const personalTask = taskById(
      evaluateReadiness({
        session: personalSession,
        status: personalStatus,
        loading: false,
        error: undefined,
      }).tasks,
      'save-shared-decision',
    );
    expect(personalTask.state).toBe('blocked');
    expect(personalTask.scopeFact).toContain('Actual write reach: person/alice');
    expect(personalTask.warnings[0]?.detail).toContain('No writable team or org vault');
    expect(personalTask.warnings[0]?.detail).toContain(
      'Readable shared vaults (team/platform) are read-only here.',
    );
    expect(personalTask.warnings[0]?.neutral).toBeUndefined();

    // The same with org: read, and not written.
    const orgReadOnly = taskById(
      evaluateReadiness({
        session: {
          ...READY_SESSION,
          vaults: { read: ['person/alice', 'org'], write: ['person/alice'] },
        },
        status: {
          ...READY_STATUS,
          server: {
            ...READY_STATUS.server,
            vaults: ['person/alice', 'org'],
            write_vaults: ['person/alice'],
          },
        },
        loading: false,
        error: undefined,
      }).tasks,
      'save-shared-decision',
    );
    expect(orgReadOnly.state).toBe('blocked');
    expect(orgReadOnly.summary).toBe(
      'Blocked: this connection cannot write to any team or org vault.',
    );
    expect(orgReadOnly.warnings[0]?.detail).toBe(
      'No writable team or org vault on this connection. Actual write reach is limited to person/alice. Readable shared vaults (org) are read-only here.',
    );

    // With no shared vault in reach at all, nothing shows that one was meant for this connection.
    const alone = (mode: Session['mode'], failed_commits?: number) =>
      taskById(
        evaluateReadiness({
          session: {
            ...READY_SESSION,
            mode,
            vaults: { read: ['person/alice'], write: ['person/alice'] },
          },
          status: {
            ...READY_STATUS,
            server: {
              ...READY_STATUS.server,
              vaults: ['person/alice'],
              write_vaults: ['person/alice'],
            },
            vault: { ...READY_STATUS.vault, ...(failed_commits ? { failed_commits } : {}) },
          },
          loading: false,
          error: undefined,
        }).tasks,
        'save-shared-decision',
      );
    const aloneTask = alone('local');
    expect(aloneTask.state).toBe('not-set-up');
    expect(aloneTask.summary).toBe(
      'No shared vault is in this connection’s reach, which is optional. What it saves stays in its own vaults.',
    );
    expect(aloneTask.scopeFact).toBe('Actual write reach: person/alice (no team/* or org vault)');
    expect(aloneTask.warnings).toEqual([
      {
        id: 'save-shared-none-in-reach',
        category: 'optional',
        neutral: true,
        field: 'server.vaults, server.write_vaults',
        detail:
          'No team or org vault is in this connection’s reach, so what it saves stays in person/alice. A shared vault is optional.',
        nextCheck:
          'To share with a team, give its people a team in exograph.toml (teams under [people.<name>]), then reload the page.',
        links: [
          { kind: 'section', target: 'status-write-vaults', label: 'Vaults you write to' },
          { kind: 'route', to: '/setup', label: 'Setup' },
        ],
      },
    ]);
    expect(alone('hosted').warnings[0]?.nextCheck).toBe(
      'If you expected a team vault here, ask whoever runs this server to check your teams.',
    );
    // With nowhere to save a shared decision, a fault of its own vaults is listed and is no
    // ground for "ready with caveats".
    const aloneFailing = alone('local', 3);
    expect(aloneFailing.state).toBe('not-set-up');
    expect(aloneFailing.summary).toBe(
      'No shared vault is in this connection’s reach, so it has nowhere to save a shared decision. The warnings below still apply.',
    );
    expect(aloneFailing.warnings.map((w) => [w.id, w.neutral])).toEqual([
      ['save-shared-none-in-reach', true],
      ['save-shared-failed-commits', undefined],
    ]);
    // The same for a team vault the tab had when it signed in and live status no longer lists.
    const lost = taskById(
      evaluateReadiness({
        session: {
          ...READY_SESSION,
          vaults: { read: ['person/alice'], write: ['person/alice', 'team/platform'] },
        },
        status: {
          ...READY_STATUS,
          server: {
            ...READY_STATUS.server,
            vaults: ['person/alice'],
            write_vaults: ['person/alice'],
          },
        },
        loading: false,
        error: undefined,
      }).tasks,
      'save-shared-decision',
    );
    expect(lost.state).toBe('not-set-up');
    // The warning here is about a shared vault that was lost: the summary says of none what it is about.
    expect(lost.summary).toBe(
      'No shared vault is in this connection’s reach, so it has nowhere to save a shared decision. The warnings below still apply.',
    );
    expect(lost.warnings[0]?.detail).toBe(
      'Writable vaults returned by status differ from the vaults cached when this tab signed in.',
    );
    expect(lost.warnings.map((w) => [w.id, w.neutral])).toEqual([
      ['save-shared-write-drift', undefined],
      ['save-shared-none-in-reach', true],
    ]);
    // With org to save to, a fault is a caveat of a task that can be done.
    const orgFailing = taskById(
      evaluateReadiness({
        session: {
          ...READY_SESSION,
          vaults: { read: ['person/alice', 'org'], write: ['person/alice', 'org'] },
        },
        status: {
          ...READY_STATUS,
          server: {
            ...READY_STATUS.server,
            vaults: ['person/alice', 'org'],
            write_vaults: ['person/alice', 'org'],
          },
          vault: { ...READY_STATUS.vault, failed_commits: 3 },
        },
        loading: false,
        error: undefined,
      }).tasks,
      'save-shared-decision',
    );
    expect(orgFailing.state).toBe('caveats');
    expect(orgFailing.summary).toBe(
      'Shared write access exists on this connection, with scope or persistence caveats.',
    );
    expect(orgFailing.warnings.map((w) => [w.id, w.neutral])).toEqual([
      ['save-shared-no-team-vault', true],
      ['save-shared-failed-commits', undefined],
    ]);

    const orgOnlySession: Session = {
      ...READY_SESSION,
      vaults: { read: ['person/alice', 'org'], write: ['person/alice', 'org'] },
    };
    const orgOnlyStatus: StatusResult = {
      ...READY_STATUS,
      server: {
        ...READY_STATUS.server,
        vaults: ['person/alice', 'org'],
        write_vaults: ['person/alice', 'org'],
      },
    };
    const orgTask = taskById(
      evaluateReadiness({
        session: orgOnlySession,
        status: orgOnlyStatus,
        loading: false,
        error: undefined,
      }).tasks,
      'save-shared-decision',
    );
    expect(orgTask.state).toBe('not-set-up');
    expect(orgTask.summary).toBe(
      'No team vault is in this connection’s reach, which is optional. It can save a shared decision to org.',
    );
    expect(orgTask.scopeFact).toContain('org only (no team/* vault)');
    expect(orgTask.warnings).toEqual([
      {
        id: 'save-shared-no-team-vault',
        category: 'optional',
        neutral: true,
        field: 'server.vaults, server.write_vaults',
        detail:
          'No team vault is in this connection’s reach. A team vault is optional: a decision meant for others can be saved to org, which the whole organisation can read.',
        nextCheck:
          'If you expected a team vault here, ask whoever runs this server to check your teams.',
        links: [
          { kind: 'section', target: 'status-write-vaults', label: 'Vaults you write to' },
          { kind: 'route', to: '/setup', label: 'Setup' },
        ],
      },
    ]);

    // A team vault that is read and cannot be written is one this connection has and cannot use.
    const orgAndReadOnlyTeam = taskById(
      evaluateReadiness({
        session: {
          ...READY_SESSION,
          vaults: {
            read: ['person/alice', 'team/platform', 'org'],
            write: ['person/alice', 'org'],
          },
        },
        status: {
          ...READY_STATUS,
          server: {
            ...READY_STATUS.server,
            vaults: ['person/alice', 'team/platform', 'org'],
            write_vaults: ['person/alice', 'org'],
          },
        },
        loading: false,
        error: undefined,
      }).tasks,
      'save-shared-decision',
    );
    expect(orgAndReadOnlyTeam.state).toBe('caveats');
    expect(orgAndReadOnlyTeam.warnings.map((w) => [w.id, w.neutral])).toEqual([
      ['save-shared-org-only', undefined],
    ]);
    expect(orgAndReadOnlyTeam.warnings[0]?.detail).toContain(
      'Readable team vaults (team/platform) are read-only here.',
    );

    const roSession: Session = {
      ...READY_SESSION,
      vaults: { read: ['team/platform'], write: [] },
    };
    const roStatus: StatusResult = {
      ...READY_STATUS,
      server: { ...READY_STATUS.server, vaults: ['team/platform'], write_vaults: [] },
    };
    const roTask = taskById(
      evaluateReadiness({
        session: roSession,
        status: roStatus,
        loading: false,
        error: undefined,
      }).tasks,
      'save-shared-decision',
    );
    expect(roTask.state).toBe('blocked');
    expect(roTask.summary).toContain('no write access');
    expect(roTask.scopeFact).toContain('Actual write reach: none');

    const blindSession: Session = {
      ...READY_SESSION,
      vaults: { read: ['person/alice'], write: ['team/blind'] },
    };
    const blindStatus: StatusResult = {
      ...READY_STATUS,
      server: { ...READY_STATUS.server, vaults: ['person/alice'], write_vaults: ['team/blind'] },
      vault: { ...READY_STATUS.vault, failed_commits: 2 },
    };
    const blindTask = taskById(
      evaluateReadiness({
        session: blindSession,
        status: blindStatus,
        loading: false,
        error: undefined,
      }).tasks,
      'save-shared-decision',
    );
    expect(blindTask.state).toBe('caveats');
    expect(blindTask.warnings.map((w) => w.field)).toEqual([
      'server.vaults, server.write_vaults',
      'vault.failed_commits',
    ]);
  });

  // What `exograph init` makes for one person (issue 1489): four agent vaults, a personal
  // vault and org, no team, no repository, no note.
  const INIT_VAULTS = [
    'agent/claude-code',
    'agent/claude-desktop',
    'agent/codex',
    'agent/cursor',
    'org',
    'person/dana',
  ];
  const INIT_SESSION: Session = {
    ...READY_SESSION,
    mode: 'local',
    caller: { actor: 'person:dana', chain: ['person:dana'], identity_trust: 'local' },
    vaults: { read: INIT_VAULTS, write: ['person/dana', 'org'] },
  };
  const INIT_STATUS: StatusResult = {
    server: {
      version: '0.2.0-test',
      schema: 2,
      role: 'indexer',
      principal: 'dana',
      chain: ['person:dana'],
      identity_trust: 'local',
      vaults: INIT_VAULTS,
      write_vaults: ['person/dana', 'org'],
    },
    totals: { repos: 0, behind: 0, max_lag_seconds: 0 },
    repos: [],
    vault: {
      notes: 0,
      lines: 0,
      defects: 0,
      drifted: 0,
      rejected_authors: 0,
      skipped: { oversize: 0, unreadable: 0 },
    },
  };
  const states = (session: Session, status: StatusResult) =>
    evaluateReadiness({ session, status, loading: false, error: undefined }).tasks.map(
      (task) => task.state,
    );

  it('reads a new personal memory as fine: no notes yet, and what is optional not set up', () => {
    // The three memories of the issue's table: just made, five notes, five notes and a repository.
    const report = evaluateReadiness({
      session: INIT_SESSION,
      status: INIT_STATUS,
      loading: false,
      error: undefined,
    });
    expect(report.tasks.map((t) => t.state)).toEqual(['no-notes', 'not-set-up', 'not-set-up']);
    for (const task of report.tasks) {
      expect(task.warnings).toHaveLength(1);
      expect(task.warnings[0]?.neutral).toBe(true);
      expect(task.summary).not.toMatch(/blocked|caveat/i);
    }
    expect(report.tasks.map((t) => t.warnings[0]?.id)).toEqual([
      'read-notes-none-yet',
      'code-pins-not-set-up',
      'save-shared-no-team-vault',
    ]);
    expect(taskById(report.tasks, 'save-shared-decision').warnings[0]?.nextCheck).toBe(
      'To share with a team, give its people a team in exograph.toml (teams under [people.<name>]), then reload the page.',
    );

    const fiveNotes: StatusResult = {
      ...INIT_STATUS,
      vault: { ...INIT_STATUS.vault, notes: 5, lines: 40 },
    };
    expect(states(INIT_SESSION, fiveNotes)).toEqual(['ready', 'not-set-up', 'not-set-up']);

    const withRepository: StatusResult = {
      ...fiveNotes,
      totals: READY_STATUS.totals,
      repos: READY_STATUS.repos,
    };
    expect(states(INIT_SESSION, withRepository)).toEqual(['ready', 'ready', 'not-set-up']);

    // An assistant of that person reaches the same vaults.
    const agent = ['person:dana', 'agent:claude-code'];
    expect(
      states(
        {
          ...INIT_SESSION,
          caller: { ...INIT_SESSION.caller, actor: agent[1] ?? '', chain: agent },
        },
        { ...INIT_STATUS, server: { ...INIT_STATUS.server, chain: agent } },
      ),
    ).toEqual(['no-notes', 'not-set-up', 'not-set-up']);
  });

  it('says how to save a first note in an empty memory, and only to a caller that can save', () => {
    const notes = (session: Session, status: StatusResult) =>
      taskById(
        evaluateReadiness({ session, status, loading: false, error: undefined }).tasks,
        'read-notes',
      );
    const empty = notes(INIT_SESSION, INIT_STATUS);
    expect(empty.state).toBe('no-notes');
    expect(empty.summary).toBe(
      'No notes are indexed yet for the vaults this connection reads, and no entry is reported as left out.',
    );
    expect(empty.scopeFact).toContain('0 indexed notes');
    expect(empty.warnings).toEqual([
      {
        id: 'read-notes-none-yet',
        category: 'new-memory',
        neutral: true,
        field: 'vault.notes',
        detail:
          'The index holds 0 notes for the vaults this connection reads, and reports no entry left out. A new memory looks like this. A note saved a moment ago may not be indexed yet, and one in a vault outside this connection’s reach is not counted here.',
        nextCheck:
          'Ask an assistant to save a first note: the Atlas has a prompt to copy. If one was saved just now, choose Refresh.',
        links: [{ kind: 'route', to: '/atlas', label: 'Atlas' }],
      },
    ]);

    // Without a vault to write, or without the tool, the prompt would lead nowhere. Nor does
    // it help when the first note would land where this connection cannot read it: a write
    // that names no vault goes to the first one.
    const blind = (write: string[]) =>
      notes(
        { ...INIT_SESSION, vaults: { read: ['person/dana'], write } },
        {
          ...INIT_STATUS,
          server: { ...INIT_STATUS.server, vaults: ['person/dana'], write_vaults: write },
        },
      );
    const readOnly = [
      blind(['team/blind']),
      blind(['team/blind', 'person/dana']),
      notes(
        { ...INIT_SESSION, vaults: { read: INIT_VAULTS, write: [] } },
        { ...INIT_STATUS, server: { ...INIT_STATUS.server, write_vaults: [] } },
      ),
      notes(
        { ...INIT_SESSION, tools: INIT_SESSION.tools.filter((t) => t !== 'note_append') },
        INIT_STATUS,
      ),
    ];
    expect(blind(['person/dana', 'team/blind']).warnings[0]?.links).toEqual([
      { kind: 'route', to: '/atlas', label: 'Atlas' },
    ]);
    for (const task of readOnly) {
      expect(task.state).toBe('no-notes');
      expect(task.warnings[0]?.nextCheck).toBe(
        'A note shows here once it is indexed in a vault this connection reads. If one was saved just now, choose Refresh.',
      );
      expect(task.warnings[0]?.links).toEqual([
        { kind: 'section', target: 'status-read-vaults', label: 'Vaults you read' },
      ]);
    }

    // An entry left out of the index may be the note that is missed: the count of 0 stays a caveat.
    for (const skipped of [
      { oversize: 1, unreadable: 0 },
      { oversize: 0, unreadable: 1 },
    ]) {
      const leftOut = notes(INIT_SESSION, {
        ...INIT_STATUS,
        vault: { ...INIT_STATUS.vault, skipped },
      });
      expect(leftOut.state).toBe('caveats');
      expect(leftOut.warnings.map((w) => w.id)).toEqual([
        skipped.oversize ? 'read-notes-oversize' : 'read-notes-unreadable',
        'read-notes-empty',
      ]);
      expect(leftOut.warnings.every((w) => !w.neutral)).toBe(true);
    }

    // A fault takes the state, and the empty memory is still said.
    const stale = notes(
      { ...INIT_SESSION, vaults: { ...INIT_SESSION.vaults, read: ['person/dana'] } },
      INIT_STATUS,
    );
    expect(stale.state).toBe('caveats');
    expect(stale.warnings.map((w) => [w.id, w.neutral])).toEqual([
      ['read-notes-vault-drift', undefined],
      ['read-notes-none-yet', true],
    ]);
    const rejected = notes(INIT_SESSION, {
      ...INIT_STATUS,
      vault: { ...INIT_STATUS.vault, rejected_authors: 1 },
    });
    expect(rejected.state).toBe('caveats');

    // What blocks or withholds a verdict still does, in an empty memory too.
    expect(
      states(
        { ...INIT_SESSION, vaults: { read: [], write: [] } },
        { ...INIT_STATUS, server: { ...INIT_STATUS.server, vaults: [], write_vaults: [] } },
      ),
    ).toEqual(['blocked', 'not-set-up', 'blocked']);
    expect(states(INIT_SESSION, { ...INIT_STATUS, cut: true })).toEqual([
      'unconfirmed',
      'unconfirmed',
      'unconfirmed',
    ]);
    expect(
      evaluateReadiness({
        session: INIT_SESSION,
        status: undefined,
        loading: false,
        error: new ApiError(409, 'not_indexed', 'index not ready'),
      }).tasks.map((t) => t.state),
    ).toEqual(['unconfirmed', 'unconfirmed', 'unconfirmed']);
  });

  it('exercises failed status refresh as missing observation rather than ready or negative', () => {
    const failed = evaluateReadiness({
      session: READY_SESSION,
      status: READY_STATUS,
      loading: false,
      error: new ApiError(0, 'network', 'connection reset'),
    });
    expect(failed.scope.statusState).toBe('error');
    for (const task of failed.tasks) {
      expect(task.state).toBe('unconfirmed');
      expect(task.warnings[0]).toMatchObject({
        category: 'missing-observation',
        field: 'status (error: network)',
      });
      expect(task.warnings[0]?.detail).toContain('missing observation, not a negative result');
      expect(task.warnings[0]?.detail).not.toContain('connection reset');
    }

    const notIndexed = evaluateReadiness({
      session: READY_SESSION,
      status: undefined,
      loading: false,
      error: new ApiError(409, 'not_indexed', 'index building'),
    });
    expect(notIndexed.tasks[0].warnings[0]?.field).toBe('status (error: not_indexed)');

    const brokenConfig = evaluateReadiness({
      session: READY_SESSION,
      status: undefined,
      loading: false,
      error: new ApiError(
        503,
        'internal',
        "internal: the server's config cannot be read: line 4 bad",
      ),
    });
    expect(brokenConfig.tasks[0].warnings[0]?.detail).toContain('exograph.toml');
  });

  it('treats identity chain, trust, and author conflicts as unconfirmed for all tasks', () => {
    // Delegation-chain switch: session is Alice, status reports Bob with Bob's vaults.
    const chainConflict = evaluateReadiness({
      session: READY_SESSION,
      status: {
        ...READY_STATUS,
        server: {
          ...READY_STATUS.server,
          chain: ['person:bob'],
          vaults: ['person/bob', 'team/ops'],
          write_vaults: ['person/bob', 'team/ops'],
        },
      },
      loading: false,
      error: undefined,
    });
    expect(chainConflict.scope.identityConflict).toContain('person:alice');
    expect(chainConflict.scope.identityConflict).toContain('person:bob');
    expect(chainConflict.tasks.map((t) => t.state)).toEqual([
      'unconfirmed',
      'unconfirmed',
      'unconfirmed',
    ]);
    for (const task of chainConflict.tasks) {
      expect(task.warnings[0]?.field).toBe('server.chain');
      expect(task.scopeFact).not.toContain('team/ops');
      expect(task.scopeFact).toContain('Caller identity conflicts');
    }

    // Empty session chain still catches mismatched actor in status.server.chain.
    const emptyChainConflict = evaluateReadiness({
      session: { ...READY_SESSION, caller: { ...READY_SESSION.caller, chain: [] } },
      status: {
        ...READY_STATUS,
        server: { ...READY_STATUS.server, chain: ['person:bob'] },
      },
      loading: false,
      error: undefined,
    });
    expect(emptyChainConflict.tasks.every((t) => t.state === 'unconfirmed')).toBe(true);

    // Authentication trust change: session credential vs status local.
    const trustConflict = evaluateReadiness({
      session: READY_SESSION,
      status: {
        ...READY_STATUS,
        server: { ...READY_STATUS.server, identity_trust: 'local' },
      },
      loading: false,
      error: undefined,
    });
    expect(trustConflict.scope.identityConflict).toContain('credential');
    expect(trustConflict.scope.identityConflict).toContain('local');
    expect(trustConflict.tasks.every((t) => t.state === 'unconfirmed')).toBe(true);
    expect(trustConflict.tasks[0].warnings[0]?.field).toBe('server.identity_trust');

    // Status author mismatch.
    const authorConflict = evaluateReadiness({
      session: READY_SESSION,
      status: {
        ...READY_STATUS,
        author: {
          id: '1234abcd',
          kind: 'human',
          actor: 'person:bob',
          chain: ['person:bob'],
          owners: {},
          identity_trust: 'credential',
          origin: 'record',
        },
      },
      loading: false,
      error: undefined,
    });
    expect(authorConflict.tasks.every((t) => t.state === 'unconfirmed')).toBe(true);
    expect(authorConflict.tasks[2].warnings[0]?.field).toBe('author');
  });

  it('suppresses definitive negative facts when responses are truncated', () => {
    const truncatedZero: StatusResult = {
      ...READY_STATUS,
      server: { ...READY_STATUS.server, vaults: [], write_vaults: [], cut: true },
      totals: { repos: 0, behind: 0, max_lag_seconds: 0, cut: true },
      repos: [],
      vault: { ...READY_STATUS.vault, notes: 0, cut: true },
    };
    const report = evaluateReadiness({
      session: { ...READY_SESSION, vaults: { read: [], write: [] } },
      status: truncatedZero,
      loading: false,
      error: undefined,
    });
    expect(report.tasks.map((t) => t.state)).toEqual(['unconfirmed', 'unconfirmed', 'unconfirmed']);
    const text = report.tasks.map((t) => `${t.summary} ${t.scopeFact}`).join(' ');
    expect(text).not.toContain('0 readable vaults');
    expect(text).not.toContain('0 configured repositories');
    expect(text).not.toContain('Actual write reach: none');
    expect(text).not.toContain('0 indexed notes');
    expect(taskById(report.tasks, 'read-notes').scopeFact).toContain('unconfirmed');
    expect(taskById(report.tasks, 'check-code-pins').scopeFact).toContain('unconfirmed');
    expect(taskById(report.tasks, 'save-shared-decision').scopeFact).toContain('unconfirmed');
  });

  it.each([
    [
      'session.cut with missing tools',
      { ...READY_SESSION, tools: [], cut: true },
      READY_STATUS,
      ['unconfirmed', 'unconfirmed', 'unconfirmed'],
    ],
    [
      'session.caller.cut',
      { ...READY_SESSION, caller: { ...READY_SESSION.caller, cut: true } },
      READY_STATUS,
      ['unconfirmed', 'unconfirmed', 'unconfirmed'],
    ],
    [
      'status.server.cut with empty vaults',
      READY_SESSION,
      { ...READY_STATUS, server: { ...READY_STATUS.server, vaults: [], cut: true } },
      ['unconfirmed', 'unconfirmed', 'unconfirmed'],
    ],
    [
      'status.totals.cut',
      READY_SESSION,
      { ...READY_STATUS, totals: { ...READY_STATUS.totals, cut: true } },
      ['ready', 'unconfirmed', 'ready'],
    ],
    [
      'repos[].skipped.cut',
      READY_SESSION,
      {
        ...READY_STATUS,
        repos: [
          {
            repo: 'acme/payments',
            ref: 'main',
            indexed: 'a'.repeat(40),
            lag_seconds: 0,
            skipped: { binary: 0, oversize: 0, not_utf8: 0, cut: true },
          },
        ],
      },
      ['ready', 'unconfirmed', 'ready'],
    ],
    [
      'status.vault.skipped.cut',
      READY_SESSION,
      {
        ...READY_STATUS,
        vault: {
          ...READY_STATUS.vault,
          skipped: { ...READY_STATUS.vault.skipped, cut: true },
        },
      },
      ['unconfirmed', 'ready', 'ready'],
    ],
    [
      'status.author.cut',
      READY_SESSION,
      {
        ...READY_STATUS,
        author: {
          id: '1234abcd',
          kind: 'human',
          actor: 'person:alice',
          chain: ['person:alice'],
          owners: {},
          identity_trust: 'credential',
          origin: 'record',
          cut: true,
        },
      },
      ['ready', 'ready', 'unconfirmed'],
    ],
    [
      'session.vaults.cut',
      { ...READY_SESSION, vaults: { ...READY_SESSION.vaults, cut: true } },
      READY_STATUS,
      ['unconfirmed', 'unconfirmed', 'unconfirmed'],
    ],
  ] satisfies [string, Session, StatusResult, string[]][])(
    'handles each truncation flag independently: %s',
    (_, session, status, expectedStates) => {
      const report = evaluateReadiness({
        session,
        status,
        loading: false,
        error: undefined,
      });
      expect(report.tasks.map((t) => t.state)).toEqual([...expectedStates]);
    },
  );

  it('names the exact missing tool in blocked summaries instead of blaming vaults or repos', () => {
    const withoutSearch = evaluateReadiness({
      session: { ...READY_SESSION, tools: TOOLS.filter((t) => t !== 'search') },
      status: READY_STATUS,
      loading: false,
      error: undefined,
    });
    const notes = taskById(withoutSearch.tasks, 'read-notes');
    expect(notes.state).toBe('blocked');
    expect(notes.summary).toContain('search');
    expect(notes.summary).not.toContain('cannot read notes from any vault');

    const withoutLinks = evaluateReadiness({
      session: { ...READY_SESSION, tools: TOOLS.filter((t) => t !== 'links') },
      status: READY_STATUS,
      loading: false,
      error: undefined,
    });
    const pins = taskById(withoutLinks.tasks, 'check-code-pins');
    expect(pins.state).toBe('blocked');
    expect(pins.summary).toContain('links');
    expect(pins.summary).not.toContain('0 repositories');
    expect(pins.summary).not.toContain('no indexed');

    const withoutWrite = evaluateReadiness({
      session: { ...READY_SESSION, tools: TOOLS.filter((t) => t !== 'note_append') },
      status: READY_STATUS,
      loading: false,
      error: undefined,
    });
    const save = taskById(withoutWrite.tasks, 'save-shared-decision');
    expect(save.state).toBe('blocked');
    expect(save.summary).toContain('note_append');
    expect(save.summary).not.toContain('any team or org vault');
  });

  it('flags session-vs-status vault drift and code-only callers cleanly', () => {
    const codeOnlySession: Session = {
      ...READY_SESSION,
      vaults: { read: [], write: [] },
    };
    const codeOnlyStatus: StatusResult = {
      ...READY_STATUS,
      server: { ...READY_STATUS.server, vaults: [], write_vaults: [] },
    };
    const codeOnly = evaluateReadiness({
      session: codeOnlySession,
      status: codeOnlyStatus,
      loading: false,
      error: undefined,
    });
    expect(taskById(codeOnly.tasks, 'read-notes').state).toBe('blocked');
    expect(taskById(codeOnly.tasks, 'save-shared-decision').state).toBe('blocked');
    expect(taskById(codeOnly.tasks, 'check-code-pins').state).toBe('caveats');
    expect(taskById(codeOnly.tasks, 'check-code-pins').warnings[0]?.field).toBe('server.vaults');

    const drifted = evaluateReadiness({
      session: READY_SESSION,
      status: {
        ...READY_STATUS,
        server: {
          ...READY_STATUS.server,
          vaults: ['person/alice'],
          write_vaults: ['person/alice', 'team/platform'],
        },
      },
      loading: false,
      error: undefined,
    });
    expect(taskById(drifted.tasks, 'read-notes').state).toBe('caveats');
    expect(taskById(drifted.tasks, 'read-notes').warnings[0]?.field).toBe('server.vaults');
    expect(taskById(drifted.tasks, 'save-shared-decision').state).toBe('caveats');
    expect(taskById(drifted.tasks, 'save-shared-decision').warnings[0]?.field).toBe(
      'server.write_vaults',
    );
  });

  it.each(['chain', 'identity_trust', 'empty'])(
    'withholds readiness without live identity (%s)',
    (field) => {
      const server = { ...READY_STATUS.server };
      if (field === 'chain') delete server.chain;
      if (field === 'empty') server.chain = [];
      if (field === 'identity_trust') delete server.identity_trust;
      const report = evaluateReadiness({
        session: READY_SESSION,
        status: { ...READY_STATUS, server },
        loading: false,
        error: undefined,
      });
      for (const task of report.tasks) {
        expect(task.state).toBe('unconfirmed');
        expect(task.warnings[0]?.category).toBe('missing-observation');
        expect(task.warnings[0]?.field).toBe(
          field === 'identity_trust' ? 'server.identity_trust' : 'server.chain',
        );
      }
    },
  );

  it('flags binary-only skips without marking notes or write access stale', () => {
    const status = {
      ...READY_STATUS,
      repos: READY_STATUS.repos.map((r) => ({
        ...r,
        skipped: { binary: 5, oversize: 0, not_utf8: 0 },
      })),
    };
    const report = evaluateReadiness({
      session: READY_SESSION,
      status,
      loading: false,
      error: undefined,
    });
    expect(report.tasks.map((t) => t.state)).toEqual(['ready', 'caveats', 'ready']);
    expect(report.tasks[1].warnings[0]?.detail).toContain('binary');
  });

  it('requires repository rows before claiming code pins are current', () => {
    const report = evaluateReadiness({
      session: READY_SESSION,
      status: { ...READY_STATUS, repos: [] },
      loading: false,
      error: undefined,
    });
    expect(report.tasks[1].state).toBe('unconfirmed');
    expect(report.tasks[1].warnings[0]?.field).toBe('repos');
  });

  it('tracks initial loading vs in-flight refresh', () => {
    const initial = evaluateReadiness({
      session: READY_SESSION,
      status: undefined,
      loading: true,
      error: undefined,
    });
    expect(initial.scope.statusState).toBe('loading');
    expect(initial.scope.refreshing).toBe(false);
    expect(initial.tasks.every((t) => t.state === 'unconfirmed')).toBe(true);

    const refreshing = evaluateReadiness({
      session: READY_SESSION,
      status: READY_STATUS,
      loading: true,
      error: undefined,
    });
    expect(refreshing.scope.statusState).toBe('ready');
    expect(refreshing.scope.refreshing).toBe(true);
  });
});
