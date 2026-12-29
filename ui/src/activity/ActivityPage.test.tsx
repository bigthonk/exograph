import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createElement } from 'react';
import { Route, Routes, useLocation, useNavigate } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import type { ListPage } from '../components/usePagedList';
import { fakeApi, signedIn, WRITER } from '../compose/testing';
import { publishMemoryChange } from '../live/changes';
import { ADA, CURSOR, VAULT } from '../provenance/testing';
import ActivityPage from './ActivityPage';
import {
  ActivitySourceContext,
  activityPages,
  filtersFrom,
  type ActivityFilters,
  type ActivityWrite,
} from './data';

// The clock of this file. The write log reads the time once, when it mounts, and names a
// write's day ("Today", "Yesterday", else the date) by the reader's own calendar. So no
// time here comes from the machine's clock: the fixture counts back from NOW, and a test
// that reads a day label sets the reader's zone and clock first, then counts its writes
// back from the same instant:
//
//   const now = setClock('America/Los_Angeles', '2026-12-22T00:03:11');
//   expect(await daysOf(writesAt(now, 5, 16))).toEqual(['Yesterday', null]);
//
// It runs with the rest of the unit tests (`npm test`, or `npx vitest run
// src/activity/ActivityPage.test.tsx` in `ui/`), whatever the hour and the zone of the run.
//
// Limits. `setClock` stops `Date` only, so timers, waits and clicks run as in a browser;
// the zone is Node's `TZ`, which a browser does not have. A test that does not call it
// runs on the machine's clock, where the fixture is days or years old: such a test must
// not read a day label. The hour and the date are worded by the machine's locale, so a
// test words the ones it expects the same way (`hourOf`, `dateOf`), after `setClock`. Days
// that a zone makes 23 or 25 hours long are not tried. Every test opens the page afresh:
// none leaves it open over midnight.
const NOW = new Date('2026-12-21T12:00:00Z');
const at = (minutesAgo: number, now: Date = NOW) =>
  new Date(now.getTime() - minutesAgo * 60_000).toISOString();

const zone = () => new Intl.DateTimeFormat().resolvedOptions().timeZone;
const offset = () => new Date(NOW.getTime()).getTimezoneOffset();
const MACHINE = { zone: zone(), offset: offset() };

/**
 * Puts the reader in `readerZone` and stops the clock at `time`: an instant, or a wall time
 * there (`2026-12-22T00:03:11`, no `Z`). `afterEach` below gives both back.
 */
function setClock(readerZone: string, time: Date | string): Date {
  vi.stubEnv('TZ', readerZone);
  // A zone the runtime does not know would leave the test in another one, unnoticed.
  expect(zone()).toBe(readerZone);
  const now = new Date(time);
  if (Number.isNaN(now.getTime())) throw new Error(`not a time: ${String(time)}`);
  vi.useFakeTimers({ toFake: ['Date'], now });
  return now;
}

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
  // The next test, here or in another file, has the machine's clock and zone again.
  expect(vi.isFakeTimers()).toBe(false);
  expect({ zone: zone(), offset: offset() }).toEqual(MACHINE);
});

const WRITES: ActivityWrite[] = [
  {
    t: at(5),
    write_id: 'w-0012',
    author: CURSOR,
    vault: VAULT,
    note: 'decisions/refund-window.md',
    lines: [
      {
        line_id: '7eb7bae91f7a',
        category: 'fact',
        provenance: 'inferred',
        text: '- [fact] Retries are capped in code://example.test/acme/payments/src/retry.rs#cap@3c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d #inferred (by:cursor-ada@5e6f7a8b 2026-12-21) (2026-12-21)',
      },
    ],
  },
  {
    t: at(16),
    write_id: 'w-0011',
    author: { ...CURSOR, actor: 'agent:claude-code', id: '015ee0e9', model: 'example/model-2' },
    vault: 'org',
    note: 'plans/inspector.md',
    lines: [
      {
        line_id: 'aaaabbbbcccc',
        category: 'decision',
        provenance: 'inferred',
        text: '- [decision] Ship the inspector in M2 #inferred (by:claude-code@015ee0e9 2026-12-21) (2026-12-21)',
      },
      {
        line_id: 'ddddeeeeffff',
        category: 'risk',
        provenance: 'hunch',
        text: '- [risk] The atlas may be slow on old laptops #hunch (by:claude-code@015ee0e9 2026-12-21) (2026-12-21)',
      },
    ],
  },
];

