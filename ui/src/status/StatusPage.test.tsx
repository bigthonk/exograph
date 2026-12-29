import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { describe, expect, it } from 'vitest';

import { ApiError, type ApiClient } from '../api/client';
import type { RepoStatus, Session, StatusResult } from '../api/generated';
import { ROUTES } from '../app/router';
import { publishMemoryChange } from '../live/changes';
import '../test/views';
import { SessionProvider } from '../app/session';
import { SESSION, STATUS, fakeClient } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';

const WHY =
  'git: git ls-remote failed (exit status: 128): authentication failed (check Git credentials)';
const SINCE = '2026-12-23T19:04:11Z';

/** The Status page over `client`. */
function show(client: ApiClient) {
  const router = createMemoryRouter(ROUTES, { initialEntries: ['/status'] });
  render(
    <ThemeProvider>
      <SessionProvider client={client}>
        <RouterProvider router={router} />
      </SessionProvider>
    </ThemeProvider>,
  );
}

/**
 * The rows of the Repositories table for a `status` that lists `repos`, each under its
 * repository and ref (`acme/pay main`): two repositories may track a ref of one name.
 * The page keeps the order the server sent.
 */
async function rows(repos: RepoStatus[]): Promise<Map<string, HTMLElement>> {
  const status = { ...STATUS, totals: { ...STATUS.totals, repos: repos.length }, repos };
  show(fakeClient({ status }));
  const table = await screen.findByRole('table');
  const shown = within(table).getAllByRole('row').slice(1);
  expect(shown).toHaveLength(repos.length);
  const found = new Map<string, HTMLElement>();
  repos.forEach((repo, at) => {
    const row = shown[at];
    if (!row) throw new Error('no row');
    const cells = within(row).getAllByRole('cell');
    expect(within(row).getByText(repo.repo)).toBeInTheDocument();
    expect(cells[1]).toHaveTextContent(repo.ref);
    expect(cells[1]?.textContent).toBe(repo.ref);
    found.set(`${repo.repo} ${repo.ref}`, row);
  });
  expect(found.size).toBe(repos.length);
  return found;
}

/** The Freshness cell of a row. */
function freshness(row: HTMLElement | undefined): HTMLElement {
  const cell = row ? within(row).getAllByRole('cell')[3] : undefined;
  if (!cell) throw new Error('no Freshness cell');
  return cell;
}

