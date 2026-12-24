// Back to a search left for another view, or for another search: design spec 8.2.

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import type { Hit, ReadArgs, SearchArgs, SearchResult } from '../api/generated';
import { ROUTES } from '../app/router';
import { SessionProvider } from '../app/session';
import { publishMemoryChange } from '../live/changes';
import { fakeClient } from '../test/fixtures';
import '../test/views';
import { ThemeProvider } from '../theme/theme';

/** jsdom does not lay out: each result is this high, and the reader comes after them. */
const ROW = 100;
const HEAD = 300;

const note = (n: number): Hit => ({
  loc: { vault: 'eng', note: `note-${String(n)}.md`, checksum: `sha256:${'a'.repeat(64)}` },
  scope: 'notes',
  score: 1,
  text: [`Window ${String(n)}`],
});
const stated = (n: number): Hit => ({
  ...note(n),
  line: {
    loc: { vault: 'eng', note: `note-${String(n)}.md`, checksum: `sha256:${'a'.repeat(64)}` },
    category: 'fact',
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
    sources: [],
    pointers: [],
    anchors: [],
  },
});
const code = (n: number): Hit => ({
  loc: { repo: 'payments', path: `src/part-${String(n)}.rs`, commit: '3c9d0e1f2a', lines: [1, 1] },
  scope: 'code',
  score: 1,
  text: [`fn window_${String(n)}`],
});
const range = (from: number, to: number) => Array.from({ length: to - from }, (_, i) => from + i);

type Answer = SearchResult | Error | Promise<SearchResult>;

type Search = (query: string, cursor: string | undefined) => Answer;

/** Answers a search by its query and cursor, and any read with a citing note. */
function searching(first: Search) {
  const client = fakeClient();
  let search = first;
  let read = Promise.resolve();
  const answer = (tool: string, args: unknown): Promise<unknown> => {
    if (tool === 'search') {
      const { query, cursor } = args as SearchArgs;
      const said = search(query, cursor);
      return said instanceof Error ? Promise.reject(said) : Promise.resolve(said);
    }
    if (tool === 'read' && 'repo' in (args as ReadArgs)) {
      const { repo, path, as_of, lines } = args as ReadArgs & { repo: string };
      return read.then(() => ({
        loc: { repo, path, commit: as_of, lines },
        text: 'fn window\n',
        truncated: false,
        cited_by: [{ vault: 'eng', note: 'cites.md', checksum: `sha256:${'b'.repeat(64)}` }],
      }));
    }
    return Promise.reject(new Error(`no answer for ${tool}`));
  };
  client.call = (tool, args) => {
    client.calls.push({ tool, args });
    return answer(tool, args) as never;
  };
  return Object.assign(client, {
    /** What is found from now on. */
    finds: (next: Search) => {
      search = next;
    },
    /** Holds each read until the function it returns is called. */
    holdReads: () => {
      let release: () => void = () => undefined;
      read = new Promise((resolve) => {
        release = resolve;
      });
      return release;
    },
  });
}

const page = (hits: Hit[], cursor?: string): SearchResult => ({
  hits,
  vaults: ['eng'],
  more: cursor !== undefined,
  ...(cursor === undefined ? {} : { cursor }),
});
/** Thirty hits, in two pages. */
const twoPages =
  (of: (n: number) => Hit) =>
  (_: string, cursor: string | undefined): SearchResult =>
    cursor ? page(range(20, 30).map(of)) : page(range(0, 20).map(of), 'c1');

/** Finds nothing until `release` is called, and then what `then` does. */
function held(then: Search) {
  let release: () => void = () => undefined;
  const until = new Promise<void>((resolve) => {
    release = resolve;
  });
  const search: Search = async (query, cursor) => {
    await until;
    const said = await then(query, cursor);
    if (said instanceof Error) throw said;
    return said;
  };
  return { search, release };
}

type Client = ReturnType<typeof searching>;

function renderApp(client: Client, path: string) {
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

const main = () => screen.getByRole('main');
const rows = () =>
  within(screen.getByRole('list', { name: 'Search results' })).getAllByRole('link');
const row = (n: number) => {
  const found = rows()[n];
  if (!found) throw new Error(`no result ${String(n)}`);
  return found;
};
const chosen = () => rows().findIndex((link) => link.getAttribute('aria-current') === 'true');
const reader = () => screen.getByRole('complementary', { name: 'Code reader' });
const searches = (client: Client) => client.calls.filter((c) => c.tool === 'search').length;
const scrollTo = (top: number) => {
  main().scrollTop = top;
  fireEvent.scroll(main());
};
/** The page has shown what was read. */
const hits = async (count: number) => {
  await waitFor(() => {
    expect(rows()).toHaveLength(count);
  });
};
const back = (router: ReturnType<typeof renderApp>) => {
  // The box that scrolls is the frame's: the view gone to had scrolled it elsewhere.
  if (router.state.location.pathname !== '/search') main().scrollTop = 0;
  return act(() => router.navigate(-1));
};

beforeEach(() => {
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
    const list = document.querySelector('[aria-label="Search results"]');
    const scroll = document.getElementById('main')?.scrollTop ?? 0;
    const item = this.closest('li');
    let top = 0;
    if (this.id === 'code-reader') top = HEAD + (list?.children.length ?? 0) * ROW - scroll;
    else if (item && list?.contains(item)) {
      top = HEAD + [...list.children].indexOf(item) * ROW - scroll;
    }
    return new DOMRect(0, top, 100, ROW);
  });
});
afterEach(() => {
  vi.restoreAllMocks();
});

