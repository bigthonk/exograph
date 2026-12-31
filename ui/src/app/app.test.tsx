import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { describe, expect, it, vi } from 'vitest';

import type { ApiClient } from '../api/client';
import { ApiError, createClient } from '../api/client';
import type { ReadArgs, SearchArgs } from '../api/generated';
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
  function recoveryClient(session = original) {
    const client = fakeClient({ status: STATUS }, session);
    // Exercise the real bound transport against the injected session and keep
    // recording any draft requests in the same fake as the rest of the app.
    client.bindSession = (binding) =>
      createClient({
        binding,
        getToken: readToken,
        fetch: async (url, init) => {
          if (url === '/api/session') {
            const session = await client.session();
            return Response.json(session, {
              headers: { 'Exograph-Root-Id': session.rootId ?? '' },
            });
          }
          if (url === '/api/session/new')
            return Response.json({ session: await client.openSession() });
          if ((url === '/api/read' || url === '/api/search') && typeof init?.body === 'string') {
            return Response.json(
              await client.call(
                url === '/api/read' ? 'read' : 'search',
                JSON.parse(init.body) as ReadArgs | SearchArgs,
              ),
            );
          }
          throw new Error('Unexpected recovery request');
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
