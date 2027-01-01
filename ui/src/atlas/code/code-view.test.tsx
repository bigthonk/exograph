import '../../test/classic-atlas';
// The code of a repository on the Atlas, from its name in the list to a symbol, with no
// note anywhere (issue 565), and what it says when there is less to show.

import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../../api/client';
import { publishMemoryChange } from '../../live/changes';
import { graphClient, quietCanvas, renderApp } from '../test-helpers';
import type { Graph } from '../types';
import { anchor, codeServer, HEAD, REPO, type CodeServer } from './test-server';
import { TILES } from './Tiles';

const NO_NOTES: Graph = {
  vaults: [{ id: 'eng', notes: 0 }],
  reefs: [],
  edges: [],
  ticks: [],
  more: false,
};

const DISCOUNT = 'src/pricing/rules/discount.rs';
const q = (params: Record<string, string>) => `/atlas?${new URLSearchParams(params).toString()}`;

// The page is loaded on demand: once here, so that no test waits for that.
beforeAll(() => import('../AtlasPage'), 30_000);
beforeEach(quietCanvas);

function open(
  path = '/atlas',
  server: CodeServer = codeServer(),
  notes: Graph | null | (() => Graph) = NO_NOTES,
) {
  const answer = typeof notes === 'function' ? notes : () => notes ?? NO_NOTES;
  const client = graphClient(notes ? { answer } : {});
  const calls: Array<{ tool: string; args: Record<string, unknown> }> = [];
  client.call = (tool, args) => {
    calls.push({ tool, args });
    return Promise.resolve().then(() => server.answer(tool, args));
  };
  return { router: renderApp(client, path), calls, server, user: userEvent.setup() };
}

const repositories = () => screen.findByRole('list', { name: /^Repositories/ });
const tiles = (name: string | RegExp) => screen.findByRole('list', { name });
const panelNamedBy = (id: string) =>
  waitFor(() => {
    const panel = screen
      .queryAllByRole('complementary')
      .find((aside) => aside.getAttribute('aria-labelledby') === id);
    if (!panel) throw new Error(`no panel named by ${id}`);
    return panel;
  });
const details = () => panelNamedBy('atlas-code-details');
const heading = (name: string) => screen.findByRole('heading', { level: 2, name });

describe('a repository no note points at', () => {
  it('is found by name and explored to a symbol and its definition', async () => {
    const { router, user } = open();
    await user.click(within(await repositories()).getByRole('button', { name: REPO }));
    expect(await heading(REPO)).toHaveFocus();
    await user.click(within(await tiles(`In ${REPO}`)).getByRole('button', { name: /^src/ }));
    await user.click(within(await tiles('In src')).getByRole('button', { name: /^pricing/ }));
    await user.click(within(await tiles('In src/pricing')).getByRole('button', { name: /^rules/ }));
    await user.click(
      within(await tiles('In src/pricing/rules')).getByRole('button', { name: /^discount\.rs/ }),
    );
    const symbols = await tiles(`Symbols in ${DISCOUNT}`);
    await user.click(within(symbols).getByRole('button', { name: /^bulk_discount/ }));

    const panel = await details();
    expect(within(panel).getByRole('heading', { level: 3 })).toHaveTextContent('bulk_discount');
    expect(await within(panel).findByText(/lines 7–9/)).toHaveTextContent(DISCOUNT);
    expect(await within(panel).findByRole('rowheader', { name: '7' })).toBeVisible();
    expect(within(panel).getByText('No linked notes yet.')).toBeVisible();
    // The structure of the code, apart from the notes.
    const references = within(panel).getByRole('region', { name: 'References in the code' });
    expect(await within(references).findByRole('button', { name: 'place_order' })).toBeVisible();
    // The canvas still shows the file the symbol is in.
    expect(within(symbols).getAllByRole('button')).toHaveLength(3);
    expect(Object.fromEntries(new URLSearchParams(router.state.location.search))).toEqual({
      repo: REPO,
      path: DISCOUNT,
      symbol: 'bulk_discount',
      at: '7',
    });
  });

  it('shows a file with no symbols by its text', async () => {
    open(q({ repo: REPO, path: 'README.md' }));
    expect(await screen.findByText('No symbols in this file')).toBeVisible();
    expect(await within(await details()).findByText('# Tidepool')).toBeVisible();
  });

  it('goes from a reference to the code that makes it', async () => {
    const { user } = open(q({ repo: REPO, path: DISCOUNT, symbol: 'bulk_discount' }));
    await user.click(await screen.findByRole('button', { name: 'place_order' }));
    expect(await heading('place_order')).toHaveFocus();
    expect(await tiles('Symbols in src/api/orders.rs')).toBeVisible();
  });

  it('keeps the Welcome page away, and leaves the map in reach beside the empty vaults', async () => {
    open();
    expect(await screen.findByText('7 notes in sources/ are ready to search.')).toBeVisible();
    expect(await repositories()).toBeVisible();
    expect(screen.getByTestId('atlas-canvas')).toBeVisible();
  });
});