/** A day of this year, and an hour, as the machine's locale words them in the reader's zone. */
const dateOf = (t: Date) => t.toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
const hourOf = (t: Date) => t.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });

/** The fixture's writes, newest first, each made so many minutes before `now`. */
function writesAt(now: Date, ...minutesAgo: number[]): ActivityWrite[] {
  return minutesAgo.map(
    (minutes, i) =>
      ({
        ...WRITES[i % WRITES.length],
        write_id: `w-at-${String(i)}`,
        t: at(minutes, now),
      }) as ActivityWrite,
  );
}

type Fetch = (
  filters: ActivityFilters,
  page: { cursor?: string; limit?: number },
) => ListPage<ActivityWrite> | Error | Promise<ListPage<ActivityWrite>>;

function Where() {
  const location = useLocation();
  return <p data-testid="where">{location.pathname + location.search + location.hash}</p>;
}

function Back() {
  const navigate = useNavigate();
  return (
    <button
      type="button"
      onClick={() => {
        void navigate(-1);
      }}
    >
      Back
    </button>
  );
}

function renderActivity(fetch: Fetch = () => ({ items: WRITES, more: false }), path = '/activity') {
  const asks: Array<{ filters: ActivityFilters; page: { cursor?: string; limit?: number } }> = [];
  const source = (filters: ActivityFilters, page: { cursor?: string; limit?: number }) => {
    asks.push({ filters, page });
    const answer = fetch(filters, page);
    return answer instanceof Error ? Promise.reject(answer) : Promise.resolve(answer);
  };
  const user = userEvent.setup();
  render(
    createElement(
      ActivitySourceContext.Provider,
      { value: source },
      signedIn(
        <>
          <Routes>
            <Route path="/activity" element={<ActivityPage />} />
            <Route path="/inspect" element={<h1>Inspector</h1>} />
          </Routes>
          <Where />
          <Back />
        </>,
        { path, session: { ...WRITER, vaults: { read: [VAULT, 'org'], write: [VAULT] } } },
      ),
    ),
  );
  return { user, asks };
}

function rows() {
  return within(screen.getByRole('list', { name: 'Agent writes' })).getAllByRole('article');
}

/**
 * Opens the write log on `writes` and gives the day label of each row, in order: its
 * text, or `null` for a row that has none of its own. All of them are on the page by
 * then, each beside its own time, so a `null` is a row without a label and never a row
 * or a time that did not come.
 */
async function daysOf(writes: readonly ActivityWrite[]): Promise<Array<string | null>> {
  renderActivity(() => ({ items: [...writes], more: false }));
  const list = await screen.findByRole('list', { name: 'Agent writes' });
  const days = rows().map((row, i) => {
    const time = row.closest('li')?.querySelector('time');
    if (!time) throw new Error(`row ${String(i)} shows no time`);
    expect(time).toHaveAttribute('datetime', writes[i]?.t);
    return time.previousElementSibling?.textContent ?? null;
  });
  expect(days).toHaveLength(writes.length);
  // No day label is anywhere else in the list.
  for (const day of ['Today', 'Yesterday']) {
    expect(within(list).queryAllByText(day)).toHaveLength(days.filter((d) => d === day).length);
  }
  return days;
}

