// The results of a search listed by recorded origin: design spec 8.2, README.md.

import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import type { Hit, SearchArgs, SearchResult } from '../api/generated';
import { ROUTES } from '../app/router';
import { SessionProvider } from '../app/session';
import { publishMemoryChange } from '../live/changes';
import { fakeClient } from '../test/fixtures';
import '../test/views';
import { ThemeProvider } from '../theme/theme';
import { ferry, madeMemory, type MadeMemory } from './testing';

const CODE: Hit = {
  loc: { repo: 'payments', path: 'src/ferry.rs', commit: '3c9d0e1f2a', lines: [4, 4] },
  scope: 'code',
  score: 0.1,
  text: ['fn ferry() {'],
};

type Find = (args: SearchArgs) => SearchResult;

function serving(memory: MadeMemory, first: Find) {
  const client = fakeClient();
  const state = { find: first, links: undefined as (() => Promise<void>) | undefined };
  client.call = (tool, args) => {
    client.calls.push({ tool, args });
    if (tool === 'search') return Promise.resolve(state.find(args as SearchArgs) as never);
    if (tool === 'read' && 'repo' in (args as object)) {
      return Promise.resolve({ loc: CODE.loc, text: 'fn ferry() {\n', truncated: false } as never);
    }
    const answer = () => memory.answer(tool, args) as never;
    return state.links ? state.links().then(answer) : Promise.resolve().then(answer);
  };
  return Object.assign(client, { state });
}

const page = (hits: Hit[], cursor?: string): SearchResult => ({
  hits,
  vaults: ['eng'],
  more: cursor !== undefined,
  ...(cursor === undefined ? {} : { cursor }),
});

type Client = ReturnType<typeof serving>;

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

const asked = (client: Client, tool: string) => client.calls.filter((c) => c.tool === tool).length;
const list = () => screen.getByRole('list', { name: 'Search results' });
/** The rows of the results, without the links that stand under them. */
const rows = () => [...list().querySelectorAll<HTMLElement>(':scope > li > a')];
const ranks = () => rows().map((row) => Number(/^Hit (\d+)/.exec(row.textContent)?.[1]));
const chosen = () => rows().filter((row) => row.getAttribute('aria-current') === 'true');
const groupButton = () => screen.getByRole('button', { name: 'Group by origin' });
const more = (name: RegExp | string = /^Show 9 more hits/) => screen.getByRole('button', { name });
const settled = () => screen.findByText(/recorded origins? among/);