describe('a repository on this disk', () => {
  const LOCAL = 'localhost/home/ada/work/clients/2026/tidepool';
  const OTHER = 'localhost/home/ada/archive/tidepool';
  const path = /home|ada|clients/;

  it('is called by its folder, from the list down, with its id on request', async () => {
    const { user, calls, router } = open('/atlas', codeServer(LOCAL));
    const entry = await within(await repositories()).findByRole('button', { name: 'tidepool' });
    expect(entry).toHaveAttribute('title', LOCAL);
    await user.click(entry);
    expect(await heading('tidepool')).toHaveFocus();
    expect(await heading('tidepool')).toHaveAttribute('title', LOCAL);
    expect(screen.getByRole('region', { name: 'Code of tidepool' })).toBeVisible();
    expect(screen.getByRole('search', { name: 'Find code' })).toHaveTextContent('In tidepool');
    const src = within(await tiles('In tidepool')).getByRole('button', { name: /^src/ });
    // The address and the server have the id.
    expect(new URLSearchParams(router.state.location.search).get('repo')).toBe(LOCAL);
    expect(calls.find((c) => c.tool === 'map')?.args['node']).toBe(LOCAL);

    // All of it is one press away, and nowhere before that.
    const panel = await details();
    expect(within(panel).getByRole('heading', { level: 3 })).toHaveTextContent(/^tidepool$/);
    const whole = within(panel).getByText(LOCAL);
    expect(whole).not.toBeVisible();
    expect(screen.getAllByText(path)).toEqual([whole]);
    await user.click(within(panel).getByText('Full repository name'));
    expect(whole).toBeVisible();

    await user.click(src);
    expect(await heading('src')).toHaveFocus();
    const crumbs = screen.getByRole('navigation', { name: 'Code path' });
    expect(within(crumbs).getByRole('button', { name: 'tidepool' })).toHaveAttribute(
      'title',
      LOCAL,
    );
    expect(screen.queryByText(path)).toBeNull();
  });

  it('is told from another of the same folder name, in the list and in what is found', async () => {
    const server = codeServer(LOCAL);
    server.waiting = [OTHER];
    const { user } = open('/atlas', server);
    const list = await repositories();
    expect(await within(list).findByRole('button', { name: '2026/tidepool' })).toBeVisible();
    expect(within(list).getByRole('button', { name: /^archive\/tidepool/ })).toBeVisible();
    const form = await screen.findByRole('search', { name: 'Find code' });
    await user.type(within(form).getByRole('searchbox'), 'api/ord{Enter}');
    const found = await within(form).findByRole('button', { name: /^orders\.rs/ });
    expect(found).toHaveTextContent(/2026\/tidepool$/);
    expect(within(found).getByTitle(LOCAL)).toBeVisible();
    expect(screen.queryByText(path)).toBeNull();
  });

  it('gives its id on request when it has no code to show, too', async () => {
    const server = codeServer(LOCAL);
    server.waiting = [OTHER];
    const { user } = open(q({ repo: OTHER }), server);
    expect(await screen.findByText('Not indexed yet')).toBeVisible();
    expect(await heading('archive/tidepool')).toBeVisible();
    expect(screen.getByText(OTHER)).not.toBeVisible();
    await user.click(screen.getByText('Full repository name'));
    expect(screen.getByText(OTHER)).toBeVisible();
  });

  it('is listed in the order of the names, and filtered by its folders too', async () => {
    const server = codeServer(LOCAL);
    server.waiting = [OTHER, 'localhost/zoo/abalone', 'b/b', 'c/c', 'd/d', 'e/e'];
    const { user } = open('/atlas', server);
    await user.click(await screen.findByRole('button', { name: /^Show 1 more/ }));
    const list = within(await repositories());
    const order = () => list.getAllByRole('button').map((b) => b.title);
    expect(order()).toEqual([LOCAL, 'localhost/zoo/abalone', OTHER, 'b/b', 'c/c', 'd/d', 'e/e']);
    await user.type(screen.getByRole('searchbox', { name: 'Filter repositories by name' }), 'zoo');
    expect(order()).toEqual(['localhost/zoo/abalone']);
  });

  it('has more to its name than one with a remote, which is called by its id', async () => {
    open(q({ repo: REPO }));
    expect(await heading(REPO)).toBeVisible();
    const panel = await details();
    expect(within(panel).queryByText('Full repository name')).toBeNull();
  });
});

