// The recap as a person uses it: a first visit, a quiet night, a night of two agents, a
// reload, less motion, and access that is taken away (issue 695; eval/briefing, briefing-5).

import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../../api/client';
import { SessionContext } from '../../app/session-context';
import { MOTION_KEY } from '../../theme/initial';
import { ThemeProvider } from '../../theme/theme';
import { MorningRecap, useMorning } from './index';
import { SEEN_KEY, readSeen, resetSeen, viewerOf } from './seen';
import {
  ALICE,
  EVENING,
  HARBOR,
  LEDGER,
  MORNING,
  PRIVATE,
  SCOUT,
  eveningMemory,
  overnight,
  written,
  type NightMemory,
} from './testing';

function Host() {
  return <MorningRecap morning={useMorning()} />;
}
function At() {
  const { pathname, search, hash } = useLocation();
  return <p data-testid="at">{`${pathname}${search}${hash}`}</p>;
}

/** The recap for Alice at `now`, as a fresh page: what storage holds is all it knows. */
function visit(memory: NightMemory, now = MORNING) {
  vi.setSystemTime(now);
  resetSeen();
  return render(
    <ThemeProvider>
      <SessionContext.Provider
        value={{
          state: { status: 'ready', session: memory.viewer },
          api: memory,
          signIn: () => undefined,
          signOut: () => undefined,
          retry: () => undefined,
        }}
      >
        <MemoryRouter>
          <Routes>
            <Route path="/" element={<Host />} />
            <Route path="*" element={<At />} />
          </Routes>
        </MemoryRouter>
      </SessionContext.Provider>
    </ThemeProvider>,
  );
}

const button = (name: string) => screen.getByRole('button', { name });
const find = (name: string) => screen.findByRole('button', { name });
/** The four counts, in the order shown. */
const counts = () =>
  ['New notes', 'Observations', 'New connections', 'Contributors'].map(
    (label) => screen.getByText(label, { selector: 'dt' }).nextElementSibling?.textContent,
  );
const seenAt = () => readSeen(viewerOf(ALICE))?.at ?? null;
const text = () => document.body.textContent;

/** Alice marks the evening's recap as seen and leaves; then the agents work. */
async function sleep(memory: NightMemory) {
  const { unmount } = visit(memory, EVENING);
  await userEvent.click(await find('Mark as seen'));
  unmount();
  overnight(memory);
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'], now: EVENING });
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  resetSeen();
});

