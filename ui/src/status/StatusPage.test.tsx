import { render, screen, within } from '@testing-library/react';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { describe, expect, it } from 'vitest';

import type { RepoStatus } from '../api/generated';
import { ROUTES } from '../app/router';
import { SessionProvider } from '../app/session';
import { STATUS, fakeClient } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';

const WHY =
  'git: git ls-remote failed (exit status: 128): authentication failed (check Git credentials)';
const SINCE = '2026-12-23T19:04:11Z';

/**
 * The rows of the Repositories table for a `status` that lists `repos`, each under its
 * repository and ref (`acme/pay main`): two repositories may track a ref of one name.
 * The page keeps the order the server sent.
 */
async function rows(repos: RepoStatus[]): Promise<Map<string, HTMLElement>> {
  const status = { ...STATUS, totals: { ...STATUS.totals, repos: repos.length }, repos };
  const router = createMemoryRouter(ROUTES, { initialEntries: ['/status'] });
  render(
    <ThemeProvider>
      <SessionProvider client={fakeClient({ status })}>
        <RouterProvider router={router} />
      </SessionProvider>
    </ThemeProvider>,
  );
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
