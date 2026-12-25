import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import type { Hit, NoteLoc, ReadArgs, SearchResult } from '../api/generated';
import { ROUTES } from '../app/router';
import '../test/views';
import { SessionProvider } from '../app/session';
import { publishMemoryChange } from '../live/changes';
import { STATUS, fakeClient } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';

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

const CODE: Hit = {
  loc: { repo: 'payments', path: 'src/refund.rs', commit: '3c9d0e1f2a', lines: [40, 40] },
  scope: 'code',
  score: 0.8,
  text: ['pub fn check_window(days: u32) -> bool {'],
};

const FILE = { repo: 'payments', path: 'src/refund.rs', commit: '3c9d0e1f2a' };
const WINDOW_FN = 'pub fn check_window(days: u32) -> bool {\n    days <= 30\n}\n';
const WINDOW_OUTLINE = [
  { loc: { ...FILE, lines: [40, 42], symbol: 'check_window' }, kind: 'fn', name: 'check_window' },
];

/** Answers `read` by the lines asked for. */
function answerReads(client: ReturnType<typeof fakeClient>, answer: (args: ReadArgs) => unknown) {
  const call = client.call.bind(client);
  client.call = (tool, args, options) => {
    if (tool !== 'read') return call(tool, args, options);
    client.calls.push({ tool, args });
    return Promise.resolve(answer(args as ReadArgs) as never);
  };
  return client;
}

function result(hits: Hit[], extra: Partial<SearchResult> = {}): SearchResult {
  return { more: false, hits, vaults: ['eng', 'shared'], ...extra };
}

