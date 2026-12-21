import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { afterEach, describe, expect, it } from 'vitest';

import type { Hit, SearchResult } from '../api/generated';
import { ApiError } from '../api/client';
import { ROUTES } from '../app/router';
import { SessionProvider } from '../app/session';
import { fakeClient } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';
import { rememberNote, resetRecentNotes } from './recent';

const NOTE: Hit = {
  loc: {
    vault: 'eng',
    note: 'refund.md',
    checksum: 'sha256:' + 'a'.repeat(64),
    line_id: 'aaaaaaaaaaaa',
  },
  scope: 'notes',
  score: 1,
  text: ['The refund window is 30 days'],
  line: {
    loc: {
      vault: 'eng',
      note: 'refund.md',
      checksum: 'sha256:' + 'a'.repeat(64),
      line_id: 'aaaaaaaaaaaa',
    },
    category: 'decision',
    provenance: 'stated',
    author: {
      id: 'abcd1234',
      kind: 'human',
      actor: 'person:alice',
      chain: ['person:alice'],
      owners: {},
      identity_trust: 'local',
      origin: 'record',
    },
    sources: [{ target: 'sync', resolved: true }],
    pointers: [],
    anchors: [],
  },
};

function renderApp(client: ReturnType<typeof fakeClient>, path = '/atlas') {
  const router = createMemoryRouter(ROUTES, { initialEntries: [path] });
  render(
    <ThemeProvider>
      <SessionProvider client={client}>
        <RouterProvider router={router} />
      </SessionProvider>
    </ThemeProvider>,
  );
  return router;
}

afterEach(() => {
  resetRecentNotes();
});

describe('palette note hits', () => {
  it('lists recent notes first when the query is empty', async () => {
    const user = userEvent.setup();
    rememberNote({ vault: 'eng', note: 'refund.md', title: 'Refund window' });
    renderApp(fakeClient());
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('{Control>}k{/Control}');
    const options = within(screen.getByRole('dialog')).getAllByRole('option');
    expect(options[0]).toHaveTextContent('Refund window');
    expect(options[0]).toHaveTextContent('eng');
  });

  it('loads live note hits after Search for, with the spec search arguments', async () => {
    const user = userEvent.setup();
    const answer: SearchResult = { more: false, hits: [NOTE] };
    const client = fakeClient({ search: answer });
    const router = renderApp(client);
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('{Control>}k{/Control}');
    await user.keyboard('refund');
    expect(within(screen.getByRole('dialog')).getAllByRole('option')[0]).toHaveTextContent(
      'Search for “refund”',
    );
    await waitFor(() => {
      expect(
        within(screen.getByRole('dialog'))
          .getAllByRole('option')
          .some((option) => option.textContent.includes('stated')),
      ).toBe(true);
    });
    expect(client.calls.some((call) => call.tool === 'search')).toBe(true);
    expect(client.calls.find((call) => call.tool === 'search')?.args).toEqual({
      query: 'refund',
      scope: ['notes'],
      limit: 8,
      verbosity: 'detailed',
    });
    await user.keyboard('{ArrowDown}{Enter}');
    expect(router.state.location.pathname).toBe('/inspect');
  });

  it('passes palette vault and author facets into the live note search', async () => {
    const user = userEvent.setup();
    const client = fakeClient({ search: { more: false, hits: [NOTE] } });
    renderApp(client);
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('{Control>}k{/Control}');
    await user.keyboard('refund vault:eng is:human');
    await waitFor(() => {
      expect(client.calls.some((call) => call.tool === 'search')).toBe(true);
    });
    expect(client.calls.find((call) => call.tool === 'search')?.args).toEqual({
      query: 'refund',
      scope: ['notes'],
      limit: 8,
      verbosity: 'detailed',
      vault: ['eng'],
      author: { kind: 'human' },
    });
  });

  it('passes palette facets through to Search', async () => {
    const user = userEvent.setup();
    const client = fakeClient({ search: { more: false, hits: [] } });
    const router = renderApp(client);
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('{Control>}k{/Control}');
    await user.keyboard('refund vault:eng{Enter}');
    expect(router.state.location.pathname).toBe('/search');
    expect(router.state.location.search).toContain('q=refund');
    expect(router.state.location.search).toContain('vault=eng');
  });

  it('opens Search with palette facets and no query words', async () => {
    const user = userEvent.setup();
    const router = renderApp(fakeClient());
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('{Control>}k{/Control}');
    await user.keyboard('vault:eng{Enter}');
    expect(router.state.location.pathname).toBe('/search');
    expect(router.state.location.search).toContain('vault=eng');
    expect(router.state.location.search).not.toContain('q=');
  });

  it('keeps the selected row when live hits arrive', async () => {
    const user = userEvent.setup();
    const client = fakeClient({ search: { more: false, hits: [NOTE] } });
    const inner = client.call.bind(client);
    client.call = (tool, args) => {
      if (tool === 'search') {
        return new Promise((resolve, reject) => {
          window.setTimeout(() => {
            void inner(tool, args).then(resolve, reject);
          }, 250);
        });
      }
      return inner(tool, args);
    };
    const router = renderApp(client);
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('{Control>}k{/Control}');
    await user.keyboard('status');
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getAllByRole('option')[0]).toHaveTextContent('Status');
    await user.keyboard('{ArrowDown}');
    const chosen = within(dialog)
      .getAllByRole('option')
      .find((option) => option.getAttribute('aria-selected') === 'true');
    const title = chosen?.textContent ?? '';
    expect(title.length).toBeGreaterThan(0);
    await waitFor(() => {
      expect(
        within(dialog)
          .getAllByRole('option')
          .some((option) => option.textContent.includes('stated')),
      ).toBe(true);
    });
    const still = within(dialog)
      .getAllByRole('option')
      .find((option) => option.getAttribute('aria-selected') === 'true');
    expect(still).toHaveTextContent(title);
    await user.keyboard('{Enter}');
    expect(router.state.location.pathname).not.toBe('/inspect');
  });

  it('keeps commands and shows one error row when search fails', async () => {
    const user = userEvent.setup();
    const client = fakeClient();
    client.call = (tool, args) => {
      client.calls.push({ tool, args });
      if (tool === 'search') {
        return Promise.reject(new ApiError(409, 'not_indexed', 'the index cannot answer yet'));
      }
      return Promise.reject(new Error(`no answer for ${tool}`));
    };
    renderApp(client);
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('{Control>}k{/Control}');
    await user.keyboard('refund');
    expect(
      await screen.findByRole('option', { name: /index cannot answer yet/ }),
    ).toBeInTheDocument();
    expect(screen.getByRole('option', { name: /Search for/ })).toBeInTheDocument();
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });
});