describe('agent activity', () => {
  it('lists each write with its time, agent, chain, vault, note, and every line with category and provenance', async () => {
    // An ordinary day: the page opens at the instant the fixture counts back from.
    setClock('UTC', NOW);
    const { asks } = renderActivity();
    const list = await screen.findByRole('list', { name: 'Agent writes' });
    expect(asks[0]).toEqual({ filters: {}, page: {} });
    const [first, second] = rows();
    if (!first || !second) throw new Error('two rows');

    expect(within(list).getByText('Today')).toBeInTheDocument();
    expect(within(list).getAllByText('Today')).toHaveLength(1);
    expect(within(list).queryByText('Yesterday')).not.toBeInTheDocument();
    expect(list.querySelector(`time[datetime="${WRITES[0]?.t ?? ''}"]`)).not.toBeNull();
    // The author chip names the kind, the agent and the person it acted for.
    expect(within(first).getByText('AI')).toBeInTheDocument();
    expect(within(first).getByText('cursor-ada')).toBeInTheDocument();
    expect(within(first).getByText('for ada')).toBeInTheDocument();
    expect(first).toHaveTextContent(VAULT);
    expect(within(first).getByText('[fact]')).toBeInTheDocument();
    expect(within(first).getByText('inferred')).toBeInTheDocument();
    expect(first).toHaveTextContent('Retries are capped in code://example.test');
    expect(first).not.toHaveTextContent('(by:');

    expect(within(second).getByText('example/model-2')).toBeInTheDocument();
    expect(within(second).getByText('hunch')).toBeInTheDocument();
    expect(within(second).getAllByRole('link', { name: /^Open line/ })).toHaveLength(2);
  });

  it('opens the inspector on a line, and on its evidence', async () => {
    const { user } = renderActivity();
    await screen.findByRole('list', { name: 'Agent writes' });
    const first = rows()[0];
    if (!first) throw new Error('row');
    const href = `/inspect?vault=${encodeURIComponent(VAULT)}&note=${encodeURIComponent('decisions/refund-window.md')}&line=7eb7bae91f7a`;
    expect(within(first).getByRole('link', { name: /^Open line 7eb7bae91f7a/ })).toHaveAttribute(
      'href',
      href,
    );
    const evidence = within(first).getByRole('link', { name: /What it had read/ });
    expect(evidence).toHaveAttribute('href', `${href}#evidence`);
    await user.click(evidence);
    expect(await screen.findByRole('heading', { name: 'Inspector' })).toBeInTheDocument();
    expect(screen.getByTestId('where')).toHaveTextContent('line=7eb7bae91f7a#evidence');
  });

  it('filters by vault, provenance, agent and date, in the URL', async () => {
    const { user, asks } = renderActivity();
    await screen.findByRole('list', { name: 'Agent writes' });
    await user.selectOptions(screen.getByLabelText('Vault'), 'org');
    await waitFor(() => {
      expect(asks.at(-1)?.filters).toEqual({ vault: 'org' });
    });
    await user.selectOptions(screen.getByLabelText('Provenance'), 'hunch');
    await user.type(screen.getByLabelText('Agent'), 'claude-code');
    await waitFor(() => {
      expect(asks.at(-1)?.filters).toEqual({
        vault: 'org',
        provenance: 'hunch',
        agent: 'claude-code',
      });
    });
    // Typing does not fetch once a key.
    expect(asks.filter((a) => a.filters.agent && a.filters.agent !== 'claude-code')).toEqual([]);
    const since = screen.getByLabelText('Since');
    await user.type(since, '2026-12-01');
    await waitFor(() => {
      expect(asks.at(-1)?.filters.since).toBe('2026-12-01');
    });
    expect(screen.getByTestId('where')).toHaveTextContent(
      '/activity?vault=org&prov=hunch&agent=claude-code&since=2026-12-01',
    );

    await user.click(screen.getByRole('button', { name: 'Clear filters' }));
    await waitFor(() => {
      expect(asks.at(-1)?.filters).toEqual({});
    });
    expect(screen.getByLabelText('Agent')).toHaveValue('');
    expect(screen.getByTestId('where')).toHaveTextContent(/^\/activity$/);
  });

  it('makes each filter a step Back undoes, and typing in the agent box one step', async () => {
    const { user, asks } = renderActivity();
    await screen.findByRole('list', { name: 'Agent writes' });
    await user.selectOptions(screen.getByLabelText('Vault'), 'org');
    await user.selectOptions(screen.getByLabelText('Provenance'), 'hunch');
    const agent = screen.getByLabelText('Agent');
    await user.type(agent, 'claude');
    await waitFor(() => {
      expect(screen.getByTestId('where')).toHaveTextContent('agent=claude');
    });
    await user.type(agent, '-code');
    await waitFor(() => {
      expect(screen.getByTestId('where')).toHaveTextContent('agent=claude-code');
    });

    await user.click(screen.getByRole('button', { name: 'Back' }));
    expect(screen.getByTestId('where')).toHaveTextContent(/^\/activity\?vault=org&prov=hunch$/);
    await waitFor(() => {
      expect(asks.at(-1)?.filters).toEqual({ vault: 'org', provenance: 'hunch' });
    });
    expect(screen.getByLabelText('Agent')).toHaveValue('');
    await user.click(screen.getByRole('button', { name: 'Back' }));
    expect(screen.getByTestId('where')).toHaveTextContent(/^\/activity\?vault=org$/);
    expect(screen.getByLabelText('Provenance')).toHaveValue('');
  });

  it('ignores filters in the URL the route would refuse, and vaults outside reach', () => {
    const params = new URLSearchParams(
      'vault=secret&prov=extracted&since=yesterday&until=2026-12-31&agent=%20x%20',
    );
    expect(filtersFrom(params, [VAULT])).toEqual({ until: '2026-12-31', agent: 'x' });
  });

  it('moves between writes with j and k', async () => {
    const { user } = renderActivity();
    await screen.findByRole('list', { name: 'Agent writes' });
    const firstLinks = rows().map((r) => within(r).getAllByRole('link', { name: /^Open line/ })[0]);
    await user.keyboard('j');
    expect(firstLinks[0]).toHaveFocus();
    await user.keyboard('j');
    expect(firstLinks[1]).toHaveFocus();
    await user.keyboard('k');
    expect(firstLinks[0]).toHaveFocus();
  });

  it('moves onto and past a write with no line the caller reads', async () => {
    const [w1, w2] = WRITES;
    if (!w1 || !w2) throw new Error('fixture');
    const hidden = { ...w1, write_id: 'w-0011', lines: [] };
    const { user } = renderActivity(() => ({ items: [w1, hidden, w2], more: false }));
    await screen.findByRole('list', { name: 'Agent writes' });
    const [a, b, c] = rows();
    if (!a || !b || !c) throw new Error('three rows');
    await user.keyboard('jj');
    expect(within(b).getByRole('link', { name: 'refund-window' })).toHaveFocus();
    await user.keyboard('j');
    expect(within(c).getAllByRole('link', { name: /^Open line/ })[0]).toHaveFocus();
  });

  it('pages with Load more', async () => {
    const { user, asks } = renderActivity((_, page) =>
      page.cursor === 'next'
        ? {
            items: [{ ...WRITES[0], write_id: 'w-0001', author: ADA } as ActivityWrite],
            more: false,
          }
        : { items: WRITES, more: true, cursor: 'next' },
    );
    await screen.findByRole('list', { name: 'Agent writes' });
    await user.click(screen.getByRole('button', { name: 'Load more' }));
    await waitFor(() => {
      expect(rows()).toHaveLength(3);
    });
    expect(asks.at(-1)?.page).toEqual({ cursor: 'next' });
    expect(screen.getByText('3 writes')).toBeInTheDocument();
  });
});

