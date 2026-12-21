import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { describe, expect, it, vi } from 'vitest';

import type { ApiClient } from '../api/client';
import { ApiError } from '../api/client';
import { SESSION, STATUS, fakeClient } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';
import { ROUTES } from './router';
import { SessionProvider } from './session';

function renderApp(client: ApiClient, path = '/') {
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

describe('the app shell', () => {
  it('opens on the Atlas, with every view in the sidebar', async () => {
    const router = renderApp(fakeClient());
    expect(await screen.findByRole('heading', { name: 'Atlas', level: 1 })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/atlas');
    // The sidebar; the tab bar for narrow screens lists the same views.
    const [nav] = screen.getAllByRole('navigation', { name: 'Views' });
    if (!nav) throw new Error('no navigation');
    expect(
      within(nav)
        .getAllByRole('link')
        .map((a) => a.textContent),
    ).toEqual(['Atlas', 'Search', 'Inspector', 'Activity', 'Review', 'Status']);
    expect(screen.getByTitle('person:alice')).toHaveTextContent('alice');
  });

  it('shows the status of the server on the Status view', async () => {
    const client = fakeClient({ status: STATUS });
    renderApp(client, '/status');
    expect(await screen.findByText('payments')).toBeInTheDocument();
    expect(client.calls).toEqual([{ tool: 'status', args: { verbosity: 'detailed' } }]);
  });

  it('says so for an address it does not know', async () => {
    renderApp(fakeClient(), '/nowhere');
    expect(await screen.findByText('There is no view here')).toBeInTheDocument();
  });

  it('asks for a token when the server refuses the one it had', async () => {
    renderApp(fakeClient({}, new ApiError(401, 'refused', 'unauthorized')));
    expect(await screen.findByRole('heading', { name: 'Sign in to the inspector' })).toBeVisible();
    expect(screen.getByRole('alert')).toHaveTextContent('not valid any more');
    expect(screen.getByLabelText('Token')).toHaveAttribute('type', 'password');
  });

  it('says when the server cannot be reached', async () => {
    renderApp(
      fakeClient({}, new ApiError(0, 'network', 'The Exograph server could not be reached.')),
    );
    expect(await screen.findByText('The server is not answering')).toBeInTheDocument();
  });

  it('switches theme from the sidebar and remembers it', async () => {
    const user = userEvent.setup();
    renderApp(fakeClient());
    await user.click(await screen.findByRole('radio', { name: 'Dark theme' }));
    expect(document.documentElement.dataset['theme']).toBe('dark');
    expect(window.localStorage.getItem('exograph.theme')).toBe('dark');
    await user.click(screen.getByRole('radio', { name: 'Light theme' }));
    expect(document.documentElement.dataset['theme']).toBe('light');
  });
});

describe('the command palette', () => {
  it('opens on Ctrl+K, runs the chosen command and gives focus back', async () => {
    const user = userEvent.setup();
    const router = renderApp(fakeClient({ status: STATUS }));
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });

    await user.keyboard('{Control>}k{/Control}');
    const dialog = screen.getByRole('dialog');
    const input = within(dialog).getByRole('combobox');
    expect(input).toHaveFocus();

    await user.keyboard('status');
    const first = within(dialog).getAllByRole('option')[0];
    expect(first).toHaveTextContent('Status');
    expect(first).toHaveAttribute('aria-selected', 'true');
    expect(input).toHaveAttribute('aria-activedescendant', first?.id);

    await user.keyboard('{Enter}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/status');
  });

  it('offers to search for what was typed, and moves with the arrow keys', async () => {
    const user = userEvent.setup();
    const router = renderApp(fakeClient());
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('{Meta>}k{/Meta}');
    await user.keyboard('pricing');
    const options = within(screen.getByRole('dialog')).getAllByRole('option');
    expect(options[0]).toHaveTextContent('Search for “pricing”');
    await user.keyboard('{Enter}');
    expect(router.state.location.pathname).toBe('/search');
    expect(router.state.location.search).toBe('?q=pricing');
  });

  it('closes on Escape and returns focus to where it was', async () => {
    const user = userEvent.setup();
    renderApp(fakeClient());
    const opener = await screen.findByRole('button', { name: /search or jump to/i });
    await user.click(opener);
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    await user.keyboard('{ArrowDown}{ArrowDown}{ArrowUp}');
    const options = within(screen.getByRole('dialog')).getAllByRole('option');
    expect(options[1]).toHaveAttribute('aria-selected', 'true');
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
  });

  it('runs a theme command', async () => {
    const user = userEvent.setup();
    renderApp(fakeClient());
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('{Control>}k{/Control}');
    await user.keyboard('dark theme{Enter}');
    await act(() => Promise.resolve());
    expect(document.documentElement.dataset['theme']).toBe('dark');
  });
});