describe('finding code from the Atlas', () => {
  const find = async (user: ReturnType<typeof userEvent.setup>, text: string) => {
    const form = await screen.findByRole('search', { name: 'Find code' });
    await user.type(within(form).getByRole('searchbox'), `${text}{Enter}`);
    return form;
  };

  it('opens the one definition of a name in its file, among many notes', async () => {
    const { user, calls } = open('/atlas', codeServer(), null);
    const form = await find(user, 'bulk_discount');
    expect(await heading('bulk_discount')).toHaveFocus();
    expect(await tiles(`Symbols in ${DISCOUNT}`)).toBeVisible();
    const found = within(form).getByRole('list', { name: 'Code found' });
    expect(within(found).getAllByRole('button')).toHaveLength(2);
    const searches = calls.filter((c) => c.tool === 'search');
    expect(searches.length).toBeGreaterThan(0);
    for (const { args } of searches) expect(args['scope']).toEqual(['code']);
  });

  it('lists the files a path names, to choose from', async () => {
    const { user } = open();
    const form = await find(user, 'api/ord');
    await user.click(await within(form).findByRole('button', { name: /^orders\.rs/ }));
    expect(await tiles('Symbols in src/api/orders.rs')).toBeVisible();
  });

  it('does not open a definition over a note chosen meanwhile', async () => {
    const server = codeServer();
    let release = () => {};
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.instead = (tool, args) =>
      tool === 'search' && !args['group_by']
        ? held.then(() => ({ hits: [], more: false }))
        : undefined;
    const { user, router } = open('/atlas', server, null);
    const row = await screen.findByRole('treeitem', { name: /^eng, / });
    const form = await find(user, 'bulk_discount');
    await user.click(within(row).getByText('eng'));
    await waitFor(() => expect(router.state.location.search).toBe('?vault=eng'));
    release();
    expect(await within(form).findByRole('list', { name: 'Code found' })).toBeVisible();
    expect(router.state.location.search).toBe('?vault=eng');
  });

  it('says when there is none, and when the server failed', async () => {
    const server = codeServer();
    const { user } = open('/atlas', server);
    const form = await find(user, 'kelp_forest');
    expect(await within(form).findByText('No code found for “kelp_forest”.')).toBeVisible();
    server.instead = (tool) =>
      tool === 'search' ? new ApiError(500, 'internal', 'The index is damaged') : undefined;
    await user.type(within(form).getByRole('searchbox'), '{Enter}');
    expect(await within(form).findByRole('alert')).toHaveTextContent('The index is damaged');
  });

  it('does not open a definition over what was chosen meanwhile', async () => {
    const server = codeServer();
    let release = () => {};
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.instead = (tool, args) =>
      tool === 'search' && !args['group_by']
        ? held.then(() => ({ hits: [], more: false }))
        : undefined;
    const { user } = open('/atlas', server);
    const form = await find(user, 'bulk_discount');
    await user.click(within(await repositories()).getByRole('button', { name: REPO }));
    await heading(REPO);
    release();
    expect(await within(form).findByRole('list', { name: 'Code found' })).toBeVisible();
    expect(await heading(REPO)).toBeVisible();
  });
});

describe('the list of what was found', () => {
  it('starts each answer at its first row', async () => {
    const { user } = open();
    const form = await screen.findByRole('search', { name: 'Find code' });
    const field = within(form).getByRole('searchbox');
    await user.type(field, 'discount{Enter}');
    const rows = () => within(form).getAllByRole('button', { name: /line|\.rs/ });
    await waitFor(() => expect(rows().length).toBeGreaterThan(1));
    act(() => rows()[0]?.focus());
    await user.keyboard('{End}');
    expect(rows()[0]).toHaveAttribute('tabindex', '-1');
    await user.clear(field);
    await user.type(field, 'src{Enter}');
    await waitFor(() => expect(rows().length).toBeGreaterThan(1));
    expect(rows()[0]).toHaveAttribute('tabindex', '0');
  });
});

describe('the way back', () => {
  it('empties a field with Escape before it goes up a level', async () => {
    const { user } = open(q({ repo: REPO, path: 'src' }));
    await tiles('In src');
    const field = screen.getByRole('searchbox', { name: 'Find code' });
    await user.type(field, 'half a na{Escape}');
    expect(field).toHaveValue('');
    expect(await tiles('In src')).toBeVisible();
    await user.keyboard('{Escape}');
    expect(await tiles(`In ${REPO}`)).toBeVisible();
  });

  it('goes up a level with Escape, to the tile it came from, then to the map', async () => {
    const { user, router } = open(q({ repo: REPO, path: 'src/api' }));
    await user.click(
      within(await tiles('In src/api')).getByRole('button', { name: /^orders\.rs/ }),
    );
    await tiles('Symbols in src/api/orders.rs');
    await user.keyboard('{Escape}');
    const file = within(await tiles('In src/api')).getByRole('button', { name: /^orders\.rs/ });
    await waitFor(() => expect(file).toHaveFocus());
    await user.keyboard('{Escape}');
    const api = within(await tiles('In src')).getByRole('button', { name: /^api/ });
    await waitFor(() => expect(api).toHaveFocus());
    await user.keyboard('{Escape}{Escape}');
    await waitFor(() => expect(router.state.location.search).toBe(''));
    expect(screen.queryByRole('navigation', { name: 'Code path' })).toBeNull();
    // The canvas was there all along, with its camera.
    expect(screen.getByTestId('atlas-canvas')).toBeVisible();
  });

  it('is Back too, one step for each choice', async () => {
    const { user, router } = open();
    await user.click(within(await repositories()).getByRole('button', { name: REPO }));
    await user.click(within(await tiles(`In ${REPO}`)).getByRole('button', { name: /^src/ }));
    await tiles('In src');
    await act(() => router.navigate(-1));
    expect(await heading(REPO)).toBeVisible();
    await act(() => router.navigate(-1));
    await waitFor(() => {
      expect(screen.queryByRole('navigation', { name: 'Code path' })).toBeNull();
    });
  });

  it('shows the note that was selected on the map again', async () => {
    const { user } = open('/atlas', codeServer(), null);
    const tree = await screen.findByRole('tree');
    await user.click(await within(tree).findByText('eng'));
    const note = (await within(tree).findAllByRole('treeitem')).find((row) =>
      row.dataset['row']?.startsWith('f:'),
    );
    if (!note) throw new Error('no folder');
    await user.click(within(note).getAllByText(/./)[0] as HTMLElement);
    const leaf = await waitFor(() => {
      const row = tree.querySelector<HTMLElement>('[data-row^="n:"] > div');
      if (!row) throw new Error('no note');
      return row;
    });
    await user.click(leaf);
    const panel = await panelNamedBy('atlas-note-title');
    const title = within(panel).getByRole('heading', { level: 2 }).textContent;
    await user.click(within(await repositories()).getByRole('button', { name: REPO }));
    await heading(REPO);
    expect(screen.queryByRole('heading', { level: 2, name: title })).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Atlas map' }));
    expect(await screen.findByRole('heading', { level: 2, name: title })).toBeVisible();
  });

  it('moves between the tiles with the arrow keys, from one tab stop', async () => {
    const { user } = open(q({ repo: REPO }));
    const list = await tiles(`In ${REPO}`);
    const [first, second] = within(list).getAllByRole('button');
    expect(
      within(list)
        .getAllByRole('button')
        .filter((b) => b.tabIndex === 0),
    ).toEqual([first]);
    first?.focus();
    await user.keyboard('{ArrowRight}');
    expect(second).toHaveFocus();
    expect(second).toHaveAttribute('tabindex', '0');
    await user.keyboard('{Home}');
    expect(first).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(await heading('src')).toHaveFocus();
  });

  it('leaves the code open when the keyboard only passes the vault tree', async () => {
    const { user, router } = open(q({ repo: REPO }), codeServer(), null);
    await tiles(`In ${REPO}`);
    const row = await screen.findByRole('treeitem', { name: /^eng, / });
    act(() => row.focus());
    expect(screen.getByRole('navigation', { name: 'Code path' })).toBeVisible();
    // An arrow key is a choice: it leaves the code, and Back returns to it.
    await user.keyboard('{End}{Home}');
    await waitFor(() => expect(router.state.location.search).not.toContain('repo='));
    await act(() => router.navigate(-1));
    expect(await tiles(`In ${REPO}`)).toBeVisible();
    await user.click(within(row).getByText('eng'));
    await waitFor(() => {
      expect(screen.queryByRole('navigation', { name: 'Code path' })).toBeNull();
    });
  });
});