describe('Back to a search', () => {
  /** Opens result 25 of thirty at 2100 pixels down, and goes Back from it. */
  async function leftAt25(client: Client) {
    const user = userEvent.setup();
    const router = renderApp(client, '/search?q=window');
    await user.click(await screen.findByRole('button', { name: 'More' }));
    await hits(30);
    scrollTo(2100);
    await user.click(row(25));
    expect(router.state.location.pathname).toBe('/inspect');
    return { user, router };
  }

  it('reads as many pages again, and puts back the selection, the scroll and the focus', async () => {
    const client = searching(twoPages(note));
    const { user, router } = await leftAt25(client);
    const asked = searches(client);
    await back(router);
    await hits(30);
    expect(searches(client)).toBe(asked + 2);
    expect(chosen()).toBe(25);
    expect(row(25)).toHaveFocus();
    expect(main().scrollTop).toBe(2100);
    // Left again without a step in between, it is still there.
    await user.keyboard('{Enter}');
    expect(router.state.location.search).toContain('note-25.md');
    await back(router);
    await hits(30);
    expect(chosen()).toBe(25);
    expect(main().scrollTop).toBe(2100);
  });

  it('keeps the result where it was on the screen when others came above it', async () => {
    const client = searching(twoPages(note));
    const { router } = await leftAt25(client);
    client.finds((_, cursor) =>
      cursor
        ? page(range(20, 30).map(note))
        : page([note(100), note(101), ...range(0, 20).map(note)], 'c1'),
    );
    await back(router);
    await hits(32);
    expect(chosen()).toBe(27);
    expect(row(27)).toHaveFocus();
    expect(main().scrollTop).toBe(2100 + 2 * ROW);
  });

  it('selects what is now in the place of a result that is gone', async () => {
    const client = searching(twoPages(note));
    const { router } = await leftAt25(client);
    client.finds((_, cursor) =>
      cursor
        ? page([...range(20, 25), ...range(26, 30)].map(note))
        : page(range(0, 20).map(note), 'c1'),
    );
    await back(router);
    await hits(29);
    expect(chosen()).toBe(25);
    expect(row(25)).toHaveTextContent('Window 26');
    expect(main().scrollTop).toBe(2100);
  });

  it('returns to the same line when another match came above it in a later commit', async () => {
    const match = (line: number, commit: string): Hit => ({
      ...code(1),
      loc: { repo: 'payments', path: 'src/a.rs', commit, lines: [line, line], symbol: 'window' },
      text: [`line ${String(line)}`],
    });
    const client = searching(() => page([20, 40].map((line) => match(line, '3c9d0e1f2a'))));
    const user = userEvent.setup();
    const router = renderApp(client, '/search?q=line&scope=code');
    await hits(2);
    await user.click(row(1));
    await act(() => router.navigate('/status'));
    client.finds(() => page([10, 20, 40].map((line) => match(line, '7b8a6d5e4f'))));
    await back(router);
    await hits(3);
    expect(row(chosen())).toHaveTextContent('line 40');
  });

  it('says so when nothing is found any more', async () => {
    const client = searching(twoPages(note));
    const { router } = await leftAt25(client);
    client.finds(() => page([]));
    await back(router);
    expect(await screen.findByText('No hits for window.')).toBeInTheDocument();
  });

  it('returns there after a failure, once the search is asked again', async () => {
    const client = searching(twoPages(note));
    const { user, router } = await leftAt25(client);
    client.finds(() => new ApiError(503, 'not_indexed', 'Starting.'));
    await back(router);
    const alert = await screen.findByRole('alert');
    client.finds(twoPages(note));
    await user.click(within(alert).getByRole('button', { name: 'Try again' }));
    await hits(30);
    expect(chosen()).toBe(25);
    expect(row(25)).toHaveFocus();
    expect(main().scrollTop).toBe(2100);
  });

  it('does not lose the place to a failure, though it is left meanwhile', async () => {
    const client = searching(twoPages(note));
    const { user, router } = await leftAt25(client);
    client.finds(() => new ApiError(503, 'not_indexed', 'Starting.'));
    await back(router);
    await user.click(await screen.findByRole('button', { name: 'Try again' }));
    await screen.findByRole('alert');
    await user.click(screen.getByPlaceholderText('Search notes, code and history'));
    await act(() => router.navigate(1));
    client.finds(twoPages(note));
    await back(router);
    await hits(30);
    expect(chosen()).toBe(25);
    expect(main().scrollTop).toBe(2100);
  });

  it('does not take a part of the results for the place, unless one of them is chosen', async () => {
    const client = searching(twoPages(note));
    const { user, router } = await leftAt25(client);
    const busy = new ApiError(503, 'not_indexed', 'Starting.');
    const firstPage: Search = (_, cursor) => (cursor ? busy : page(range(0, 20).map(note), 'c1'));
    client.finds(firstPage);
    await back(router);
    await screen.findByRole('alert');
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    await screen.findByRole('alert');
    scrollTo(30);
    await act(() => router.navigate(1));
    client.finds(twoPages(note));
    await back(router);
    await hits(30);
    expect(chosen()).toBe(25);
    expect(main().scrollTop).toBe(2100);

    await act(() => router.navigate(1));
    client.finds(firstPage);
    await back(router);
    await screen.findByRole('alert');
    scrollTo(300);
    await user.click(row(6));
    client.finds(twoPages(note));
    await back(router);
    await hits(20);
    expect(chosen()).toBe(6);
    expect(main().scrollTop).toBe(300);
  });

  it('shows the pages it has when a later one fails, and the rest when asked again', async () => {
    const client = searching(twoPages(note));
    const { user, router } = await leftAt25(client);
    client.finds((_, cursor) =>
      cursor ? new ApiError(503, 'not_indexed', 'Starting.') : page(range(0, 20).map(note), 'c1'),
    );
    await back(router);
    const alert = await screen.findByRole('alert');
    expect(rows()).toHaveLength(20);
    client.finds(twoPages(note));
    await user.click(within(alert).getByRole('button', { name: 'Try again' }));
    await hits(30);
    expect(chosen()).toBe(25);
    expect(main().scrollTop).toBe(2100);
  });

  /** Goes Back to thirty results of which the second page fails, and asks again, slowly. */
  async function askedAgain(client: Client) {
    const { user, router } = await leftAt25(client);
    client.finds((_, cursor) =>
      cursor ? new ApiError(503, 'not_indexed', 'Starting.') : page(range(0, 20).map(note), 'c1'),
    );
    await back(router);
    await screen.findByRole('alert');
    const { search, release } = held(twoPages(note));
    client.finds(search);
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    await screen.findByText('Searching');
    return { user, router, release };
  }

  it('returns there when asked again and the answer is slow', async () => {
    const { release } = await askedAgain(searching(twoPages(note)));
    release();
    await hits(30);
    expect(chosen()).toBe(25);
    expect(row(25)).toHaveFocus();
    expect(main().scrollTop).toBe(2100);
  });

  it('stays on the result gone to while it is asked again', async () => {
    const { user, router, release } = await askedAgain(searching(twoPages(note)));
    act(() => {
      row(5).focus();
    });
    await user.tab();
    scrollTo(300);
    release();
    await hits(30);
    expect(chosen()).toBe(6);
    expect(row(6)).toHaveFocus();
    expect(main().scrollTop).toBe(300);
    await user.keyboard('{Enter}');
    expect(router.state.location.search).toContain('note-6.md');
  });

  it('is not scrolled when a result has the focus without a key or a click', async () => {
    const { release } = await askedAgain(searching(twoPages(note)));
    scrollTo(300);
    act(() => {
      row(6).focus();
    });
    release();
    await hits(30);
    expect(row(6)).toHaveFocus();
    expect(main().scrollTop).toBe(300);
  });

  it('returns to the result opened while it is asked again', async () => {
    const client = searching(twoPages(note));
    const { user, router } = await askedAgain(client);
    scrollTo(300);
    await user.click(row(6));
    expect(router.state.location.search).toContain('note-6.md');
    client.finds(twoPages(note));
    await back(router);
    await hits(30);
    expect(chosen()).toBe(6);
    expect(row(6)).toHaveFocus();
    expect(main().scrollTop).toBe(300);
  });

  it('returns to the first result too, wherever the focus went in a part of them', async () => {
    const client = searching(twoPages(note));
    const user = userEvent.setup();
    const router = renderApp(client, '/search?q=window');
    await user.click(await screen.findByRole('button', { name: 'More' }));
    await hits(30);
    await user.click(row(0));
    client.finds((_, cursor) =>
      cursor ? new ApiError(503, 'not_indexed', 'Starting.') : page(range(0, 20).map(note), 'c1'),
    );
    await back(router);
    await screen.findByRole('alert');
    act(() => {
      row(6).focus();
    });
    client.finds(twoPages(note));
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    await hits(30);
    expect(chosen()).toBe(0);
    expect(row(0)).toHaveFocus();
  });

  it('keeps the selection where it is shown when More follows a shorter list', async () => {
    const client = searching(twoPages(note));
    const user = userEvent.setup();
    const router = renderApp(client, '/search?q=window');
    await user.click(await screen.findByRole('button', { name: 'More' }));
    await hits(30);
    screen.getByPlaceholderText('Search notes, code and history').focus();
    await user.keyboard('{ArrowUp}');
    expect(chosen()).toBe(29);
    await act(() => router.navigate('/status'));
    client.finds((_, cursor) =>
      cursor === 'c2'
        ? page(range(40, 60).map(note))
        : cursor
          ? page(range(5, 10).map(note), 'c2')
          : page(range(0, 5).map(note), 'c1'),
    );
    await back(router);
    await hits(10);
    expect(chosen()).toBe(9);
    await user.click(screen.getByRole('button', { name: 'More' }));
    await hits(30);
    expect(chosen()).toBe(9);
  });

  it('starts over once, as far as it was, when the listing changes while it is read', async () => {
    const client = searching(twoPages(note));
    const { router } = await leftAt25(client);
    let expired = false;
    client.finds((query, cursor) => {
      if (cursor && !expired) {
        expired = true;
        return new ApiError(410, 'cursor_expired', 'the cursor expired');
      }
      return twoPages(note)(query, cursor);
    });
    await back(router);
    await hits(30);
    expect(chosen()).toBe(25);
    expect(main().scrollTop).toBe(2100);
  });

  it('does not move a person who went on before the results were there', async () => {
    const client = searching(twoPages(note));
    const { user, router } = await leftAt25(client);
    let answer: (result: SearchResult) => void = () => undefined;
    client.finds((query, cursor) =>
      cursor
        ? twoPages(note)(query, cursor)
        : new Promise((resolve) => {
            answer = resolve;
          }),
    );
    await back(router);
    await screen.findByText('Searching');
    const field = screen.getByPlaceholderText('Search notes, code and history');
    await user.click(field);
    scrollTo(0);
    answer(twoPages(note)('window', undefined));
    await hits(30);
    expect(field).toHaveFocus();
    expect(main().scrollTop).toBe(0);
    // What was selected is, all the same.
    expect(chosen()).toBe(25);
  });

  it('leaves the focus on the heading when it was not in the results', async () => {
    const client = searching(twoPages(note));
    const user = userEvent.setup();
    const router = renderApp(client, '/search?q=window');
    await screen.findByRole('list', { name: 'Search results' });
    screen.getByPlaceholderText('Search notes, code and history').focus();
    await user.keyboard('{ArrowDown}{ArrowDown}');
    scrollTo(150);
    await act(() => router.navigate('/status'));
    await back(router);
    await hits(20);
    expect(chosen()).toBe(2);
    expect(main().scrollTop).toBe(150);
    expect(screen.getByRole('heading', { level: 1, name: 'Search' })).toHaveFocus();
  });

  it('opens the next result with the arrow key and Enter', async () => {
    const client = searching(twoPages(note));
    const { user, router } = await leftAt25(client);
    await back(router);
    await hits(30);
    await user.keyboard('{ArrowDown}');
    expect(row(26)).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(router.state.location.search).toContain('note-26.md');
  });

  it('gives each of two entries with the same search its own results', async () => {
    const client = searching(twoPages(note));
    const user = userEvent.setup();
    const router = renderApp(client, '/search?q=window');
    await user.click(await screen.findByRole('button', { name: 'More' }));
    await hits(30);
    act(() => {
      row(25).focus();
    });
    await user.keyboard('{ArrowDown}');
    // The same search made again opens as any does.
    await act(() => router.navigate('/search?q=window'));
    await hits(20);
    expect(chosen()).toBe(0);
    await act(() => router.navigate('/search?q=window'));
    await user.click(await screen.findByRole('button', { name: 'More' }));
    await hits(30);
    await back(router);
    await hits(20);
    await back(router);
    await hits(30);
    expect(chosen()).toBe(26);
  });

  it('lets each entry start over once when its listing expires', async () => {
    let expired = false;
    const expiring: Search = (query, cursor) => {
      if (cursor && !expired) {
        expired = true;
        return new ApiError(410, 'cursor_expired', 'the cursor expired');
      }
      return twoPages(note)(query, cursor);
    };
    const client = searching(expiring);
    const user = userEvent.setup();
    const router = renderApp(client, '/search?q=window');
    const more = () => screen.findByRole('button', { name: 'More' });
    const restarted = 'The listing restarted from the first page.';
    await user.click(await more());
    await screen.findByText(restarted);
    await hits(20);
    await act(() => router.navigate('/search?q=window'));
    await waitFor(() => {
      expect(screen.queryByText(restarted)).toBeNull();
    });
    await hits(20);
    expired = false;
    await user.click(await more());
    await screen.findByText(restarted);
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('keeps the pages a filter had read when the next one fails, without More', async () => {
    const client = searching((_, cursor) =>
      cursor
        ? new ApiError(429, 'refused', 'Too many searches.', undefined, undefined, 60)
        : page(range(0, 10).map(stated), 'c1'),
    );
    renderApp(client, '/search?q=window&prov=stated');
    expect(await screen.findByRole('alert')).toHaveTextContent('Too many searches.');
    expect(rows()).toHaveLength(10);
    expect(screen.queryByRole('button', { name: 'More' })).toBeNull();
  });

  it('reads no further than it had, though a filter now leaves fewer', async () => {
    const client = searching((_, cursor) =>
      cursor ? page(range(20, 30).map(stated)) : page(range(0, 20).map(stated), 'c1'),
    );
    const user = userEvent.setup();
    const router = renderApp(client, '/search?q=window&prov=stated');
    await hits(20);
    await user.click(row(4));
    client.finds((_, cursor) =>
      cursor
        ? new ApiError(429, 'refused', 'Too many searches.')
        : page([...range(0, 19).map(stated), note(19)], 'c1'),
    );
    await back(router);
    await hits(19);
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getByRole('button', { name: 'More' })).toBeEnabled();
    expect(chosen()).toBe(4);
  });

  it('goes with the arrow keys from the result that has the focus', async () => {
    const client = searching(twoPages(note));
    const { user, router } = await leftAt25(client);
    await back(router);
    await hits(30);
    await user.tab();
    expect(row(26)).toHaveFocus();
    await user.keyboard('{ArrowDown}');
    expect(row(27)).toHaveFocus();
    expect(chosen()).toBe(27);
    act(() => {
      row(3).focus();
    });
    await user.keyboard('{ArrowUp}');
    expect(row(2)).toHaveFocus();
  });

  it('knows a commit found by its diff from the same one found by its message', async () => {
    const commit = (scope: 'commits' | 'diffs'): Hit => ({
      loc: { repo: 'payments', commit: '3c9d0e1f2a' },
      scope,
      score: 1,
      text: [`a window in ${scope}`],
    });
    const client = searching(() => page([commit('diffs')]));
    const user = userEvent.setup();
    const router = renderApp(client, '/search?q=window&scope=commits,diffs');
    await hits(1);
    await user.click(row(0));
    client.finds(() => page([commit('commits'), commit('diffs')]));
    await act(() => router.navigate('/status'));
    await back(router);
    await hits(2);
    expect(chosen()).toBe(1);
  });

  it('goes to the result that Enter opened from the field', async () => {
    const client = searching(twoPages(note));
    const user = userEvent.setup();
    const router = renderApp(client, '/search?q=window');
    await hits(20);
    screen.getByPlaceholderText('Search notes, code and history').focus();
    await user.keyboard('{ArrowDown}{Enter}');
    expect(router.state.location.search).toContain('note-1.md');
    await back(router);
    await hits(20);
    expect(row(1)).toHaveFocus();
  });

  it('reads one page of another search that is typed after it', async () => {
    const client = searching(twoPages(note));
    const { user, router } = await leftAt25(client);
    await back(router);
    await hits(30);
    const asked = searches(client);
    const field = screen.getByPlaceholderText('Search notes, code and history');
    fireEvent.change(field, { target: { value: 'windows' } });
    await hits(20);
    expect(searches(client)).toBe(asked + 1);
    // And from its first result: Enter in the field opens that.
    expect(chosen()).toBe(0);
    await user.click(row(3));
    await back(router);
    await hits(20);
    expect(chosen()).toBe(3);
  });

  it('tells two searches apart that follow each other, back and forth', async () => {
    const client = searching((query, cursor) =>
      query === 'window' ? twoPages(note)(query, cursor) : page(range(50, 55).map(note)),
    );
    const user = userEvent.setup();
    const router = renderApp(client, '/search?q=window');
    await user.click(await screen.findByRole('button', { name: 'More' }));
    await hits(30);
    screen.getByPlaceholderText('Search notes, code and history').focus();
    await user.keyboard('{ArrowUp}');
    expect(chosen()).toBe(29);
    scrollTo(2500);
    await act(() => router.navigate('/search?q=door'));
    await hits(5);
    expect(chosen()).toBe(0);
    await user.keyboard('{ArrowDown}');
    scrollTo(40);
    await back(router);
    await hits(30);
    expect(chosen()).toBe(29);
    expect(main().scrollTop).toBe(2500);
    await act(() => router.navigate(1));
    await hits(5);
    expect(chosen()).toBe(1);
    expect(main().scrollTop).toBe(40);
  });

  it('shows none of the results of another entry while its own are on their way', async () => {
    const client = searching((query, cursor) =>
      query === 'window' ? twoPages(note)(query, cursor) : page(range(50, 55).map(note)),
    );
    const router = renderApp(client, '/search?q=window');
    await hits(20);
    await act(() => router.navigate('/search?q=door'));
    await hits(5);
    let answer: () => void = () => undefined;
    client.finds(
      () =>
        new Promise((resolve) => {
          answer = () => {
            resolve(twoPages(note)('window', undefined));
          };
        }),
    );
    await back(router);
    expect(screen.getByText('Searching')).toBeInTheDocument();
    expect(screen.queryByRole('list', { name: 'Search results' })).toBeNull();
    answer();
    await hits(20);
  });

  it('returns to the result that had the focus, by Tab as well', async () => {
    const client = searching(twoPages(note));
    const { user, router } = await leftAt25(client);
    await back(router);
    await hits(30);
    await user.tab();
    expect(chosen()).toBe(26);
    await act(() => router.navigate(1));
    await back(router);
    await hits(30);
    expect(row(26)).toHaveFocus();
    expect(chosen()).toBe(26);
  });

  it('stays at the top when a search that found nothing now finds something', async () => {
    const client = searching(() => page([]));
    const router = renderApp(client, '/search?q=window');
    await screen.findByText('No hits for window.');
    await act(() => router.navigate('/status'));
    client.finds(twoPages(note));
    await back(router);
    await hits(20);
    expect(main().scrollTop).toBe(0);
  });

  it('opens the same search afresh when it is made again', async () => {
    const client = searching(twoPages(note));
    const { router } = await leftAt25(client);
    await act(() => router.navigate('/search?q=window'));
    await hits(20);
    expect(chosen()).toBe(0);
  });
});

describe('the results of the search before', () => {
  it.each(['clicked', 'focused'])(
    'do not give the next search its selection when one is %s',
    async (how) => {
      const client = searching(twoPages(code));
      const user = userEvent.setup();
      const router = renderApp(client, '/search?q=window&scope=code');
      await hits(20);
      // Result 15 is in both, and has the focus still when the others are there.
      const next = [...range(50, 65), 15, ...range(66, 70)].map(code);
      const { search, release } = held(() => page(next));
      client.finds(search);
      const field = screen.getByPlaceholderText('Search notes, code and history');
      fireEvent.change(field, { target: { value: 'windows' } });
      await screen.findByText('Searching');
      if (how === 'clicked') await user.click(row(15));
      else {
        act(() => {
          row(15).focus();
        });
      }
      expect(chosen()).toBe(15);
      release();
      await waitFor(() => {
        expect(row(0)).toHaveTextContent('window_50');
      });
      expect(chosen()).toBe(0);
      await user.click(field);
      await user.keyboard('{Enter}');
      expect(router.state.location.search).toContain('part-50.rs');
    },
  );

  it('keep the one chosen when the same search starts over with others above it', async () => {
    const client = searching(twoPages(code));
    const user = userEvent.setup();
    renderApp(client, '/search?q=window&scope=code');
    await hits(20);
    const { search, release } = held(() => page([100, ...range(0, 19)].map(code), 'c1'));
    client.finds((query, cursor) =>
      cursor ? new ApiError(410, 'cursor_expired', 'the cursor expired') : search(query, cursor),
    );
    await user.click(screen.getByRole('button', { name: 'More' }));
    await screen.findByText('Searching');
    await user.click(row(15));
    release();
    await waitFor(() => {
      expect(row(0)).toHaveTextContent('window_100');
    });
    expect(chosen()).toBe(16);
  });
});

describe('a refresh of the results', () => {
  it('leaves the focus on the result selected when another takes its row', async () => {
    const match = (line: number): Hit => ({
      ...code(1),
      loc: { repo: 'payments', path: 'src/a.rs', commit: '3c9d0e1f2a', lines: [line, line] },
      text: [`line ${String(line)}`],
    });
    const client = searching(() => page([match(20), match(40)]));
    renderApp(client, '/search?q=line&scope=code');
    await hits(2);
    act(() => {
      row(0).focus();
    });
    client.finds(() => page([match(10), match(20), match(40)]));
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(
      () => {
        expect(rows()).toHaveLength(3);
      },
      { timeout: 3000 },
    );
    expect(chosen()).toBe(1);
    expect(row(1)).toHaveTextContent('line 20');
    expect(row(1)).toHaveFocus();
  });
});

describe('the code reader and the address', () => {
  /** Opens code result 22 of thirty, and scrolls to the notes that cite it. */
  async function reading(client: Client) {
    const user = userEvent.setup();
    const router = renderApp(client, '/search?q=window&scope=code');
    await user.click(await screen.findByRole('button', { name: 'More' }));
    await hits(30);
    const asked = searches(client);
    await user.click(row(22));
    expect(reader()).toHaveFocus();
    const citing = await within(reader()).findByRole('link', { name: /cites\.md/ });
    // Opening a result searches nothing again, and keeps what More brought.
    expect(searches(client)).toBe(asked);
    expect(rows()).toHaveLength(30);
    scrollTo(3500);
    return { user, router, citing };
  }

  it.each(['a citing note', 'the Atlas'])(
    'Back from %s opens the reader again where it was',
    async (to) => {
      const { user, router, citing } = await reading(searching(twoPages(code)));
      const link =
        to === 'the Atlas'
          ? within(reader()).getByRole('link', { name: 'Show on the Atlas' })
          : citing;
      await user.click(link);
      expect(router.state.location.pathname).not.toBe('/search');
      await back(router);
      await hits(30);
      expect(within(reader()).getByRole('heading', { level: 2 })).toHaveTextContent('part-22.rs');
      await within(reader()).findByRole('link', { name: /cites\.md/ });
      expect(chosen()).toBe(22);
      expect(reader()).toHaveFocus();
      expect(main().scrollTop).toBe(3500);
      // Close leads to the result it is of.
      await user.click(within(reader()).getByRole('button', { name: 'Close' }));
      expect(row(22)).toHaveFocus();
      expect(router.state.location.search).toBe('?q=window&scope=code');
    },
  );

  it.each([
    ['', 3500],
    [', not under a person who scrolls', 3300],
  ])('scrolls all the way once the code is there%s', async (person, top) => {
    const client = searching(twoPages(code));
    const { user, router, citing } = await reading(client);
    await user.click(citing);
    const release = client.holdReads();
    await back(router);
    await hits(30);
    expect(reader()).toHaveAttribute('aria-busy', 'true');
    if (person) fireEvent.wheel(main());
    // As far as the pane is long, in a browser.
    scrollTo(3300);
    release();
    await within(reader()).findByRole('link', { name: /cites\.md/ });
    expect(main().scrollTop).toBe(top);
  });

  it('keeps the place when it is left again before the code is there', async () => {
    const client = searching(twoPages(code));
    const { user, router, citing } = await reading(client);
    await user.click(citing);
    const release = client.holdReads();
    await back(router);
    await hits(30);
    scrollTo(3300);
    await act(() => router.navigate(1));
    release();
    await back(router);
    await hits(30);
    await within(reader()).findByRole('link', { name: /cites\.md/ });
    expect(main().scrollTop).toBe(3500);
  });

  it('is gone back to from another search as well', async () => {
    const client = searching(twoPages(code));
    const { router } = await reading(client);
    await act(() => router.navigate('/search?q=door'));
    await hits(20);
    expect(screen.queryByRole('complementary', { name: 'Code reader' })).toBeNull();
    scrollTo(10);
    await back(router);
    await hits(30);
    await within(reader()).findByRole('link', { name: /cites\.md/ });
    expect(reader()).toHaveFocus();
    expect(main().scrollTop).toBe(3500);
  });

  it('is put back where it was when the query typed since finds nothing', async () => {
    const client = searching((query, cursor) =>
      query === 'window' ? twoPages(code)(query, cursor) : page([]),
    );
    const { user, router } = await reading(client);
    const field = screen.getByPlaceholderText('Search notes, code and history');
    fireEvent.change(field, { target: { value: 'windowless' } });
    await screen.findByText('No hits for windowless.');
    scrollTo(700);
    await user.click(within(reader()).getByRole('link', { name: /cites\.md/ }));
    expect(router.state.location.pathname).toBe('/inspect');
    await back(router);
    await screen.findByText('No hits for windowless.');
    await within(reader()).findByRole('link', { name: /cites\.md/ });
    expect(reader()).toHaveFocus();
    expect(main().scrollTop).toBe(700);
  });

  it('keeps the focus when the field is empty', async () => {
    const client = searching(twoPages(code));
    const release = client.holdReads();
    renderApp(client, '/search?repo=payments&file=src%2Fpart-3.rs&commit=3c9d0e1f2a&lines=1-1');
    await screen.findByText('Search notes, code and history.');
    // Past the moment an empty field is given the focus.
    await new Promise((resolve) => {
      window.setTimeout(resolve, 20);
    });
    expect(reader()).toHaveAttribute('aria-busy', 'true');
    expect(reader()).toHaveFocus();
    release();
    await within(reader()).findByRole('link', { name: /cites\.md/ });
    expect(reader()).toHaveFocus();
  });

  it('closes to the field it was opened from, after Back as well', async () => {
    const client = searching(twoPages(code));
    const user = userEvent.setup();
    const router = renderApp(client, '/search?q=window&scope=code');
    await hits(20);
    const field = () => screen.getByPlaceholderText('Search notes, code and history');
    field().focus();
    await user.keyboard('{ArrowDown}{Enter}');
    await user.click(await within(reader()).findByRole('link', { name: /cites\.md/ }));
    await back(router);
    await hits(20);
    // And from another search, which has nothing open.
    await act(() => router.navigate('/search?q=door&scope=code'));
    await hits(20);
    await back(router);
    await hits(20);
    // Typing on is still the same reading.
    fireEvent.change(field(), { target: { value: 'windows' } });
    await waitFor(() => {
      expect(router.state.location.search).toContain('q=windows');
    });
    await hits(20);
    within(reader()).getByRole('button', { name: 'Close' }).focus();
    await user.keyboard('{Enter}');
    expect(field()).toHaveFocus();
    // A reader that comes with another entry was not opened from there.
    await act(() =>
      router.navigate(
        '/search?q=window&scope=code&repo=payments&file=src%2Fpart-3.rs&commit=3c9d0e1f2a&lines=1-1',
      ),
    );
    await hits(20);
    await user.click(within(reader()).getByRole('button', { name: 'Close' }));
    expect(row(3)).toHaveFocus();
  });

  it('opens from a link, at the reader, with its result selected', async () => {
    const client = searching(twoPages(code));
    const into = vi.spyOn(Element.prototype, 'scrollIntoView');
    renderApp(
      client,
      '/search?q=window&scope=code&repo=payments&file=src%2Fpart-3.rs&commit=3c9d0e1f2a&lines=1-1',
    );
    await hits(20);
    await waitFor(() => {
      expect(reader()).toHaveFocus();
    });
    expect(within(reader()).getByRole('heading', { level: 2 })).toHaveTextContent('src/part-3.rs');
    expect(into.mock.contexts).toContain(reader());
    expect(chosen()).toBe(3);
    expect(searches(client)).toBe(1);
  });

  it('is gone to from a link also when the search fails', async () => {
    const client = searching(() => new ApiError(503, 'not_indexed', 'Starting.'));
    renderApp(
      client,
      '/search?q=window&repo=payments&file=src%2Fpart-3.rs&commit=3c9d0e1f2a&lines=1-1',
    );
    await screen.findByRole('alert');
    await waitFor(() => {
      expect(reader()).toHaveFocus();
    });
  });

  it.each(['fails again', 'works by then'])(
    'is put back where it was though the search failed, when that %s',
    async (then) => {
      const client = searching(() => new ApiError(503, 'not_indexed', 'Starting.'));
      const user = userEvent.setup();
      const router = renderApp(
        client,
        '/search?q=window&repo=payments&file=src%2Fpart-3.rs&commit=3c9d0e1f2a&lines=1-1',
      );
      const citing = () => screen.findByRole('link', { name: /cites\.md/ });
      await user.click(await citing());
      await back(router);
      await citing();
      scrollTo(640);
      await user.click(await citing());
      const works = then === 'works by then';
      if (works) client.finds(() => page([code(3)]));
      await back(router);
      await citing();
      expect(reader()).toHaveFocus();
      // The reader comes after the results there now are.
      if (works) await hits(1);
      expect(main().scrollTop).toBe(640 + (works ? ROW : 0));
    },
  );

  it('is put back with no result, and all the pages read, after one of them failed', async () => {
    // A filter that is applied here leaves none of the 23 hits.
    const none: Search = (_, cursor) =>
      cursor ? page(range(20, 23).map(code)) : page(range(0, 20).map(code), 'c1');
    const client = searching(none);
    const user = userEvent.setup();
    const router = renderApp(
      client,
      '/search?q=window&prov=stated&repo=payments&file=src%2Fpart-3.rs&commit=3c9d0e1f2a&lines=1-1',
    );
    const citing = () => screen.findByRole('link', { name: /cites\.md/ });
    await screen.findByText('Filtered in this view from 23 hits.');
    await citing();
    scrollTo(640);
    await user.click(await citing());
    client.finds((query, cursor) =>
      cursor ? new ApiError(503, 'not_indexed', 'Starting.') : none(query, cursor),
    );
    // However often it fails.
    for (let i = 0; i < 2; i++) {
      await back(router);
      await screen.findByRole('alert');
      expect(screen.getByText('Filtered in this view from 20 hits.')).toBeInTheDocument();
      await user.click(await citing());
    }
    client.finds(none);
    const asked = searches(client);
    await back(router);
    await screen.findByText('Filtered in this view from 23 hits.');
    expect(searches(client)).toBe(asked + 2);
    await citing();
    expect(reader()).toHaveFocus();
    expect(main().scrollTop).toBe(640);
  });

  it('keeps the place when the reader is closed before all the results are there', async () => {
    const client = searching(twoPages(code));
    const { user, router, citing } = await reading(client);
    await user.click(citing);
    client.finds((_, cursor) =>
      cursor
        ? new ApiError(503, 'not_indexed', 'Starting.')
        : page([...range(0, 19), 22].map(code), 'c1'),
    );
    await back(router);
    await screen.findByRole('alert');
    await user.click(within(reader()).getByRole('button', { name: 'Close' }));
    expect(router.state.location.search).toBe('?q=window&scope=code');
    await act(() => router.navigate(1));
    client.finds(twoPages(code));
    await back(router);
    await hits(30);
    expect(chosen()).toBe(22);
    expect(main().scrollTop).toBe(3500);
  });

  it('stays open while the query is typed on, and closes with a facet', async () => {
    const client = searching(twoPages(code));
    const { user, router } = await reading(client);
    const field = screen.getByPlaceholderText('Search notes, code and history');
    await user.type(field, 's');
    await waitFor(() => {
      expect(router.state.location.search).toContain('q=windows');
    });
    expect(router.state.location.search).toContain('file=src%2Fpart-22.rs');
    expect(reader()).toBeInTheDocument();
    // Another search: its first page.
    await hits(20);
    await user.click(screen.getByRole('button', { name: 'diffs' }));
    await waitFor(() => {
      expect(screen.queryByRole('complementary', { name: 'Code reader' })).toBeNull();
    });
    expect(router.state.location.search).not.toContain('file=');
  });

  it('makes no history entry of its own, so Back leaves the search', async () => {
    const client = searching(twoPages(code));
    const user = userEvent.setup();
    const router = renderApp(client, '/status');
    await screen.findByRole('heading', { level: 1, name: /Status/ });
    await act(() => router.navigate('/search?q=window&scope=code'));
    await hits(20);
    await user.click(row(1));
    await user.click(row(2));
    expect(router.state.location.search).toContain('part-2.rs');
    await back(router);
    expect(router.state.location.pathname).toBe('/status');
  });
});