// In the run that failed in CI the page listed a write made at 23:58:11 UTC under
// Yesterday. The fixture then made that write five minutes before the machine's clock, so
// the clock read 00:03:11 UTC, past midnight: the page was right. Each zone below has its
// own midnight; the last column is the day its reader sees on that write at 00:03:11 UTC,
// which is three minutes past midnight only in UTC.
describe.each([
  { zone: 'UTC', atUtcMidnight: 'Yesterday' },
  // 16:03 on the 21st there.
  { zone: 'America/Los_Angeles', atUtcMidnight: 'Today' },
  // 13:03 on the 22nd there.
  { zone: 'Pacific/Auckland', atUtcMidnight: 'Today' },
])('the day of a write, for a reader in $zone', ({ zone, atUtcMidnight }) => {
  it('is Today at noon, for writes of the last minutes', async () => {
    const now = setClock(zone, '2026-12-21T12:00:00');
    expect(await daysOf(writesAt(now, 5, 16))).toEqual(['Today', null]);
  });

  it('is still Today two minutes before midnight', async () => {
    const now = setClock(zone, '2026-12-21T23:58:11');
    expect(await daysOf(writesAt(now, 5, 16))).toEqual(['Today', null]);
  });

  it('is Yesterday three minutes after midnight, for writes as old as those', async () => {
    const now = setClock(zone, '2026-12-22T00:03:11');
    const writes = writesAt(now, 5, 16);
    // The newer one was made at 23:58 on the 21st, by the reader's clock.
    const made = new Date(writes[0]?.t ?? '');
    expect([made.getDate(), made.getHours(), made.getMinutes()]).toEqual([21, 23, 58]);
    expect(await daysOf(writes)).toEqual(['Yesterday', null]);
  });

  it('changes at midnight itself', async () => {
    const now = setClock(zone, '2026-12-22T00:00:00');
    // 00:00 is today, and 23:59 was yesterday.
    expect(await daysOf(writesAt(now, 0, 1))).toEqual(['Today', 'Yesterday']);
  });

  it('is Today, Yesterday and then the date, down one list', async () => {
    const now = setClock(zone, '2026-12-22T00:03:11');
    // 00:01 and 00:00 today; 23:58 and 23:47 yesterday; 23:58 the day before.
    const days = await daysOf(writesAt(now, 2, 3, 5, 16, 24 * 60 + 5));
    expect(days).toEqual(['Today', null, 'Yesterday', null, dateOf(new Date(2026, 11, 20))]);
  });

  it('follows the reader’s midnight, not the one of UTC', async () => {
    const now = setClock(zone, '2026-12-22T00:03:11Z');
    expect(await daysOf(writesAt(now, 5, 16))).toEqual([atUtcMidnight, null]);
  });
});