describe('notes linked to the code', () => {
  it('are beside it and marked on its tiles, and leave it as it was when they go', async () => {
    const server = codeServer();
    server.links = [
      anchor('pricing.md', DISCOUNT, 'bulk_discount'),
      anchor('elsewhere.md', 'src/api/orders.rs'),
    ];
    open(q({ repo: REPO, path: DISCOUNT, symbol: 'bulk_discount' }), server);
    const linked = await within(await details()).findByRole('region', { name: 'Linked notes' });
    expect(await within(linked).findByRole('link', { name: 'pricing' })).toHaveAttribute(
      'href',
      expect.stringContaining('/inspect?vault=eng&note=pricing.md&line='),
    );
    expect(linked).toHaveTextContent('What pricing.md says');
    expect(linked).not.toHaveTextContent('code://');
    expect(linked).not.toHaveTextContent('elsewhere');
    const list = await tiles(`Symbols in ${DISCOUNT}`);
    const tile = within(list).getByRole('button', { name: /^bulk_discount/ });
    expect(tile).toHaveTextContent('1 linked note');
    expect(within(list).getByRole('button', { name: /^Discount struct/ })).not.toHaveTextContent(
      'linked',
    );
    // One repository, however many notes point at it.
    expect(within(await repositories()).getAllByRole('button')).toHaveLength(1);

    server.links = [];
    act(() => {
      publishMemoryChange('write');
    });
    expect(await within(linked).findByText('No linked notes yet.')).toBeVisible();
    expect(tile).toBeVisible();
    expect(tile).not.toHaveTextContent('linked');
    expect(within(await details()).getByRole('rowheader', { name: '7' })).toBeVisible();
  });

  it('are counted at every level above', async () => {
    const server = codeServer();
    server.links = [
      anchor('one.md', DISCOUNT, 'bulk_discount'),
      anchor('one.md', DISCOUNT, 'Discount'),
      anchor('three.md', 'src/api/orders.rs'),
    ];
    open(q({ repo: REPO }), server);
    const src = within(await tiles(`In ${REPO}`)).getByRole('button', { name: /^src/ });
    await waitFor(() => expect(src).toHaveTextContent('2 linked notes'));
  });

  it('include those to lines of the symbol, past the lines that are shown', async () => {
    const server = codeServer();
    server.files['long.rs'] = {
      text: 'x\n'.repeat(300),
      symbols: [
        { name: 'long', kind: 'function', lines: [1, 290] },
        { name: 'last', kind: 'function', lines: [295, 300] },
      ],
    };
    const drifted = anchor('moved.md', 'long.rs', [296, 297]);
    if (drifted.drift) drifted.drift.drift = 'changed';
    server.links = [anchor('late.md', 'long.rs', [250, 255]), drifted];
    open(q({ repo: REPO, path: 'long.rs', symbol: 'long' }), server);
    const linked = await within(await details()).findByRole('region', { name: 'Linked notes' });
    expect(await within(linked).findByRole('link', { name: 'late' })).toBeVisible();
    const list = await tiles('Symbols in long.rs');
    expect(within(list).getByRole('button', { name: /^long/ })).toHaveTextContent('1 linked note');
    // Where lines went after a drift is the server's to say.
    expect(within(list).getByRole('button', { name: /^last/ })).not.toHaveTextContent('linked');
  });

  it('are not said to be none while, or when, it is unknown whether some are', async () => {
    const server = codeServer();
    // To the whole file: only `read` says that it is about these lines too.
    server.links = [anchor('whole.md', DISCOUNT)];
    let fail = () => {};
    const held = new Promise((_, reject) => {
      fail = () => reject(new ApiError(500, 'internal', 'No text'));
    });
    server.instead = (tool) => (tool === 'read' ? held : undefined);
    open(q({ repo: REPO, path: DISCOUNT, symbol: 'bulk_discount' }), server);
    const linked = await within(await details()).findByRole('region', { name: 'Linked notes' });
    await screen.findByRole('button', { name: 'place_order' });
    expect(within(linked).queryByText(/No linked notes/)).toBeNull();
    fail();
    expect(await within(linked).findByText(/could not be read/)).toBeVisible();
    expect(within(linked).queryByText(/No linked notes/)).toBeNull();
  });

  it('say that others may be to the lines not shown, beside those that are known', async () => {
    const server = codeServer();
    const moved = anchor('moved.md', DISCOUNT, [90, 95]);
    if (moved.drift) moved.drift.drift = 'changed';
    server.links = [anchor('named.md', DISCOUNT, 'bulk_discount'), moved];
    const cut = (tool: string) =>
      tool === 'read'
        ? {
            loc: { repo: REPO, path: DISCOUNT, commit: HEAD, lines: [7, 8] },
            text: 'x\n',
            truncated: true,
            cited_by: [],
          }
        : undefined;
    server.instead = cut;
    open(q({ repo: REPO, path: DISCOUNT, symbol: 'bulk_discount' }), server);
    const linked = await within(await details()).findByRole('region', { name: 'Linked notes' });
    expect(await within(linked).findByRole('link', { name: 'named' })).toBeVisible();
    expect(await within(linked).findByText(/perhaps to those not shown here/)).toBeVisible();
  });

  it('are apart from what an author had read, which is told by its commit', async () => {
    const server = codeServer();
    const read = (note: string, commit: string, lines: [number, number]) => ({
      ...anchor(note, DISCOUNT),
      kind: 'evidence',
      to: { repo: REPO, path: DISCOUNT, commit, lines },
    });
    const evidence = [
      read('now.md', HEAD, [1, 9]),
      read('above.md', HEAD, [1, 3]),
      read('before.md', '9'.repeat(40), [7, 9]),
    ];
    server.instead = (tool, args) =>
      tool === 'links' && String(args['kind']) === 'evidence'
        ? { edges: evidence, more: false, vaults: ['eng'] }
        : undefined;
    open(q({ repo: REPO, path: DISCOUNT, symbol: 'bulk_discount' }), server);
    const section = await within(await details()).findByRole('region', {
      name: 'Read before writing',
    });
    expect(
      within(section)
        .getAllByRole('link')
        .map((a) => a.textContent),
    ).toEqual(['now']);
    expect(section).toHaveTextContent('Other sessions had read this file at another commit');
    expect(within(await details()).getByText('No linked notes yet.')).toBeVisible();
  });

  it('do not take the code with them when they cannot be read', async () => {
    const server = codeServer();
    server.instead = (tool, args) =>
      tool === 'links' && args['repo'] ? new ApiError(500, 'internal', 'No links') : undefined;
    open(q({ repo: REPO, path: DISCOUNT }), server);
    expect(await tiles(`Symbols in ${DISCOUNT}`)).toBeVisible();
    const linked = await within(await details()).findByRole('region', { name: 'Linked notes' });
    expect(await within(linked).findByRole('alert')).toHaveTextContent('No links');
    expect(within(linked).queryByText('No linked notes yet.')).toBeNull();
  });
});