describe('the Repositories table of the Status page', () => {
  it('tells a remote nobody has asked from one that is current or behind', async () => {
    const found = await rows([
      { repo: 'acme/new', ref: 'HEAD', lag_seconds: null },
      { repo: 'acme/pay', ref: 'main', indexed: 'a'.repeat(40), lag_seconds: 0 },
      { repo: 'acme/web', ref: 'trunk', indexed: 'b'.repeat(40), lag_seconds: 1500 },
    ]);
    expect(freshness(found.get('acme/new HEAD'))).toHaveTextContent(/^not checked yet$/);
    expect(freshness(found.get('acme/pay main'))).toHaveTextContent(/^up to date$/);
    expect(freshness(found.get('acme/web trunk'))).toHaveTextContent(/^25 min behind$/);
    for (const row of found.values()) {
      expect(freshness(row)).toHaveClass('text-fg-muted');
      expect(freshness(row)).not.toHaveClass('text-warning');
      expect(within(row).queryByText(/Failing since/)).not.toBeInTheDocument();
    }
  });

  it('says that the sync of a repository that never answered fails, why, and since when', async () => {
    const found = await rows([
      {
        repo: 'github.com/acme/no-such-repo',
        ref: 'HEAD',
        lag_seconds: null,
        sync_error: { message: WHY, since: SINCE },
      },
      // Another repository that tracks a ref of the same name, and works.
      { repo: 'acme/pay', ref: 'HEAD', indexed: 'a'.repeat(40), lag_seconds: 0 },
    ]);
    const failing = found.get('github.com/acme/no-such-repo HEAD');
    if (!failing) throw new Error('no row');
    // In words, and in the warning colour; never "not checked yet".
    expect(freshness(failing)).toHaveTextContent(/^sync failing$/);
    expect(freshness(failing)).toHaveClass('text-warning');
    // Two words that stay on one line in the narrow column.
    expect(freshness(failing)).toHaveClass('whitespace-nowrap');
    expect(failing).not.toHaveTextContent('not checked yet');
    expect(within(failing).getByText(WHY)).toBeInTheDocument();
    const since = within(failing).getByText(new Date(SINCE).toLocaleString());
    expect(since.tagName).toBe('TIME');
    expect(since).toHaveAttribute('datetime', SINCE);
    expect(since.parentElement).toHaveTextContent(/^Failing since /);
    // The row under it is as it was.
    const working = found.get('acme/pay HEAD');
    expect(freshness(working)).toHaveTextContent(/^up to date$/);
    expect(freshness(working)).toHaveClass('text-fg-muted');
    expect(working).not.toHaveTextContent('Failing since');
    expect(screen.getAllByText(/Failing since/)).toHaveLength(1);
  });

  it('says so for an indexed repository too, once for all of its refs', async () => {
    const error = { message: 'git: HTTP 503: unavailable', since: SINCE };
    const found = await rows([
      {
        repo: 'acme/pay',
        ref: 'main',
        indexed: 'a'.repeat(40),
        lag_seconds: 1500,
        sync_error: error,
      },
      {
        repo: 'acme/pay',
        ref: 'dev',
        indexed: 'b'.repeat(40),
        lag_seconds: 1500,
        sync_error: error,
      },
      { repo: 'acme/pay', ref: 'later', lag_seconds: null, sync_error: error },
      {
        repo: 'acme/web',
        ref: 'trunk',
        lag_seconds: null,
        sync_error: { ...error, message: 'other' },
      },
    ]);
    for (const row of ['acme/pay main', 'acme/pay dev', 'acme/pay later', 'acme/web trunk']) {
      // Not "25 min behind": a repository that fails says so, whatever its lag is.
      expect(freshness(found.get(row))).toHaveTextContent(/^sync failing$/);
      expect(freshness(found.get(row))).toHaveClass('text-warning');
    }
    expect(screen.getAllByText('git: HTTP 503: unavailable')).toHaveLength(1);
    const first = found.get('acme/pay main');
    if (!first) throw new Error('no row');
    expect(within(first).getByText('git: HTTP 503: unavailable')).toBeInTheDocument();
    // The next repository says its own.
    const other = found.get('acme/web trunk');
    if (!other) throw new Error('no row');
    expect(within(other).getByText('other')).toBeInTheDocument();
    expect(screen.getAllByText(/Failing since/)).toHaveLength(2);
  });

  it('shows a failure with no words, and a time it cannot read as it came', async () => {
    const found = await rows([
      {
        repo: 'acme/pay',
        ref: 'main',
        lag_seconds: null,
        sync_error: { message: '', since: 'soon' },
      },
    ]);
    const row = found.get('acme/pay main');
    if (!row) throw new Error('no row');
    expect(freshness(row)).toHaveTextContent(/^sync failing$/);
    const since = within(row).getByText('soon');
    expect(since).toHaveAttribute('datetime', 'soon');
    const said = since.parentElement?.parentElement;
    expect(said).toHaveTextContent(/^Failing since soon$/);
    expect(said?.querySelectorAll('p')).toHaveLength(1);
  });
});

/** A `status` whose vaults left these entries out. */
function skipping(skipped: { oversize: number; unreadable: number }): StatusResult {
  return { ...STATUS, vault: { ...STATUS.vault, skipped } };
}

/** The Notes card, once its counts are there. */
async function notesCard(): Promise<HTMLElement> {
  const card = (await screen.findByRole('heading', { level: 2, name: 'Notes' })).closest('section');
  if (!card) throw new Error('no Notes card');
  return card;
}

/** The number under a label of the Notes card. */
function stat(card: HTMLElement, label: string): Element {
  const value = within(card).getByText(label, { selector: 'dt' }).nextElementSibling;
  if (!value) throw new Error(`no number for ${label}`);
  return value;
}

/** The reasons the Notes card gives, as a person reads them. */
const reasons = (card: HTMLElement) =>
  within(card)
    .queryAllByRole('listitem')
    .map((item) => item.textContent);

const LEAD = 'Search and the Atlas do not show what is left out:';
const SKIPPED =
  'could not be indexed. Exograph skips symbolic links, even broken ones. Copy the actual notes or folders into sources/ in the vault. Also check for unreadable notes, folders or write log files and for names with a backslash or invalid UTF-8. A folder counts once, whatever it holds.';