describe('signing in', () => {
  it('takes a token from a link opened in a tab already on the page', async () => {
    renderApp(fakeClient({}, new ApiError(401, 'refused', 'unauthorized')));
    await screen.findByRole('heading', { name: 'Sign in to the inspector' });
    window.history.replaceState(null, '', '/atlas#token=exgui_fresh');
    act(() => {
      window.dispatchEvent(new HashChangeEvent('hashchange'));
    });
    expect(window.sessionStorage.getItem('exograph.token')).toBe('exgui_fresh');
    expect(window.location.hash).toBe('');
  });

  it('keeps a pasted token for this tab only', async () => {
    const user = userEvent.setup();
    renderApp(fakeClient({}, new ApiError(401, 'refused', 'unauthorized')));
    await user.type(await screen.findByLabelText('Token'), '  exg_pasted  ');
    await user.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(window.sessionStorage.getItem('exograph.token')).toBe('exg_pasted');
    expect(window.localStorage.getItem('exograph.token')).toBeNull();
  });
});

describe('the session', () => {
  it('signs a hosted tab out, and forgets its token', async () => {
    const user = userEvent.setup();
    window.sessionStorage.setItem('exograph.token', 'exg_mine');
    renderApp(fakeClient({}, { ...SESSION, mode: 'hosted' }));
    await user.click(await screen.findByRole('button', { name: 'Sign out' }));
    expect(window.sessionStorage.getItem('exograph.token')).toBeNull();
    expect(await screen.findByRole('heading', { name: 'Sign in to the inspector' })).toBeVisible();
  });

  it('keeps a newer token when a call made with an older one is refused', async () => {
    window.sessionStorage.setItem('exograph.token', 'exgui_old');
    let refuse: (() => void) | undefined;
    const fetch = vi.fn<typeof globalThis.fetch>((url) => {
      if (typeof url === 'string' && url.endsWith('/api/session')) {
        return Promise.resolve(new Response(JSON.stringify(SESSION), { status: 200 }));
      }
      return new Promise((resolve) => {
        refuse = () => {
          resolve(
            new Response(JSON.stringify({ error: { code: 'refused', message: 'unauthorized' } }), {
              status: 401,
            }),
          );
        };
      });
    });
    vi.stubGlobal('fetch', fetch);
    const router = createMemoryRouter(ROUTES, { initialEntries: ['/status'] });
    render(
      <ThemeProvider>
        <SessionProvider>
          <RouterProvider router={router} />
        </SessionProvider>
      </ThemeProvider>,
    );
    await waitFor(() => {
      expect(refuse).toBeDefined();
    });
    // A new link is opened in the tab while the old token's call is out.
    window.sessionStorage.setItem('exograph.token', 'exgui_new');
    act(() => {
      refuse?.();
    });
    // The refused call has settled once the view shows its failure (or, were the newer
    // token dropped, the sign-in page shows its own alert).
    await screen.findByRole('alert');
    expect(window.sessionStorage.getItem('exograph.token')).toBe('exgui_new');
    expect(screen.queryByRole('heading', { name: 'Sign in to the inspector' })).toBeNull();
    vi.unstubAllGlobals();
  });
});