describe('when there is no code to show', () => {
  it('says an empty index has no repository', async () => {
    const server = codeServer();
    server.status = () => ({
      ...codeServer().status(),
      totals: { repos: 0, behind: 0, max_lag_seconds: 0 },
      repos: [],
    });
    open('/atlas?as_of=2026-12-01', server);
    const hint = await screen.findByText(/No repository is configured/);
    expect(hint).toBeVisible();
    expect(hint).toHaveTextContent('run exograph repo add . inside it');
    expect(hint).toHaveTextContent(/Once added, its code can be explored here\.$/);
  });

  it('says the list could not be loaded, and loads it on Try again', async () => {
    const server = codeServer();
    server.instead = (tool, args) =>
      tool === 'status' && args['verbosity']
        ? new ApiError(500, 'internal', 'The catalog is damaged')
        : undefined;
    const { user } = open('/atlas', server);
    const section = await screen.findByRole('region', { name: /^Repositories/ });
    expect(await within(section).findByRole('alert')).toHaveTextContent('The catalog is damaged');
    expect(screen.queryByText(/No repository is configured/)).toBeNull();
    server.instead = () => undefined;
    await user.click(within(section).getByRole('button', { name: 'Try again' }));
    expect(await within(section).findByRole('button', { name: REPO })).toBeVisible();
  });

  it('lists the repositories when the map of the notes cannot be loaded', async () => {
    const failed = () => {
      throw new ApiError(500, 'internal', 'No graph');
    };
    const { user } = open('/atlas', codeServer(), failed);
    expect(await screen.findByText('No graph')).toBeVisible();
    await user.click(within(await repositories()).getByRole('button', { name: REPO }));
    expect(await tiles(`In ${REPO}`)).toBeVisible();
  });

  it('asks nothing more of a server that wants time, and does not say it is loading', async () => {
    const busy = () => {
      throw new ApiError(503, 'internal', 'Busy', undefined, undefined, 60);
    };
    const { calls } = open('/atlas', codeServer(), busy);
    expect(
      await screen.findByText('The repositories are listed once the server answers.'),
    ).toBeVisible();
    expect(screen.queryByText('Loading the repositories')).toBeNull();
    expect(calls.filter((c) => c.tool === 'status')).toEqual([]);
  });

  it('says a repository is not indexed yet, and shows it once it is', async () => {
    const server = codeServer();
    server.waiting = ['larkspur/new'];
    const { user } = open('/atlas', server);
    const entry = within(await repositories()).getByRole('button', { name: /^larkspur\/new/ });
    expect(entry).toHaveTextContent('not indexed yet');
    await user.click(entry);
    expect(await screen.findByText('Not indexed yet')).toBeVisible();
    const children = [{ node: 'larkspur/new/a.rs', kind: 'file', files: 1, bytes: 1 }];
    server.instead = (tool) =>
      tool === 'map' ? { node: 'larkspur/new', children, notes: [], truncated: false } : undefined;
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await tiles('In larkspur/new')).toBeVisible();
  });

  it.each([
    ['a repository that is not configured', { repo: 'larkspur/secret' }],
    ['a path that is not there', { repo: REPO, path: 'src/secret' }],
    ['a file that is not there', { repo: REPO, path: 'src/secret.rs', symbol: 'run' }],
  ])('says the same of %s', async (_, place) => {
    const { user, router } = open(q(place));
    expect(await screen.findByText('Not in the code index')).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Back to the map' }));
    await waitFor(() => expect(router.state.location.search).toBe(''));
  });

  it('keeps the file when the symbol named is gone from it', async () => {
    open(q({ repo: REPO, path: DISCOUNT, symbol: 'old_name', at: '7' }));
    expect(
      await within(await details()).findByText(/no symbol of this name in this file/),
    ).toBeVisible();
    expect(within(await tiles(`Symbols in ${DISCOUNT}`)).getAllByRole('button')).toHaveLength(3);
  });

  it('tells a failure from a place that is not there', async () => {
    const server = codeServer();
    server.instead = (tool) =>
      tool === 'map' ? new ApiError(500, 'internal', 'The index is damaged') : undefined;
    const { user } = open(q({ repo: REPO }), server);
    expect(await screen.findByRole('alert')).toHaveTextContent('The index is damaged');
    server.instead = () => undefined;
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await tiles(`In ${REPO}`)).toBeVisible();
  });

  it('says the code does not follow the date of the map', async () => {
    open(q({ repo: REPO, as_of: '2026-12-01' }));
    expect(await screen.findByText(/Code and its links are shown as they are now/)).toBeVisible();
  });
});