describe('while you were away', () => {
  it('starts with a day of writes, and does not take old notes for new ones', async () => {
    const memory = eveningMemory();
    overnight(memory);
    visit(memory);
    expect(await screen.findByText(/^The 24 hours up to /)).toBeVisible();
    expect(counts()).toEqual(['Unknown', '5', 'Unknown', '2']);
    expect(screen.queryByRole('heading', { name: /^New notes/ })).not.toBeInTheDocument();
    expect(screen.getByText(/Mark this one as seen to start/)).toBeVisible();
    // Reading it is not seeing it.
    expect(window.localStorage).toHaveLength(0);
    await userEvent.click(button('Mark as seen'));
    expect(seenAt()).toBe(MORNING);
    expect(screen.getByText(/^Marked as seen\. The next recap starts at /)).toHaveFocus();
  });

  it('briefing-5: shows what two agents changed overnight, by whom, and how much was read', async () => {
    const memory = eveningMemory();
    await sleep(memory);
    visit(memory);
    expect(
      await screen.findByText(/^From .*, the last recap you marked as seen, to /),
    ).toBeVisible();
    expect(counts()).toEqual(['1', '5', '2', '2']);
    expect(screen.getByText('3 lines on earlier notes')).toBeVisible();
    expect(
      screen.getByText('Complete: every agent write and every note of the 2 vaults you can read.'),
    ).toBeVisible();
    const writes = screen.getAllByRole('article');
    expect(writes.map((write) => write.getAttribute('aria-label'))).toEqual([
      `${SCOUT} wrote to Berth plan`,
      `${LEDGER} wrote to Berth plan`,
      `${LEDGER} wrote to Pilot roster`,
    ]);
    expect(writes[2]).toHaveTextContent('Two pilots share the night watch');
    expect(writes[2]).toHaveTextContent(', a new note');
    expect(screen.getByText('Berth plan → Pilot call')).toBeVisible();
    expect(screen.getByText('Pilot roster → Tide table')).toBeVisible();
    // Only the two read routes were asked: nothing is written, and no tool is called.
    expect(new Set(memory.calls.map(({ tool }) => tool))).toEqual(new Set(['activity', 'graph']));
  });

  it('leads from a line, a note and a connection to its source', async () => {
    const memory = eveningMemory();
    await sleep(memory);
    visit(memory);
    const line = await screen.findByRole('link', {
      name: 'Inspect source: The closure costs 400 euros',
    });
    expect(line).toHaveAttribute(
      'href',
      '/inspect?vault=team%2Fharbor&note=berths.md&line=w2-0#evidence',
    );
    for (const [name, note] of [
      ['Inspect source: Pilot roster', 'pilots.md'],
      ['Inspect source: Berth plan to Pilot call', 'berths.md'],
    ] as const) {
      expect(screen.getByRole('link', { name })).toHaveAttribute(
        'href',
        `/inspect?vault=team%2Fharbor&note=${note}`,
      );
    }
    await userEvent.click(line);
    expect(screen.getByTestId('at')).toHaveTextContent('line=w2-0#evidence');
    expect(seenAt()).toBe(EVENING);
  });

  it('loses nothing when it is left in the middle of the replay, or reloaded', async () => {
    const memory = eveningMemory();
    await sleep(memory);
    const stored = JSON.stringify(window.localStorage);
    const { unmount } = visit(memory);
    await userEvent.click(await find('Watch your brain grow'));
    expect(button('Pause')).toBeVisible();
    unmount();
    expect(JSON.stringify(window.localStorage)).toBe(stored);
    visit(memory, MORNING + 60_000);
    await find('Watch your brain grow');
    expect(counts()).toEqual(['1', '5', '2', '2']);
    expect(screen.getAllByRole('article')).toHaveLength(3);
  });

  it('says so on a night without a change, once the last one was marked', async () => {
    const memory = eveningMemory();
    await sleep(memory);
    const { unmount } = visit(memory);
    await userEvent.click(await find('Mark as seen'));
    unmount();
    visit(memory, MORNING + 3_600_000);
    expect(await screen.findByText('Nothing changed while you were away.')).toBeVisible();
    expect(counts()).toEqual(['0', '0', '0', '0']);
    expect(screen.queryByRole('button', { name: 'Watch your brain grow' })).not.toBeInTheDocument();
    expect(screen.queryByRole('article')).not.toBeInTheDocument();
  });

  it('plays when asked, again and not at all, and keeps the keyboard where it was', async () => {
    const memory = eveningMemory();
    await sleep(memory);
    visit(memory);
    const watch = await find('Watch your brain grow');
    expect(screen.queryByRole('slider')).not.toBeInTheDocument();
    watch.focus();
    await userEvent.keyboard('{Enter}');
    expect(button('Pause')).toBeVisible();
    expect(button('Replay')).toHaveFocus();
    await userEvent.click(button('Skip to end'));
    expect(screen.getByText('After the changes')).toBeVisible();
    await userEvent.click(button('Replay'));
    expect(screen.queryByText('After the changes')).not.toBeInTheDocument();
    expect(button('Pause')).toBeVisible();
    await userEvent.click(button('Skip the replay'));
    expect(screen.queryByRole('slider')).not.toBeInTheDocument();
    expect(button('Watch your brain grow')).toHaveFocus();
  });

  it('opens on the outcome when motion is reduced, and plays nothing by itself', async () => {
    window.localStorage.setItem(MOTION_KEY, 'reduce');
    const memory = eveningMemory();
    await sleep(memory);
    visit(memory);
    await userEvent.click(await find('Watch your brain grow'));
    expect(screen.getByText('After the changes')).toBeVisible();
    expect(button('Play')).toBeVisible();
    expect(screen.getByRole('heading', { name: 'In words' })).toBeVisible();
  });

  it('lists a write that arrived late apart from the counts', async () => {
    const memory = eveningMemory();
    const { unmount } = visit(memory, EVENING);
    await userEvent.click(await find('Mark as seen'));
    unmount();
    memory.writes.push(written('late', '2026-12-24T20:59:00Z', SCOUT, 'tides.md', ['Low at six']));
    visit(memory);
    const late = await screen.findByRole('region', { name: /^Arrived late/ });
    expect(late).toHaveTextContent('Low at six');
    expect(counts()).toEqual(['0', '0', '0', '0']);
    expect(text()).toContain(
      'Nothing new was written in this time. Some earlier writes arrived late.',
    );
    expect(text()).not.toContain('Nothing changed while you were away');
  });

  it('shows a long night a part at a time, and moves the focus to what it adds', async () => {
    const memory = eveningMemory();
    await sleep(memory);
    memory.writes.push(
      ...Array.from({ length: 60 }, (_, i) =>
        written(`m${String(i)}`, '2026-12-25T05:00:00Z', SCOUT, 'tides.md', [`Tide ${String(i)}`]),
      ),
    );
    visit(memory);
    expect(await screen.findAllByRole('article')).toHaveLength(5);
    await userEvent.click(button('Show 50 more: Agent writes'));
    expect(screen.getAllByRole('article')).toHaveLength(55);
    await userEvent.click(button('Show 8 more: Agent writes'));
    const all = screen.getAllByRole('article');
    expect(all).toHaveLength(63);
    expect(all[55]?.closest('li')).toHaveFocus();
  });
});