function renderApp(client: ReturnType<typeof fakeClient>, path: string) {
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

/**
 * Makes one navigation the moment the address holds `part`, before the page shows it.
 * `before` lists the other addresses it went through on the way.
 */
function onArrival(router: ReturnType<typeof renderApp>, part: string, go: () => Promise<void>) {
  const from = router.state.location;
  const move = { made: false, before: [] as string[] };
  const stop = router.subscribe(({ location }) => {
    // `go` tells its subscribers before it returns.
    if (move.made || location === from) return;
    if (!location.search.includes(part)) {
      move.before.push(location.search);
      return;
    }
    move.made = true;
    stop();
    void go();
  });
  return move;
}

describe('the Search view', () => {
  it('shows the empty state and focuses the field when q is empty', async () => {
    renderApp(fakeClient(), '/search');
    expect(await screen.findByRole('heading', { name: 'Search', level: 1 })).toBeInTheDocument();
    expect(screen.getByText('Search notes, code and history.')).toBeInTheDocument();
    const field = document.querySelector('[data-search-field]');
    expect(field).toBeInstanceOf(HTMLInputElement);
    await waitFor(() => {
      expect(field).toHaveFocus();
    });
  });

  it('focuses the field on / while Search is open', async () => {
    const user = userEvent.setup();
    renderApp(fakeClient(), '/search');
    const field = await screen.findByPlaceholderText('Search notes, code and history');
    await user.click(screen.getByRole('heading', { name: 'Search', level: 1 }));
    await user.keyboard('/');
    expect(field).toHaveFocus();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('searches from the URL, marks the query, and opens a note in the Inspector', async () => {
    const user = userEvent.setup();
    const client = fakeClient({ search: result([NOTE]) });
    const router = renderApp(client, '/search?q=refund');
    const results = await screen.findByRole('list', { name: 'Search results' });
    expect(within(results).getByRole('link', { name: /refund/i })).toBeInTheDocument();
    expect(within(results).getByText('stated')).toBeInTheDocument();
    expect(within(results).getByText(/human/)).toBeInTheDocument();
    expect(document.querySelector('mark')).toHaveTextContent('refund');
    // Exactly one search, for the query in the URL, with every argument. The frame makes
    // calls of its own (the Review badge reads GET /api/review), so the search is picked
    // out by its tool rather than its place in the list.
    expect(client.calls.filter((c) => c.tool === 'search')).toEqual([
      {
        tool: 'search',
        args: {
          query: 'refund',
          mode: 'words',
          scope: ['notes', 'code'],
          verbosity: 'detailed',
          limit: 20,
        },
      },
    ]);
    await user.click(within(results).getByRole('link', { name: /refund/i }));
    expect(router.state.location.pathname).toBe('/inspect');
    expect(router.state.location.search).toContain('note=refund.md');
    expect(router.state.location.search).toContain('vault=eng');
  });

  it('marks a line as superseded from the day its replacement starts, also past midnight', async () => {
    vi.useFakeTimers({
      toFake: ['Date', 'setTimeout', 'clearTimeout'],
      now: new Date(2027, 0, 13, 23, 58),
      shouldAdvanceTime: true,
    });
    try {
      const old: Hit = {
        ...NOTE,
        line: {
          ...(NOTE.line as NonNullable<Hit['line']>),
          valid: { from: '2026-12-25', to: '2027-01-14' },
        },
        superseded_by: [{ ...(NOTE.loc as NoteLoc), line_id: 'bbbbbbbbbbbb' }],
      };
      const client = fakeClient({ search: result([old]) });
      // The filter goes by what is recorded, so it lists the line before that day too.
      renderApp(client, '/search?q=refund&superseded=1');
      const list = await screen.findByRole('list', { name: 'Search results' });
      expect(within(list).queryByText('superseded')).toBeNull();
      expect(within(list).getByText('Will be replaced from 2027-01-14')).toBeInTheDocument();
      const searches = client.calls.filter((c) => c.tool === 'search').length;
      act(() => {
        vi.advanceTimersByTime(3 * 60_000);
      });
      expect(within(list).getByText('superseded')).toBeInTheDocument();
      expect(within(list).queryByText(/Will be replaced/)).toBeNull();
      expect(client.calls.filter((c) => c.tool === 'search')).toHaveLength(searches);
    } finally {
      vi.useRealTimers();
    }
  });

  it('marks a line for the day searched, and for no day when that is a commit', async () => {
    const old: Hit = {
      ...NOTE,
      line: {
        ...(NOTE.line as NonNullable<Hit['line']>),
        valid: { from: '2026-10-01', to: '2026-10-20' },
      },
      superseded_by: [{ ...(NOTE.loc as NoteLoc), line_id: 'bbbbbbbbbbbb' }],
    };
    for (const [asOf, marked] of [
      ['2026-10-19', false],
      ['2026-10-20', true],
      ['3c9d0e1f2a', true],
    ] as const) {
      renderApp(fakeClient({ search: result([old]) }), `/search?q=refund&as_of=${asOf}`);
      const list = await screen.findByRole('list', { name: 'Search results' });
      expect(within(list).queryAllByText('superseded')).toHaveLength(marked ? 1 : 0);
      // What came after the day searched is not told there.
      expect(within(list).queryByText(/Will be replaced/)).toBeNull();
      cleanup();
    }
  });

  it('asks to wait calmly on a 429, and searches again once Retry-After has passed', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
      const client = fakeClient();
      let searches = 0;
      client.call = (tool, args) => {
        client.calls.push({ tool, args });
        if (tool !== 'search') return Promise.reject(new Error(`no answer for ${tool}`));
        searches += 1;
        if (searches === 1) {
          return Promise.reject(
            new ApiError(429, 'refused', 'Too many searches.', undefined, undefined, 2),
          );
        }
        return Promise.resolve(result([NOTE]) as never);
      };
      renderApp(client, '/search?q=refund');
      const alert = await screen.findByRole('alert');
      expect(alert).toHaveTextContent('The server asked to slow down');
      expect(alert).toHaveTextContent('Too many searches.');
      expect(alert.closest('.border-danger')).toBeNull();
      const retry = within(alert).getByRole('button', { name: 'Try again' });
      expect(retry).toHaveAttribute('aria-disabled', 'true');
      await user.click(retry);
      expect(searches).toBe(1);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2000);
      });
      expect(retry).not.toHaveAttribute('aria-disabled');
      await user.click(retry);
      expect(await screen.findByRole('list', { name: 'Search results' })).toBeInTheDocument();
      expect(searches).toBe(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it('writes facet chips into the URL and filters stated lines in the view', async () => {
    const user = userEvent.setup();
    const inferred: Hit = {
      ...NOTE,
      loc: { ...NOTE.loc, line_id: 'bbbbbbbbbbbb' },
      ...(NOTE.line ? { line: { ...NOTE.line, provenance: 'inferred' as const } } : {}),
    };
    const client = fakeClient({ search: result([NOTE, inferred]) });
    const router = renderApp(client, '/search?q=refund');
    await screen.findByRole('list', { name: 'Search results' });
    await user.click(screen.getByRole('button', { name: 'stated' }));
    await waitFor(() => {
      expect(router.state.location.search).toContain('prov=stated');
    });
    expect(await screen.findByText(/Filtered in this view from/)).toBeInTheDocument();
  });

  it('parses facet tokens typed in the field into the URL', async () => {
    const user = userEvent.setup();
    const client = fakeClient({ search: result([NOTE]) });
    const router = renderApp(client, '/search');
    const field = await screen.findByPlaceholderText('Search notes, code and history');
    await user.type(field, 'refund vault:eng prov:stated');
    await waitFor(() => {
      expect(router.state.location.search).toContain('q=refund');
      expect(router.state.location.search).toContain('vault=eng');
      expect(router.state.location.search).toContain('prov=stated');
    });
  });

  it('moves the hit cursor with arrows and opens with Enter', async () => {
    const user = userEvent.setup();
    const second: Hit = {
      ...NOTE,
      loc: { ...NOTE.loc, note: 'payments.md', line_id: 'cccccccccccc' },
      text: ['Payments go through refunds'],
    };
    const client = fakeClient({ search: result([NOTE, second]) });
    const router = renderApp(client, '/search?q=refund');
    const field = await screen.findByPlaceholderText('Search notes, code and history');
    await screen.findByRole('list', { name: 'Search results' });
    field.focus();
    await user.keyboard('{ArrowDown}');
    await user.keyboard('{Enter}');
    expect(router.state.location.pathname).toBe('/inspect');
    expect(router.state.location.search).toContain('payments.md');
  });

  it('shows banners for skipped, unindexed, partial, cut and partial match', async () => {
    const client = fakeClient({
      search: result([NOTE], {
        skipped: [{ scope: 'code', filter: 'prov' }],
        unindexed: { notes: true, repos: ['payments'] },
        partial: [{ repo: 'payments' }],
        cut: true,
        match: 'partial',
      }),
    });
    renderApp(client, '/search?q=refund');
    expect(await screen.findByText('Skipped code: prov')).toBeInTheDocument();
    expect(screen.getByText('Notes are not indexed yet.')).toBeInTheDocument();
    expect(screen.getByText('Unindexed repositories: payments')).toBeInTheDocument();
    expect(screen.getByText('Partial scan of payments')).toBeInTheDocument();
    expect(screen.getByText('The answer was cut to the size cap.')).toBeInTheDocument();
    expect(screen.getByText('Partial match: not every word was found.')).toBeInTheDocument();
  });

  it('says when there are no hits, and names the vaults searched', async () => {
    renderApp(fakeClient({ search: result([]) }), '/search?q=zzzz');
    expect(await screen.findByText('No hits for zzzz.')).toBeInTheDocument();
    expect(screen.getByText(/Searched eng, shared/)).toBeInTheDocument();
  });

  it('shows the server error and retries', async () => {
    const user = userEvent.setup();
    const client = fakeClient();
    renderApp(client, '/search?q=refund');
    expect(await screen.findByRole('alert')).toHaveTextContent('no answer for search');
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(client.calls.filter((call) => call.tool === 'search').length).toBeGreaterThan(1);
  });

  it('names a repository on this disk by its folder, apart from another of that name', async () => {
    const user = userEvent.setup();
    const local = 'localhost/home/ada/work/refunds';
    const other = 'localhost/home/ada/archive/refunds';
    const loc = { repo: local, path: 'src/refund.rs', commit: '3c9d0e1f2a' };
    const client = fakeClient({
      search: result([{ ...CODE, loc }, CODE], {
        unindexed: { repos: [other] },
        // A vault can be called what a folder is.
        partial: [{ repo: local }, { vault: 'work/refunds' }],
      }),
      status: {
        ...STATUS,
        repos: [local, other].map((repo) => ({ repo, ref: 'main', lag_seconds: 0 })),
      },
      read: { loc, text: 'pub fn check_window', truncated: false, cited_by: [] },
    });
    renderApp(client, '/search?q=window&scope=code');
    const list = await screen.findByRole('list', { name: 'Search results' });
    const [hit, remote] = within(list).getAllByRole('link');
    if (!hit || !remote) throw new Error('two hits expected');
    expect(await within(hit).findByText('work/refunds')).toHaveAttribute('title', local);
    expect(within(remote).getByText('payments')).toBeVisible();
    expect(screen.getByText('Unindexed repositories: archive/refunds')).toHaveAttribute(
      'title',
      other,
    );
    const partial = screen.getAllByText('Partial scan of work/refunds');
    expect(partial.map((line) => line.getAttribute('title'))).toEqual([local, null]);
    await user.click(hit);
    const pane = await screen.findByRole('complementary', { name: 'Code reader' });
    expect(within(pane).getByText('work/refunds')).toHaveAttribute('title', local);
    expect(screen.queryByText(/home\/ada/)).toBeNull();
  });

  it('tells apart those it shows when the index does not say what else there is', async () => {
    const hits = ['work', 'archive'].map((folder) => ({
      ...CODE,
      loc: { repo: `localhost/ada/${folder}/refunds`, path: 'src/refund.rs', commit: '3c9d0e1f2a' },
    }));
    const client = fakeClient({ search: result(hits) });
    renderApp(client, '/search?q=window&scope=code');
    expect(await screen.findByText('work/refunds')).toBeVisible();
    expect(screen.getByText('archive/refunds')).toBeVisible();
    // Asked, and refused.
    expect(client.calls.filter((c) => c.tool === 'status')).toHaveLength(1);
  });

  it('asks for no other repository when none it names is on this disk', async () => {
    const client = fakeClient({ search: result([CODE]) });
    renderApp(client, '/search?q=window&scope=code');
    expect(await screen.findByText('payments')).toBeVisible();
    expect(client.calls.some((c) => c.tool === 'status')).toBe(false);
  });

  it('opens a code hit at the definition it is in, with the match marked', async () => {
    const user = userEvent.setup();
    const match: Hit = {
      ...CODE,
      loc: { ...FILE, lines: [41, 41], symbol: 'check_window' },
      text: ['    days <= 30'],
    };
    const client = answerReads(fakeClient({ search: result([match]) }), ({ lines }) =>
      lines?.[0] === 41
        ? {
            loc: match.loc,
            text: '    days <= 30\n',
            truncated: false,
            outline: WINDOW_OUTLINE,
            cited_by: [],
          }
        : {
            loc: { ...FILE, lines: [40, 42] },
            text: WINDOW_FN,
            truncated: false,
            outline: WINDOW_OUTLINE,
            cited_by: [NOTE.loc],
          },
    );
    renderApp(client, '/search?q=days&scope=code');
    await user.click(await screen.findByRole('link', { name: /src\/refund.rs/i }));
    const pane = await screen.findByRole('complementary', { name: 'Code reader' });
    expect(await within(pane).findByText(/check_window\(/)).toBeInTheDocument();
    expect(pane.querySelector('pre')?.textContent).toBe(
      '  40  pub fn check_window(days: u32) -> bool {\n  41      days <= 30\n  42  }',
    );
    expect([...pane.querySelectorAll('mark')].map((mark) => mark.textContent)).toEqual([
      '  41      days <= 30',
    ]);
    expect(pane).toHaveTextContent('Lines 40–42, all of check_window. The match is on line 41.');
    // The notes are those of the lines shown, not of the match alone.
    expect(pane).toHaveTextContent('Notes that cite any of lines 40–42, or the whole file.');
    expect(within(pane).getByRole('link', { name: /refund.md/ })).toBeInTheDocument();
    expect(within(pane).queryByText('This span has no citing notes.')).not.toBeInTheDocument();
    expect(within(pane).getByRole('link', { name: 'Show on the Atlas' })).toHaveAttribute(
      'href',
      '/atlas?repo=payments&path=src%2Frefund.rs&symbol=check_window',
    );
    const asked = {
      repo: 'payments',
      path: 'src/refund.rs',
      as_of: '3c9d0e1f2a',
      verbosity: 'detailed',
    };
    expect(client.calls.filter((call) => call.tool === 'read').map((call) => call.args)).toEqual([
      { ...asked, lines: [41, 41] },
      { ...asked, lines: [40, 42] },
    ]);
  });

  it('shows the lines near a code hit that is in no definition', async () => {
    const user = userEvent.setup();
    const match: Hit = { ...CODE, loc: { ...FILE, lines: [2, 2] }, text: ['use crate::days;'] };
    // The file ends before the last line asked for.
    const client = answerReads(fakeClient({ search: result([match]) }), ({ lines }) => ({
      loc: lines?.[0] === 2 ? match.loc : { ...FILE, lines: [1, 3] },
      text: lines?.[0] === 2 ? 'use crate::days;\n' : '//! Refunds.\nuse crate::days;\n\n',
      truncated: false,
      outline: [],
      cited_by: [],
    }));
    renderApp(client, '/search?q=days&scope=code');
    await user.click(await screen.findByRole('link', { name: /src\/refund.rs/i }));
    const pane = await screen.findByRole('complementary', { name: 'Code reader' });
    expect(await within(pane).findByText(/Refunds/)).toBeInTheDocument();
    expect(pane.querySelector('pre')?.textContent).toBe(
      '   1  //! Refunds.\n   2  use crate::days;\n   3  ',
    );
    expect(pane).toHaveTextContent('Lines 1–3 of the file. The match is on line 2.');
    expect(within(pane).getByText('This span has no citing notes.')).toBeInTheDocument();
    expect(client.calls.at(-1)?.args).toMatchObject({ lines: [1, 12] });
  });

  it('keeps to the matching line when what is around it is over the size limit', async () => {
    const user = userEvent.setup();
    const client = answerReads(fakeClient({ search: result([CODE]) }), ({ lines }) =>
      lines?.[0] === 40
        ? { loc: CODE.loc, text: 'let found = 1;\n', truncated: false, outline: [], cited_by: [] }
        : { loc: { ...FILE, lines: [30, 50] }, text: 'let huge = "', truncated: false, cut: true },
    );
    renderApp(client, '/search?q=window&scope=code');
    await user.click(await screen.findByRole('link', { name: /src\/refund.rs/i }));
    const pane = await screen.findByRole('complementary', { name: 'Code reader' });
    expect(await within(pane).findByText(/over the server’s size limit/)).toBeInTheDocument();
    expect(pane.querySelector('pre')?.textContent).toBe('  40  let found = 1;');
    expect(pane).toHaveTextContent('The match alone, line 40. The lines around it are over');
    expect(pane).toHaveTextContent('Notes that cite line 40, or the whole file.');
  });

  it('says so when the matching line is itself over the size limit', async () => {
    const user = userEvent.setup();
    const client = answerReads(fakeClient({ search: result([CODE]) }), () => ({
      loc: CODE.loc,
      text: 'let huge = "',
      truncated: false,
      outline: [],
      cited_by: [],
      cut: true,
    }));
    renderApp(client, '/search?q=window&scope=code');
    await user.click(await screen.findByRole('link', { name: /src\/refund.rs/i }));
    const pane = await screen.findByRole('complementary', { name: 'Code reader' });
    expect(await within(pane).findByText(/only a part of it is shown/)).toBeInTheDocument();
    expect(pane.querySelector('pre')?.textContent).toBe('  40  let huge = "');
    // What is around it would be shortened as well.
    expect(client.calls.filter((call) => call.tool === 'read')).toHaveLength(1);
  });

  it('waits for the lines around a match, and keeps to the match if they cannot be read', async () => {
    const user = userEvent.setup();
    let fail!: (error: ApiError) => void;
    let around: Promise<unknown> = new Promise((_, reject) => {
      fail = reject;
    });
    const client = answerReads(fakeClient({ search: result([CODE]) }), ({ lines }) =>
      lines?.[1] === 40
        ? {
            loc: CODE.loc,
            text: 'pub fn check_window(days: u32) -> bool {\n',
            truncated: false,
            outline: WINDOW_OUTLINE,
            cited_by: [],
          }
        : around,
    );
    renderApp(client, '/search?q=window&scope=code');
    await user.click(await screen.findByRole('link', { name: /src\/refund.rs/i }));
    const pane = await screen.findByRole('complementary', { name: 'Code reader' });
    await waitFor(() => {
      expect(client.calls.filter((call) => call.tool === 'read')).toHaveLength(2);
    });
    expect(within(pane).getByText('Reading the span')).toBeInTheDocument();
    expect(within(pane).queryByText('Cited by')).not.toBeInTheDocument();

    act(() => {
      fail(new ApiError(500, 'internal', 'the mirror is busy'));
    });
    expect(await within(pane).findByRole('alert')).toHaveTextContent('the mirror is busy');
    expect(within(pane).queryByText('Reading the span')).not.toBeInTheDocument();
    expect(pane).toHaveTextContent('The match alone, line 40. The lines around it could not be');
    expect(pane.querySelector('pre')?.textContent).toBe(
      '  40  pub fn check_window(days: u32) -> bool {',
    );
    around = Promise.resolve({
      loc: { ...FILE, lines: [40, 42] },
      text: WINDOW_FN,
      truncated: false,
      cited_by: [],
    });
    await user.click(within(pane).getByRole('button', { name: 'Try again' }));
    expect(await within(pane).findByText(/days <= 30/)).toBeInTheDocument();
    expect(pane).toHaveTextContent('Lines 40–42, all of check_window.');
    expect(within(pane).queryByRole('alert')).not.toBeInTheDocument();
  });

  it('shows only the failure when the match itself cannot be read', async () => {
    const user = userEvent.setup();
    const client = answerReads(fakeClient({ search: result([CODE]) }), () =>
      Promise.reject(new ApiError(500, 'internal', 'the mirror is busy')),
    );
    renderApp(client, '/search?q=window&scope=code');
    await user.click(await screen.findByRole('link', { name: /src\/refund.rs/i }));
    const pane = await screen.findByRole('complementary', { name: 'Code reader' });
    expect(await within(pane).findByRole('alert')).toHaveTextContent('the mirror is busy');
    expect(within(pane).queryByText('Reading the span')).not.toBeInTheDocument();
    expect(pane.querySelector('pre')).toBeNull();
    expect(client.calls.filter((call) => call.tool === 'read')).toHaveLength(1);
  });

  it('returns to the diff hit when the same commit also matched by message', async () => {
    const user = userEvent.setup();
    const loc = { repo: 'payments', commit: '3c9d0e1f2a' };
    const client = fakeClient({
      search: result([
        { loc, scope: 'commits', score: 1, text: ['Check the refund window'] },
        { loc, scope: 'diffs', score: 1, text: ['+fn check_window() {}'] },
      ]),
      read: { loc, text: '+fn check_window() {}', truncated: false },
    });
    renderApp(client, '/search?q=window&scope=commits,diffs');
    const diff = await screen.findByRole('link', { name: /check_window/ });
    await user.click(diff);
    const pane = screen.getByRole('complementary', { name: 'Code reader' });
    await user.click(within(pane).getByRole('button', { name: 'Close' }));
    expect(diff).toHaveFocus();
  });

  it('returns to the search field when Back removes the focused reader', async () => {
    const user = userEvent.setup();
    const client = fakeClient({
      search: result([CODE]),
      read: { loc: CODE.loc, text: 'pub fn check_window', truncated: false },
    });
    const router = renderApp(client, '/search?q=refund');
    const field = await screen.findByPlaceholderText('Search notes, code and history');
    await act(() => router.navigate('/search?q=window'));
    await user.click(await screen.findByRole('link', { name: /check_window/ }));
    expect(screen.getByRole('complementary', { name: 'Code reader' })).toHaveFocus();
    await act(() => router.navigate(-1));
    expect(field).toHaveValue('refund');
    expect(field).toHaveFocus();
  });

  it.each(['src/order.rs', 'src/refund.rs'])(
    'clears the previous code and citations while another hit in %s loads',
    async (path) => {
      const user = userEvent.setup();
      const next: Hit = {
        ...CODE,
        loc: { repo: 'payments', path, commit: '3c9d0e1f2a', lines: [4, 4] },
        text: ['const WINDOW_DAYS: u32 = 30;'],
      };
      const answers = {
        search: result([CODE, next]),
        read: Promise.resolve({
          loc: CODE.loc,
          text: 'pub fn check_window(days: u32) -> bool {\n    days <= 30\n}\n',
          truncated: false,
          cited_by: [NOTE.loc],
        }),
      };
      renderApp(fakeClient(answers), '/search?q=window&scope=code');
      await user.click(await screen.findByRole('link', { name: /check_window/ }));
      const reader = () => within(screen.getByRole('complementary', { name: 'Code reader' }));
      expect(await reader().findByText(/check_window/)).toBeInTheDocument();
      expect(reader().getByRole('link', { name: /refund.md/ })).toBeInTheDocument();

      answers.read = new Promise(() => undefined);
      await user.click(screen.getByRole('link', { name: /WINDOW_DAYS/ }));
      expect(reader().getByRole('heading', { name: path })).toBeInTheDocument();
      expect(reader().queryByText(/check_window/)).not.toBeInTheDocument();
      expect(reader().queryByRole('link', { name: /refund.md/ })).not.toBeInTheDocument();
    },
  );

  it('keeps the typed field while the page writes the URL', async () => {
    const user = userEvent.setup();
    const client = fakeClient({ search: result([NOTE]) });
    const router = renderApp(client, '/search');
    const field = await screen.findByPlaceholderText('Search notes, code and history');
    await user.type(field, 'vault:eng ');
    await waitFor(() => {
      expect(router.state.location.search).toContain('vault=eng');
    });
    expect(field).toHaveValue('vault:eng ');
    await user.type(field, 'refund');
    await waitFor(() => {
      expect(router.state.location.search).toContain('q=refund');
    });
    expect(field).toHaveValue('vault:eng refund');
  });

  it('keeps a partial author id typed in the advanced fields', async () => {
    const user = userEvent.setup();
    const client = fakeClient({ search: result([NOTE]) });
    const router = renderApp(client, '/search?q=refund');
    await screen.findByRole('list', { name: 'Search results' });
    await user.click(screen.getByText('Author, path, category and dates'));
    const author = screen.getByLabelText('Author id');
    await user.type(author, 'abcd');
    await waitFor(() => {
      expect(router.state.location.search).toContain('author=abcd');
    });
    await new Promise((resolve) => {
      window.setTimeout(resolve, 200);
    });
    expect(author).toHaveValue('abcd');
    expect(router.state.location.search).toContain('author=abcd');
  });

  it('opens the focused hit on Enter', async () => {
    const user = userEvent.setup();
    const second: Hit = {
      ...NOTE,
      loc: { ...NOTE.loc, note: 'payments.md', line_id: 'cccccccccccc' },
      text: ['Payments go through refunds'],
    };
    const client = fakeClient({ search: result([NOTE, second]) });
    const router = renderApp(client, '/search?q=refund');
    const results = await screen.findByRole('list', { name: 'Search results' });
    const links = within(results).getAllByRole('link');
    links[1]?.focus();
    await user.keyboard('{Enter}');
    expect(router.state.location.pathname).toBe('/inspect');
    expect(router.state.location.search).toContain('payments.md');
  });

  it('restores the field when Back returns to an earlier query', async () => {
    const user = userEvent.setup();
    const client = fakeClient({ search: result([NOTE]) });
    const router = renderApp(client, '/search');
    const field = await screen.findByPlaceholderText('Search notes, code and history');
    await user.type(field, 'alpha');
    await waitFor(() => {
      expect(router.state.location.search).toContain('q=alpha');
    });
    await router.navigate('/search?q=beta');
    await waitFor(() => {
      expect(field).toHaveValue('beta');
    });
    await router.navigate(-1);
    await waitFor(() => {
      expect(field).toHaveValue('alpha');
    });
    await new Promise((resolve) => {
      window.setTimeout(resolve, 200);
    });
    expect(router.state.location.search).toContain('q=alpha');
    expect(field).toHaveValue('alpha');
  });

  it.each([
    ['another query, then Back', '/search', '/search?q=beta', true],
    ['the query shown before it', '/search?q=beta', '/search?q=beta', false],
  ])(
    'shows the address in the field when the page moves on before its own write is shown: %s',
    async (_, start, next, back) => {
      const router = renderApp(fakeClient({ search: result([NOTE]) }), start);
      const field = await screen.findByPlaceholderText('Search notes, code and history');
      // In one go with the page's own write of the address, so that it is never rendered.
      const move = onArrival(router, 'q=alpha', () => router.navigate(next));
      // In one change, so that the page writes the address once however slow the machine.
      fireEvent.change(field, { target: { value: 'alpha' } });
      await waitFor(() => {
        expect(move).toEqual({ made: true, before: [] });
      });
      await waitFor(() => {
        expect(field).toHaveValue('beta');
      });
      if (back) await act(() => router.navigate(-1));
      const shown = back ? 'alpha' : 'beta';
      expect(field).toHaveValue(shown);
      // Nor does the field's write put the other query back.
      await new Promise((resolve) => {
        window.setTimeout(resolve, 200);
      });
      expect(router.state.location.search).toContain(`q=${shown}`);
      expect(field).toHaveValue(shown);
    },
  );

  it('restores the field on a Back that leads to the address its unshown write had', async () => {
    const router = renderApp(fakeClient({ search: result([NOTE]) }), '/search?q=alpha&vault=eng');
    const field = await screen.findByPlaceholderText('Search notes, code and history');
    const written = (field as HTMLInputElement).value;
    expect(written).toBe('alpha vault:eng');
    await act(() => router.navigate('/search?q=beta'));
    expect(field).toHaveValue('beta');
    const move = onArrival(router, 'q=alpha', () => router.navigate(-1));
    // The same query as the entry before, in other words than the page's.
    fireEvent.change(field, { target: { value: 'vault:eng alpha' } });
    await waitFor(() => {
      expect(move).toEqual({ made: true, before: [] });
    });
    await waitFor(() => {
      expect(field).toHaveValue(written);
    });
  });

  it('starts at the first hit again on a Back to another entry with the same address', async () => {
    const user = userEvent.setup();
    const second: Hit = {
      ...NOTE,
      loc: { ...NOTE.loc, note: 'payments.md', line_id: 'cccccccccccc' },
      text: ['Payments go through refunds'],
    };
    const client = fakeClient({ search: result([NOTE, second]) });
    const router = renderApp(client, '/search?q=beta');
    const field = await screen.findByPlaceholderText('Search notes, code and history');
    await act(() => router.navigate('/search?q=beta'));
    await screen.findByRole('list', { name: 'Search results' });
    const current = () =>
      within(screen.getByRole('list', { name: 'Search results' }))
        .getAllByRole('link')
        .map((link) => link.getAttribute('aria-current'));
    field.focus();
    await user.keyboard('{ArrowDown}');
    expect(current()).toEqual([null, 'true']);
    const move = onArrival(router, 'q=alpha', () => router.navigate(-1));
    fireEvent.change(field, { target: { value: 'alpha' } });
    await waitFor(() => {
      expect(move).toEqual({ made: true, before: [] });
    });
    await waitFor(() => {
      expect(field).toHaveValue('beta');
    });
    // The entry gone back to reads its own results.
    await screen.findByRole('list', { name: 'Search results' });
    expect(current()).toEqual(['true', null]);
    await user.keyboard('{Enter}');
    expect(router.state.location.pathname).toBe('/inspect');
    expect(router.state.location.search).toContain('refund.md');
  });

  it('does not open a stale hit while the next query is still loading', async () => {
    const user = userEvent.setup();
    const client = fakeClient({ search: result([NOTE]) });
    const inner = client.call.bind(client);
    let hold = false;
    client.call = (tool, args) => {
      if (tool === 'search' && hold) {
        return new Promise(() => undefined);
      }
      return inner(tool, args);
    };
    const router = renderApp(client, '/search?q=refund');
    const field = await screen.findByPlaceholderText('Search notes, code and history');
    await screen.findByRole('list', { name: 'Search results' });
    hold = true;
    await user.clear(field);
    await user.type(field, 'window');
    field.focus();
    await user.keyboard('{Enter}');
    expect(router.state.location.pathname).toBe('/search');
  });

  it('keeps a banner from an earlier page after the next page arrives', async () => {
    const client = fakeClient();
    client.call = (tool, args) => {
      client.calls.push({ tool, args });
      if (tool !== 'search') return Promise.reject(new Error(`no answer for ${tool}`));
      const cursor = (args as { cursor?: string }).cursor;
      if (!cursor) {
        return Promise.resolve(
          result([NOTE], {
            more: true,
            cursor: 'page-2',
            skipped: [{ scope: 'code', filter: 'prov' }],
          }) as never,
        );
      }
      return Promise.resolve(
        result([{ ...NOTE, loc: { ...NOTE.loc, line_id: 'bbbbbbbbbbbb' } }], {
          skipped: [{ scope: 'code', filter: 'prov' }],
        }) as never,
      );
    };
    renderApp(client, '/search?q=refund&prov=stated');
    expect(await screen.findByText('Skipped code: prov')).toBeInTheDocument();
    await waitFor(() => {
      expect(client.calls.filter((call) => call.tool === 'search').length).toBeGreaterThan(1);
    });
    expect(screen.getAllByText('Skipped code: prov')).toHaveLength(1);
  });

  it('fetches another filtered batch when More is pressed', async () => {
    const user = userEvent.setup();
    const inferred: Hit = {
      ...NOTE,
      loc: { ...NOTE.loc, line_id: 'bbbbbbbbbbbb' },
      ...(NOTE.line ? { line: { ...NOTE.line, provenance: 'inferred' as const } } : {}),
    };
    const client = fakeClient();
    let pages = 0;
    client.call = (tool, args) => {
      client.calls.push({ tool, args });
      if (tool !== 'search') return Promise.reject(new Error(`no answer for ${tool}`));
      pages += 1;
      return Promise.resolve(
        result(pages <= 5 ? [inferred] : [NOTE], {
          more: true,
          cursor: `page-${String(pages + 1)}`,
        }) as never,
      );
    };
    renderApp(client, '/search?q=refund&prov=stated');
    const more = await screen.findByRole('button', { name: 'More' });
    const before = client.calls.filter((call) => call.tool === 'search').length;
    expect(before).toBe(5);
    await user.click(more);
    await waitFor(() => {
      expect(client.calls.filter((call) => call.tool === 'search').length).toBeGreaterThan(
        before + 1,
      );
    });
  });

  it('keeps typed text when a chip is clicked before the debounce', async () => {
    const user = userEvent.setup();
    const client = fakeClient({ search: result([NOTE]) });
    const router = renderApp(client, '/search');
    const field = await screen.findByPlaceholderText('Search notes, code and history');
    await user.type(field, 'refund');
    await user.click(screen.getByRole('button', { name: 'drift' }));
    await waitFor(() => {
      expect(router.state.location.search).toContain('q=refund');
      expect(router.state.location.search).toContain('drift=1');
    });
    expect(field).toHaveValue('refund is:drifted');
  });

  it('does not send a Search ref as the Inspector as_of', async () => {
    const user = userEvent.setup();
    const client = fakeClient({ search: result([NOTE]) });
    const router = renderApp(client, '/search?q=refund&as_of=main');
    const results = await screen.findByRole('list', { name: 'Search results' });
    await user.click(within(results).getByRole('link', { name: /refund/i }));
    expect(router.state.location.pathname).toBe('/inspect');
    expect(router.state.location.search).not.toContain('as_of=');
  });

  it('restarts once when a later page cursor expires', async () => {
    const user = userEvent.setup();
    const client = fakeClient();
    let expired = false;
    client.call = (tool, args) => {
      client.calls.push({ tool, args });
      if (tool !== 'search') return Promise.reject(new Error(`no answer for ${tool}`));
      const cursor = (args as { cursor?: string }).cursor;
      if (cursor && !expired) {
        expired = true;
        return Promise.reject(new ApiError(410, 'cursor_expired', 'the cursor expired'));
      }
      return Promise.resolve(
        result([NOTE], {
          more: !cursor && !expired,
          ...(cursor || expired ? {} : { cursor: 'page-2' }),
        }) as never,
      );
    };
    renderApp(client, '/search?q=refund');
    await screen.findByRole('list', { name: 'Search results' });
    await user.click(await screen.findByRole('button', { name: 'More' }));
    expect(
      await screen.findByText('The listing restarted from the first page.'),
    ).toBeInTheDocument();
    expect(screen.getByRole('list', { name: 'Search results' })).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('shows the error when the listing expires a second time', async () => {
    const user = userEvent.setup();
    const client = fakeClient();
    let firstPages = 0;
    client.call = (tool, args) => {
      client.calls.push({ tool, args });
      if (tool !== 'search') return Promise.reject(new Error(`no answer for ${tool}`));
      const cursor = (args as { cursor?: string }).cursor;
      if (cursor) {
        return Promise.reject(new ApiError(410, 'cursor_expired', 'the cursor expired'));
      }
      firstPages += 1;
      if (firstPages === 1) {
        return Promise.resolve(result([NOTE], { more: true, cursor: 'page-2' }) as never);
      }
      return Promise.reject(new ApiError(410, 'cursor_expired', 'the cursor expired'));
    };
    renderApp(client, '/search?q=refund');
    await screen.findByRole('list', { name: 'Search results' });
    await user.click(await screen.findByRole('button', { name: 'More' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('cursor_expired');
  });

  it('writes the category facet into the URL', async () => {
    const user = userEvent.setup();
    const client = fakeClient({ search: result([NOTE]) });
    const router = renderApp(client, '/search?q=refund&scope=notes');
    await screen.findByRole('list', { name: 'Search results' });
    await user.click(screen.getByText('Author, path, category and dates'));
    await user.type(screen.getByLabelText('Category'), 'decision,fact');
    await waitFor(() => {
      expect(router.state.location.search).toContain('cat=decision%2Cfact');
    });
    expect(screen.getByLabelText('Category')).toHaveValue('decision,fact');
  });
});

describe('results left open while the memory is written to elsewhere', () => {
  const NEWER = 'f'.repeat(64);
  const LATER: Hit = {
    ...NOTE,
    loc: { ...NOTE.loc, line_id: 'bbbbbbbbbbbb' },
    text: ['The refund window becomes 45 days'],
    ...(NOTE.line
      ? { line: { ...NOTE.line, loc: { ...NOTE.line.loc, line_id: 'bbbbbbbbbbbb' } } }
      : {}),
  };
  /** A reading follows a change within a second and a quarter (live/changes.ts). */
  const SOON = { timeout: 3000 };

  /** Counts each time the page says it is searching. */
  function watchSearching() {
    const seen = vi.fn();
    const observer = new MutationObserver(() => {
      if (screen.queryByText('Searching')) seen();
    });
    observer.observe(document.body, { childList: true, subtree: true });
    return { seen, stop: () => observer.disconnect() };
  }

  it('shows the new hit without a searching state, and leaves the field and its focus alone', async () => {
    const answers: Record<string, unknown> = { search: result([NOTE]) };
    const client = fakeClient(answers);
    renderApp(client, '/search?q=refund');
    const results = await screen.findByRole('list', { name: 'Search results' });
    expect(within(results).getAllByRole('link', { name: /refund/i })).toHaveLength(1);
    const field = screen.getByPlaceholderText('Search notes, code and history');
    field.focus();
    const asked = client.calls.filter((c) => c.tool === 'search');
    const watch = watchSearching();

    answers['search'] = result([NOTE, LATER]);
    act(() => {
      publishMemoryChange('look');
    });

    await waitFor(() => {
      expect(screen.getByText(/becomes 45 days/)).toBeInTheDocument();
    }, SOON);
    watch.stop();
    expect(watch.seen).not.toHaveBeenCalled();
    expect(field).toHaveFocus();
    expect(field).toHaveValue('refund');
    // The same search, asked once more.
    const again = client.calls.filter((c) => c.tool === 'search');
    expect(again).toHaveLength(asked.length + 1);
    expect(again.at(-1)).toEqual(asked[0]);
  });

  it('leaves focus alone on a late read and returns to the field if the opener disappeared', async () => {
    const user = userEvent.setup();
    let finish!: (data: unknown) => void;
    const answers = {
      search: result([CODE]),
      read: new Promise((resolve) => {
        finish = resolve;
      }),
    };
    renderApp(fakeClient(answers), '/search?q=refund');
    const hit = await screen.findByRole('link', { name: /check_window/ });
    await user.click(hit);
    const pane = screen.getByRole('complementary', { name: 'Code reader' });
    expect(pane).toHaveFocus();
    const close = within(pane).getByRole('button', { name: 'Close' });
    close.focus();
    finish({ loc: CODE.loc, text: 'pub fn check_window', truncated: false });
    await within(pane).findByText(/check_window/);
    expect(close).toHaveFocus();

    answers.search = result([NOTE]);
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(() => expect(hit).not.toBeInTheDocument(), SOON);
    await user.click(close);
    expect(screen.getByPlaceholderText('Search notes, code and history')).toHaveFocus();
  });

  it('returns to the opened line when a refresh reuses its row for another line', async () => {
    const user = userEvent.setup();
    const answers = {
      search: result([CODE]),
      read: { loc: CODE.loc, text: 'pub fn check_window', truncated: false },
    };
    renderApp(fakeClient(answers), '/search?q=window');
    await user.click(await screen.findByRole('link', { name: /check_window/ }));
    const earlier: Hit = {
      ...CODE,
      loc: { ...CODE.loc, lines: [3, 3] },
      text: ['const WINDOW_DAYS: u32 = 30;'],
    };
    answers.search = result([earlier, { ...CODE }]);
    act(() => {
      publishMemoryChange('look');
    });
    await screen.findByRole('link', { name: /WINDOW_DAYS/ }, SOON);
    const pane = screen.getByRole('complementary', { name: 'Code reader' });
    await user.click(within(pane).getByRole('button', { name: 'Close' }));
    expect(screen.getByRole('link', { name: /check_window/ })).toHaveFocus();
  });

  it('keeps the hits, with no error, when that search fails', async () => {
    const answers: Record<string, unknown> = { search: result([NOTE]) };
    const client = fakeClient(answers);
    renderApp(client, '/search?q=refund');
    await screen.findByRole('list', { name: 'Search results' });
    const asked = client.calls.filter((c) => c.tool === 'search').length;
    delete answers['search'];
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(() => {
      expect(client.calls.filter((c) => c.tool === 'search')).toHaveLength(asked + 1);
    }, SOON);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    const results = screen.getByRole('list', { name: 'Search results' });
    expect(within(results).getAllByRole('link', { name: /refund/i })).toHaveLength(1);
  });

  it('reads every page shown again, so More does not have to be pressed twice', async () => {
    const user = userEvent.setup();
    const pages = {
      first: result([NOTE], { more: true, cursor: 'c1' }),
      second: result([CODE]),
    };
    const client = fakeClient();
    client.call = ((tool: string, args: { cursor?: string }) => {
      client.calls.push({ tool: tool as 'search', args });
      if (tool !== 'search') return Promise.reject(new Error(`no answer for ${tool}`));
      return Promise.resolve(args.cursor ? pages.second : pages.first);
    }) as typeof client.call;
    renderApp(client, '/search?q=refund');
    await user.click(await screen.findByRole('button', { name: 'More' }));
    await screen.findByText(/check_window/);

    pages.first = result([NOTE, LATER], { more: true, cursor: 'c1' });
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(() => {
      expect(screen.getByText(/becomes 45 days/)).toBeInTheDocument();
    }, SOON);
    // The second page is still there.
    expect(screen.getByText(/check_window/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'More' })).not.toBeInTheDocument();
  });

  it('keeps the selection on its hit when a new hit ranks above it', async () => {
    const user = userEvent.setup();
    const second: Hit = {
      ...NOTE,
      loc: { ...NOTE.loc, note: 'payments.md', line_id: 'cccccccccccc' },
      text: ['Payments go through refunds'],
    };
    const answers: Record<string, unknown> = { search: result([NOTE, second]) };
    const router = renderApp(fakeClient(answers), '/search?q=refund');
    const field = await screen.findByPlaceholderText('Search notes, code and history');
    const results = await screen.findByRole('list', { name: 'Search results' });
    field.focus();
    await user.keyboard('{ArrowDown}');
    const current = () =>
      within(results)
        .getAllByRole('link')
        .filter((link) => link.getAttribute('aria-current') === 'true');
    expect(current()).toHaveLength(1);
    expect(current()[0]).toHaveTextContent('Payments go through refunds');

    // An assistant writes a line that ranks first.
    answers['search'] = result([LATER, NOTE, second]);
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(() => {
      expect(screen.getByText(/becomes 45 days/)).toBeInTheDocument();
    }, SOON);
    expect(current()).toHaveLength(1);
    expect(current()[0]).toHaveTextContent('Payments go through refunds');
    await user.keyboard('{Enter}');
    expect(router.state.location.pathname).toBe('/inspect');
    expect(router.state.location.search).toContain('payments.md');
  });

  it('knows the selected hit again when its note has changed, and when the list got shorter', async () => {
    const user = userEvent.setup();
    const place = NOTE.loc as NoteLoc;
    const hit = (note: string, id: string, text: string, checksum = place.checksum): Hit => ({
      ...NOTE,
      loc: { ...place, note, line_id: id, checksum },
      text: [text],
    });
    const changed = (h: Hit): Hit => ({ ...h, loc: { ...(h.loc as NoteLoc), checksum: NEWER } });
    const a = hit('a.md', 'aaaaaaaaaaa1', 'Refund rule A');
    const b = hit('b.md', 'aaaaaaaaaaa2', 'Refund rule B');
    const c = hit('c.md', 'aaaaaaaaaaa3', 'Refund rule C');
    const answers: Record<string, unknown> = { search: result([a, b, c]) };
    renderApp(fakeClient(answers), '/search?q=refund');
    const field = await screen.findByPlaceholderText('Search notes, code and history');
    const results = await screen.findByRole('list', { name: 'Search results' });
    field.focus();
    await user.keyboard('{ArrowDown}{ArrowDown}');
    const current = () =>
      within(results)
        .getAllByRole('link')
        .filter((link) => link.getAttribute('aria-current') === 'true')
        .map((link) => link.textContent);
    expect(current()).toEqual([expect.stringContaining('rule C')]);

    // The assistant wrote to the selected hit's own note: its checksum is another now.
    const newer = hit('c.md', 'aaaaaaaaaaa4', 'Refund rule D', NEWER);
    answers['search'] = result([newer, a, b, changed(c)]);
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(() => {
      expect(screen.getByText(/rule D/)).toBeInTheDocument();
    }, SOON);
    expect(current()).toEqual([expect.stringContaining('rule C')]);

    // The list gets shorter than the selected place was: the hit is still the one selected.
    answers['search'] = result([changed(c), a]);
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(() => {
      expect(screen.queryByText(/rule D/)).not.toBeInTheDocument();
    }, SOON);
    expect(current()).toEqual([expect.stringContaining('rule C')]);
  });

  it('keeps the selection on the second of two hits in one place', async () => {
    const user = userEvent.setup();
    const inSymbol = (lines: [number, number], text: string, commit = '3c9d0e1f2a'): Hit => ({
      ...CODE,
      loc: { repo: 'payments', path: 'src/refund.rs', commit, symbol: 'check_window', lines },
      text: [text],
    });
    const first = inSymbol([40, 42], 'refund window opens');
    const second = inSymbol([47, 49], 'refund window closes');
    const answers: Record<string, unknown> = { search: result([first, second]) };
    renderApp(fakeClient(answers), '/search?q=refund');
    const field = await screen.findByPlaceholderText('Search notes, code and history');
    const results = await screen.findByRole('list', { name: 'Search results' });
    field.focus();
    await user.keyboard('{ArrowDown}');
    const current = () =>
      within(results)
        .getAllByRole('link')
        .filter((link) => link.getAttribute('aria-current') === 'true')
        .map((link) => link.textContent);
    expect(current()).toEqual([expect.stringContaining('window closes')]);

    // A reading that finds the same two hits moves nothing.
    answers['search'] = result([first, second, NOTE]);
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(() => {
      expect(within(results).getAllByRole('listitem')).toHaveLength(3);
    }, SOON);
    expect(current()).toEqual([expect.stringContaining('window closes')]);

    // The two change places: the hit is known by its own lines, not by coming second.
    answers['search'] = result([second, first, NOTE]);
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(() => {
      expect(within(results).getAllByRole('listitem')[0]).toHaveTextContent('window closes');
    }, SOON);
    expect(current()).toEqual([expect.stringContaining('window closes')]);
    answers['search'] = result([first, second, NOTE]);
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(() => {
      expect(within(results).getAllByRole('listitem')[0]).toHaveTextContent('window opens');
    }, SOON);
    expect(current()).toEqual([expect.stringContaining('window closes')]);

    // A new commit moved both, and a hit joined above: still the second of the two.
    answers['search'] = result([
      NOTE,
      inSymbol([41, 43], 'refund window opens', '4d0e1f2a3b'),
      inSymbol([48, 50], 'refund window closes', '4d0e1f2a3b'),
    ]);
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(() => {
      expect(within(results).getAllByRole('listitem')[0]).toHaveTextContent('30 days');
    }, SOON);
    expect(current()).toEqual([expect.stringContaining('window closes')]);
  });

  it('rests the readings for the time a refused refresh asks for', async () => {
    const answers: Record<string, unknown> = { search: result([NOTE]) };
    const client = fakeClient(answers);
    renderApp(client, '/search?q=refund');
    await screen.findByRole('list', { name: 'Search results' });
    const searches = () => client.calls.filter((c) => c.tool === 'search').length;
    const first = searches();
    const refused = Promise.reject(new ApiError(429, 'refused', 'Later.', undefined, undefined, 2));
    refused.catch(() => undefined);
    answers['search'] = refused;
    // The rest runs from the refusal, a quarter of a second or more after this.
    const from = Date.now();
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(() => {
      expect(searches()).toBe(first + 1);
    }, SOON);
    answers['search'] = result([LATER, NOTE]);
    act(() => {
      publishMemoryChange('look');
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 1300));
    });
    expect(searches()).toBe(first + 1);
    await waitFor(
      () => {
        expect(searches()).toBe(first + 2);
      },
      { timeout: 3000 },
    );
    expect(Date.now() - from).toBeGreaterThanOrEqual(2000);
  });

  it('leaves More to finish, and a failure of More in place', async () => {
    const user = userEvent.setup();
    let releaseMore: ((fail: boolean) => void) | undefined;
    const client = fakeClient();
    client.call = ((tool: string, args: { cursor?: string }) => {
      client.calls.push({ tool: tool as 'search', args });
      if (tool !== 'search') return Promise.reject(new Error(`no answer for ${tool}`));
      if (!args.cursor) return Promise.resolve(result([NOTE], { more: true, cursor: 'c1' }));
      return new Promise<unknown>((resolve, reject) => {
        releaseMore = (fail) => {
          if (fail) reject(new ApiError(503, 'internal', 'The server is busy.'));
          else resolve(result([CODE]));
        };
      });
    }) as typeof client.call;
    renderApp(client, '/search?q=refund');
    await user.click(await screen.findByRole('button', { name: 'More' }));
    await waitFor(() => {
      expect(releaseMore).toBeDefined();
    });
    const asked = client.calls.filter((c) => c.tool === 'search').length;
    // A reading while More is on its way searches nothing.
    act(() => {
      publishMemoryChange('look');
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 1300));
    });
    expect(client.calls.filter((c) => c.tool === 'search')).toHaveLength(asked);
    // More fails: its failure is shown, and no reading searches over it.
    await act(async () => {
      releaseMore?.(true);
      await Promise.resolve();
    });
    expect(await screen.findByRole('alert')).toHaveTextContent('The server is busy.');
    act(() => {
      publishMemoryChange('look');
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 1300));
    });
    expect(client.calls.filter((c) => c.tool === 'search')).toHaveLength(asked);
    expect(screen.getByRole('alert')).toHaveTextContent('The server is busy.');
  });

  it('lets a refresh on its way finish instead of starting it over', async () => {
    let release: (() => void) | undefined;
    let answer = result([NOTE]);
    const client = fakeClient();
    let asked = 0;
    client.call = ((tool: string, args: object) => {
      client.calls.push({ tool: tool as 'search', args });
      if (tool !== 'search') return Promise.reject(new Error(`no answer for ${tool}`));
      asked += 1;
      if (asked !== 2) return Promise.resolve(answer);
      // The first refresh is slow.
      return new Promise<unknown>((resolve) => {
        release = () => {
          resolve(result([NOTE, LATER]));
        };
      });
    }) as typeof client.call;
    renderApp(client, '/search?q=refund');
    await screen.findByRole('list', { name: 'Search results' });
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(() => {
      expect(release).toBeDefined();
    }, SOON);
    // Another reading comes while it is on its way.
    answer = result([NOTE, LATER]);
    act(() => {
      publishMemoryChange('look');
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 1400));
    });
    expect(asked).toBe(2);
    act(() => {
      release?.();
    });
    await waitFor(() => {
      expect(screen.getByText(/becomes 45 days/)).toBeInTheDocument();
    });
    // The next reading asks again.
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(() => {
      expect(asked).toBe(3);
    }, SOON);
  });

  it('searches nothing while no query is shown', async () => {
    const client = fakeClient();
    renderApp(client, '/search');
    await screen.findByText('Search notes, code and history.');
    act(() => {
      publishMemoryChange('look');
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 1300));
    });
    expect(client.calls.filter((c) => c.tool === 'search')).toHaveLength(0);
  });
});