// A button that moves the focus on does so at once. Done a frame later, it would take the
// focus from what a quick person clicked meanwhile, and their typing with it.
describe('the focus a button moves on', () => {
  /** Clicks `button`, then the field to find code, and only then paints a frame. */
  async function quick(user: ReturnType<typeof userEvent.setup>, button: HTMLElement) {
    const form = screen.getByRole('search', { name: 'Find code' });
    const field = within(form).getByRole('searchbox');
    const frames: FrameRequestCallback[] = [];
    const frame = vi
      .spyOn(window, 'requestAnimationFrame')
      .mockImplementation((run) => frames.push(run));
    let moved: Element | null;
    try {
      await user.click(button);
      moved = document.activeElement;
      await user.click(field);
    } finally {
      frame.mockRestore();
    }
    act(() => {
      for (const run of frames) run(performance.now());
    });
    expect(field).toHaveFocus();
    return moved;
  }

  it('goes to the first repository more of the list shows', async () => {
    const server = codeServer('a/a');
    server.waiting = ['b/b', 'c/c', 'd/d', 'e/e', 'f/f', 'g/g'];
    const { user } = open('/atlas', server);
    const more = await screen.findByRole('button', { name: /^Show 1 more/ });
    const moved = await quick(user, more);
    expect(moved).toBe(within(await repositories()).getByRole('button', { name: /^g\/g/ }));
  });

  it('goes to the first tile more of a level shows', async () => {
    const server = codeServer();
    server.files = Object.fromEntries(
      Array.from({ length: 70 }, (_, i) => [
        `gen/f${String(i).padStart(3, '0')}.rs`,
        { text: 'x\n', symbols: [] },
      ]),
    );
    const { user } = open(q({ repo: REPO, path: 'gen' }), server);
    const list = await tiles('In gen');
    const more = screen.getByRole('button', { name: `Show ${String(70 - TILES)} more of 70` });
    const moved = await quick(user, more);
    expect(moved).toBe(within(list).getAllByRole('button')[TILES]);
  });

  it('goes to the repositories once their panel is open', async () => {
    const { user } = open();
    await repositories();
    const moved = await quick(user, screen.getByRole('button', { name: 'Repositories' }));
    expect(moved).toBe(screen.getByRole('heading', { name: /^Repositories/ }));
  });
});