describe('the Notes card of the Status page', () => {
  it('keeps its other numbers, and says nothing of reasons when nothing is left out', async () => {
    show(fakeClient({ status: STATUS }));
    const card = await notesCard();
    const numbers = within(card)
      .getAllByRole('term')
      .map((term) => [term.textContent, term.nextElementSibling?.textContent]);
    expect(numbers).toEqual([
      ['Notes', '7'],
      ['Lines', '120'],
      ['Defects', '0'],
      ['Drifted anchors', '1'],
      ['Rejected authors', '0'],
      ['Left out', '0'],
    ]);
    expect(stat(card, 'Left out')).toHaveClass('text-fg');
    expect(stat(card, 'Left out')).not.toHaveClass('text-warning');
    expect(within(card).queryByText(LEAD)).not.toBeInTheDocument();
    expect(reasons(card)).toEqual([]);
  });

  it.each([
    {
      what: 'one note over the size limit',
      skipped: { oversize: 1, unreadable: 0 },
      sum: 1,
      said: ['1 note is larger than 8 MiB, the most the server reads.'],
    },
    {
      what: 'one entry the server could not read',
      skipped: { oversize: 0, unreadable: 1 },
      sum: 1,
      said: [`1 entry ${SKIPPED}`],
    },
    {
      what: 'both, as the issue has them',
      skipped: { oversize: 1, unreadable: 2 },
      sum: 3,
      said: ['1 note is larger than 8 MiB, the most the server reads.', `2 entries ${SKIPPED}`],
    },
    {
      what: 'thousands of each',
      skipped: { oversize: 1200, unreadable: 3400 },
      sum: 4600,
      said: [
        `${(1200).toLocaleString()} notes are larger than 8 MiB, the most the server reads.`,
        `${(3400).toLocaleString()} entries ${SKIPPED}`,
      ],
    },
  ])('says how many entries are left out, and why: $what', async ({ skipped, sum, said }) => {
    show(fakeClient({ status: skipping(skipped) }));
    const card = await notesCard();
    expect(stat(card, 'Left out').textContent).toBe(sum.toLocaleString());
    expect(stat(card, 'Left out')).toHaveClass('text-warning');
    expect(within(card).getByText(LEAD)).toBeInTheDocument();
    expect(reasons(card)).toEqual(said);
    // The other numbers do not take them in.
    expect(stat(card, 'Notes').textContent).toBe('7');
    expect(stat(card, 'Defects').textContent).toBe('0');
  });

  it('keeps Refresh in reach of the keyboard while the status loads, and asks once', async () => {
    let answer: (status: StatusResult) => void = () => undefined;
    const client = fakeClient({});
    const asked: string[] = [];
    client.call = (tool: string) => {
      asked.push(tool);
      return new Promise((resolve) => {
        answer = resolve as typeof answer;
      });
    };
    show(client);
    // The page's one control: with it out of reach, Tab from the skip link leaves the page.
    const refresh = await screen.findByRole('button', { name: 'Refresh' });
    const ofStatus = () => asked.filter((tool) => tool === 'status').length;
    expect(ofStatus()).toBe(1);
    expect(refresh).toBeEnabled();
    expect(refresh).toHaveAttribute('aria-disabled', 'true');
    // From where the skip link leads.
    const main = screen.getByRole('main');
    main.focus();
    expect(main).toHaveFocus();
    await userEvent.tab();
    expect(refresh).toHaveFocus();
    await userEvent.keyboard('{Enter}');
    expect(ofStatus()).toBe(1);
    act(() => {
      answer(STATUS);
    });
    await notesCard();
    expect(refresh).not.toHaveAttribute('aria-disabled');
    // A press while it can answer keeps the focus where the reader has it.
    await userEvent.keyboard('{Enter}');
    expect(ofStatus()).toBe(2);
    expect(refresh).toHaveFocus();
  });

  it('follows the counts when they are read again', async () => {
    const answers: Record<string, unknown> = { status: skipping({ oversize: 1, unreadable: 0 }) };
    show(fakeClient(answers));
    expect(reasons(await notesCard())).toHaveLength(1);
    answers['status'] = STATUS;
    await userEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(async () => {
      expect(stat(await notesCard(), 'Left out').textContent).toBe('0');
    });
    expect(reasons(await notesCard())).toEqual([]);
  });
});

describe('the Status page of a memory without a repository', () => {
  const EMPTY = { ...STATUS, totals: { ...STATUS.totals, repos: 0 }, repos: [] };

  it('names the command that adds one, and never the table to write by hand', async () => {
    show(fakeClient({ status: EMPTY }));
    const hint = await screen.findByText(/No repository is configured/);
    expect(hint).toHaveTextContent(
      'To add one, run exograph repo add . inside it, or give the command a clone URL in place of the dot. If this memory is not in the default folder, add --root and its folder.',
    );
    expect(hint).not.toHaveTextContent('[[repo]]');
  });

  it('says on a hosted server who can add one', async () => {
    show(fakeClient({ status: EMPTY }, { ...SESSION, mode: 'hosted' }));
    const hint = await screen.findByText(/No repository is configured/);
    expect(hint).toHaveTextContent(
      'Whoever runs this server can add one there with exograph repo add and a clone URL.',
    );
    expect(hint).not.toHaveTextContent('inside it');
  });
});