describe('the day of a write whose time cannot be read', () => {
  it('is not given, and the rows around it keep theirs', async () => {
    const now = setClock('UTC', '2026-12-22T00:03:11');
    const [today, unread, yesterday] = writesAt(now, 2, 3, 5);
    if (!today || !unread || !yesterday) throw new Error('fixture');
    const days = await daysOf([today, { ...unread, t: 'not a time' }, yesterday]);
    expect(days).toEqual(['Today', null, 'Yesterday']);
    // Unlike a row under the label of the one above, it shows what the server sent.
    const times = rows().map((row) => row.closest('li')?.querySelector('time')?.textContent);
    expect(times).toEqual([hourOf(new Date(today.t)), 'not a time', hourOf(new Date(yesterday.t))]);
    expect(hourOf(new Date(today.t))).not.toBe(hourOf(new Date(yesterday.t)));
  });
});

describe('the activity states', () => {
  it('says when no agent has written yet', async () => {
    renderActivity(() => ({ items: [], more: false }));
    expect(
      await screen.findByRole('heading', { name: 'No agent writes yet.' }),
    ).toBeInTheDocument();
  });

  it('offers to clear filters that match nothing', async () => {
    const { user } = renderActivity(
      (f) => ({ items: f.vault ? [] : WRITES, more: false }),
      '/activity?vault=org',
    );
    expect(
      await screen.findByRole('heading', { name: 'No agent writes match these filters.' }),
    ).toBeInTheDocument();
    const clear = screen.getAllByRole('button', { name: 'Clear filters' }).at(-1);
    if (!clear) throw new Error('clear');
    await user.click(clear);
    expect(await screen.findByRole('list', { name: 'Agent writes' })).toBeInTheDocument();
  });

  it('shows the loading state, then the list', async () => {
    let answer: (page: ListPage<ActivityWrite>) => void = () => undefined;
    renderActivity(
      () =>
        new Promise((resolve) => {
          answer = resolve;
        }),
    );
    expect(screen.getByRole('status')).toHaveTextContent('Loading activity');
    act(() => {
      answer({ items: WRITES, more: false });
    });
    expect(await screen.findByRole('list', { name: 'Agent writes' })).toBeInTheDocument();
  });

  it('shows the server’s error above the list, and tries again', async () => {
    let fail = true;
    const { user } = renderActivity(() =>
      fail ? new ApiError(503, 'internal', 'The server is busy.') : { items: WRITES, more: false },
    );
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('The server is busy.');
    fail = false;
    await user.click(within(alert).getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('list', { name: 'Agent writes' })).toBeInTheDocument();
  });

  it('reads GET /api/activity through the client, and says so when the server has no such route', async () => {
    const api = fakeApi(() => ({ writes: WRITES, more: false }));
    const fetch = activityPages(api);
    const controller = new AbortController();
    const routes = await import('../api/generated');
    if ('activity' in routes.ROUTES) {
      const page = await fetch({ vault: 'org' }, {}, controller.signal);
      expect(page.items).toEqual(WRITES);
      expect(api.calls).toEqual([{ tool: 'activity', args: { vault: 'org', limit: 50 } }]);
    } else {
      await expect(fetch({}, {}, controller.signal)).rejects.toMatchObject({ code: 'not_found' });
      expect(api.calls).toEqual([]);
    }
    vi.restoreAllMocks();
  });
});