describe('a large index', () => {
  it('draws a long level a part at a time, and lists symbols by the page', async () => {
    const server = codeServer();
    server.files = Object.fromEntries(
      Array.from({ length: 150 }, (_, i) => [
        `gen/f${String(i).padStart(3, '0')}.rs`,
        { text: 'x\n', symbols: [] },
      ]),
    );
    server.files['many.rs'] = {
      text: 'x\n',
      symbols: Array.from({ length: 130 }, (_, i) => ({
        name: `s${String(i)}`,
        kind: 'function',
        lines: [i + 1, i + 1] as [number, number],
      })),
    };
    const { user, calls, router } = open(q({ repo: REPO, path: 'gen' }), server);
    const list = await tiles('In gen');
    expect(count(list)).toBe(TILES);
    await user.click(screen.getByRole('button', { name: `Show ${String(TILES)} more of 150` }));
    expect(count(list)).toBe(2 * TILES);
    await waitFor(() => {
      expect(within(list).getAllByRole('button')[TILES]).toHaveFocus();
    });

    await act(() => router.navigate(q({ repo: REPO, path: 'many.rs' })));
    const symbols = await tiles('Symbols in many.rs');
    expect(count(symbols)).toBe(TILES);
    const outlines = () => calls.filter((c) => c.args['op'] === 'outline');
    // Strict Mode asks twice; either way, one page.
    expect(outlines().every((c) => c.args['cursor'] === undefined)).toBe(true);
    await user.click(screen.getByRole('button', { name: 'Show 40 more of 100' }));
    await user.click(await screen.findByRole('button', { name: 'Load more symbols' }));
    await waitFor(() => expect(count(symbols)).toBe(TILES * 2));
  });

  const many = () => {
    const server = codeServer();
    server.files['many.rs'] = {
      text: 'x\n',
      symbols: Array.from({ length: 130 }, (_, i) => ({
        name: `s${String(i)}`,
        kind: 'function',
        lines: [i + 1, i + 1] as [number, number],
      })),
    };
    return server;
  };

  const count = (list: HTMLElement) => within(list).getAllByRole('button').length;
  const press = async (user: ReturnType<typeof userEvent.setup>, name: string) =>
    user.click(await screen.findByRole('button', { name }));

  it('says that a listing restarted, and keeps its place', async () => {
    const server = many();
    const { user } = open(q({ repo: REPO, path: 'many.rs' }), server);
    const list = await tiles('Symbols in many.rs');
    await press(user, 'Show 40 more of 100');
    const panel = await details();
    server.instead = (tool, args) =>
      tool === 'symbol' && args['cursor']
        ? new ApiError(400, 'cursor_expired', 'The index changed')
        : undefined;
    await press(user, 'Load more symbols');
    expect(await screen.findByText(/The listing restarted from the first page/)).toBeVisible();
    expect(screen.getByRole('button', { name: 'Load more symbols' })).toHaveFocus();
    expect(count(list)).toBe(100);
    expect(panel).toBeInTheDocument();
  });

  it('puts the focus on the notice when a restart leaves nothing more to load', async () => {
    const server = many();
    const { user } = open(q({ repo: REPO, path: 'many.rs' }), server);
    await tiles('Symbols in many.rs');
    await press(user, 'Show 40 more of 100');
    server.instead = (tool, args) => {
      if (tool !== 'symbol' || !args['cursor']) return undefined;
      const file = server.files['many.rs'];
      if (file) file.symbols = file.symbols.slice(0, 3);
      return new ApiError(400, 'cursor_expired', 'The index changed');
    };
    await press(user, 'Load more symbols');
    expect(await screen.findByText(/The listing restarted from the first page/)).toHaveFocus();
    expect(count(await tiles('Symbols in many.rs'))).toBe(3);
  });

  it.each([
    ['a page', undefined],
    ['the restart of a listing', 'restart'],
  ])('keeps what it lists when %s fails, and goes on from there', async (_, restart) => {
    const server = many();
    const { user } = open(q({ repo: REPO, path: 'many.rs' }), server);
    const list = await tiles('Symbols in many.rs');
    await press(user, 'Show 40 more of 100');
    server.instead = (tool, args) => {
      if (tool !== 'symbol') return undefined;
      return args['cursor'] && restart
        ? new ApiError(400, 'cursor_expired', 'The index changed')
        : new ApiError(500, 'internal', 'The index is busy');
    };
    await press(user, 'Load more symbols');
    expect(await screen.findByRole('alert')).toHaveTextContent('The index is busy');
    expect(count(list)).toBe(100);
    server.instead = () => undefined;
    await press(user, 'Try again');
    await waitFor(() => expect(count(list)).toBe(TILES * 2));
    expect(screen.queryByRole('alert')).toBeNull();
    expect(document.body).not.toHaveFocus();
  });

  it('has one tile for two definitions of one name on one line', async () => {
    const server = codeServer();
    server.files['min.js'] = {
      text: 'x\n',
      symbols: [
        { name: 'dup', kind: 'function', lines: [1, 1] },
        { name: 'dup', kind: 'function', lines: [1, 1] },
      ],
    };
    open(q({ repo: REPO, path: 'min.js' }), server);
    expect(count(await tiles('Symbols in min.js'))).toBe(1);
  });

  it('goes on to the first symbol that is new, past one that was shown before its page', async () => {
    const { user } = open('/atlas', many());
    const form = await screen.findByRole('search', { name: 'Find code' });
    await user.type(within(form).getByRole('searchbox'), 's120{Enter}');
    const list = await tiles('Symbols in many.rs');
    await screen.findByTitle('s120');
    await press(user, 'Show 41 more of 101');
    await press(user, 'Load more symbols');
    await waitFor(() => expect(screen.getByTitle('s100')).toHaveFocus());
    expect(within(list).getAllByTitle('s120')).toHaveLength(1);
  });

  describe('a directory the server cuts', () => {
    const children = (n: number) =>
      Array.from({ length: n }, (_, i) => ({
        node: `${REPO}/gen/f${String(i).padStart(3, '0')}.rs`,
        kind: 'file',
        files: 1,
        bytes: 1,
      }));
    /** 40 files at first; what a larger question answers is the test's. */
    const cutAt40 = (rest: () => unknown) => {
      const server = codeServer();
      server.instead = (tool, args) => {
        if (tool !== 'map') return undefined;
        if (Number(args['budget_tokens']) > 8000) return rest();
        return { node: `${REPO}/gen`, children: children(40), notes: [], truncated: true };
      };
      return server;
    };

    it('keeps its tiles and the button while more is on its way, then goes on to the first', async () => {
      let answer = () => {};
      const held = new Promise((resolve) => {
        answer = () => resolve({ children: children(55), notes: [], truncated: false });
      });
      const { user } = open(
        q({ repo: REPO, path: 'gen' }),
        cutAt40(() => held),
      );
      const list = await tiles('In gen');
      await press(user, 'Load more');
      const button = await screen.findByRole('button', { name: 'Loading more…' });
      expect(button).toHaveFocus();
      expect(button).toHaveAttribute('aria-disabled', 'true');
      expect(screen.queryByText(/lists no more/)).toBeNull();
      expect(count(list)).toBe(40);
      answer();
      await waitFor(() => expect(count(list)).toBe(55));
      expect(within(list).getAllByRole('button')[40]).toHaveFocus();
      expect(screen.queryByText(/lists no more/)).toBeNull();
    });

    it('loads on by itself to the file it is returned to', async () => {
      const server = cutAt40(() => ({ children: children(55), notes: [], truncated: false }));
      const { user } = open(q({ repo: REPO, path: 'gen' }), server);
      const list = await tiles('In gen');
      await press(user, 'Load more');
      await waitFor(() => expect(count(list)).toBe(55));
      const inDirectory = server.instead;
      server.instead = (tool, args) =>
        tool === 'map' && String(args['node']).endsWith('.rs')
          ? new ApiError(400, 'invalid_argument', 'a file', undefined, 'node')
          : tool === 'symbol'
            ? { symbols: [], more: false, exhaustive: false }
            : inDirectory(tool, args);
      await user.click(screen.getByTitle('f050.rs'));
      await screen.findByText('No symbols in this file');
      await user.keyboard('{Escape}');
      await waitFor(() => expect(screen.getByTitle('f050.rs')).toHaveFocus());
    });

    it('keeps its tiles when more cannot be had, and says when the server has told all', async () => {
      let fails = true;
      const rest = () =>
        fails
          ? new ApiError(500, 'internal', 'The index is busy')
          : { children: children(50), notes: [], truncated: true };
      const { user } = open(q({ repo: REPO, path: 'gen' }), cutAt40(rest));
      const list = await tiles('In gen');
      await press(user, 'Load more');
      expect(await screen.findByRole('alert')).toHaveTextContent('The index is busy');
      expect(count(list)).toBe(40);
      fails = false;
      await press(user, 'Try again');
      await waitFor(() => expect(count(list)).toBe(50));
      expect(screen.getByText(/lists no more of this directory at once/)).toBeVisible();
    });
  });

  it('goes up from a symbol the outline has not come to, to its tile', async () => {
    const { user } = open('/atlas', many());
    const form = await screen.findByRole('search', { name: 'Find code' });
    await user.type(within(form).getByRole('searchbox'), 's120{Enter}');
    expect(await heading('s120')).toHaveFocus();
    await screen.findByTitle('s120');
    await user.keyboard('{Escape}');
    expect(await heading('many.rs')).toBeVisible();
    await waitFor(() => expect(screen.getByTitle('s120')).toHaveFocus());
  });

  it('draws the tile of the symbol a link names, however far down its file', async () => {
    const server = codeServer();
    server.files['many.rs'] = {
      text: 'x\n',
      symbols: Array.from({ length: 100 }, (_, i) => ({
        name: `s${String(i)}`,
        kind: 'function',
        lines: [i + 1, i + 1] as [number, number],
      })),
    };
    open(q({ repo: REPO, path: 'many.rs', symbol: 's90', at: '91' }), server);
    expect(await screen.findByTitle('s90')).toHaveAttribute('aria-current', 'true');
  });

  it('lists some repositories at first, and finds the others by name', async () => {
    const server = codeServer();
    server.waiting = Array.from({ length: 199 }, (_, i) => `acme/r${String(i).padStart(3, '0')}`);
    const { user, router } = open('/atlas', server);
    const list = await repositories();
    expect(within(list).getAllByRole('button')).toHaveLength(6);
    expect(screen.getByText(/The map has room for only some of these/)).toBeVisible();
    await user.type(screen.getByRole('searchbox', { name: 'Filter repositories by name' }), 'tide');
    expect(
      within(list)
        .getAllByRole('button')
        .map((b) => b.title),
    ).toEqual([REPO]);
    // One opened from elsewhere has its row for the way back, however far down it is.
    await user.clear(screen.getByRole('searchbox', { name: 'Filter repositories by name' }));
    expect(within(list).queryByTitle(REPO)).toBeNull();
    await act(() => router.navigate(q({ repo: REPO })));
    expect(within(list).getByTitle(REPO)).toHaveAttribute('aria-current', 'true');
    await user.click(screen.getByRole('button', { name: 'Atlas map' }));
    await waitFor(() => {
      expect(within(list).getByTitle(REPO)).not.toHaveAttribute('aria-current');
    });
    await user.type(screen.getByRole('searchbox', { name: 'Filter repositories by name' }), 'tide');
    // A list that got short keeps the field that filters it.
    server.waiting = [];
    act(() => {
      publishMemoryChange('write');
    });
    await waitFor(() => expect(screen.queryByText(/The map has room/)).toBeNull());
    expect(screen.getByRole('searchbox', { name: 'Filter repositories by name' })).toBeVisible();
  });
});
