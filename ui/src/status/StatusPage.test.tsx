import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { describe, expect, it } from 'vitest';

import type { ApiClient } from '../api/client';
import type { RepoStatus, StatusResult } from '../api/generated';
import { ROUTES } from '../app/router';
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