describe('a recap that could not be read whole', () => {
  it('shows what it found as a part, and cannot be marked as seen', async () => {
    const memory = eveningMemory();
    await sleep(memory);
    let down = true;
    memory.override = (route, { cursor }) => {
      if (route !== 'activity' || !down) return undefined;
      return cursor
        ? new ApiError(0, 'network', 'offline')
        : { writes: memory.writes.slice(0, 1), more: true, cursor: 'next' };
    };
    visit(memory);
    expect(await screen.findByText('Agent writes: the server stopped answering.')).toBeVisible();
    expect(counts()).toEqual(['1', 'Unknown', '2', 'Unknown']);
    expect(screen.getAllByRole('article')).toHaveLength(1);
    expect(screen.queryByRole('button', { name: 'Mark as seen' })).not.toBeInTheDocument();
    expect(text()).toContain('The next recap starts at the same time as this one.');
    down = false;
    await userEvent.click(button('Read the recap again'));
    await find('Mark as seen');
    expect(counts()).toEqual(['1', '5', '2', '2']);
    expect(seenAt()).toBe(EVENING);
  });

  it('never calls a short reading a quiet night', async () => {
    const memory = eveningMemory();
    const { unmount } = visit(memory, EVENING);
    await userEvent.click(await find('Mark as seen'));
    unmount();
    memory.override = (route) =>
      route === 'graph' ? new ApiError(0, 'network', 'off') : undefined;
    visit(memory);
    expect(await screen.findByText('Nothing new was found in what could be read.')).toBeVisible();
    expect(counts()).toEqual(['Unknown', '0', 'Unknown', '0']);
  });

  it('reads further when a limit stopped it', async () => {
    const memory = eveningMemory();
    memory.override = (route, { cursor }) => {
      const at = Number(cursor ?? 0);
      return route === 'activity' && at < 25
        ? { writes: [], more: true, cursor: String(at + 1) }
        : undefined;
    };
    visit(memory);
    await userEvent.click(await find('Read further'));
    await find('Mark as seen');
    expect(screen.queryByRole('button', { name: 'Read further' })).not.toBeInTheDocument();
  });

  it('keeps the recap shown when reading it again fails', async () => {
    const memory = eveningMemory();
    await sleep(memory);
    visit(memory);
    await find('Mark as seen');
    memory.session = () => Promise.reject(new ApiError(0, 'network', 'offline'));
    await userEvent.click(button('Read the recap again'));
    expect(await screen.findByRole('alert')).toHaveTextContent('The server could not be reached');
    expect(screen.getAllByRole('article')).toHaveLength(3);
  });

  it('says that the clock is behind, and keeps the last recap', async () => {
    const memory = eveningMemory();
    await sleep(memory);
    visit(memory, EVENING - 1000);
    expect(await screen.findByRole('alert')).toHaveTextContent('This browser’s clock is behind');
    expect(seenAt()).toBe(EVENING);
  });
});