describe('the Readiness summary on the Status page', () => {
  const TEAM_SESSION: Session = {
    ...SESSION,
    mode: 'hosted',
    caller: { actor: 'person:alice', chain: ['person:alice'], identity_trust: 'credential' },
    vaults: {
      read: ['person/alice', 'team/platform', 'org'],
      write: ['person/alice', 'team/platform', 'org'],
    },
  };

  const HEALTHY_TEAM_STATUS: StatusResult = {
    ...STATUS,
    server: {
      ...STATUS.server,
      schema: 2,
      role: 'indexer',
      chain: ['person:alice'],
      identity_trust: 'credential',
      vaults: ['person/alice', 'team/platform', 'org'],
      write_vaults: ['person/alice', 'team/platform', 'org'],
    },
    totals: { repos: 1, behind: 0, max_lag_seconds: 0 },
    repos: [
      {
        repo: 'acme/api',
        ref: 'main',
        indexed: 'a'.repeat(40),
        lag_seconds: 0,
        skipped: { binary: 0, oversize: 0, not_utf8: 0 },
      },
    ],
    vault: {
      notes: 8,
      lines: 90,
      defects: 0,
      drifted: 0,
      rejected_authors: 0,
      skipped: { oversize: 0, unreadable: 0 },
    },
  };

  async function readinessCard(): Promise<HTMLElement> {
    // The readiness heading appears before the first detailed status has arrived.
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Refresh' })).not.toHaveAttribute('aria-disabled'),
    );
    const heading = await screen.findByRole('heading', {
      level: 2,
      name: 'Readiness for this connection',
    });
    const card = heading.closest('section');
    if (!card) throw new Error('no Readiness card');
    return card;
  }

  function taskPanel(card: HTMLElement, name: string): HTMLElement {
    return within(card).getByRole('article', { name });
  }

  /** The verdict of a task, beside its heading. */
  function badge(panel: HTMLElement): HTMLElement {
    const found = within(panel).getByRole('heading', { level: 3 }).nextElementSibling;
    if (!(found instanceof HTMLElement)) throw new Error('no verdict');
    return found;
  }

  it('scopes all three tasks to this connection with no global healthy badge', async () => {
    show(fakeClient({ status: HEALTHY_TEAM_STATUS }, TEAM_SESSION));
    const card = await readinessCard();
    expect(card).toHaveTextContent('Observed on this connection as person:alice');
    expect(card).toHaveTextContent('Another assistant can use a different credential');
    expect(within(card).queryByText(/all healthy|server healthy/i)).not.toBeInTheDocument();

    for (const name of ['Reading notes', 'Checking code pins', 'Saving a shared decision']) {
      expect(taskPanel(card, name)).toHaveTextContent('Ready on this connection');
    }
    expect(within(card).getByRole('link', { name: 'Open Setup' })).toHaveAttribute(
      'href',
      '/setup',
    );
  });

  it('exercises no repos: code pins are not set up while notes and shared writes stay ready', async () => {
    const noRepos: StatusResult = {
      ...HEALTHY_TEAM_STATUS,
      totals: { repos: 0, behind: 0, max_lag_seconds: 0 },
      repos: [],
    };
    show(fakeClient({ status: noRepos }, TEAM_SESSION));
    const card = await readinessCard();
    expect(taskPanel(card, 'Reading notes')).toHaveTextContent('Ready on this connection');
    expect(taskPanel(card, 'Saving a shared decision')).toHaveTextContent(
      'Ready on this connection',
    );
    const pins = taskPanel(card, 'Checking code pins');
    expect(badge(pins)).toHaveTextContent(/^Not set up$/);
    expect(badge(pins)).toHaveClass('bg-surface-2', 'text-fg-muted');
    expect(pins).not.toHaveTextContent('Blocked');
    expect(pins).toHaveTextContent('Optional');
    expect(pins).toHaveTextContent('totals.repos');
    expect(pins).toHaveTextContent(
      'Next step: To use code pins, ask whoever runs this server to add a repository. Repositories',
    );
    const link = within(pins).getByRole('link', { name: 'Repositories' });
    expect(link).toHaveAttribute('href', '#status-repositories');
    // The card it leads to says who can add one, and how.
    expect(document.getElementById('status-repositories')).toHaveTextContent(
      'No repository is configured. Whoever runs this server can add one there with exograph repo add',
    );
  });

  it('keeps no repos blocked when a note in reach has a code pin', async () => {
    const pinned: StatusResult = {
      ...HEALTHY_TEAM_STATUS,
      totals: { repos: 0, behind: 0, max_lag_seconds: 0 },
      repos: [],
      vault: { ...HEALTHY_TEAM_STATUS.vault, drifted: 1 },
    };
    show(fakeClient({ status: pinned }, TEAM_SESSION));
    const pins = taskPanel(await readinessCard(), 'Checking code pins');
    expect(badge(pins)).toHaveTextContent(/^Blocked on this connection$/);
    expect(badge(pins)).toHaveClass('bg-danger-soft', 'text-danger');
    expect(pins).toHaveTextContent('Not configured');
    expect(pins).toHaveTextContent(
      '1 code anchor in readable vaults cannot be resolved, because no repository is configured to check it against.',
    );
    expect(pins).not.toHaveTextContent(/changed|moved/);
    expect(pins).toHaveTextContent('Next check:');
    expect(pins).not.toHaveTextContent('Next step:');
  });

  it('opens on a new personal memory without a fault: no notes yet, the rest not set up', async () => {
    // What `exograph init` makes for one person (issue 1489).
    const vaults = [
      'agent/claude-code',
      'agent/claude-desktop',
      'agent/codex',
      'agent/cursor',
      'org',
      'person/dana',
    ];
    const session: Session = {
      ...SESSION,
      caller: { actor: 'person:dana', chain: ['person:dana'], identity_trust: 'local' },
      vaults: { read: vaults, write: ['person/dana', 'org'] },
    };
    const made: StatusResult = {
      ...HEALTHY_TEAM_STATUS,
      server: {
        ...HEALTHY_TEAM_STATUS.server,
        principal: 'dana',
        chain: ['person:dana'],
        identity_trust: 'local',
        vaults,
        write_vaults: ['person/dana', 'org'],
      },
      totals: { repos: 0, behind: 0, max_lag_seconds: 0 },
      repos: [],
      vault: { ...HEALTHY_TEAM_STATUS.vault, notes: 0, lines: 0 },
    };
    show(fakeClient({ status: made }, session));
    const card = await readinessCard();
    const notes = taskPanel(card, 'Reading notes');
    const pins = taskPanel(card, 'Checking code pins');
    const save = taskPanel(card, 'Saving a shared decision');
    expect(badge(notes)).toHaveTextContent(/^No notes yet$/);
    expect(badge(pins)).toHaveTextContent(/^Not set up$/);
    expect(badge(save)).toHaveTextContent(/^Not set up$/);
    for (const panel of [notes, pins, save]) {
      expect(badge(panel)).toHaveClass('bg-surface-2', 'text-fg-muted');
      expect(panel).toHaveTextContent('Next step:');
      expect(panel).not.toHaveTextContent('Next check:');
    }
    expect(card).not.toHaveTextContent(/Blocked|caveats|Unconfirmed|Ready on this connection/);
    expect(card.querySelector('.text-danger, .text-warning')).toBeNull();

    expect(notes).toHaveTextContent('New memory');
    expect(notes).toHaveTextContent(
      'Next step: Ask an assistant to save a first note: the Atlas has a prompt to copy. If one was saved just now, choose Refresh. Atlas',
    );
    expect(within(notes).getByRole('link', { name: 'Atlas' })).toHaveAttribute('href', '/atlas');
    expect(pins).toHaveTextContent(
      'Next step: To use code pins, add a repository with the command under Repositories. Repositories',
    );
    expect(document.getElementById('status-repositories')).toHaveTextContent(
      'No repository is configured. To add one, run exograph repo add . inside it',
    );
    expect(save).toHaveTextContent('It can save a shared decision to org.');
    expect(save).toHaveTextContent('Writable shared vault: org only (no team/* vault)');
    expect(within(save).getByRole('link', { name: 'Vaults you write to' })).toHaveAttribute(
      'href',
      '#status-write-vaults',
    );
  });

  it('says ready for the notes once a new memory has some, with the optional parts as they were', async () => {
    const vaults = ['org', 'person/dana'];
    const session: Session = {
      ...SESSION,
      caller: { actor: 'person:dana', chain: ['person:dana'], identity_trust: 'local' },
      vaults: { read: vaults, write: ['person/dana', 'org'] },
    };
    const withNotes: StatusResult = {
      ...HEALTHY_TEAM_STATUS,
      server: {
        ...HEALTHY_TEAM_STATUS.server,
        chain: ['person:dana'],
        identity_trust: 'local',
        vaults,
        write_vaults: ['person/dana', 'org'],
      },
      totals: { repos: 0, behind: 0, max_lag_seconds: 0 },
      repos: [],
      vault: { ...HEALTHY_TEAM_STATUS.vault, notes: 5, lines: 40 },
    };
    show(fakeClient({ status: withNotes }, session));
    const card = await readinessCard();
    expect(badge(taskPanel(card, 'Reading notes'))).toHaveTextContent(/^Ready on this connection$/);
    expect(badge(taskPanel(card, 'Checking code pins'))).toHaveTextContent(/^Not set up$/);
    expect(badge(taskPanel(card, 'Saving a shared decision'))).toHaveTextContent(/^Not set up$/);
    expect(card).not.toHaveTextContent(/Blocked|caveats/);
  });

  it('exercises fresh notes with lagging code separately', async () => {
    const lagging: StatusResult = {
      ...HEALTHY_TEAM_STATUS,
      totals: { repos: 1, behind: 1, max_lag_seconds: 1500 },
      repos: [{ repo: 'acme/api', ref: 'main', indexed: 'a'.repeat(40), lag_seconds: 1500 }],
    };
    show(fakeClient({ status: lagging }, TEAM_SESSION));
    const card = await readinessCard();
    expect(taskPanel(card, 'Reading notes')).toHaveTextContent('Ready on this connection');
    const pins = taskPanel(card, 'Checking code pins');
    expect(pins).toHaveTextContent('Ready with caveats');
    expect(pins).toHaveTextContent('Stale data');
    expect(pins).toHaveTextContent('totals.behind, totals.max_lag_seconds');
    expect(pins).toHaveTextContent('25 min');
    expect(taskPanel(card, 'Saving a shared decision')).toHaveTextContent(
      'Ready on this connection',
    );
  });

  it('exercises unreadable records and preserves the phrase diagnostic from #927', async () => {
    const unreadable: StatusResult = {
      ...HEALTHY_TEAM_STATUS,
      vault: { ...HEALTHY_TEAM_STATUS.vault, skipped: { oversize: 0, unreadable: 2 } },
    };
    show(fakeClient({ status: unreadable }, TEAM_SESSION));
    const card = await readinessCard();
    const notes = taskPanel(card, 'Reading notes');
    expect(notes).toHaveTextContent('Ready with caveats');
    expect(notes).toHaveTextContent('Missing observation');
    expect(notes).toHaveTextContent('vault.skipped.unreadable');
    expect(notes).toHaveTextContent('vault owner');
    expect(notes).not.toHaveTextContent('on disk');
    expect(within(notes).getByRole('link', { name: 'Notes' })).toHaveAttribute(
      'href',
      '#status-notes',
    );
    expect(within(notes).getByRole('link', { name: 'Phrase check' })).toHaveAttribute(
      'href',
      '#status-phrase-check',
    );
    expect(document.getElementById('status-phrase-check')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Check phrase' })).toBeInTheDocument();
  });

  it('exercises no writable team vault for personal-only and org-only write reach', async () => {
    const personalSession: Session = {
      ...TEAM_SESSION,
      vaults: { read: ['person/alice', 'team/platform'], write: ['person/alice'] },
    };
    const personalStatus: StatusResult = {
      ...HEALTHY_TEAM_STATUS,
      server: {
        ...HEALTHY_TEAM_STATUS.server,
        vaults: ['person/alice', 'team/platform'],
        write_vaults: ['person/alice'],
      },
    };
    show(fakeClient({ status: personalStatus }, personalSession));
    const card = await readinessCard();
    const save = taskPanel(card, 'Saving a shared decision');
    expect(save).toHaveTextContent('Blocked on this connection');
    expect(save).toHaveTextContent('Write reach');
    expect(save).toHaveTextContent('server.write_vaults');
    expect(save).toHaveTextContent('Actual write reach: person/alice');
    expect(within(save).getByRole('link', { name: 'Vaults you write to' })).toHaveAttribute(
      'href',
      '#status-write-vaults',
    );
  });

  it('exercises org-only shared write reach (no writable team vault)', async () => {
    const orgOnlySession: Session = {
      ...TEAM_SESSION,
      vaults: { read: ['person/alice', 'org'], write: ['person/alice', 'org'] },
    };
    const orgOnlyStatus: StatusResult = {
      ...HEALTHY_TEAM_STATUS,
      server: {
        ...HEALTHY_TEAM_STATUS.server,
        vaults: ['person/alice', 'org'],
        write_vaults: ['person/alice', 'org'],
      },
    };
    show(fakeClient({ status: orgOnlyStatus }, orgOnlySession));
    const card = await readinessCard();
    const save = taskPanel(card, 'Saving a shared decision');
    expect(badge(save)).toHaveTextContent(/^Not set up$/);
    expect(save).toHaveTextContent('No team vault is in this connection’s reach.');
    expect(save).toHaveTextContent('org only (no team/* vault)');
    expect(within(save).getByRole('link', { name: 'Setup' })).toHaveAttribute('href', '/setup');
  });

  it('keeps org-only write reach a caveat beside a team vault that is read-only', async () => {
    const vaults = ['person/alice', 'team/platform', 'org'];
    const session: Session = {
      ...TEAM_SESSION,
      vaults: { read: vaults, write: ['person/alice', 'org'] },
    };
    const status: StatusResult = {
      ...HEALTHY_TEAM_STATUS,
      server: { ...HEALTHY_TEAM_STATUS.server, vaults, write_vaults: ['person/alice', 'org'] },
    };
    show(fakeClient({ status }, session));
    const save = taskPanel(await readinessCard(), 'Saving a shared decision');
    expect(badge(save)).toHaveTextContent(/^Ready with caveats$/);
    expect(badge(save)).toHaveClass('bg-warning-soft', 'text-warning');
    expect(save).toHaveTextContent('No writable team vault');
    expect(save).toHaveTextContent('Readable team vaults (team/platform) are read-only here.');
  });

  it('identifies unavailable skip counts in the linked repository row', async () => {
    show(
      fakeClient(
        {
          status: {
            ...HEALTHY_TEAM_STATUS,
            repos: [{ repo: 'acme/api', ref: 'main', indexed: 'b'.repeat(40), lag_seconds: 0 }],
          },
        },
        TEAM_SESSION,
      ),
    );
    const pins = taskPanel(await readinessCard(), 'Checking code pins');
    expect(pins).toHaveTextContent('repos[].skipped');
    expect(document.getElementById('status-repositories')).toHaveTextContent(
      'Skip counts unavailable',
    );
  });

  it('links warnings to the current write reach, skipped code and failed commit counts', async () => {
    const status: StatusResult = {
      ...HEALTHY_TEAM_STATUS,
      server: { ...HEALTHY_TEAM_STATUS.server, write_vaults: [] },
      totals: { repos: 1, behind: 1, max_lag_seconds: 15 },
      repos: [
        {
          repo: 'acme/api',
          ref: 'main',
          indexed: 'b'.repeat(40),
          lag_seconds: 15,
          skipped: { binary: 5, oversize: 1, not_utf8: 2 },
        },
      ],
      vault: { ...HEALTHY_TEAM_STATUS.vault, failed_commits: 2 },
    };
    show(fakeClient({ status }, TEAM_SESSION));
    const card = await readinessCard();
    const destination = (name: string) => {
      const [link] = within(card).getAllByRole('link', { name });
      return document.querySelector(link?.getAttribute('href') ?? 'missing');
    };
    expect(destination('Vaults you write to')).toHaveTextContent('None: this caller cannot write.');
    expect(destination('Vaults you write to')).toHaveTextContent(/sign-in session.*team\/platform/);
    expect(destination('Repositories')).toHaveTextContent('5 binary, 1 oversize, 2 non-UTF-8');
    expect(destination('Repositories')).toHaveTextContent('15 s behind');
    expect(destination('Notes')).toHaveTextContent('2 consecutive vault commit ticks failed');
  });

  it('removes revoked vaults from the phrase check when live access changes', async () => {
    const answers = { status: HEALTHY_TEAM_STATUS };
    show(fakeClient(answers, TEAM_SESSION));
    await readinessCard();
    expect(screen.getByRole('option', { name: 'team/platform' })).toBeInTheDocument();
    answers.status = {
      ...HEALTHY_TEAM_STATUS,
      server: { ...HEALTHY_TEAM_STATUS.server, vaults: ['org'] },
    };
    await userEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() =>
      expect(screen.queryByRole('option', { name: 'team/platform' })).not.toBeInTheDocument(),
    );
    expect(screen.getByRole('option', { name: 'org' })).toBeInTheDocument();
  });

  it.each(['failed', 'cut'])('does not restore revoked vaults after a %s refresh', async (kind) => {
    const limited = {
      ...HEALTHY_TEAM_STATUS,
      server: { ...HEALTHY_TEAM_STATUS.server, vaults: ['org'] },
    };
    const client = fakeClient({}, TEAM_SESSION);
    let count = 0;
    client.call = () => {
      count++;
      if (count === 1) return Promise.resolve(limited as never);
      return kind === 'failed'
        ? Promise.reject(new ApiError(0, 'network', 'offline'))
        : Promise.resolve({ ...HEALTHY_TEAM_STATUS, cut: true } as never);
    };
    show(client);
    const card = await readinessCard();
    expect(screen.getByRole('option', { name: 'org' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(within(card).getAllByText('Unconfirmed')).toHaveLength(3));
    expect(screen.queryByRole('option', { name: 'team/platform' })).toBeNull();
  });

  it('separates the sign-in caller from missing live identity', async () => {
    show(fakeClient({ status: { ...HEALTHY_TEAM_STATUS, server: STATUS.server } }, TEAM_SESSION));
    const card = await readinessCard();
    expect(within(card).getAllByText('Unconfirmed')).toHaveLength(3);
    expect(card).not.toHaveTextContent('Observed on this connection as');
    expect(document.getElementById('status-you')).toHaveTextContent('server.chain');
  });

  it('does not claim that a cut repository row is current', async () => {
    show(
      fakeClient(
        {
          status: {
            ...HEALTHY_TEAM_STATUS,
            repos: [{ ...HEALTHY_TEAM_STATUS.repos[0], cut: true }],
          },
        },
        TEAM_SESSION,
      ),
    );
    expect(taskPanel(await readinessCard(), 'Checking code pins')).toHaveTextContent('Unconfirmed');
    expect(document.getElementById('status-repositories')).not.toHaveTextContent('up to date');
    expect(document.getElementById('status-repositories')).toHaveTextContent('incomplete');
  });

  it('does not present another caller’s write permissions or attribute their counts to this session', async () => {
    const status = {
      ...HEALTHY_TEAM_STATUS,
      server: { ...HEALTHY_TEAM_STATUS.server, chain: ['person:bob'], write_vaults: ['team/ops'] },
    };
    show(fakeClient({ status }, TEAM_SESSION));
    const card = await readinessCard();
    expect(within(card).getAllByText('Unconfirmed')).toHaveLength(3);
    expect(card).not.toHaveTextContent('Observed on this connection as person:alice');
    expect(document.getElementById('status-you')).toHaveTextContent('person:bob');
    expect(document.getElementById('status-write-vaults')).toHaveTextContent(/unconfirmed/i);
    expect(screen.queryByText(/team\/ops/)).not.toBeInTheDocument();
    expect(document.getElementById('status-notes')).toBeNull();
  });

  it('does not turn a cut response into absence even at the linked destinations', async () => {
    const status = {
      ...HEALTHY_TEAM_STATUS,
      cut: true,
      server: { ...HEALTHY_TEAM_STATUS.server, vaults: [], write_vaults: [] },
      totals: { repos: 0, behind: 0, max_lag_seconds: 0 },
      repos: [],
    };
    show(fakeClient({ status }, { ...TEAM_SESSION, vaults: { read: [], write: [] } }));
    expect(within(await readinessCard()).getAllByText('Unconfirmed')).toHaveLength(3);
    expect(document.getElementById('status-server')).toHaveTextContent('status.cut');
    expect(document.getElementById('status-notes')?.querySelector('dd')).toBeNull();
    expect(screen.getByRole('main')).not.toHaveTextContent(
      /No repository is configured|reads code only|cannot write|0 configured repositories|Actual write reach: none/,
    );
  });

  it.each(['manual', 'automatic'])(
    'replaces earlier verdicts after a failed %s refresh',
    async (trigger) => {
      let calls = 0;
      const client = fakeClient({}, TEAM_SESSION);
      client.call = () => {
        calls += 1;
        if (calls === 1) return Promise.resolve(HEALTHY_TEAM_STATUS as never);
        return Promise.reject(new ApiError(0, 'network', 'server offline'));
      };
      show(client);
      const card = await readinessCard();
      await waitFor(() => {
        expect(taskPanel(card, 'Reading notes')).toHaveTextContent('Ready on this connection');
      });

      if (trigger === 'manual')
        await userEvent.click(screen.getByRole('button', { name: 'Refresh' }));
      else publishMemoryChange('look');
      await waitFor(
        () => {
          for (const name of ['Reading notes', 'Checking code pins', 'Saving a shared decision']) {
            const panel = taskPanel(card, name);
            expect(panel).toHaveTextContent('Unconfirmed');
            expect(panel).not.toHaveTextContent('Ready on this connection');
            expect(panel).toHaveTextContent('Missing observation');
            expect(panel).toHaveTextContent('status (error: network)');
            expect(within(panel).getByRole('link', { name: 'Error banner' })).toHaveAttribute(
              'href',
              '#status-error',
            );
          }
        },
        { timeout: 3000 },
      );
      expect(document.getElementById('status-error')).toBeInTheDocument();
    },
  );
});
