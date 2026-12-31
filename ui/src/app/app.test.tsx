import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { describe, expect, it, vi } from 'vitest';

import type { ApiClient } from '../api/client';
import { ApiError, createClient } from '../api/client';
import type { NoteAppendArgs, ReadArgs, ReadResult, SearchArgs } from '../api/generated';
import { readToken } from '../api/token';
import { publishMemoryChange } from '../live/changes';
import { SESSION, STATUS, fakeClient } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';
import { ROUTES } from './router';
import '../test/views';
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
    ).toEqual([
      'Atlas',
      'Briefing',
      'Search',
      'Inspector',
      'Activity',
      'Review',
      'Status',
      'Setup',
    ]);
    expect(screen.getByTitle('person:alice')).toHaveTextContent('alice');
  });

  it('shows the status of the server on the Status view', async () => {
    const client = fakeClient({ status: STATUS });
    renderApp(client, '/status');
    expect(await screen.findByText('payments')).toBeInTheDocument();
    // Besides the Review badge's count, the view makes the one call it needs.
    expect(client.calls.filter((c) => c.tool !== 'review')).toEqual([
      { tool: 'status', args: { verbosity: 'detailed' } },
    ]);
  });

  it('says so for an address it does not know', async () => {
    renderApp(fakeClient(), '/nowhere');
    expect(await screen.findByText('There is no view here')).toBeInTheDocument();
  });

  it('asks for a token when the server refuses the one it had', async () => {
    renderApp(fakeClient({}, new ApiError(401, 'refused', 'unauthorized')));
    expect(await screen.findByRole('heading', { name: 'Sign in to the inspector' })).toBeVisible();
    expect(screen.getByRole('alert')).toHaveTextContent('not accepted');
    expect(screen.getByLabelText('Token')).toHaveAttribute('type', 'password');
  });

  it('says when the server cannot be reached', async () => {
    renderApp(
      fakeClient({}, new ApiError(0, 'network', 'The Exograph server could not be reached.')),
    );
    expect(await screen.findByText('The server could not be reached')).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('Is exograph ui still running?');
  });

  // What `exograph ui` answers every call with: rattle/rust/crates/exo_cli/src/api/tests.rs.
  const REFUSAL = "internal: the server's config cannot be read";
  const WHY = 'exograph.toml: TOML parse error at line 30, column 1: missing field `url`';

  it('says which line of the config the server cannot read, and opens once it can', async () => {
    const user = userEvent.setup();
    const client = fakeClient({ status: STATUS });
    const session = vi
      .spyOn(client, 'session')
      .mockRejectedValueOnce(new ApiError(503, 'internal', `${REFUSAL}: ${WHY}`));
    renderApp(client, '/status');
    expect(
      await screen.findByRole('heading', { name: 'The server cannot read its exograph.toml' }),
    ).toBeVisible();
    const alert = screen.getByRole('alert');
    expect(within(alert).getByText(WHY)).toBeVisible();
    expect(
      within(alert).getByText(
        'Once the file is corrected, try again. The server does not need a restart.',
      ),
    ).toBeVisible();
    expect(alert).not.toHaveTextContent(/log|still running/);
    expect(document.body).not.toHaveTextContent('could not be reached');
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('payments')).toBeInTheDocument();
    expect(session).toHaveBeenCalledTimes(2);
  });

  it('points to the log when the server does not say why it cannot read the config', async () => {
    renderApp(fakeClient({}, new ApiError(503, 'internal', REFUSAL)));
    expect(
      await screen.findByRole('heading', { name: 'The server cannot read its exograph.toml' }),
    ).toBeVisible();
    const alert = screen.getByRole('alert');
    expect(within(alert).getByText(REFUSAL)).toBeVisible();
    expect(alert).toHaveTextContent(
      'The reason is in the server’s log. For exograph ui that is the terminal it runs in.',
    );
    expect(alert).not.toHaveTextContent('still running');
  });

  it.each([
    new ApiError(503, 'refused', 'refused: the server has 64 API sessions open'),
    new ApiError(500, 'internal', 'internal: the disk is full'),
    new ApiError(403, 'refused', 'refused: person:alice may no longer act under exograph.toml'),
  ])('says that the server answered with an error: $message', async (error) => {
    renderApp(fakeClient({}, error));
    expect(
      await screen.findByRole('heading', { name: 'The server answered with an error' }),
    ).toBeVisible();
    expect(screen.getByRole('alert')).toHaveTextContent(error.message);
    expect(screen.getByRole('alert')).not.toHaveTextContent(/still running|corrected/);
    expect(document.body).not.toHaveTextContent('could not be reached');
  });

  it('says it in a view that was open when the config broke', async () => {
    const client = fakeClient({ status: STATUS });
    const call = client.call.bind(client);
    let broken = true;
    client.call = (tool, args, options) =>
      broken && tool === 'status'
        ? Promise.reject(new ApiError(503, 'internal', `${REFUSAL}: ${WHY}`))
        : call(tool, args, options);
    const user = userEvent.setup();
    renderApp(client, '/status');
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('The server cannot read its exograph.toml');
    expect(alert).toHaveTextContent('line 30, column 1: missing field `url`');
    expect(alert).toHaveTextContent('Once the file is corrected, try again.');
    expect(alert).not.toHaveTextContent('refused this');
    broken = false;
    await user.click(within(alert).getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('payments')).toBeInTheDocument();
  });

  it('brings the tab of the current view into sight on a narrow screen', async () => {
    const shown: Array<string | null> = [];
    const scroll = vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(function (
      this: Element,
    ) {
      shown.push(this.textContent);
    });
    const user = userEvent.setup();
    renderApp(fakeClient({ status: STATUS }));
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('gt');
    expect(shown.at(-1)).toBe('Status');
    scroll.mockRestore();
  });

  it('marks each side of the tab bar that has tabs out of sight', async () => {
    renderApp(fakeClient({ status: STATUS }));
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    const bar = screen.getAllByRole('navigation', { name: 'Views' })[1];
    if (!bar) throw new Error('no tab bar');
    // jsdom does not lay out: a bar 390 wide, its tabs from 8 to 712, scrolled as said.
    let scrolled = 0;
    let tabs = 712;
    const rect = (left: number, right: number) => () => new DOMRect(left, 0, right - left, 32);
    bar.getBoundingClientRect = rect(0, 390);
    const first = bar.firstElementChild;
    const last = bar.lastElementChild;
    if (!first || !last) throw new Error('no tabs');
    first.getBoundingClientRect = () => rect(8 - scrolled, 90 - scrolled)();
    last.getBoundingClientRect = () => rect(tabs - 80 - scrolled, tabs - scrolled)();
    const scrollTo = (left: number) => {
      scrolled = left;
      act(() => {
        bar.dispatchEvent(new Event('scroll'));
      });
    };
    expect(bar).not.toHaveAttribute('data-more');
    scrollTo(0);
    expect(bar).toHaveAttribute('data-more', 'right');
    scrollTo(120);
    expect(bar).toHaveAttribute('data-more', 'left right');
    scrollTo(330);
    expect(bar).toHaveAttribute('data-more', 'left');
    // Only the bar's own padding is out of sight, and half a pixel of a tab: a scroll
    // position is that far off at some zoom levels.
    scrollTo(8.5);
    expect(bar).toHaveAttribute('data-more', 'right');
    scrollTo(321.5);
    expect(bar).toHaveAttribute('data-more', 'left');
    // A bar that shows every tab has no side to mark.
    tabs = 382;
    scrollTo(0);
    expect(bar).not.toHaveAttribute('data-more');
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

  it('lists Go to, Actions and Theme when nothing is typed', async () => {
    const user = userEvent.setup();
    renderApp(fakeClient());
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('{Control>}k{/Control}');
    const dialog = screen.getByRole('dialog', { name: 'Command palette' });
    expect(within(dialog).getByRole('listbox', { name: 'Commands' })).toBeInTheDocument();
    expect(
      within(dialog)
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual([
      'Atlas',
      'BriefingWhile you were away, unreviewed inferences, open questions',
      'Search',
      'Inspector',
      'Activity',
      'Review',
      'Status',
      'Setup',
      'Add a memoryRecord a decision, a fact or a rule in your own words',
      'Correct a memoryReplace something that is wrong; the earlier version is kept',
      'New observation',
      'New note',
      'Toggle live firingLight the notes agents touch on the atlas',
      'Open trace drawerAgent calls as they happen',
      'Keyboard map',
      'Light theme',
      'Dark theme',
      'System theme',
    ]);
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

describe('quick capture', () => {
  const original = { ...SESSION, rootId: 'a'.repeat(32) };
  const other = { ...SESSION, rootId: 'b'.repeat(32) };
  function recoveryClient(
    session = original,
    answers: Parameters<typeof fakeClient>[0] = { status: STATUS },
  ) {
    const client = fakeClient(answers, session);
    // Exercise the real bound transport against the injected session and keep
    // recording any draft requests in the same fake as the rest of the app.
    client.bindSession = (binding) =>
      createClient({
        binding,
        getToken: readToken,
        fetch: async (url, init) => {
          const path = typeof url === 'string' ? url.split('?')[0] : '';
          const toResponse = async (run: () => Promise<unknown>) => {
            try {
              return Response.json(await run());
            } catch (error) {
              if (error instanceof ApiError && error.status > 0) {
                return Response.json(
                  {
                    error: {
                      code: error.code === 'network' ? 'internal' : error.code,
                      message: error.message,
                    },
                  },
                  { status: error.status },
                );
              }
              throw error;
            }
          };
          if (path === '/api/session') {
            try {
              const session = await client.session();
              return Response.json(session, {
                headers: { 'Exograph-Root-Id': session.rootId ?? '' },
              });
            } catch (error) {
              if (error instanceof ApiError && error.status > 0) {
                return Response.json(
                  {
                    error: {
                      code: error.code === 'network' ? 'internal' : error.code,
                      message: error.message,
                    },
                  },
                  { status: error.status },
                );
              }
              throw error;
            }
          }
          if (path === '/api/session/new')
            return toResponse(async () => ({ session: await client.openSession() }));
          if (path?.startsWith('/api/session/') && init?.method === 'DELETE') {
            return toResponse(async () => {
              await client.closeSession(path.slice('/api/session/'.length));
              return { closed: true };
            });
          }
          if (path === '/api/graph') {
            const vault =
              typeof url === 'string'
                ? (new URLSearchParams(url.split('?')[1]).get('vault') ?? '')
                : '';
            return toResponse(() => client.get('graph', vault ? { vault } : undefined));
          }
          if (
            (path === '/api/read' || path === '/api/search' || path === '/api/note_append') &&
            typeof init?.body === 'string'
          ) {
            const rawBody = init.body;
            if (path === '/api/read')
              return toResponse(() => client.call('read', JSON.parse(rawBody) as ReadArgs));
            if (path === '/api/search')
              return toResponse(() => client.call('search', JSON.parse(rawBody) as SearchArgs));
            return toResponse(() =>
              client.call('note_append', JSON.parse(rawBody) as NoteAppendArgs),
            );
          }
          throw new Error(`Unexpected recovery request: ${path ?? ''}`);
        },
      });
    return client;
  }

  function openLink(token: string) {
    window.history.replaceState(null, '', `/status#token=${token}`);
    act(() => {
      window.dispatchEvent(new HashChangeEvent('hashchange'));
    });
  }

  it('recovers after a topic lookup rejects the token, asking for the source again', async () => {
    const user = userEvent.setup();
    const session = { ...original, vaults: { read: ['eng', 'shared'], write: ['eng', 'shared'] } };
    const source = { title: 'Minutes', path: 'sources/minutes.md' };
    const graph = { vaults: [{ id: 'shared', sources: [source] }] };
    let rejected = false;
    vi.stubGlobal(
      'fetch',
      vi.fn<typeof globalThis.fetch>((url) => {
        const path = typeof url === 'string' ? url.split('?')[0] : undefined;
        if (path === '/api/session')
          return Promise.resolve(
            Response.json(session, { headers: { 'Exograph-Root-Id': original.rootId } }),
          );
        if (path === '/api/session/new')
          return Promise.resolve(Response.json({ session: 'write' }));
        if (path === '/api/graph') return Promise.resolve(Response.json(graph));
        if (path === '/api/read' && !rejected) {
          rejected = true;
          return Promise.resolve(new Response(null, { status: 401 }));
        }
        return new Promise(() => undefined);
      }),
    );
    try {
      window.sessionStorage.setItem('exograph.token', 'original');
      const router = createMemoryRouter(ROUTES, { initialEntries: ['/status'] });
      render(
        <ThemeProvider>
          <SessionProvider>
            <RouterProvider router={router} />
          </SessionProvider>
        </ThemeProvider>,
      );
      await user.click(await screen.findByRole('button', { name: 'Add a memory' }));
      const label = 'What should be remembered?';
      await user.type(await screen.findByLabelText(label), 'Friday');
      await user.selectOptions(screen.getByLabelText('Who can see it'), 'shared');
      await user.click(screen.getByRole('radio', { name: 'It is written in a source' }));
      await user.selectOptions(await screen.findByLabelText('Source'), 'Minutes');
      await user.type(screen.getByLabelText('Topic'), 'Launch');
      expect(await screen.findByText(/To recover your draft/)).toBeVisible();
      expect(window.sessionStorage.getItem('exograph.token')).toBeNull();
      openLink('fresh');
      expect(await screen.findByLabelText(label)).toHaveValue('Friday');
      expect(screen.getByLabelText('Who can see it')).toHaveValue('shared');
      expect(await screen.findByLabelText('Source')).toHaveValue('');
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('forgets an open draft on explicit sign-out', async () => {
    const user = userEvent.setup();
    renderApp(fakeClient({ status: STATUS }, { ...original, mode: 'hosted' }), '/status');
    const signOut = await screen.findByRole('button', { name: 'Sign out' });
    await user.click(screen.getByRole('button', { name: 'Add a memory' }));
    const label = 'What should be remembered?';
    await user.type(await screen.findByLabelText(label), 'Private draft');
    // Invoke the explicit action even though the dialog makes the frame inert.
    act(() => {
      signOut.click();
    });
    await screen.findByLabelText('Token');
    expect(screen.queryByText(/To recover your draft/)).toBeNull();
    openLink('fresh');
    await user.click(await screen.findByRole('button', { name: 'Add a memory' }));
    expect(await screen.findByLabelText(label)).toHaveValue('');
  });

  it('keeps typing through a rejected link and reopens only the interrupted draft', async () => {
    const user = userEvent.setup();
    const client = recoveryClient();
    renderApp(client, '/status');
    await user.click(await screen.findByRole('button', { name: 'Add a memory' }));
    const label = 'What should be remembered?';
    await user.type(await screen.findByLabelText(label), 'Private draft');
    await user.click(screen.getByRole('radio', { name: 'Fact' }));
    vi.spyOn(client, 'session').mockRejectedValueOnce(new ApiError(401, 'refused', 'unauthorized'));
    openLink('expired');
    expect(await screen.findByText(/To recover your draft/)).toBeVisible();
    expect(document.body).not.toHaveTextContent('Private draft');
    for (const storage of [window.sessionStorage, window.localStorage]) {
      expect(JSON.stringify(storage)).not.toContain('Private draft');
    }
    openLink('fresh');
    expect(await screen.findByLabelText(label)).toHaveValue('Private draft');
    expect(screen.getByRole('radio', { name: 'Fact' })).toBeChecked();
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    openLink('another');
    await user.click(await screen.findByRole('button', { name: 'Add a memory' }));
    expect(await screen.findByLabelText(label)).toHaveValue('');
  });

  it.each([
    ['another root', other],
    ['no root identity', SESSION],
    ['another caller', { ...original, caller: { ...SESSION.caller, actor: 'person:bob' } }],
    ['lost access', { ...original, vaults: { read: ['shared'], write: ['shared'] } }],
    ['read-only access', { ...original, vaults: { read: ['eng', 'shared'], write: ['shared'] } }],
  ])('discards the draft on sign-in with %s', async (_, next) => {
    const user = userEvent.setup();
    const client = recoveryClient();
    renderApp(client, '/status');
    await user.click(await screen.findByRole('button', { name: 'Add a memory' }));
    const label = 'What should be remembered?';
    await user.type(await screen.findByLabelText(label), 'Private draft');
    vi.spyOn(client, 'session').mockResolvedValueOnce(next);
    openLink('replacement');
    await screen.findByRole('heading', { name: 'Status', level: 1 });
    expect(screen.queryByLabelText(label)).toBeNull();
    openLink('original');
    await screen.findByRole('heading', { name: 'Status', level: 1 });
    expect(screen.queryByLabelText(label)).toBeNull();
    expect(client.sessions.opened).toHaveLength(1);
  });

  it('does not recover between two servers that both omit the identity', async () => {
    const user = userEvent.setup();
    renderApp(fakeClient({ status: STATUS }), '/status');
    await user.click(await screen.findByRole('button', { name: 'Add a memory' }));
    const label = 'What should be remembered?';
    await user.type(await screen.findByLabelText(label), 'Private draft');
    openLink('replacement');
    await screen.findByRole('heading', { name: 'Status', level: 1 });
    expect(screen.queryByLabelText(label)).toBeNull();
  });

  it('checks again before mounting when another restart overtakes sign-in', async () => {
    const user = userEvent.setup();
    const client = recoveryClient();
    renderApp(client, '/status');
    await user.click(await screen.findByRole('button', { name: 'Add a memory' }));
    const label = 'What should be remembered?';
    await user.type(await screen.findByLabelText(label), 'Private draft');
    await user.type(screen.getByLabelText('Topic'), 'Privatetopic');
    client.calls.length = 0;
    let resolve!: (value: typeof other) => void;
    const check = new Promise<typeof other>((done) => {
      resolve = done;
    });
    const session = vi
      .spyOn(client, 'session')
      .mockResolvedValueOnce(original)
      .mockReturnValueOnce(check);
    openLink('replacement');
    await waitFor(() => expect(session).toHaveBeenCalledTimes(2));
    expect(screen.queryByLabelText(label)).toBeNull();
    resolve(other);
    await screen.findByRole('heading', { name: 'Status', level: 1 });
    expect(screen.queryByLabelText(label)).toBeNull();
    expect(client.sessions.opened).toHaveLength(1);
    expect(JSON.stringify(client.calls)).not.toContain('Privatetopic');
  });

  it('checks the root again after the delay before looking up a restored topic', async () => {
    const user = userEvent.setup();
    const client = recoveryClient();
    renderApp(client, '/status');
    await user.click(await screen.findByRole('button', { name: 'Add a memory' }));
    await user.type(await screen.findByLabelText('Topic'), 'Privatetopic');
    openLink('replacement');
    expect(await screen.findByLabelText('Topic')).toHaveValue('Privatetopic');
    client.calls.length = 0;
    vi.spyOn(client, 'session').mockResolvedValue(other);
    await screen.findByLabelText('Token');
    expect(screen.queryByText(/To recover your draft/)).toBeNull();
    expect(JSON.stringify(client.calls)).not.toContain('Privatetopic');
  });

  it('discards recovery without signing out when the marker becomes unavailable', async () => {
    const user = userEvent.setup();
    const client = recoveryClient();
    renderApp(client, '/status');
    await user.click(await screen.findByRole('button', { name: 'Add a memory' }));
    await user.type(await screen.findByLabelText('Topic'), 'Privatetopic');
    openLink('replacement');
    expect(await screen.findByLabelText('Topic')).toHaveValue('Privatetopic');
    client.calls.length = 0;
    vi.spyOn(client, 'session').mockResolvedValue(SESSION);
    await waitFor(() => expect(screen.queryByLabelText('Topic')).toBeNull());
    expect(window.sessionStorage.getItem('exograph.token')).toBe('replacement');
    expect(JSON.stringify(client.calls)).not.toContain('Privatetopic');
    await user.click(await screen.findByRole('button', { name: 'Add a memory' }));
    expect(await screen.findByLabelText('Topic')).toHaveValue('');
  });

  it.each(['correction search', 'vault change', 'topic edit', 'retry'])(
    'checks the recovered draft before a %s',
    async (action) => {
      const user = userEvent.setup();
      const session = {
        ...original,
        vaults: { read: ['eng', 'shared'], write: ['eng', 'shared'] },
      };
      const client = recoveryClient(session);
      renderApp(client, '/status');
      await user.click(await screen.findByRole('button', { name: 'Add a memory' }));
      if (action === 'correction search') {
        await user.type(await screen.findByLabelText('What should be remembered?'), 'Privatewords');
      } else {
        await user.type(await screen.findByLabelText('Topic'), 'Privatetopic');
      }
      openLink('replacement');
      await screen.findByText(/Draft restored/);
      if (action !== 'correction search') {
        // The fake refuses the first lookup. Return to the same form behind the search.
        await screen.findByRole('button', { name: 'Look it up again' });
        await user.click(screen.getByRole('radio', { name: 'Correct a memory' }));
        await user.click(screen.getByRole('radio', { name: 'Add a memory' }));
      }
      client.calls.length = 0;
      vi.spyOn(client, 'session').mockResolvedValue(other);
      if (action === 'correction search') {
        await user.click(screen.getByRole('radio', { name: 'Correct a memory' }));
      } else if (action === 'vault change') {
        await user.selectOptions(screen.getByLabelText('Who can see it'), 'shared');
      } else if (action === 'topic edit') {
        await user.type(screen.getByLabelText('Topic'), ' edited');
      } else {
        await user.click(await screen.findByRole('button', { name: 'Look it up again' }));
      }
      await screen.findByLabelText('Token');
      expect(JSON.stringify(client.calls)).not.toMatch(/private(words|topic)/i);
    },
  );

  it('opens from the top bar on any view, and gives focus back', async () => {
    const user = userEvent.setup();
    renderApp(fakeClient({ status: STATUS }), '/status');
    const add = await screen.findByRole('button', { name: 'Add a memory' });
    await user.click(add);
    const dialog = await screen.findByRole('dialog', { name: 'Add a memory' });
    const text = within(dialog).getByLabelText('What should be remembered?');
    expect(text).toHaveFocus();
    // The frame's keys are text here.
    await user.keyboard('g?');
    expect(text).toHaveValue('g?');
    expect(text).toHaveFocus();
    expect(screen.getAllByRole('dialog')).toHaveLength(1);
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(add).toHaveFocus();
  });

  it('has no button for an assistant signed in on its own', async () => {
    const caller = { actor: 'agent:codex', chain: [], identity_trust: 'local' as const };
    renderApp(fakeClient({ status: STATUS }, { ...SESSION, caller }), '/status');
    await screen.findByRole('heading', { name: 'Status', level: 1 });
    expect(screen.queryByRole('button', { name: 'Add a memory' })).not.toBeInTheDocument();
  });

  describe('correction and inspector composer recovery', () => {
    const KESTREL_CHECKSUM = `sha256:${'1'.repeat(64)}`;
    const KESTREL_LINE_ID = 'a1b2c3d4e5f6';
    const KESTREL_RAW =
      '- [decision] Kestrel launches on Friday #stated (by:alice@1a2b3c4d 2026-12-17) (unsourced - owner fiat, planning call) (2026-12-17)';
    const KESTREL_AUTHOR = {
      id: '1a2b3c4d',
      kind: 'human' as const,
      actor: 'person:alice',
      chain: ['person:alice'],
      owners: {},
      identity_trust: 'local' as const,
      harness_trust: 'client-reported' as const,
      origin: 'record' as const,
    };
    const KESTREL_OBS = {
      loc: {
        vault: 'eng',
        note: 'notes/kestrel.md',
        checksum: KESTREL_CHECKSUM,
        lines: [3, 3] as [number, number],
        line_id: KESTREL_LINE_ID,
      },
      category: 'decision',
      provenance: 'stated' as const,
      written: '2026-12-17',
      author: KESTREL_AUTHOR,
      sources: [],
      anchors: [],
      links: [],
      pointers: [],
    };
    const KESTREL_READ: ReadResult = {
      loc: {
        vault: 'eng',
        note: 'notes/kestrel.md',
        checksum: KESTREL_CHECKSUM,
      },
      text: `# Kestrel\n\n${KESTREL_RAW}\n`,
      truncated: false,
      lines: [KESTREL_OBS],
    };
    const KESTREL_SEARCH = {
      match: 'all',
      more: false,
      hits: [
        {
          scope: 'notes',
          loc: KESTREL_OBS.loc,
          text: [KESTREL_RAW],
          line: KESTREL_OBS,
        },
      ],
    };
    const KESTREL_GRAPH = {
      vaults: [{ id: 'eng', notes: 1, sources: [] }],
      reefs: [],
      edges: [],
      ticks: [],
      more: false,
    };
    const KESTREL_APPEND = {
      vault: 'eng',
      note: 'notes/kestrel.md',
      checksum: `sha256:${'2'.repeat(64)}`,
      write_id: 'w-ui-0001',
      author: KESTREL_AUTHOR,
      written: [{ line: 4, line_id: 'fedcba654321' }],
      text: [
        `- [supersedes] Kestrel launches on Saturday, replacing [[Kestrel#^${KESTREL_LINE_ID}]] #stated (by:alice@1a2b3c4d 2026-12-31) (unsourced - owner fiat, release review) (2026-12-31)`,
      ],
    };

    function kestrelAnswers() {
      return {
        status: STATUS,
        search: KESTREL_SEARCH,
        read: KESTREL_READ,
        graph: KESTREL_GRAPH,
        note_append: KESTREL_APPEND,
      };
    }

    it('recovers a quick-capture correction draft after a rejected sign-in and saves it', async () => {
      const user = userEvent.setup();
      const client = recoveryClient(original, kestrelAnswers());
      renderApp(client, '/status');
      await user.click(await screen.findByRole('button', { name: 'Add a memory' }));
      await user.click(await screen.findByRole('radio', { name: 'Correct a memory' }));
      await user.type(await screen.findByLabelText('Which memory is wrong?'), 'Kestrel');
      await user.click(await screen.findByRole('button', { name: /Kestrel launches on Friday/ }));
      const field = await screen.findByLabelText('What should it say instead?');
      await user.clear(field);
      await user.type(field, 'Kestrel launches on Saturday');
      await user.type(screen.getByLabelText('Where or when was this said?'), 'release review');

      vi.spyOn(client, 'session').mockRejectedValueOnce(
        new ApiError(401, 'refused', 'unauthorized'),
      );
      openLink('expired');
      expect(await screen.findByText(/To recover your draft/)).toBeVisible();
      expect(document.body).not.toHaveTextContent('Kestrel launches on Saturday');
      expect(document.body).not.toHaveTextContent('release review');
      for (const storage of [window.sessionStorage, window.localStorage]) {
        expect(JSON.stringify(storage)).not.toContain('Kestrel launches on Saturday');
      }

      openLink('fresh');
      expect(await screen.findByText(/Draft restored/)).toBeVisible();
      expect(await screen.findByLabelText('What should it say instead?')).toHaveValue(
        'Kestrel launches on Saturday',
      );
      expect(screen.getByLabelText('Where or when was this said?')).toHaveValue('release review');
      const save = screen.getByRole('button', { name: 'Save' });
      await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'));
      await user.click(save);
      expect(await screen.findByRole('dialog', { name: 'Memory saved' })).toBeVisible();
      const appended = client.calls.find((c) => c.tool === 'note_append');
      expect(appended).toBeDefined();
      expect(JSON.stringify(appended?.args)).toContain('Kestrel launches on Saturday');
    });

    it('checks root identity before reloading a recovered quick-capture correction line', async () => {
      const user = userEvent.setup();
      const client = recoveryClient(original, kestrelAnswers());
      renderApp(client, '/status');
      await user.click(await screen.findByRole('button', { name: 'Add a memory' }));
      await user.click(await screen.findByRole('radio', { name: 'Correct a memory' }));
      await user.type(await screen.findByLabelText('Which memory is wrong?'), 'Kestrel');
      await user.click(await screen.findByRole('button', { name: /Kestrel launches on Friday/ }));
      const field = await screen.findByLabelText('What should it say instead?');
      await user.clear(field);
      await user.type(field, 'Private correction');

      // Initial sign-in passes twice, then the bound LoadLine check sees another root.
      client.calls.length = 0;
      vi.spyOn(client, 'session')
        .mockResolvedValueOnce(original)
        .mockResolvedValueOnce(original)
        .mockResolvedValue(other);
      openLink('replacement');
      await screen.findByLabelText('Token');
      expect(screen.queryByText(/To recover your draft/)).toBeNull();
      expect(client.calls.filter((c) => c.tool === 'read')).toEqual([]);
    });

    it('discards a quick-capture correction draft on different root and sends no read', async () => {
      const user = userEvent.setup();
      const client = recoveryClient(original, kestrelAnswers());
      renderApp(client, '/status');
      await user.click(await screen.findByRole('button', { name: 'Add a memory' }));
      await user.click(await screen.findByRole('radio', { name: 'Correct a memory' }));
      await user.type(await screen.findByLabelText('Which memory is wrong?'), 'Kestrel');
      await user.click(await screen.findByRole('button', { name: /Kestrel launches on Friday/ }));
      const field = await screen.findByLabelText('What should it say instead?');
      await user.clear(field);
      await user.type(field, 'Private correction');

      client.calls.length = 0;
      vi.spyOn(client, 'session').mockResolvedValueOnce(other);
      openLink('other-root');
      await screen.findByRole('heading', { name: 'Status', level: 1 });
      expect(screen.queryByRole('dialog')).toBeNull();
      expect(client.calls.filter((c) => c.tool === 'read')).toEqual([]);
    });

    it('recovers an Inspector Correct draft, strips compose from the URL, and rewrites a renamed pointer', async () => {
      const user = userEvent.setup();
      let currentTitle = 'Kestrel';
      const answers = kestrelAnswers();
      const client = recoveryClient(original, {
        ...answers,
      });
      const baseCall = client.call.bind(client);
      client.call = ((tool: Parameters<ApiClient['call']>[0], args: never, options?: never) => {
        if (tool === 'read') {
          client.calls.push({ tool: 'read', args });
          return Promise.resolve({
            ...KESTREL_READ,
            text: `# ${currentTitle}\n\n${KESTREL_RAW}\n`,
          });
        }
        return baseCall(tool, args, options);
      }) as ApiClient['call'];

      const router = renderApp(
        client,
        `/inspect?vault=eng&note=notes%2Fkestrel.md&line=${KESTREL_LINE_ID}&compose=replace`,
      );
      const dialog = await screen.findByRole('dialog', { name: `Correct line ${KESTREL_LINE_ID}` });
      const text = within(dialog).getByLabelText('Text');
      await user.clear(text);
      await user.click(text);
      await user.paste(`Kestrel launches on Saturday, replacing [[Kestrel#^${KESTREL_LINE_ID}]]`);
      await user.click(within(dialog).getByRole('radio', { name: 'Unsourced' }));
      await user.type(within(dialog).getByLabelText('Where the owner stated it'), 'release review');

      // Note renamed while server restarted.
      currentTitle = 'Kestrel launch';
      vi.spyOn(client, 'session').mockRejectedValueOnce(
        new ApiError(401, 'refused', 'unauthorized'),
      );
      openLink('expired');
      expect(await screen.findByText(/To recover your draft/)).toBeVisible();
      expect(document.body).not.toHaveTextContent('Kestrel launches on Saturday');
      expect(new URLSearchParams(router.state.location.search).get('compose')).toBeNull();

      openLink('fresh');
      expect(await screen.findByText(/Draft restored/)).toBeVisible();
      const dialogs = screen.getAllByRole('dialog', { name: `Correct line ${KESTREL_LINE_ID}` });
      expect(dialogs).toHaveLength(1);
      const [restoredDialog] = dialogs;
      if (!restoredDialog) throw new Error('expected restored dialog');
      expect(within(restoredDialog).getByLabelText('Text')).toHaveValue(
        `Kestrel launches on Saturday, replacing [[Kestrel launch#^${KESTREL_LINE_ID}]]`,
      );
      expect(within(restoredDialog).getByLabelText('Where the owner stated it')).toHaveValue(
        'release review',
      );
      const append = within(restoredDialog).getByRole('button', { name: 'Append' });
      await waitFor(() => expect(append).not.toHaveAttribute('aria-disabled'));
      await user.click(append);
      await waitFor(() => {
        expect(screen.queryByRole('dialog')).toBeNull();
      });
      const appended = client.calls.find((c) => c.tool === 'note_append');
      expect(appended).toBeDefined();
      expect(JSON.stringify(appended?.args)).toContain('Kestrel launches on Saturday');
    });

    it('drops compose from the URL when an Inspector draft is discarded on another root or missing rootId', async () => {
      const user = userEvent.setup();
      for (const nextSession of [other, SESSION]) {
        const client = recoveryClient(original, kestrelAnswers());
        const router = renderApp(
          client,
          `/inspect?vault=eng&note=notes%2Fkestrel.md&line=${KESTREL_LINE_ID}&compose=replace`,
        );
        const dialog = await screen.findByRole('dialog', {
          name: `Correct line ${KESTREL_LINE_ID}`,
        });
        const text = within(dialog).getByLabelText('Text');
        await user.clear(text);
        await user.click(text);
        await user.paste(`Private inspector wording, replacing [[Kestrel#^${KESTREL_LINE_ID}]]`);

        client.calls.length = 0;
        vi.spyOn(client, 'session').mockResolvedValueOnce(nextSession);
        openLink('replacement');
        await screen.findByRole('heading', { name: 'Inspector', level: 1 });
        expect(new URLSearchParams(router.state.location.search).get('compose')).toBeNull();
        expect(screen.queryByRole('dialog')).toBeNull();
        expect(JSON.stringify(client.calls)).not.toContain('Private inspector wording');
        cleanup();
      }
    });

    it('recovers an Inspector New observation draft with type, dates, and note metadata and appends it', async () => {
      const user = userEvent.setup();
      const client = recoveryClient(original, {
        ...kestrelAnswers(),
        read: new ApiError(404, 'not_found', 'not found'),
      });
      client.call = ((tool: Parameters<ApiClient['call']>[0], args: never) => {
        client.calls.push({ tool, args });
        if (tool === 'read') return Promise.reject(new ApiError(404, 'not_found', 'not found'));
        if (tool === 'note_append')
          return Promise.resolve({ ...KESTREL_APPEND, note: 'notes/brand-new.md' });
        return Promise.reject(new Error(`no answer for ${tool}`));
      }) as ApiClient['call'];

      const router = renderApp(client, '/inspect?compose=new');
      const dialog = await screen.findByRole('dialog', { name: 'New observation' });
      await user.type(within(dialog).getByLabelText('Note'), 'notes/brand-new.md');
      await waitFor(() => expect(within(dialog).getByLabelText('Title')).toBeEnabled());
      await user.type(within(dialog).getByLabelText('Title'), 'Brand new');
      await user.type(within(dialog).getByLabelText('Type'), 'plan');
      await user.type(within(dialog).getByLabelText('Category'), 'decision');
      await user.type(within(dialog).getByLabelText('Text'), 'Ship on Monday');
      await user.click(within(dialog).getByRole('radio', { name: 'Unsourced' }));
      await user.type(within(dialog).getByLabelText('Where the owner stated it'), 'kickoff');
      await user.click(within(dialog).getByText(/Observed today/));
      await user.type(within(dialog).getByLabelText('Observed'), '2026-12-30');
      await user.type(within(dialog).getByLabelText('Effective from'), '2027-01-01');
      await user.type(within(dialog).getByLabelText('Effective to'), '2027-06-01');

      vi.spyOn(client, 'session').mockRejectedValueOnce(
        new ApiError(401, 'refused', 'unauthorized'),
      );
      openLink('expired');
      expect(await screen.findByText(/To recover your draft/)).toBeVisible();
      expect(new URLSearchParams(router.state.location.search).get('compose')).toBeNull();

      openLink('fresh');
      expect(await screen.findByText(/Draft restored/)).toBeVisible();
      const restored = screen.getByRole('dialog', { name: 'New observation' });
      expect(within(restored).getByLabelText('Note')).toHaveValue('notes/brand-new.md');
      await waitFor(() => expect(within(restored).getByLabelText('Title')).toBeEnabled());
      expect(within(restored).getByLabelText('Title')).toHaveValue('Brand new');
      expect(within(restored).getByLabelText('Type')).toHaveValue('plan');
      expect(within(restored).getByLabelText('Category')).toHaveValue('decision');
      expect(within(restored).getByLabelText('Text')).toHaveValue('Ship on Monday');
      expect(within(restored).getByLabelText('Where the owner stated it')).toHaveValue('kickoff');
      expect(within(restored).getByLabelText('Observed')).toHaveValue('2026-12-30');
      expect(within(restored).getByLabelText('Effective from')).toHaveValue('2027-01-01');
      expect(within(restored).getByLabelText('Effective to')).toHaveValue('2027-06-01');
      const append = within(restored).getByRole('button', { name: 'Append' });
      await waitFor(() => expect(append).not.toHaveAttribute('aria-disabled'));
      await user.click(append);
      await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
      const appended = client.calls.find((c) => c.tool === 'note_append');
      expect(appended?.args).toMatchObject({
        vault: 'eng',
        note: 'notes/brand-new.md',
        title: 'Brand new',
        type: 'plan',
        observations: [
          expect.objectContaining({
            category: 'decision',
            text: 'Ship on Monday',
            unsourced: 'kickoff',
            date: '2026-12-30',
            effective_from: '2027-01-01',
            effective_to: '2027-06-01',
          }),
        ],
      });
    });

    it('keeps a direct /inspect?compose=new bookmark when signing in with no interrupted composer', async () => {
      const client = recoveryClient(original, kestrelAnswers());
      vi.spyOn(client, 'session').mockRejectedValueOnce(
        new ApiError(401, 'refused', 'unauthorized'),
      );
      renderApp(client, '/inspect?compose=new');
      await screen.findByLabelText('Token');
      expect(screen.queryByText(/To recover your draft/)).toBeNull();
      openLink('fresh');
      expect(await screen.findByRole('dialog', { name: 'New observation' })).toBeVisible();
    });

    it('shows the unsaved draft when a recovered Inspector line is gone and keeps it across another restart', async () => {
      const user = userEvent.setup();
      let removed = false;
      const client = recoveryClient(original, kestrelAnswers());
      const baseCall = client.call.bind(client);
      client.call = ((tool: Parameters<ApiClient['call']>[0], args: never, options?: never) => {
        if (tool === 'read' && removed) {
          return Promise.reject(new ApiError(404, 'not_found', 'Line not found'));
        }
        return baseCall(tool, args, options);
      }) as ApiClient['call'];

      renderApp(
        client,
        `/inspect?vault=eng&note=notes%2Fkestrel.md&line=${KESTREL_LINE_ID}&compose=replace`,
      );
      const dialog = await screen.findByRole('dialog', { name: `Correct line ${KESTREL_LINE_ID}` });
      const text = within(dialog).getByLabelText('Text');
      await user.clear(text);
      await user.click(text);
      await user.paste(`Edited wording, replacing [[Kestrel#^${KESTREL_LINE_ID}]]`);

      removed = true;
      vi.spyOn(client, 'session').mockRejectedValueOnce(
        new ApiError(401, 'refused', 'unauthorized'),
      );
      openLink('expired-1');
      expect(await screen.findByText(/To recover your draft/)).toBeVisible();

      openLink('fresh-1');
      const fallback = await screen.findByRole('region', { name: 'Recovered draft' });
      expect(fallback).toHaveTextContent('Edited wording');

      // A second restart while the error/loader is up still preserves the draft.
      vi.spyOn(client, 'session').mockRejectedValueOnce(
        new ApiError(401, 'refused', 'unauthorized'),
      );
      openLink('expired-2');
      expect(await screen.findByText(/To recover your draft/)).toBeVisible();
      removed = false;
      openLink('fresh-2');
      expect(await screen.findByText(/Draft restored/)).toBeVisible();
      expect(await screen.findByLabelText('Text')).toHaveValue(
        `Edited wording, replacing [[Kestrel#^${KESTREL_LINE_ID}]]`,
      );
    });

    it('drops compose from the URL and forgets the draft on explicit sign-out from Inspector composer', async () => {
      const user = userEvent.setup();
      const client = recoveryClient({ ...original, mode: 'hosted' }, kestrelAnswers());
      const router = renderApp(
        client,
        `/inspect?vault=eng&note=notes%2Fkestrel.md&line=${KESTREL_LINE_ID}&compose=endorse`,
      );
      const dialog = await screen.findByRole('dialog', { name: `Endorse line ${KESTREL_LINE_ID}` });
      await user.click(within(dialog).getByRole('radio', { name: 'Unsourced' }));
      await user.type(within(dialog).getByLabelText('Where the owner stated it'), 'confirmed');

      const signOut = screen.getByRole('button', { name: 'Sign out' });
      act(() => {
        signOut.click();
      });
      await screen.findByLabelText('Token');
      expect(screen.queryByText(/To recover your draft/)).toBeNull();
      expect(new URLSearchParams(router.state.location.search).get('compose')).toBeNull();
      openLink('fresh');
      await screen.findByRole('heading', { name: 'Inspector', level: 1 });
      expect(screen.queryByRole('dialog')).toBeNull();
    });

    it('recovers an Inspector Endorse draft and appends it', async () => {
      const user = userEvent.setup();
      const client = recoveryClient(original, kestrelAnswers());
      renderApp(
        client,
        `/inspect?vault=eng&note=notes%2Fkestrel.md&line=${KESTREL_LINE_ID}&compose=endorse`,
      );
      const dialog = await screen.findByRole('dialog', { name: `Endorse line ${KESTREL_LINE_ID}` });
      await user.click(within(dialog).getByRole('radio', { name: 'Unsourced' }));
      await user.type(within(dialog).getByLabelText('Where the owner stated it'), 'board sync');

      vi.spyOn(client, 'session').mockRejectedValueOnce(
        new ApiError(401, 'refused', 'unauthorized'),
      );
      openLink('expired');
      expect(await screen.findByText(/To recover your draft/)).toBeVisible();

      openLink('fresh');
      expect(await screen.findByText(/Draft restored/)).toBeVisible();
      const restored = screen.getByRole('dialog', { name: `Endorse line ${KESTREL_LINE_ID}` });
      expect(within(restored).getByLabelText('Where the owner stated it')).toHaveValue(
        'board sync',
      );
      const append = within(restored).getByRole('button', { name: 'Append' });
      await waitFor(() => expect(append).not.toHaveAttribute('aria-disabled'));
      await user.click(append);
      await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
      expect(client.calls.find((c) => c.tool === 'note_append')?.args).toMatchObject({
        observations: [expect.objectContaining({ category: 'endorsed', unsourced: 'board sync' })],
      });
    });

    it('carries correction wording and unsourced text when following the current version and survives a restart while loading', async () => {
      const user = userEvent.setup();
      const currentId = 'b2c3d4e5f6a1';
      const currentRaw = `- [supersedes] Kestrel launches on Saturday, replacing [[Kestrel#^${KESTREL_LINE_ID}]] #stated (by:alice@1a2b3c4d 2026-12-18) (unsourced - owner fiat, sync) (2026-12-18)`;
      const oldObs = {
        ...KESTREL_OBS,
        superseded_by: [
          {
            vault: 'eng',
            note: 'notes/kestrel.md',
            checksum: KESTREL_CHECKSUM,
            lines: [4, 4] as [number, number],
            line_id: currentId,
          },
        ],
      };
      const currentObs = {
        ...KESTREL_OBS,
        loc: {
          vault: 'eng',
          note: 'notes/kestrel.md',
          checksum: KESTREL_CHECKSUM,
          lines: [4, 4] as [number, number],
          line_id: currentId,
        },
        category: 'supersedes',
      };
      const replacedRead: ReadResult = {
        loc: { vault: 'eng', note: 'notes/kestrel.md', checksum: KESTREL_CHECKSUM },
        text: `# Kestrel\n\n${KESTREL_RAW}\n${currentRaw}\n`,
        truncated: false,
        lines: [oldObs, currentObs],
      };
      let holdCurrentRead = false;
      const client = recoveryClient(original, {
        ...kestrelAnswers(),
        search: {
          match: 'all',
          more: false,
          hits: [{ scope: 'notes', loc: KESTREL_OBS.loc, text: [KESTREL_RAW], line: KESTREL_OBS }],
        },
        read: replacedRead,
      });
      const baseCall = client.call.bind(client);
      client.call = ((tool: Parameters<ApiClient['call']>[0], args: never, options?: never) => {
        if (tool === 'read' && holdCurrentRead) {
          return new Promise(() => undefined);
        }
        return baseCall(tool, args, options);
      }) as ApiClient['call'];

      renderApp(client, '/status');
      await user.click(await screen.findByRole('button', { name: 'Add a memory' }));
      await user.click(await screen.findByRole('radio', { name: 'Correct a memory' }));
      await user.type(await screen.findByLabelText('Which memory is wrong?'), 'Kestrel');
      await user.click(await screen.findByRole('button', { name: /Kestrel launches on Friday/ }));
      const field = await screen.findByLabelText('What should it say instead?');
      await user.clear(field);
      await user.type(field, 'Kestrel launches on Monday');
      await user.type(screen.getByLabelText('Where or when was this said?'), 'ops call');

      // Follow "Correct the current version", then restart while that load is unresolved.
      holdCurrentRead = true;
      await user.click(await screen.findByRole('button', { name: 'Correct the current version' }));
      vi.spyOn(client, 'session').mockRejectedValueOnce(
        new ApiError(401, 'refused', 'unauthorized'),
      );
      openLink('expired');
      expect(await screen.findByText(/To recover your draft/)).toBeVisible();

      holdCurrentRead = false;
      openLink('fresh');
      expect(await screen.findByText(/Draft restored/)).toBeVisible();
      expect(await screen.findByLabelText('What should it say instead?')).toHaveValue(
        'Kestrel launches on Monday',
      );
      expect(screen.getByLabelText('Where or when was this said?')).toHaveValue('ops call');
      const save = screen.getByRole('button', { name: 'Save' });
      await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'));
      await user.click(save);
      expect(await screen.findByRole('dialog', { name: 'Memory saved' })).toBeVisible();
      const appended = client.calls.find((c) => c.tool === 'note_append');
      expect(JSON.stringify(appended?.args)).toContain(`[[Kestrel#^${currentId}]]`);
      expect(JSON.stringify(appended?.args)).not.toContain(`[[Kestrel#^${KESTREL_LINE_ID}]]`);
    });

    it('keeps an untouched superseded correction initialized from the current line without a restored notice', async () => {
      const user = userEvent.setup();
      const currentId = 'b2c3d4e5f6a1';
      const currentRaw = `- [supersedes] Kestrel launches on Saturday, replacing [[Kestrel#^${KESTREL_LINE_ID}]] #stated (by:alice@1a2b3c4d 2026-12-18) (unsourced - owner fiat, sync) (2026-12-18)`;
      const oldObs = {
        ...KESTREL_OBS,
        superseded_by: [
          {
            vault: 'eng',
            note: 'notes/kestrel.md',
            checksum: KESTREL_CHECKSUM,
            lines: [4, 4] as [number, number],
            line_id: currentId,
          },
        ],
      };
      const currentObs = {
        ...KESTREL_OBS,
        loc: {
          vault: 'eng',
          note: 'notes/kestrel.md',
          checksum: KESTREL_CHECKSUM,
          lines: [4, 4] as [number, number],
          line_id: currentId,
        },
        category: 'supersedes',
      };
      const client = recoveryClient(original, {
        ...kestrelAnswers(),
        read: {
          loc: { vault: 'eng', note: 'notes/kestrel.md', checksum: KESTREL_CHECKSUM },
          text: `# Kestrel\n\n${KESTREL_RAW}\n${currentRaw}\n`,
          truncated: false,
          lines: [oldObs, currentObs],
        },
      });
      renderApp(client, '/status');
      await user.click(await screen.findByRole('button', { name: 'Add a memory' }));
      await user.click(await screen.findByRole('radio', { name: 'Correct a memory' }));
      await user.type(await screen.findByLabelText('Which memory is wrong?'), 'Kestrel');
      await user.click(await screen.findByRole('button', { name: /Kestrel launches on Friday/ }));
      expect(await screen.findByLabelText('What should it say instead?')).toHaveValue(
        'Kestrel launches on Friday',
      );
      await user.click(await screen.findByRole('button', { name: 'Correct the current version' }));
      await waitFor(() =>
        expect(screen.getByLabelText('What should it say instead?')).toHaveValue(
          'Kestrel launches on Saturday',
        ),
      );
      expect(screen.queryByText(/Draft restored/)).toBeNull();
    });

    it('keeps a carried correction draft across a restart during Find it again', async () => {
      const user = userEvent.setup();
      let removed = false;
      const client = recoveryClient(original, kestrelAnswers());
      const baseCall = client.call.bind(client);
      client.call = ((tool: Parameters<ApiClient['call']>[0], args: never, options?: never) => {
        if (tool === 'note_append' && removed) {
          return Promise.reject(new ApiError(409, 'stale_checksum', 'stale'));
        }
        if (tool === 'read' && removed) {
          return Promise.resolve({
            loc: { vault: 'eng', note: 'notes/kestrel.md', checksum: `sha256:${'9'.repeat(64)}` },
            text: '# Kestrel\n\n- [fact] Other note content #stated (by:alice@1a2b3c4d 2026-12-17) (unsourced - owner fiat, sync) (2026-12-17)\n',
            truncated: false,
            lines: [],
          });
        }
        return baseCall(tool, args, options);
      }) as ApiClient['call'];

      renderApp(client, '/status');
      await user.click(await screen.findByRole('button', { name: 'Add a memory' }));
      await user.click(await screen.findByRole('radio', { name: 'Correct a memory' }));
      await user.type(await screen.findByLabelText('Which memory is wrong?'), 'Kestrel');
      await user.click(await screen.findByRole('button', { name: /Kestrel launches on Friday/ }));
      const field = await screen.findByLabelText('What should it say instead?');
      await user.clear(field);
      await user.type(field, 'Launch Monday');
      await user.type(screen.getByLabelText('Where or when was this said?'), 'ops call');

      // Line disappears before Save; user clicks Find it again, then restarts before choosing.
      removed = true;
      await user.click(await screen.findByRole('button', { name: 'Save' }));
      await user.click(await screen.findByRole('button', { name: 'Find it again' }));
      expect(await screen.findByLabelText('Which memory is wrong?')).toBeVisible();

      removed = false;
      vi.spyOn(client, 'session').mockRejectedValueOnce(
        new ApiError(401, 'refused', 'unauthorized'),
      );
      openLink('expired');
      expect(await screen.findByText(/To recover your draft/)).toBeVisible();

      openLink('fresh');
      expect(await screen.findByText(/Choose the memory to correct/)).toBeVisible();
      const kept = screen.getByRole('region', { name: 'Recovered draft' });
      expect(within(kept).getByText('Launch Monday')).toBeVisible();
      expect(within(kept).getByText(/ops call/)).toBeVisible();
      await user.type(screen.getByLabelText('Which memory is wrong?'), 'Kestrel');
      await user.click(await screen.findByRole('button', { name: /Kestrel launches on Friday/ }));
      expect(await screen.findByLabelText('What should it say instead?')).toHaveValue(
        'Launch Monday',
      );
      expect(screen.getByLabelText('Where or when was this said?')).toHaveValue('ops call');
    });

    it.each(['New schedule', 'Release minutes'])(
      'drops carried citations on a recovered vault switch and appends only the new selection (%s)',
      async (selection) => {
        const user = userEvent.setup();
        const vaults = ['eng', 'shared'];
        const answers = {
          ...kestrelAnswers(),
          graph: {
            ...KESTREL_GRAPH,
            vaults: vaults.map((id) => ({
              id,
              notes: 1,
              sources: [
                { title: 'Release minutes', path: `sources/${id}-minutes.md` },
                { title: 'New schedule', path: 'sources/schedule.md' },
              ],
            })),
          },
          note_append: { ...KESTREL_APPEND, vault: 'shared' },
        };
        const client = recoveryClient(
          { ...original, vaults: { read: vaults, write: vaults } },
          answers,
        );
        renderApp(client, '/inspect?compose=new');
        const form = within(await screen.findByRole('dialog', { name: 'New observation' }));
        await user.type(form.getByLabelText('Category'), 'decision');
        await user.type(form.getByLabelText('Text'), 'Ship on Monday');
        await user.type(form.getByLabelText('Source 1 title'), 'Release minutes');
        await user.type(form.getByLabelText('Source 1 place'), 'p.41');
        vi.spyOn(client, 'session').mockRejectedValueOnce(
          new ApiError(401, 'refused', 'unauthorized'),
        );
        openLink('expired');
        expect(await screen.findByText(/To recover your draft/)).toBeVisible();
        openLink('fresh');
        await screen.findByText(/Draft restored/);
        const restored = within(screen.getByRole('dialog', { name: 'New observation' }));
        expect(restored.getByLabelText('Source 1 title')).toHaveValue('Release minutes');
        await user.selectOptions(restored.getByLabelText('Vault'), 'shared');
        expect(restored.getByLabelText('Source 1 title')).toHaveValue('');
        expect(restored.getByLabelText('Source 1 place')).toHaveValue('');
        answers.read = {
          ...KESTREL_READ,
          loc: { vault: 'shared', note: 'notes/kestrel.md', checksum: KESTREL_CHECKSUM },
        };
        await user.type(restored.getByLabelText('Note'), 'notes/kestrel.md');
        const append = restored.getByRole('button', { name: 'Append' });
        expect(append).toHaveAttribute('aria-disabled', 'true');
        await user.type(restored.getByLabelText('Source 1 title'), selection);
        await waitFor(() => expect(append).not.toHaveAttribute('aria-disabled'));
        await user.click(append);
        await waitFor(() =>
          expect(client.calls.find((c) => c.tool === 'note_append')?.args).toMatchObject({
            vault: 'shared',
            observations: [{ sources: [{ title: selection }] }],
          }),
        );
      },
    );

    it('drops carried citations when the recovered Inspector line resolves to another vault', async () => {
      const user = userEvent.setup();
      const vaults = ['eng', 'shared'];
      const answers = kestrelAnswers();
      const client = recoveryClient(
        { ...original, vaults: { read: vaults, write: vaults } },
        answers,
      );
      renderApp(
        client,
        `/inspect?vault=eng&note=notes%2Fkestrel.md&line=${KESTREL_LINE_ID}&compose=replace`,
      );
      await user.type(await screen.findByLabelText('Source 1 title'), 'Release minutes');
      vi.spyOn(client, 'session').mockRejectedValueOnce(
        new ApiError(401, 'refused', 'unauthorized'),
      );
      openLink('expired');
      expect(await screen.findByText(/To recover your draft/)).toBeVisible();
      answers.read = {
        ...KESTREL_READ,
        loc: { vault: 'shared', note: 'notes/kestrel.md', checksum: KESTREL_CHECKSUM },
        lines: [{ ...KESTREL_OBS, loc: { ...KESTREL_OBS.loc, vault: 'shared' } }],
      };
      openLink('fresh');
      await screen.findByText(/Draft restored/);
      expect(screen.getByLabelText('Source 1 title')).toHaveValue('');
    });

    it('keeps a recovered New observation alive when switching vaults and losing access to the original vault', async () => {
      const user = userEvent.setup();
      const twoVaults = {
        ...original,
        vaults: { read: ['eng', 'shared'], write: ['eng', 'shared'] },
      };
      const onlyShared = {
        ...original,
        vaults: { read: ['shared'], write: ['shared'] },
      };
      const client = recoveryClient(twoVaults, {
        ...kestrelAnswers(),
        graph: {
          vaults: [
            { id: 'eng', notes: 1, sources: [] },
            { id: 'shared', notes: 1, sources: [] },
          ],
          reefs: [],
          edges: [],
          ticks: [],
          more: false,
        },
      });
      const baseCall = client.call.bind(client);
      client.call = ((tool: Parameters<ApiClient['call']>[0], args: never, options?: never) => {
        if (tool === 'read') return Promise.reject(new ApiError(404, 'not_found', 'not found'));
        return baseCall(tool, args, options);
      }) as ApiClient['call'];

      renderApp(client, '/inspect?compose=new');
      const dialog = await screen.findByRole('dialog', { name: 'New observation' });
      await user.type(within(dialog).getByLabelText('Text'), 'Vault switch draft');
      vi.spyOn(client, 'session').mockRejectedValueOnce(
        new ApiError(401, 'refused', 'unauthorized'),
      );
      openLink('expired');
      expect(await screen.findByText(/To recover your draft/)).toBeVisible();

      openLink('fresh');
      expect(await screen.findByText(/Draft restored/)).toBeVisible();
      const restored = screen.getByRole('dialog', { name: 'New observation' });
      await user.selectOptions(within(restored).getByLabelText('Vault'), 'shared');

      // Access to the original vault ("eng") is revoked while "shared" remains writable.
      vi.spyOn(client, 'session').mockResolvedValue(onlyShared);
      await user.type(within(restored).getByLabelText('Note'), 'notes/shared-note.md');
      await waitFor(() => expect(within(restored).getByLabelText('Title')).toBeEnabled());
      expect(within(restored).getByLabelText('Text')).toHaveValue('Vault switch draft');
    });

    it('gives recovery precedence over a fresh ?compose=new route opened while signed out', async () => {
      const user = userEvent.setup();
      const client = recoveryClient(original, kestrelAnswers());
      const router = renderApp(
        client,
        `/inspect?vault=eng&note=notes%2Fkestrel.md&line=${KESTREL_LINE_ID}&compose=replace`,
      );
      const dialog = await screen.findByRole('dialog', { name: `Correct line ${KESTREL_LINE_ID}` });
      const text = within(dialog).getByLabelText('Text');
      await user.clear(text);
      await user.click(text);
      await user.paste(`Recovered wins, replacing [[Kestrel#^${KESTREL_LINE_ID}]]`);

      vi.spyOn(client, 'session').mockRejectedValueOnce(
        new ApiError(401, 'refused', 'unauthorized'),
      );
      openLink('expired');
      expect(await screen.findByText(/To recover your draft/)).toBeVisible();

      // Navigate in same-document history to a fresh compose bookmark while signed out.
      await act(() => router.navigate('/inspect?compose=new'));
      openLink('fresh');
      expect(await screen.findByText(/Draft restored/)).toBeVisible();
      const dialogs = screen.getAllByRole('dialog');
      expect(dialogs).toHaveLength(1);
      expect(screen.getByRole('dialog', { name: `Correct line ${KESTREL_LINE_ID}` })).toBeVisible();
      expect(new URLSearchParams(router.state.location.search).get('compose')).toBeNull();

      // Navigating back to a ?compose=new history entry while recovery stays open still keeps 1 dialog.
      await act(() => router.navigate('/inspect?compose=new'));
      expect(screen.getAllByRole('dialog')).toHaveLength(1);
      expect(screen.getByRole('dialog', { name: `Correct line ${KESTREL_LINE_ID}` })).toBeVisible();
    });

    it('blocks Append on a recovered Inspector composer when viewing a past as_of date', async () => {
      const user = userEvent.setup();
      const client = recoveryClient(original, kestrelAnswers());
      const router = renderApp(
        client,
        `/inspect?vault=eng&note=notes%2Fkestrel.md&line=${KESTREL_LINE_ID}&compose=replace`,
      );
      const dialog = await screen.findByRole('dialog', { name: `Correct line ${KESTREL_LINE_ID}` });
      const text = within(dialog).getByLabelText('Text');
      await user.clear(text);
      await user.click(text);
      await user.paste(`Historical write, replacing [[Kestrel#^${KESTREL_LINE_ID}]]`);
      await user.click(within(dialog).getByRole('radio', { name: 'Unsourced' }));
      await user.type(within(dialog).getByLabelText('Where the owner stated it'), 'review');

      vi.spyOn(client, 'session').mockRejectedValueOnce(
        new ApiError(401, 'refused', 'unauthorized'),
      );
      openLink('expired');
      expect(await screen.findByText(/To recover your draft/)).toBeVisible();

      await act(() =>
        router.navigate('/inspect?vault=eng&note=notes%2Fkestrel.md&as_of=2026-12-17'),
      );
      openLink('fresh');
      expect(await screen.findByText(/Draft restored/)).toBeVisible();
      const restoredDialog = screen.getByRole('dialog', {
        name: `Correct line ${KESTREL_LINE_ID}`,
      });
      const append = within(restoredDialog).getByRole('button', { name: 'Append' });
      expect(append).toHaveAttribute('aria-disabled', 'true');
      expect(
        within(restoredDialog).getByText(/Writes are off while you view a past date/),
      ).toBeVisible();
      client.calls.length = 0;
      await user.click(append);
      expect(client.calls.filter((c) => c.tool === 'note_append')).toEqual([]);
    });

    it('never restores a scrubbed #token= fragment when stripping compose from the URL', async () => {
      const user = userEvent.setup();
      const client = recoveryClient(original, kestrelAnswers());
      const router = renderApp(
        client,
        `/inspect?vault=eng&note=notes%2Fkestrel.md&line=${KESTREL_LINE_ID}&compose=replace#token=secret_token`,
      );
      const dialog = await screen.findByRole('dialog', { name: `Correct line ${KESTREL_LINE_ID}` });
      await user.click(within(dialog).getByRole('radio', { name: 'Unsourced' }));
      await user.type(within(dialog).getByLabelText('Where the owner stated it'), 'sync');

      vi.spyOn(client, 'session').mockRejectedValueOnce(
        new ApiError(401, 'refused', 'unauthorized'),
      );
      openLink('expired');
      await screen.findByText(/To recover your draft/);
      expect(new URLSearchParams(router.state.location.search).get('compose')).toBeNull();
      expect(router.state.location.hash).not.toContain('secret_token');
    });

    it('handles an HTTP 401 session check before a recovered Inspector append without sending note_append', async () => {
      const user = userEvent.setup();
      let refuseBound = false;
      let appendCalls = 0;
      vi.stubGlobal(
        'fetch',
        vi.fn<typeof globalThis.fetch>((url, init) => {
          const path = typeof url === 'string' ? url.split('?')[0] : '';
          if (path === '/api/session') {
            if (refuseBound) {
              return Promise.resolve(
                Response.json(
                  { error: { code: 'refused', message: 'unauthorized' } },
                  { status: 401 },
                ),
              );
            }
            return Promise.resolve(
              Response.json(original, { headers: { 'Exograph-Root-Id': original.rootId } }),
            );
          }
          if (path === '/api/session/new') return Promise.resolve(Response.json({ session: 'w1' }));
          if (path?.startsWith('/api/session/') && init?.method === 'DELETE')
            return Promise.resolve(Response.json({ closed: true }));
          if (path === '/api/graph') return Promise.resolve(Response.json(KESTREL_GRAPH));
          if (path === '/api/read') return Promise.resolve(Response.json(KESTREL_READ));
          if (path === '/api/note_append') {
            appendCalls += 1;
            return Promise.resolve(
              Response.json(
                { error: { code: 'internal', message: 'unexpected' } },
                { status: 500 },
              ),
            );
          }
          return new Promise(() => undefined);
        }),
      );
      try {
        window.sessionStorage.setItem('exograph.token', 'initial');
        const router = createMemoryRouter(ROUTES, {
          initialEntries: [
            `/inspect?vault=eng&note=notes%2Fkestrel.md&line=${KESTREL_LINE_ID}&compose=replace`,
          ],
        });
        render(
          <ThemeProvider>
            <SessionProvider>
              <RouterProvider router={router} />
            </SessionProvider>
          </ThemeProvider>,
        );
        const dialog = await screen.findByRole('dialog', {
          name: `Correct line ${KESTREL_LINE_ID}`,
        });
        const text = within(dialog).getByLabelText('Text');
        await user.clear(text);
        await user.click(text);
        await user.paste(`Private401, replacing [[Kestrel#^${KESTREL_LINE_ID}]]`);
        await user.click(within(dialog).getByRole('radio', { name: 'Unsourced' }));
        await user.type(within(dialog).getByLabelText('Where the owner stated it'), 'call');

        openLink('fresh');
        expect(await screen.findByText(/Draft restored/)).toBeVisible();
        const append = screen.getByRole('button', { name: 'Append' });
        await waitFor(() => expect(append).not.toHaveAttribute('aria-disabled'));

        refuseBound = true;
        await user.click(append);
        await screen.findByLabelText('Token');
        expect(window.sessionStorage.getItem('exograph.token')).toBeNull();
        expect(await screen.findByText(/To recover your draft/)).toBeVisible();
        expect(appendCalls).toBe(0);
      } finally {
        vi.unstubAllGlobals();
      }
    });

    it('returns focus to the Inspector heading when cancelling a recovered standalone New observation', async () => {
      const user = userEvent.setup();
      const client = recoveryClient(original, kestrelAnswers());
      renderApp(client, '/inspect?compose=new');
      const dialog = await screen.findByRole('dialog', { name: 'New observation' });
      await user.type(within(dialog).getByLabelText('Text'), 'Cancel focus test');
      vi.spyOn(client, 'session').mockRejectedValueOnce(
        new ApiError(401, 'refused', 'unauthorized'),
      );
      openLink('expired');
      expect(await screen.findByText(/To recover your draft/)).toBeVisible();

      openLink('fresh');
      expect(await screen.findByText(/Draft restored/)).toBeVisible();
      await user.keyboard('{Escape}');
      await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
      await waitFor(() =>
        expect(screen.getByRole('heading', { name: 'Inspector', level: 1 })).toHaveFocus(),
      );
    });

    it('blocks a recovered Inspector append when an outstanding session confirmation resolves to another root before next sign-in', async () => {
      const user = userEvent.setup();
      const client = recoveryClient(original, kestrelAnswers());
      renderApp(
        client,
        `/inspect?vault=eng&note=notes%2Fkestrel.md&line=${KESTREL_LINE_ID}&compose=replace`,
      );
      const dialog = await screen.findByRole('dialog', { name: `Correct line ${KESTREL_LINE_ID}` });
      const text = within(dialog).getByLabelText('Text');
      await user.clear(text);
      await user.click(text);
      await user.paste(`Privatewords, replacing [[Kestrel#^${KESTREL_LINE_ID}]]`);
      await user.click(within(dialog).getByRole('radio', { name: 'Unsourced' }));
      await user.type(within(dialog).getByLabelText('Where the owner stated it'), 'Privatecall');

      vi.spyOn(client, 'session').mockRejectedValueOnce(
        new ApiError(401, 'refused', 'unauthorized'),
      );
      openLink('expired');
      expect(await screen.findByText(/To recover your draft/)).toBeVisible();

      openLink('fresh');
      expect(await screen.findByText(/Draft restored/)).toBeVisible();
      const append = screen.getByRole('button', { name: 'Append' });
      await waitFor(() => expect(append).not.toHaveAttribute('aria-disabled'));

      // Hold the pre-append session check and resolve it to another root before any new sign-in.
      let resolveCheck!: (value: typeof other) => void;
      const pendingCheck = new Promise<typeof other>((resolve) => {
        resolveCheck = resolve;
      });
      client.calls.length = 0;
      vi.spyOn(client, 'session').mockReturnValueOnce(pendingCheck);
      await user.click(append);
      resolveCheck(other);
      await screen.findByLabelText('Token');
      expect(screen.queryByText(/To recover your draft/)).toBeNull();
      expect(JSON.stringify(client.calls)).not.toMatch(/private(words|call)/i);
    });

    it('recovers evidence-only source edits in Inspector Correct across a restart', async () => {
      const user = userEvent.setup();
      const client = recoveryClient(original, kestrelAnswers());
      renderApp(
        client,
        `/inspect?vault=eng&note=notes%2Fkestrel.md&line=${KESTREL_LINE_ID}&compose=replace`,
      );
      const dialog = await screen.findByRole('dialog', { name: `Correct line ${KESTREL_LINE_ID}` });
      // Leave generated wording intact; only enter a source title and location.
      await user.type(within(dialog).getByLabelText('Source 1 title'), 'Release minutes');
      await user.type(within(dialog).getByLabelText('Source 1 place'), 'p.41');

      vi.spyOn(client, 'session').mockRejectedValueOnce(
        new ApiError(401, 'refused', 'unauthorized'),
      );
      openLink('expired');
      expect(await screen.findByText(/To recover your draft/)).toBeVisible();

      openLink('fresh');
      expect(await screen.findByText(/Draft restored/)).toBeVisible();
      const restored = screen.getByRole('dialog', { name: `Correct line ${KESTREL_LINE_ID}` });
      expect(within(restored).getByLabelText('Source 1 title')).toHaveValue('Release minutes');
      expect(within(restored).getByLabelText('Source 1 place')).toHaveValue('p.41');
    });

    it('recovers source selection edits in Quick Capture Correct across a restart', async () => {
      const user = userEvent.setup();
      const client = recoveryClient(
        { ...original },
        {
          ...kestrelAnswers(),
          graph: {
            vaults: [
              {
                id: 'eng',
                notes: 1,
                sources: [{ title: 'Release minutes', path: 'sources/release-minutes.md' }],
              },
            ],
            reefs: [],
            edges: [],
            ticks: [],
            more: false,
          },
        },
      );
      renderApp(client, '/status');
      await user.click(await screen.findByRole('button', { name: 'Add a memory' }));
      await user.click(await screen.findByRole('radio', { name: 'Correct a memory' }));
      await user.type(await screen.findByLabelText('Which memory is wrong?'), 'Kestrel');
      await user.click(await screen.findByRole('button', { name: /Kestrel launches on Friday/ }));
      await screen.findByLabelText('What should it say instead?');
      await user.click(screen.getByRole('radio', { name: 'It is written in a source' }));
      await user.selectOptions(await screen.findByLabelText('Source'), 'Release minutes');

      vi.spyOn(client, 'session').mockRejectedValueOnce(
        new ApiError(401, 'refused', 'unauthorized'),
      );
      openLink('expired');
      expect(await screen.findByText(/To recover your draft/)).toBeVisible();

      openLink('fresh');
      expect(await screen.findByText(/Draft restored/)).toBeVisible();
      expect(await screen.findByLabelText('Source')).toHaveValue('Release minutes');
    });

    it('does not reopen a blank URL composer when a second restart discards recovery after navigating to ?compose=new', async () => {
      const user = userEvent.setup();
      const client = recoveryClient(original, kestrelAnswers());
      const router = renderApp(
        client,
        `/inspect?vault=eng&note=notes%2Fkestrel.md&line=${KESTREL_LINE_ID}&compose=replace`,
      );
      const dialog = await screen.findByRole('dialog', { name: `Correct line ${KESTREL_LINE_ID}` });
      const text = within(dialog).getByLabelText('Text');
      await user.clear(text);
      await user.click(text);
      await user.paste(`Draft before discard, replacing [[Kestrel#^${KESTREL_LINE_ID}]]`);

      vi.spyOn(client, 'session').mockRejectedValueOnce(
        new ApiError(401, 'refused', 'unauthorized'),
      );
      openLink('expired');
      expect(await screen.findByText(/To recover your draft/)).toBeVisible();

      openLink('fresh');
      expect(await screen.findByText(/Draft restored/)).toBeVisible();

      // Navigate via history to /inspect?compose=new while recovery is open, then sign in on another root.
      await act(() => router.navigate('/inspect?compose=new'));
      vi.spyOn(client, 'session').mockResolvedValue(other);
      openLink('other-root');
      await screen.findByRole('heading', { name: 'Inspector', level: 1 });
      expect(screen.queryByRole('dialog')).toBeNull();
      expect(new URLSearchParams(router.state.location.search).get('compose')).toBeNull();
    });

    it('blocks Append when switching to a past as_of date while the bound session confirmation is pending', async () => {
      const user = userEvent.setup();
      const client = recoveryClient(original, kestrelAnswers());
      const router = renderApp(
        client,
        `/inspect?vault=eng&note=notes%2Fkestrel.md&line=${KESTREL_LINE_ID}&compose=replace`,
      );
      const dialog = await screen.findByRole('dialog', { name: `Correct line ${KESTREL_LINE_ID}` });
      const text = within(dialog).getByLabelText('Text');
      await user.clear(text);
      await user.click(text);
      await user.paste(`Race as_of write, replacing [[Kestrel#^${KESTREL_LINE_ID}]]`);
      await user.click(within(dialog).getByRole('radio', { name: 'Unsourced' }));
      await user.type(within(dialog).getByLabelText('Where the owner stated it'), 'review');

      vi.spyOn(client, 'session').mockRejectedValueOnce(
        new ApiError(401, 'refused', 'unauthorized'),
      );
      openLink('expired');
      expect(await screen.findByText(/To recover your draft/)).toBeVisible();

      openLink('fresh');
      expect(await screen.findByText(/Draft restored/)).toBeVisible();
      const restored = screen.getByRole('dialog', { name: `Correct line ${KESTREL_LINE_ID}` });
      const append = within(restored).getByRole('button', { name: 'Append' });
      await waitFor(() => expect(append).not.toHaveAttribute('aria-disabled'));

      let resolveCheck!: (value: typeof original) => void;
      const pendingCheck = new Promise<typeof original>((resolve) => {
        resolveCheck = resolve;
      });
      client.calls.length = 0;
      vi.spyOn(client, 'session').mockReturnValueOnce(pendingCheck);
      await user.click(append);

      // Navigate to a past as_of date before the session confirmation settles.
      await act(() =>
        router.navigate('/inspect?vault=eng&note=notes%2Fkestrel.md&as_of=2026-12-17'),
      );
      resolveCheck(original);

      await waitFor(() => expect(append).toHaveAttribute('aria-disabled', 'true'));
      expect(client.calls.filter((c) => c.tool === 'note_append')).toEqual([]);
      expect(within(restored).getByLabelText('Text')).toHaveValue(
        `Race as_of write, replacing [[Kestrel#^${KESTREL_LINE_ID}]]`,
      );
    });

    it('initializes from the current line when a superseded correction is edited and reverted back to the original words', async () => {
      const user = userEvent.setup();
      const currentId = 'b2c3d4e5f6a1';
      const currentRaw = `- [supersedes] Kestrel launches on Saturday, replacing [[Kestrel#^${KESTREL_LINE_ID}]] #stated (by:alice@1a2b3c4d 2026-12-18) (unsourced - owner fiat, sync) (2026-12-18)`;
      const oldObs = {
        ...KESTREL_OBS,
        superseded_by: [
          {
            vault: 'eng',
            note: 'notes/kestrel.md',
            checksum: KESTREL_CHECKSUM,
            lines: [4, 4] as [number, number],
            line_id: currentId,
          },
        ],
      };
      const currentObs = {
        ...KESTREL_OBS,
        loc: {
          vault: 'eng',
          note: 'notes/kestrel.md',
          checksum: KESTREL_CHECKSUM,
          lines: [4, 4] as [number, number],
          line_id: currentId,
        },
        category: 'supersedes',
      };
      const client = recoveryClient(original, {
        ...kestrelAnswers(),
        read: {
          loc: { vault: 'eng', note: 'notes/kestrel.md', checksum: KESTREL_CHECKSUM },
          text: `# Kestrel\n\n${KESTREL_RAW}\n${currentRaw}\n`,
          truncated: false,
          lines: [oldObs, currentObs],
        },
      });
      renderApp(client, '/status');
      await user.click(await screen.findByRole('button', { name: 'Add a memory' }));
      await user.click(await screen.findByRole('radio', { name: 'Correct a memory' }));
      await user.type(await screen.findByLabelText('Which memory is wrong?'), 'Kestrel');
      await user.click(await screen.findByRole('button', { name: /Kestrel launches on Friday/ }));
      const field = await screen.findByLabelText('What should it say instead?');
      await user.type(field, '!');
      await user.keyboard('{Backspace}');
      expect(field).toHaveValue('Kestrel launches on Friday');
      await user.click(await screen.findByRole('button', { name: 'Correct the current version' }));
      await waitFor(() =>
        expect(screen.getByLabelText('What should it say instead?')).toHaveValue(
          'Kestrel launches on Saturday',
        ),
      );
      expect(screen.queryByText(/Draft restored/)).toBeNull();
    });

    it('discards correction drafts when a different caller signs in or vault access is lost', async () => {
      const user = userEvent.setup();
      const differentCaller = {
        ...original,
        caller: {
          actor: 'person:bob',
          chain: ['person:bob'],
          identity_trust: 'local' as const,
        },
      };
      const readOnlyAccess = {
        ...original,
        vaults: { read: ['eng'], write: [] },
      };
      const writeOnlyAccess = {
        ...original,
        vaults: { read: [], write: ['eng'] },
      };

      for (const nextSession of [differentCaller, readOnlyAccess, writeOnlyAccess]) {
        // Quick Capture Correct
        {
          const client = recoveryClient(original, kestrelAnswers());
          renderApp(client, '/status');
          await user.click(await screen.findByRole('button', { name: 'Add a memory' }));
          await user.click(await screen.findByRole('radio', { name: 'Correct a memory' }));
          await user.type(await screen.findByLabelText('Which memory is wrong?'), 'Kestrel');
          await user.click(
            await screen.findByRole('button', { name: /Kestrel launches on Friday/ }),
          );
          const field = await screen.findByLabelText('What should it say instead?');
          await user.clear(field);
          await user.type(field, 'Private quick correction');

          vi.spyOn(client, 'session').mockRejectedValueOnce(
            new ApiError(401, 'refused', 'unauthorized'),
          );
          openLink('expired');
          expect(await screen.findByText(/To recover your draft/)).toBeVisible();

          client.calls.length = 0;
          vi.spyOn(client, 'session').mockResolvedValue(nextSession);
          openLink('next');
          await screen.findByRole('heading', { name: 'Status', level: 1 });
          expect(screen.queryByRole('dialog')).toBeNull();
          expect(screen.queryByText(/Private quick correction/)).toBeNull();
          expect(client.calls.filter((c) => c.tool === 'note_append')).toEqual([]);
          expect(JSON.stringify(client.calls)).not.toContain('Private quick correction');
          cleanup();
        }

        // Inspector Correct
        {
          const client = recoveryClient(original, kestrelAnswers());
          renderApp(
            client,
            `/inspect?vault=eng&note=notes%2Fkestrel.md&line=${KESTREL_LINE_ID}&compose=replace`,
          );
          const dialog = await screen.findByRole('dialog', {
            name: `Correct line ${KESTREL_LINE_ID}`,
          });
          const text = within(dialog).getByLabelText('Text');
          await user.clear(text);
          await user.click(text);
          await user.paste(
            `Private inspector correction, replacing [[Kestrel#^${KESTREL_LINE_ID}]]`,
          );

          vi.spyOn(client, 'session').mockRejectedValueOnce(
            new ApiError(401, 'refused', 'unauthorized'),
          );
          openLink('expired');
          expect(await screen.findByText(/To recover your draft/)).toBeVisible();

          client.calls.length = 0;
          vi.spyOn(client, 'session').mockResolvedValue(nextSession);
          openLink('next');
          await screen.findByRole('heading', { name: 'Inspector', level: 1 });
          expect(screen.queryByRole('dialog')).toBeNull();
          expect(screen.queryByText(/Private inspector correction/)).toBeNull();
          expect(client.calls.filter((c) => c.tool === 'note_append')).toEqual([]);
          expect(JSON.stringify(client.calls)).not.toContain('Private inspector correction');
          cleanup();
        }
      }
    });

    it('confirms root identity before sending note_append from an original Quick Capture or Inspector correction', async () => {
      const user = userEvent.setup();

      // Original Quick Capture Correct: root B answers /api/session before Save sends note_append.
      {
        const client = recoveryClient({ ...original }, kestrelAnswers());
        renderApp(client, '/status');
        await user.click(await screen.findByRole('button', { name: 'Add a memory' }));
        await user.click(await screen.findByRole('radio', { name: 'Correct a memory' }));
        await user.type(await screen.findByLabelText('Which memory is wrong?'), 'Kestrel');
        await user.click(await screen.findByRole('button', { name: /Kestrel launches on Friday/ }));
        const field = await screen.findByLabelText('What should it say instead?');
        await user.clear(field);
        await user.type(field, 'Original secret quick wording');
        await user.type(screen.getByLabelText('Where or when was this said?'), 'secret call');
        const save = screen.getByRole('button', { name: 'Save' });
        await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'));

        client.calls.length = 0;
        vi.spyOn(client, 'session').mockResolvedValue(other);
        await user.click(save);
        await screen.findByLabelText('Token');
        expect(screen.queryByText(/To recover your draft/)).toBeNull();
        expect(client.calls.filter((c) => c.tool === 'note_append')).toEqual([]);
        expect(JSON.stringify(client.calls)).not.toContain('Original secret quick wording');
        cleanup();
      }

      // Original Inspector Correct: root B answers /api/session before Append sends note_append.
      {
        let activeSession = { ...original };
        const client = recoveryClient(activeSession, kestrelAnswers());
        vi.spyOn(client, 'session').mockImplementation(() => Promise.resolve(activeSession));
        renderApp(
          client,
          `/inspect?vault=eng&note=notes%2Fkestrel.md&line=${KESTREL_LINE_ID}&compose=replace`,
        );
        const dialog = await screen.findByRole('dialog', {
          name: `Correct line ${KESTREL_LINE_ID}`,
        });
        const text = within(dialog).getByLabelText('Text');
        await user.clear(text);
        await user.click(text);
        await user.paste(
          `Original secret inspector wording, replacing [[Kestrel#^${KESTREL_LINE_ID}]]`,
        );
        await user.click(within(dialog).getByRole('radio', { name: 'Unsourced' }));
        await user.type(within(dialog).getByLabelText('Where the owner stated it'), 'secret call');
        const append = within(dialog).getByRole('button', { name: 'Append' });
        await waitFor(() => expect(append).not.toHaveAttribute('aria-disabled'));

        client.calls.length = 0;
        activeSession = other;
        await user.click(append);
        await screen.findByLabelText('Token');
        expect(screen.queryByText(/To recover your draft/)).toBeNull();
        expect(client.calls.filter((c) => c.tool === 'note_append')).toEqual([]);
        expect(JSON.stringify(client.calls)).not.toContain('Original secret inspector wording');
        cleanup();
      }
    });

    it.each(['Quick Capture', 'Inspector'])(
      'keeps only the selected original as a reminder across repeated %s recoveries',
      async (form) => {
        const user = userEvent.setup();
        const answers = kestrelAnswers();
        answers.read = {
          ...KESTREL_READ,
          text: KESTREL_READ.text.replace(
            '(unsourced - owner fiat, planning call)',
            'src:[[Agenda]] src:[[Release minutes]] p.41',
          ),
          lines: [
            {
              ...KESTREL_OBS,
              sources: [
                { target: 'Agenda', resolved: true },
                { target: 'Release minutes', at: 'p.41', resolved: true },
              ],
            },
          ],
        };
        const client = recoveryClient(original, answers);
        if (form === 'Quick Capture') {
          renderApp(client, '/status');
          await user.click(await screen.findByRole('button', { name: 'Add a memory' }));
          await user.click(await screen.findByRole('radio', { name: 'Correct a memory' }));
          await user.type(await screen.findByLabelText('Which memory is wrong?'), 'Kestrel');
          await user.click(
            await screen.findByRole('button', { name: /Kestrel launches on Friday/ }),
          );
        } else {
          renderApp(
            client,
            `/inspect?vault=eng&note=notes%2Fkestrel.md&line=${KESTREL_LINE_ID}&compose=replace`,
          );
        }
        await user.click(await screen.findByRole('checkbox', { name: /Release minutes/ }));

        const restart = async (attempt: number) => {
          vi.spyOn(client, 'session').mockRejectedValueOnce(
            new ApiError(401, 'refused', 'unauthorized'),
          );
          openLink(`expired-${attempt}`);
          expect(await screen.findByText(/To recover your draft/)).toBeVisible();
          openLink(`fresh-${attempt}`);
        };
        for (const attempt of [1, 2]) {
          await restart(attempt);
          const reminder = await screen.findByText(/Draft restored/);
          expect(reminder).toHaveTextContent(
            'Confirm previously checked original sources again: Release minutes (p.41).',
          );
          expect(reminder).not.toHaveTextContent('Agenda');
          expect(screen.getByRole('checkbox', { name: /Release minutes/ })).not.toBeChecked();
          expect(screen.getByRole('checkbox', { name: /Agenda/ })).not.toBeChecked();
        }
        answers.read = { ...KESTREL_READ, lines: [] };
        await restart(3);
        const fallback = await screen.findByRole('region', { name: 'Recovered draft' });
        expect(fallback).toHaveTextContent('Sources: Release minutes (p.41)');
        expect(fallback).not.toHaveTextContent('Agenda');
      },
    );

    it('keeps original line sources unchecked after recovery so they require renewed confirmation', async () => {
      const user = userEvent.setup();
      const sourcedObs = {
        ...KESTREL_OBS,
        sources: [{ target: 'Release minutes', at: 'p.41' }],
      };
      const sourcedRead = {
        ...KESTREL_READ,
        text: `# Kestrel\n\n- [fact] Kestrel launches on Friday #stated (by:alice@1a2b3c4d 2026-12-17) src:[[Release minutes]] p.41 (2026-12-17)\n`,
        lines: [sourcedObs],
      };
      const client = recoveryClient(
        { ...original },
        {
          ...kestrelAnswers(),
          read: sourcedRead,
        },
      );
      renderApp(
        client,
        `/inspect?vault=eng&note=notes%2Fkestrel.md&line=${KESTREL_LINE_ID}&compose=replace`,
      );
      const dialog = await screen.findByRole('dialog', { name: `Correct line ${KESTREL_LINE_ID}` });
      const origBox = within(dialog).getByRole('checkbox', { name: /Release minutes/ });
      expect(origBox).not.toBeChecked();
      await user.click(origBox);
      expect(origBox).toBeChecked();

      vi.spyOn(client, 'session').mockRejectedValueOnce(
        new ApiError(401, 'refused', 'unauthorized'),
      );
      openLink('expired');
      expect(await screen.findByText(/To recover your draft/)).toBeVisible();

      openLink('fresh');
      expect(await screen.findByText(/Draft restored/)).toBeVisible();
      expect(
        screen.getByText(/Confirm previously checked original sources again: Release minutes/),
      ).toBeVisible();
      const restored = screen.getByRole('dialog', { name: `Correct line ${KESTREL_LINE_ID}` });
      const restoredBox = within(restored).getByRole('checkbox', { name: /Release minutes/ });
      expect(restoredBox).not.toBeChecked();
      const append = within(restored).getByRole('button', { name: 'Append' });
      expect(append).toHaveAttribute('aria-disabled', 'true');
    });

    it('preserves evidence-only edits while initializing untouched wording from the current version', async () => {
      const user = userEvent.setup();
      const currentId = 'b2c3d4e5f6a1';
      const currentRaw = `- [supersedes] Kestrel launches on Saturday, replacing [[Kestrel#^${KESTREL_LINE_ID}]] #stated (by:alice@1a2b3c4d 2026-12-18) (unsourced - owner fiat, sync) (2026-12-18)`;
      const oldObs = {
        ...KESTREL_OBS,
        superseded_by: [
          {
            vault: 'eng',
            note: 'notes/kestrel.md',
            checksum: KESTREL_CHECKSUM,
            lines: [4, 4] as [number, number],
            line_id: currentId,
          },
        ],
      };
      const currentObs = {
        ...KESTREL_OBS,
        loc: {
          vault: 'eng',
          note: 'notes/kestrel.md',
          checksum: KESTREL_CHECKSUM,
          lines: [4, 4] as [number, number],
          line_id: currentId,
        },
        category: 'supersedes',
      };
      const client = recoveryClient(
        { ...original },
        {
          ...kestrelAnswers(),
          read: {
            loc: { vault: 'eng', note: 'notes/kestrel.md', checksum: KESTREL_CHECKSUM },
            text: `# Kestrel\n\n${KESTREL_RAW}\n${currentRaw}\n`,
            truncated: false,
            lines: [oldObs, currentObs],
          },
        },
      );
      renderApp(client, '/status');
      await user.click(await screen.findByRole('button', { name: 'Add a memory' }));
      await user.click(await screen.findByRole('radio', { name: 'Correct a memory' }));
      await user.type(await screen.findByLabelText('Which memory is wrong?'), 'Kestrel');
      await user.click(await screen.findByRole('button', { name: /Kestrel launches on Friday/ }));
      await screen.findByLabelText('What should it say instead?');
      // Change only evidence, leaving wording untouched.
      await user.type(screen.getByLabelText('Where or when was this said?'), 'release review');
      await user.click(await screen.findByRole('button', { name: 'Correct the current version' }));

      await waitFor(() =>
        expect(screen.getByLabelText('What should it say instead?')).toHaveValue(
          'Kestrel launches on Saturday',
        ),
      );
      expect(screen.getByLabelText('Where or when was this said?')).toHaveValue('release review');
      expect(screen.queryByText(/Draft restored/)).toBeNull();
    });

    it('clears vault-specific source citations when Find it again selects a line in another vault', async () => {
      const user = userEvent.setup();
      const twoVaults = {
        ...original,
        vaults: { read: ['eng', 'shared'], write: ['eng', 'shared'] },
      };
      const sharedLineId = 'c3d4e5f6a1b2';
      const sharedRaw =
        '- [fact] Shared release date is Friday #stated (by:alice@1a2b3c4d 2026-12-17) (unsourced - owner fiat, sync) (2026-12-17)';
      const sharedObs = {
        ...KESTREL_OBS,
        loc: {
          vault: 'shared',
          note: 'notes/release.md',
          checksum: KESTREL_CHECKSUM,
          lines: [3, 3] as [number, number],
          line_id: sharedLineId,
        },
      };
      let gone = false;
      const client = recoveryClient(twoVaults, {
        ...kestrelAnswers(),
        graph: {
          vaults: [
            {
              id: 'eng',
              notes: 1,
              sources: [{ title: 'Release minutes', path: 'sources/eng-minutes.md' }],
            },
            {
              id: 'shared',
              notes: 1,
              sources: [{ title: 'Release minutes', path: 'sources/shared-minutes.md' }],
            },
          ],
          reefs: [],
          edges: [],
          ticks: [],
          more: false,
        },
      });
      const baseCall = client.call.bind(client);
      client.call = ((tool: Parameters<ApiClient['call']>[0], args: never, options?: never) => {
        if (tool === 'read') {
          const readArgs = args as ReadArgs;
          if (readArgs.vault === 'shared') {
            return Promise.resolve({
              loc: { vault: 'shared', note: 'notes/release.md', checksum: KESTREL_CHECKSUM },
              text: `# Release\n\n${sharedRaw}\n`,
              truncated: false,
              lines: [sharedObs],
            });
          }
          if (gone) {
            return Promise.reject(new ApiError(404, 'not_found', 'gone'));
          }
        }
        if (tool === 'search' && gone) {
          return Promise.resolve({
            hits: [{ text: [sharedRaw], line: sharedObs }],
            more: false,
            match: 'all',
          });
        }
        return baseCall(tool, args, options);
      }) as ApiClient['call'];

      renderApp(client, '/status');
      await user.click(await screen.findByRole('button', { name: 'Add a memory' }));
      await user.click(await screen.findByRole('radio', { name: 'Correct a memory' }));
      await user.type(await screen.findByLabelText('Which memory is wrong?'), 'Kestrel');
      await user.click(await screen.findByRole('button', { name: /Kestrel launches on Friday/ }));
      await screen.findByLabelText('What should it say instead?');
      await user.click(screen.getByRole('radio', { name: 'It is written in a source' }));
      await user.selectOptions(await screen.findByLabelText('Source'), 'Release minutes');

      // Line disappears; restart and recover -> LoadLine fails -> Find it again -> select line in shared.
      gone = true;
      vi.spyOn(client, 'session').mockRejectedValueOnce(
        new ApiError(401, 'refused', 'unauthorized'),
      );
      openLink('expired');
      expect(await screen.findByText(/To recover your draft/)).toBeVisible();

      openLink('fresh');
      await user.click(await screen.findByRole('button', { name: 'Find it again' }));
      await user.type(await screen.findByLabelText('Which memory is wrong?'), 'Shared');
      await user.click(
        await screen.findByRole('button', { name: /Shared release date is Friday/ }),
      );
      expect(await screen.findByLabelText('Source')).toHaveValue('');
    });

    it('sends DELETE for the write session when cancelling a recovered Inspector correction', async () => {
      const user = userEvent.setup();
      const client = recoveryClient({ ...original }, kestrelAnswers());
      renderApp(
        client,
        `/inspect?vault=eng&note=notes%2Fkestrel.md&line=${KESTREL_LINE_ID}&compose=replace`,
      );
      const dialog = await screen.findByRole('dialog', { name: `Correct line ${KESTREL_LINE_ID}` });
      const text = within(dialog).getByLabelText('Text');
      await user.clear(text);
      await user.click(text);
      await user.paste(`Cancel cleanup test, replacing [[Kestrel#^${KESTREL_LINE_ID}]]`);

      vi.spyOn(client, 'session').mockRejectedValueOnce(
        new ApiError(401, 'refused', 'unauthorized'),
      );
      openLink('expired');
      expect(await screen.findByText(/To recover your draft/)).toBeVisible();

      openLink('fresh');
      expect(await screen.findByText(/Draft restored/)).toBeVisible();
      // Wait for the recovered composer's write session to open and read the note.
      await waitFor(() => expect(client.sessions.opened.length).toBeGreaterThanOrEqual(2));
      const recoveredSessionId = client.sessions.opened.at(-1);
      expect(recoveredSessionId).toBeDefined();
      client.sessions.closed.length = 0;

      await user.keyboard('{Escape}');
      await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
      await waitFor(() => expect(client.sessions.closed).toContain(recoveredSessionId));
    });
  });
});

describe('the keyboard', () => {
  it('opens the keyboard map on ?, and gives focus back on Escape', async () => {
    const user = userEvent.setup();
    renderApp(fakeClient());
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    const help = screen.getByRole('button', { name: 'Keyboard map' });
    help.focus();
    await user.keyboard('?');
    const map = screen.getByRole('dialog', { name: 'Keyboard map' });
    expect(
      within(map)
        .getAllByRole('row')
        .map((row) => row.textContent),
    ).toEqual(expect.arrayContaining(['/Search', '?This map', 'gsSearch', 'gtStatus']));
    expect(within(map).getByRole('switch', { name: 'Character key shortcuts' })).toHaveFocus();
    // The frame behind it can be neither reached nor read.
    expect(help.closest('[inert]')).not.toBeNull();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(help).toHaveFocus();
  });

  it('keeps Tab inside a dialog', async () => {
    const user = userEvent.setup();
    renderApp(fakeClient());
    await user.click(await screen.findByRole('button', { name: 'Keyboard map' }));
    const map = screen.getByRole('dialog', { name: 'Keyboard map' });
    const close = within(map).getByRole('button', { name: 'Close' });
    close.focus();
    await user.tab();
    expect(within(map).getByRole('switch')).toHaveFocus();
    await user.tab({ shift: true });
    expect(close).toHaveFocus();
  });

  it('goes to a view on g and its key, and moves focus to its heading', async () => {
    const user = userEvent.setup();
    const router = renderApp(fakeClient({ status: STATUS }));
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('gt');
    expect(router.state.location.pathname).toBe('/status');
    expect(await screen.findByRole('heading', { name: 'Status', level: 1 })).toHaveFocus();
    await user.keyboard('gx');
    expect(router.state.location.pathname).toBe('/status');
  });

  it('opens the palette on /, but not while typing', async () => {
    const user = userEvent.setup();
    renderApp(fakeClient());
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('/');
    const input = within(screen.getByRole('dialog')).getByRole('combobox');
    // In the palette's own field, / and g are text.
    await user.keyboard('g/?');
    expect(input).toHaveValue('g/?');
    expect(screen.getAllByRole('dialog')).toHaveLength(1);
  });

  it('turns character keys off from the keyboard map, and remembers it', async () => {
    const user = userEvent.setup();
    const router = renderApp(fakeClient());
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('?');
    await user.click(screen.getByRole('switch', { name: 'Character key shortcuts' }));
    expect(screen.getByRole('switch')).toHaveAttribute('aria-checked', 'false');
    expect(window.localStorage.getItem('exograph.shortcuts')).toBe('off');
    await user.keyboard('{Escape}');
    await user.keyboard('gs?/');
    expect(router.state.location.pathname).toBe('/atlas');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    // Cmd+K always works.
    await user.keyboard('{Control>}k{/Control}');
    expect(screen.getByRole('dialog', { name: 'Command palette' })).toBeInTheDocument();
  });

  it('sets motion from the keyboard map', async () => {
    const user = userEvent.setup();
    renderApp(fakeClient());
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    expect(document.documentElement.dataset['motion']).toBe('full');
    await user.keyboard('?');
    await user.selectOptions(screen.getByLabelText('Motion'), 'reduce');
    expect(document.documentElement.dataset['motion']).toBe('reduce');
    expect(window.localStorage.getItem('exograph.motion')).toBe('reduce');
  });

  it('opens the keyboard map from the palette', async () => {
    const user = userEvent.setup();
    renderApp(fakeClient());
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('{Control>}k{/Control}keyboard{Enter}');
    expect(screen.getByRole('dialog', { name: 'Keyboard map' })).toBeInTheDocument();
    // And Cmd+K from the map swaps it for the palette.
    await user.keyboard('{Control>}k{/Control}');
    expect(screen.getByRole('dialog', { name: 'Command palette' })).toBeInTheDocument();
    expect(screen.queryByRole('dialog', { name: 'Keyboard map' })).not.toBeInTheDocument();
  });
});

describe('what is selected', () => {
  const NOTE = '?vault=eng&note=ops%2Fdeploy.md&line=k7&as_of=2026-11-02';

  /** Where the sidebar's link to a view leads. */
  function sidebarHref(name: string) {
    const [nav] = screen.getAllByRole('navigation', { name: 'Views' });
    if (!nav) throw new Error('no navigation');
    return within(nav).getByRole('link', { name }).getAttribute('href');
  }

  it('goes along from the Atlas to the Inspector and back, by link and by key', async () => {
    const user = userEvent.setup();
    const router = renderApp(fakeClient(), `/atlas${NOTE}`);
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    expect(sidebarHref('Inspector')).toBe(`/inspect${NOTE}`);
    // Every tab of the narrow bar leads where the sidebar does.
    const [side, tabs] = screen.getAllByRole('navigation', { name: 'Views' }).map((nav) =>
      within(nav)
        .getAllByRole('link')
        .map((a) => a.getAttribute('href')),
    );
    expect(tabs).toEqual(side);

    await user.keyboard('gi');
    await screen.findByRole('heading', { name: 'Inspector', level: 1 });
    expect(router.state.location.search).toBe(NOTE);
    await user.keyboard('ga');
    expect(router.state.location.pathname + router.state.location.search).toBe(`/atlas${NOTE}`);
  });

  it('is there again after a view that has none, and from the palette', async () => {
    const user = userEvent.setup();
    const router = renderApp(fakeClient({ status: STATUS }), `/inspect${NOTE}`);
    await screen.findByRole('heading', { name: 'Inspector', level: 1 });
    await user.keyboard('gt');
    await screen.findByRole('heading', { name: 'Status', level: 1 });
    // Status has no selection of its own to put in its address.
    expect(router.state.location.search).toBe('');
    expect(sidebarHref('Search')).toBe('/search');
    await user.keyboard('{Control>}k{/Control}atlas{Enter}');
    expect(router.state.location.pathname + router.state.location.search).toBe(`/atlas${NOTE}`);
  });

  it('is let go by a link to the view it is shown on', async () => {
    const user = userEvent.setup();
    const router = renderApp(fakeClient(), `/atlas${NOTE}`);
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('ga');
    expect(router.state.location.pathname + router.state.location.search).toBe('/atlas');
    expect(sidebarHref('Inspector')).toBe('/inspect');
  });

  it.each([
    ['reads code', 'anchor=code%3A%2F%2Fpayments'],
    ['reads code cited by a note', 'anchor=code%3A%2F%2Fpayments&note=b.md'],
    ['writes a new note', 'compose=new'],
    ['is given an empty note', 'note=&compose=new'],
    ['has nothing to show yet', ''],
  ])('waits behind the Inspector while it %s', async (_, params) => {
    const router = renderApp(fakeClient(), `/atlas${NOTE}`);
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await act(() =>
      router.navigate(`/inspect?${[params, 'as_of=2026-11-02'].filter(Boolean).join('&')}`),
    );
    await screen.findByRole('heading', { name: 'Inspector', level: 1 });
    expect(sidebarHref('Atlas')).toBe(`/atlas${NOTE}`);
    // At Now, only the day is gone.
    await act(() => router.navigate(params ? `/inspect?${params}` : '/inspect'));
    expect(sidebarHref('Atlas')).toBe(`/atlas${NOTE.replace('&as_of=2026-11-02', '')}`);
  });

  it.each(['/ATLAS/', '/%61tlas'])('is read from %s, which the router opens too', async (path) => {
    renderApp(fakeClient(), `${path}${NOTE}`);
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    expect(sidebarHref('Inspector')).toBe(`/inspect${NOTE}`);
  });

  it('is not taken from a page below a view, such as the synthetic fixture', async () => {
    renderApp(fakeClient(), `/atlas/fixture/map${NOTE}`);
    await screen.findAllByRole('navigation', { name: 'Views' });
    expect(sidebarHref('Inspector')).toBe('/inspect');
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

  it.each([
    'https://other.example/#token=exgui_other',
    `${window.location.origin}/#token=exgui_bad%0Avalue`,
  ])('allows a fresh paste after rejecting %s and keeps the requested page', async (invalid) => {
    const user = userEvent.setup();
    const router = renderApp(
      fakeClient({}, new ApiError(401, 'refused', 'unauthorized')),
      '/status',
    );
    const field = await screen.findByLabelText('Token');
    await user.click(field);
    await user.paste(invalid);
    await user.keyboard('{Enter}');
    expect(window.sessionStorage.getItem('exograph.token')).toBeNull();
    expect(screen.getByRole('alert')).toHaveTextContent('this server');
    await user.clear(field);
    await user.paste(`  ${window.location.origin}/#token=exgui_pasted  `);
    await user.keyboard('{Enter}');
    expect(window.sessionStorage.getItem('exograph.token')).toBe('exgui_pasted');
    expect(router.state.location.pathname).toBe('/status');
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
    const pending: Array<() => void> = [];
    const fetch = vi.fn<typeof globalThis.fetch>((url) => {
      if (typeof url === 'string' && url.endsWith('/api/session')) {
        return Promise.resolve(new Response(JSON.stringify(SESSION), { status: 200 }));
      }
      if (typeof url === 'string' && url.startsWith('/api/trace')) {
        return Promise.resolve(
          new Response(JSON.stringify({ events: [] }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          }),
        );
      }
      if (typeof url === 'string' && url.startsWith('/api/events')) {
        return new Promise(() => undefined);
      }
      return new Promise((resolve) => {
        pending.push(() => {
          resolve(
            new Response(JSON.stringify({ error: { code: 'refused', message: 'unauthorized' } }), {
              status: 401,
            }),
          );
        });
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
      expect(pending.length).toBeGreaterThan(0);
    });
    // A new link is opened in the tab while the old token's call is out.
    window.sessionStorage.setItem('exograph.token', 'exgui_new');
    act(() => {
      for (const refuse of pending) refuse();
    });
    // The refused call has settled once the view shows its failure (or, were the newer
    // token dropped, the sign-in page shows its own alert).
    await screen.findByRole('alert');
    expect(window.sessionStorage.getItem('exograph.token')).toBe('exgui_new');
    expect(screen.queryByRole('heading', { name: 'Sign in to the inspector' })).toBeNull();
    vi.unstubAllGlobals();
  });
});

describe('the Status page left open while the memory is written to elsewhere', () => {
  it('follows the counts, with Refresh never disabled for it', async () => {
    const answers: Record<string, unknown> = { status: STATUS };
    renderApp(fakeClient(answers), '/status');
    const refresh = await screen.findByRole('button', { name: 'Refresh' });
    await waitFor(() => {
      expect(refresh).toBeEnabled();
    });
    const main = screen.getByRole('main');
    expect(main).not.toHaveTextContent(/4,?321/);
    const disabled = vi.fn();
    const observer = new MutationObserver(() => {
      if (refresh.hasAttribute('disabled')) disabled();
    });
    observer.observe(refresh, { attributes: true });

    answers['status'] = { ...STATUS, vault: { ...STATUS.vault, notes: 4321 } };
    act(() => {
      publishMemoryChange('write');
    });
    await waitFor(
      () => {
        expect(main).toHaveTextContent(/4,?321/);
      },
      { timeout: 3000 },
    );
    observer.disconnect();
    expect(disabled).not.toHaveBeenCalled();
  });
});