describe('access that is taken away', () => {
  /** The window comes back to the front, which is a reason to look again. */
  const comeBack = () => {
    act(() => {
      window.dispatchEvent(new Event('focus'));
    });
  };
  const withPrivate = async () => {
    const memory = eveningMemory();
    await sleep(memory);
    memory.writes.push(
      written('p', '2026-12-25T05:00:00Z', SCOUT, 'diary.md', ['A private thought'], PRIVATE),
    );
    return memory;
  };

  it('takes a vault out of an open recap and its replay, and keeps the cutoff', async () => {
    const memory = await withPrivate();
    visit(memory);
    await userEvent.click(await find('Watch your brain grow'));
    expect(text()).toContain('A private thought');
    memory.viewer = { ...ALICE, vaults: { read: [HARBOR], write: [] } };
    comeBack();
    await waitFor(() => {
      expect(text()).not.toMatch(/private thought|Private diary|person\/alice/);
    });
    expect(await screen.findByText(/vaults you can read have changed since then/)).toBeVisible();
    expect(screen.queryByRole('slider')).not.toBeInTheDocument();
    expect(text()).not.toMatch(/private thought|Private diary|diary\.md/);
    expect(counts()).toEqual(['Unknown', '5', 'Unknown', '2']);
    expect(screen.getByText(/^From .*, the last recap you marked as seen, to /)).toBeVisible();
    expect(seenAt()).toBe(EVENING);
  });

  it('asks before a replay, too', async () => {
    const memory = await withPrivate();
    visit(memory);
    const watch = await find('Watch your brain grow');
    memory.viewer = { ...ALICE, vaults: { read: [HARBOR], write: [] } };
    await userEvent.click(watch);
    await waitFor(() => {
      expect(text()).not.toContain('A private thought');
    });
  });

  it('starts again for the access of now when it changes during a reading', async () => {
    const memory = await withPrivate();
    memory.override = (route) => {
      if (route === 'graph') memory.viewer = { ...ALICE, vaults: { read: [HARBOR], write: [] } };
      return undefined;
    };
    visit(memory);
    expect(await screen.findByText(/vaults you can read have changed since then/)).toBeVisible();
    expect(text()).not.toMatch(/private thought|diary/i);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('keeps one viewer’s recap from the next one on the same browser', async () => {
    const memory = eveningMemory();
    await sleep(memory);
    memory.viewer = { ...ALICE, caller: { ...ALICE.caller, actor: 'person:bea' } };
    visit(memory);
    expect(await screen.findByText(/^The 24 hours up to /)).toBeVisible();
    expect(counts()[0]).toBe('Unknown');
  });

  it('keeps no words, titles or tokens in the browser, and forgets on request', async () => {
    const memory = eveningMemory();
    await sleep(memory);
    visit(memory);
    await userEvent.click(await find('Mark as seen'));
    const stored = JSON.stringify(window.localStorage);
    expect(stored).toContain('pilots.md');
    expect(stored).not.toMatch(/Pilot roster|outer buoy|token/);
    await userEvent.click(screen.getByText('What the recap counts, and what it keeps'));
    await userEvent.click(button('Forget the last recap'));
    expect(Object.keys(window.localStorage).filter((key) => key.startsWith(SEEN_KEY))).toEqual([]);
    expect(button('Mark as seen')).toBeVisible();
  });
});