describe('agent activity left open while an agent writes', () => {
  const NEW: ActivityWrite = {
    t: at(0),
    write_id: 'w-0013',
    author: CURSOR,
    vault: VAULT,
    note: 'decisions/kestrel.md',
    lines: [
      {
        line_id: '0123456789ab',
        category: 'decision',
        provenance: 'stated',
        text: '- [decision] Kestrel launches on Thursday #stated (by:cursor-ada@5e6f7a8b 2026-12-23) (2026-12-23)',
      },
    ],
  };

  it('adds the write to the list, with the rows shown kept on screen meanwhile', async () => {
    let writes = WRITES;
    let release: (() => void) | undefined;
    const { asks } = renderActivity((_, page) => {
      // The reading after the change waits, to see what the page shows meanwhile. Like
      // the route, it gives no more rows than it was asked for.
      const limit = page.limit;
      if (limit === undefined) return { items: writes, more: false };
      return new Promise((resolve) => {
        release = () =>
          resolve({ items: writes.slice(0, limit), more: writes.length > limit, cursor: 'c' });
      });
    });
    await screen.findByRole('list', { name: 'Agent writes' });
    expect(rows()).toHaveLength(2);

    writes = [NEW, ...WRITES];
    act(() => {
      publishMemoryChange('write');
    });
    await waitFor(
      () => {
        expect(release).toBeDefined();
      },
      { timeout: 3000 },
    );
    // A page is asked for again (two rows are shown), and they stay while the answer comes.
    expect(asks.at(-1)).toEqual({ filters: {}, page: { limit: 50 } });
    expect(rows()).toHaveLength(2);
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    act(() => {
      release?.();
    });
    await waitFor(() => {
      expect(rows()).toHaveLength(3);
    });
    expect(rows()[0]).toHaveTextContent('Kestrel launches on Thursday');
    // The oldest row is not pushed behind a Load more it never had.
    expect(screen.queryByRole('button', { name: 'Load more' })).not.toBeInTheDocument();
  });

  it('shows no error when that reading fails, and keeps the list', async () => {
    let fail = false;
    const { asks } = renderActivity(() =>
      fail ? new ApiError(503, 'internal', 'The server is busy.') : { items: WRITES, more: false },
    );
    await screen.findByRole('list', { name: 'Agent writes' });
    fail = true;
    const asked = asks.length;
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(
      () => {
        expect(asks).toHaveLength(asked + 1);
      },
      { timeout: 3000 },
    );
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(rows()).toHaveLength(2);
  });

  it('keeps the remembered row on its write when a new one joins above it', async () => {
    let writes = WRITES;
    const { user } = renderActivity(() => ({ items: writes, more: false }));
    await screen.findByRole('list', { name: 'Agent writes' });
    const openLine = (row: HTMLElement | undefined) =>
      within(row ?? document.body).getAllByRole('link', { name: /^Open line/ })[0];
    // The second write is the remembered row; then the focus leaves the list.
    await user.keyboard('jj');
    const remembered = openLine(rows()[1]);
    expect(remembered).toHaveFocus();
    act(() => {
      remembered?.blur();
    });

    writes = [NEW, ...WRITES];
    act(() => {
      publishMemoryChange('write');
    });
    await waitFor(
      () => {
        expect(rows()).toHaveLength(3);
      },
      { timeout: 3000 },
    );
    // From outside the list the first press lands on the remembered row: the same write.
    await user.keyboard('j');
    expect(openLine(rows()[2])).toHaveFocus();
    expect(openLine(rows()[2])).toBe(remembered);
  });

  it('lands on the newest row at the first press when the person had moved to none', async () => {
    let writes = WRITES;
    const { user } = renderActivity(() => ({ items: writes, more: false }));
    await screen.findByRole('list', { name: 'Agent writes' });
    writes = [NEW, ...WRITES];
    act(() => {
      publishMemoryChange('write');
    });
    await waitFor(
      () => {
        expect(rows()).toHaveLength(3);
      },
      { timeout: 3000 },
    );
    await user.keyboard('j');
    expect(
      within(rows()[0] ?? document.body).getAllByRole('link', { name: /^Open line/ })[0],
    ).toHaveFocus();
  });
});