describe('the results by recorded origin', () => {
  it('are asked for: a search is listed by rank, and looks no origin up', async () => {
    const { memory, hits } = ferry();
    const client = serving(memory, () => page(hits));
    renderApp(client, '/search?q=ferry');
    await screen.findByRole('list', { name: 'Search results' });
    expect(rows()).toHaveLength(14);
    expect(groupButton()).toHaveAttribute('aria-pressed', 'false');
    expect(list()).not.toHaveTextContent(/Hit 1|Origin/);
    expect(asked(client, 'links')).toBe(0);
  });

  it('fold ten copies under the best ranked, beside every other source, and unfold again', async () => {
    const user = userEvent.setup();
    const { memory, hits } = ferry();
    const client = serving(memory, () => page(hits));
    const router = renderApp(client, '/search?q=ferry');
    await screen.findByRole('list', { name: 'Search results' });
    const before = rows().map((row) => row.textContent);
    await user.click(groupButton());
    await screen.findByText('4 recorded origins among 13 of them, 1 not fully known');
    expect(router.state.location.search).toBe('?q=ferry&group=origin');
    expect(ranks()).toEqual([1, 11, 12, 13, 14]);
    expect(within(list()).getAllByText(/^Origin:/)).toHaveLength(4);
    // The words found stay marked.
    expect(list().querySelectorAll('mark')).toHaveLength(5);
    expect(list()).toHaveTextContent(
      'Disagreement: survey (hit 11) contradicts 1 of these 10 hits: “The ferry cannot use the east quay”',
    );
    // What is not known is no "nothing recorded".
    expect(rows()[4]?.closest('li')).toHaveTextContent(
      'Origin not fully known: it cites something that is missing or not yours to open.',
    );
    expect(list()).not.toHaveTextContent('No origin recorded');
    // Its name is in the line itself, which may be read. Nothing under the row repeats it.
    const [row, ...under] = rows()[4]?.closest('li')?.children ?? [];
    expect(row).toHaveTextContent('src:[[closed-file]]');
    expect(under).toHaveLength(1);
    expect(under[0]).not.toHaveTextContent('closed-file');
    expect(under[0]?.querySelector('a, button')).toBeNull();

    await user.click(more());
    expect(ranks()).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14]);
    await user.click(more('Hide 9 more hits with this origin'));
    expect(ranks()).toEqual([1, 11, 12, 13, 14]);

    await user.click(groupButton());
    expect(rows().map((row) => row.textContent)).toEqual(before);
    expect(router.state.location.search).toBe('?q=ferry');
    // Nothing was searched for either change.
    expect(asked(client, 'search')).toBe(1);
  });

  it('go from a disagreement to the hit it is about, folded or not', async () => {
    const user = userEvent.setup();
    const { memory, hits } = ferry();
    renderApp(
      serving(memory, () => page(hits)),
      '/search?q=ferry&group=origin',
    );
    await settled();
    const survey = rows()[1]?.closest('li') as HTMLElement;
    expect(survey).toHaveTextContent('Disagreement: this hit contradicts copy-03');
    await user.click(within(survey).getByRole('button', { name: 'hit 3' }));
    expect(ranks()).toHaveLength(14);
    expect(rows()[2]).toHaveFocus();
    expect(chosen()).toEqual([rows()[2]]);
    // Folded away again, the selection stays in sight, on the hit that stands for it.
    await user.click(more('Hide 9 more hits with this origin'));
    expect(ranks()).toEqual([1, 11, 12, 13, 14]);
    expect(chosen()).toEqual([rows()[0]]);
  });

  it('are gone through by the arrow keys as listed, and Enter leaves the buttons alone', async () => {
    const user = userEvent.setup();
    const { memory, hits } = ferry();
    const router = renderApp(
      serving(memory, () => page(hits)),
      '/search?q=ferry&group=origin',
    );
    await settled();
    act(() => {
      rows()[0]?.focus();
    });
    await user.keyboard('{ArrowDown}');
    expect(rows()[1]).toHaveFocus();
    expect(ranks()[1]).toBe(11);
    await user.keyboard('{ArrowUp}{ArrowUp}');
    expect(rows()[4]).toHaveFocus();
    act(() => {
      more().focus();
    });
    expect(more()).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(ranks()).toHaveLength(14);
    expect(more(/^Hide/)).toHaveFocus();
    expect(router.state.location.pathname).toBe('/search');
    await user.keyboard('{ArrowDown}');
    expect(rows()[1]).toHaveFocus();
    expect(ranks()[1]).toBe(2);
    await user.keyboard('{Enter}');
    expect(router.state.location.pathname).toBe('/inspect');
    expect(router.state.location.search).toContain('note=copy-02.md');
  });

  it('hold only what the filters leave', async () => {
    const { memory, hits } = ferry();
    const left = hits.map((hit, i) =>
      i < 7 && hit.line ? { ...hit, line: { ...hit.line, provenance: 'hunch' as const } } : hit,
    );
    const client = serving(memory, () => page(left));
    renderApp(client, '/search?q=ferry&prov=stated&group=origin');
    await settled();
    expect(ranks()).toEqual([1, 4, 5, 6, 7]);
    expect(more('Show 2 more hits with this origin')).toBeInTheDocument();
    expect(asked(client, 'links')).toBe(7);
    // The copy it contradicts was filtered out, and is named without a rank.
    expect(rows()[1]?.closest('li')).toHaveTextContent('contradicts copy-03, not among these hits');
  });

  it('keep the selected copy in sight when they are grouped', async () => {
    const user = userEvent.setup();
    const { memory, hits } = ferry();
    renderApp(
      serving(memory, () => page(hits)),
      '/search?q=ferry',
    );
    await screen.findByRole('list', { name: 'Search results' });
    const fifth = rows()[4] as HTMLElement;
    act(() => {
      fifth.focus();
    });
    await user.click(groupButton());
    await settled();
    expect(ranks()).toHaveLength(14);
    expect(chosen()).toEqual([fifth]);
  });

  it('are restored by Back: the group unfolded, the result, and its focus', async () => {
    const user = userEvent.setup();
    const { memory, hits } = ferry();
    const client = serving(memory, () => page(hits));
    const router = renderApp(client, '/search?q=ferry&group=origin');
    await settled();
    await user.click(more());
    await user.click(rows()[6] as HTMLElement);
    expect(router.state.location.pathname).toBe('/inspect');
    // The links take their time: nothing is put back among results about to be folded.
    let release: () => void = () => undefined;
    const until = new Promise<void>((resolve) => {
      release = resolve;
    });
    client.state.links = () => until;
    await act(() => router.navigate(-1));
    await screen.findByText('Looking up their recorded origins…');
    expect(chosen()).toEqual([rows()[0]]);
    release();
    await settled();
    expect(router.state.location.search).toBe('?q=ferry&group=origin');
    expect(ranks()).toHaveLength(14);
    expect(chosen()).toEqual([rows()[6]]);
    await waitFor(() => {
      expect(rows()[6]).toHaveFocus();
    });

    // From a hit that stands for its group, the group comes back folded as it was left.
    await user.click(more(/^Hide/));
    await user.click(rows()[1] as HTMLElement);
    await act(() => router.navigate(-1));
    await settled();
    expect(ranks()).toEqual([1, 11, 12, 13, 14]);
    expect(chosen()).toEqual([rows()[1]]);
  });

  it('come back unfolded from another search too, which starts folded', async () => {
    const user = userEvent.setup();
    const { memory, hits } = ferry();
    const router = renderApp(
      serving(memory, () => page(hits)),
      '/search?q=ferry&group=origin',
    );
    await settled();
    await user.click(more());
    // Selected outside the group, so that the selection is not what keeps it unfolded.
    act(() => {
      rows()[12]?.focus();
    });
    await act(() => router.navigate('/search?q=quay&group=origin'));
    await settled();
    expect(ranks()).toEqual([1, 11, 12, 13, 14]);
    await act(() => router.navigate(-1));
    await settled();
    expect(router.state.location.search).toBe('?q=ferry&group=origin');
    expect(ranks()).toHaveLength(14);
    expect(chosen()).toEqual([rows()[12]]);
  });

  it('start folded in another search', async () => {
    const user = userEvent.setup();
    const { memory, hits } = ferry();
    const client = serving(memory, () => page(hits));
    renderApp(client, '/search?q=ferry&group=origin');
    await settled();
    await user.click(more());
    expect(ranks()).toHaveLength(14);
    await user.type(screen.getByRole('textbox', { name: /Search notes/ }), ' quay');
    await waitFor(() => {
      expect(asked(client, 'search')).toBeGreaterThan(1);
    });
    await settled();
    await waitFor(() => {
      expect(ranks()).toEqual([1, 11, 12, 13, 14]);
    });
  });

  it('take in what More brings, and look only that up', async () => {
    const user = userEvent.setup();
    const { memory, hits } = ferry();
    const client = serving(memory, ({ cursor }) =>
      cursor ? page(hits.slice(6)) : page(hits.slice(0, 6), 'c1'),
    );
    renderApp(client, '/search?q=ferry&group=origin');
    await screen.findByText('1 recorded origin among 6 of them');
    expect(ranks()).toEqual([1]);
    expect(asked(client, 'links')).toBe(6);
    await user.click(screen.getByRole('button', { name: 'More' }));
    await screen.findByText(/4 recorded origins/);
    expect(ranks()).toEqual([1, 11, 12, 13, 14]);
    expect(asked(client, 'links')).toBe(14);
  });

  it('come apart when the source they share can no longer be opened', async () => {
    const { memory, copies, hits } = ferry();
    const client = serving(memory, () => page(hits));
    renderApp(client, '/search?q=ferry&group=origin');
    await settled();
    act(() => {
      within(list()).getByRole('link', { name: 'harbour-minutes' }).focus();
    });
    memory.close('harbour-minutes');
    client.state.find = () => page(copies.map(memory.hit));
    let release: () => void = () => undefined;
    const until = new Promise<void>((resolve) => {
      release = resolve;
    });
    client.state.links = () => until;
    act(() => {
      publishMemoryChange('look');
    });
    await screen.findByText('Looking up their recorded origins…');
    // Until that is known, no record is named or quoted, and no row moves.
    expect(within(list()).queryByRole('link', { name: 'harbour-minutes' })).toBeNull();
    expect(list()).not.toHaveTextContent(/survey|too shallow|cannot use the east quay/);
    expect(ranks()).toEqual([1]);
    expect(rows()[0]?.closest('li')).toHaveTextContent('Origin not checked yet');
    expect(rows()[0]).toHaveFocus();
    release();
    await screen.findByText('0 recorded origins among 0 of them, 10 not fully known');
    expect(ranks()).toHaveLength(10);
    expect(within(list()).queryByRole('link', { name: 'harbour-minutes' })).toBeNull();
  });

  it('say when the records cannot be read, leave those hits alone, and ask again', async () => {
    const user = userEvent.setup();
    const { memory, hits } = ferry();
    const client = serving(memory, () => page(hits));
    client.state.links = () => Promise.reject(new ApiError(500, 'internal', 'The index broke.'));
    renderApp(client, '/search?q=ferry&group=origin');
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('The index broke.');
    expect(ranks()).toHaveLength(14);
    expect(rows()[0]?.closest('li')).toHaveTextContent('Origin not known');
    expect(list()).not.toHaveTextContent(/No origin recorded|Origin: /);
    client.state.links = undefined;
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    await screen.findByText(/4 recorded origins/);
    expect(screen.queryByRole('alert')).toBeNull();
    expect(ranks()).toEqual([1, 11, 12, 13, 14]);
    expect(asked(client, 'search')).toBe(1);
  });

  it('leave no failure of theirs over another search that finds nothing', async () => {
    const user = userEvent.setup();
    const { memory, hits } = ferry();
    const client = serving(memory, ({ query }) => page(query === 'ferry' ? hits : []));
    client.state.links = () => Promise.reject(new ApiError(500, 'internal', 'The index broke.'));
    renderApp(client, '/search?q=ferry&group=origin');
    await screen.findByRole('alert');
    await user.type(screen.getByRole('textbox', { name: /Search notes/ }), 'boat');
    await waitFor(() => {
      expect(screen.queryByRole('list', { name: 'Search results' })).toBeNull();
    });
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.queryByText(/^Some origins could not be read/)).toBeNull();
  });

  it('are looked up again at midnight, when a line on the way may end', async () => {
    vi.useFakeTimers({
      toFake: ['Date', 'setTimeout', 'clearTimeout'],
      now: new Date(2027, 0, 13, 23, 58),
      shouldAdvanceTime: true,
    });
    try {
      const memory = madeMemory(
        [
          { name: 'digest', text: 'East', cites: ['minutes'], until: '2027-01-14' },
          { name: 'a', text: 'The digest says east', cites: ['digest'] },
          { name: 'b', text: 'East', cites: ['minutes'] },
        ],
        ['minutes'],
      );
      const client = serving(memory, () => page([memory.hit('a'), memory.hit('b')]));
      renderApp(client, '/search?q=east&group=origin');
      await screen.findByText('1 recorded origin among 2 of them');
      expect(ranks()).toEqual([1]);
      act(() => {
        vi.advanceTimersByTime(3 * 60_000);
      });
      await screen.findByText('1 recorded origin among 1 of them, 1 not fully known');
      expect(ranks()).toEqual([1, 2]);
      expect(list()).toHaveTextContent('it cites a line that no longer holds');
      expect(asked(client, 'search')).toBe(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it('are listed by rank for a past day, and say why', async () => {
    const { memory, hits } = ferry();
    const client = serving(memory, () => page(hits));
    renderApp(client, '/search?q=ferry&as_of=2026-12-01&group=origin');
    await screen.findByRole('list', { name: 'Search results' });
    expect(screen.getByText(/^Not grouped for a past day/)).toBeInTheDocument();
    expect(rows()).toHaveLength(14);
    expect(asked(client, 'links')).toBe(0);
  });

  it('stay grouped while code is read, while a facet changes and while the query is typed', async () => {
    const user = userEvent.setup();
    const { memory, hits } = ferry();
    const router = renderApp(
      serving(memory, () => page([...hits, CODE])),
      '/search?q=ferry&group=origin',
    );
    await settled();
    expect(ranks()).toEqual([1, 11, 12, 13, 14, 15]);
    const search = () => new URLSearchParams(router.state.location.search);
    await user.click(rows()[5] as HTMLElement);
    await screen.findByRole('complementary', { name: 'Code reader' });
    expect(search().get('group')).toBe('origin');
    expect(search().get('file')).toBe('src/ferry.rs');
    // Turned off and on, the reader stays.
    await user.click(groupButton());
    expect(search().get('file')).toBe('src/ferry.rs');
    expect(search().get('group')).toBeNull();
    await user.click(groupButton());
    await user.click(screen.getByRole('button', { name: /close/i }));
    expect(search().get('file')).toBeNull();
    expect(search().get('group')).toBe('origin');
    await user.click(screen.getByRole('button', { name: 'commits' }));
    expect(search().get('scope')).toContain('commits');
    expect(search().get('group')).toBe('origin');
    await user.type(screen.getByRole('textbox', { name: /Search notes/ }), ' quay');
    await waitFor(() => {
      expect(search().get('q')).toBe('ferry quay');
    });
    expect(search().get('group')).toBe('origin');
  });
});
