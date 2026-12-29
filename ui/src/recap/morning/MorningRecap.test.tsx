// The recap as a person uses it: a first visit, a quiet night, a night of two agents, a
// reload, less motion, and access that is taken away (issue 695; eval/briefing, briefing-5).

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';

import reports from '../../../../eval/writers/reports.md?raw';
import runs from '../../../../eval/writers/runs.md?raw';
import { ApiError } from '../../api/client';
import type { Session } from '../../api/generated';
import { SessionContext } from '../../app/session-context';
import { MOTION_KEY } from '../../theme/initial';
import { ThemeProvider } from '../../theme/theme';
import { storageKey } from './deferred';
import { MorningRecap, forgetSeen as forgetBriefingRecap, useMorning } from './index';
import { SEEN_KEY, readSeen, resetSeen, viewerOf } from './seen';
import {
  ALICE,
  EVENING,
  FRIDAY,
  HARBOR,
  LEDGER,
  MORNING,
  PRIVATE,
  SCOUT,
  THURSDAY,
  corrected,
  eveningMemory,
  graphOf,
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
    expect(await find('Pause')).toBeVisible();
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
    expect(await find('Pause')).toBeVisible();
    expect(button('Replay')).toHaveFocus();
    await userEvent.click(button('Skip to end'));
    expect(screen.getByText('After the changes')).toBeVisible();
    await userEvent.click(button('Replay'));
    await waitFor(() => {
      expect(screen.queryByText('After the changes')).not.toBeInTheDocument();
    });
    expect(button('Pause')).toBeVisible();
    await userEvent.click(button('Skip the replay'));
    expect(screen.queryByRole('slider')).not.toBeInTheDocument();
    expect(button('Watch your brain grow')).toHaveFocus();
  });

  it('brings the picture and the controls into view before it plays, each time', async () => {
    const memory = eveningMemory();
    await sleep(memory);
    visit(memory);
    /** The parts brought into view and the player's buttons pressed, in order. */
    let steps: (Element | string | null)[] = [];
    vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(function (this: Element) {
      steps.push(this);
    });
    const note = ({ target }: MouseEvent) => {
      if (target instanceof Element && target.closest('[data-recap-replay]'))
        steps.push(target.textContent);
    };
    document.addEventListener('click', note, true);
    onTestFinished(() => {
      document.removeEventListener('click', note, true);
    });
    const picture = () => screen.getByRole('img', { name: /^Map of the recap/ });
    await userEvent.click(await find('Watch your brain grow'));
    await find('Pause');
    const whole = picture().parentElement;
    expect(whole).toContainElement(button('Pause'));
    expect(steps).toEqual([whole, picture(), 'Play']);
    await userEvent.click(button('Skip to end'));
    await find('Play');
    steps = [];
    await userEvent.click(button('Replay'));
    await find('Pause');
    expect(steps).toEqual([whole, picture(), 'Restart']);
  });

  it('opens on the outcome when motion is reduced, and plays nothing by itself', async () => {
    window.localStorage.setItem(MOTION_KEY, 'reduce');
    const memory = eveningMemory();
    await sleep(memory);
    visit(memory);
    await userEvent.click(await find('Watch your brain grow'));
    expect(await screen.findByText('After the changes')).toBeVisible();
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

/** The seven quotes and message numbers of eval/writers, in Activity and detailed read. */
async function factory(receipts = runs, messages = reports) {
  const memory = eveningMemory();
  memory.viewer = { ...ALICE, vaults: { read: [HARBOR], write: [] } };
  const source = async (note: string, text: string) => {
    const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
    const checksum =
      'sha256:' +
      Array.from(new Uint8Array(bytes), (b) => b.toString(16).padStart(2, '0')).join('');
    return { loc: { note, vault: HARBOR, checksum }, text, truncated: false };
  };
  const ledger = await source('sources/runs.md', receipts);
  const quotes = await source('sources/reports.md', messages);
  memory.override = (route, args) => {
    if (route !== 'read' || args.vault !== HARBOR) return;
    if (args.note === ledger.loc.note) return ledger;
    if (args.note === quotes.loc.note) return quotes;
  };
  for (const [i, quote] of messages.trim().split('\n').slice(1).entries()) {
    const at = `m${String(i + 1)}`;
    const write = written(at, '2026-12-25T01:00:00Z', `agent:${at}`, 'berths.md', [
      `- [fact] ${quote} #stated (by:${at}@abcdef123456 2026-12-25) src:[[Reports]] @${at}`,
    ]);
    for (const line of write.lines) line.category = 'fact';
    memory.records[at + '-0'] = { sources: [{ target: 'Reports', at, resolved: true }] };
    memory.writes.push(write);
  }
  return memory;
}

describe('reports by receipt', () => {
  it('recognizes repeated IDs with identical fields in a different order', async () => {
    const memory = await factory(
      runs +
        '{"result":"pass","test":"guard-v1","run":"job-17","fixtures":["press-v2"],"assumptions":["power on"],"claim":"Guard closes"}\n',
      reports + '{"report":"bench","result":"pass","claim":"Guard closes","run":"job-17"}\n',
    );
    // The duplicate message is in the source only. The same seven writes landed.
    memory.writes.pop();
    visit(memory);
    await userEvent.click(await find('Group by receipt'));
    expect(
      screen.getByText('7 reports · 2 distinct visible runs · 2 with unknown origin'),
    ).toBeVisible();
    expect(screen.getByText('job-17 · pass · 4 reports')).toBeVisible();
    expect(screen.queryByText(/Conflicting receipts/)).toBeNull();
  });

  it('requires stated facts in both the raw quote and the Activity record', async () => {
    const memory = await factory();
    const original = memory.writes[0]?.lines[0];
    if (!original) throw new Error('Missing bench');
    const extra = written('lookalike', '2026-12-25T03:00:00Z', SCOUT, 'berths.md', [
      original.text.replace('[fact]', '[decision]'),
      original.text,
      original.text,
    ]);
    for (const [i, line] of extra.lines.entries()) {
      if (i !== 1) line.category = 'fact';
      if (i === 2) line.provenance = 'inferred';
      memory.records[line.line_id] = { sources: [{ target: 'Reports', at: 'm1', resolved: true }] };
    }
    memory.writes.push(extra);
    visit(memory);
    await userEvent.click(await find('Group by receipt'));
    expect(
      screen.getByText('7 reports · 2 distinct visible runs · 2 with unknown origin'),
    ).toBeVisible();
  });

  it('offers one Read further when both graph and receipt budgets run out', async () => {
    const memory = await factory();
    const original = memory.writes[0];
    if (!original) throw new Error('Missing bench');
    // The vault with the seven reports sorts last for source reads.
    for (let i = 0; i < 30; ++i) {
      const vault = 'team/a' + String(i);
      memory.viewer.vaults.read.push(vault);
      memory.vaults[vault] = { notes: { 'berths.md': 'Plan' }, edges: [] };
      memory.writes.push({ ...original, vault });
    }
    visit(memory);
    await userEvent.click(await find('Group by receipt'));
    expect(screen.getByText(/Some receipt sources were beyond/)).toBeVisible();
    expect(
      screen.getByText('7 reports · 0 distinct visible runs · 7 with unknown origin'),
    ).toBeVisible();
    await userEvent.click(button('Read further'));
    expect(
      await screen.findByText('7 reports · 2 distinct visible runs · 2 with unknown origin'),
    ).toBeVisible();
    expect(screen.queryByText(/Some receipt sources were beyond/)).toBeNull();
    expect(screen.queryByRole('button', { name: 'Read further' })).toBeNull();
  });

  it('counts the seven writers once per visible run, regardless of arrival order', async () => {
    const memory = await factory();
    visit(memory);
    await userEvent.click(await find('Group by receipt'));
    const summary = '7 reports · 2 distinct visible runs · 2 with unknown origin';
    expect(screen.getByText(summary)).toBeVisible();
    const pass = screen.getByText(/job-17 · pass · 4 reports/);
    expect(pass).toBeVisible();
    expect(screen.getByText(/job-18 · fail · 1 report/)).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Mark as seen' })).toBeNull();
    expect(screen.getByText(/"copy_of":"digest"/)).not.toBeVisible();
    await userEvent.click(pass);
    const details = pass.closest('details');
    if (!details) throw new Error('Missing run disclosure');
    expect(within(details).getByRole('link', { name: 'Inspect source: job-17' })).toHaveAttribute(
      'href',
      '/inspect?vault=team%2Fharbor&note=sources%2Fruns.md&at=2.034e0223',
    );
    const links = within(details).getAllByRole('link', {
      name: /^Inspect source: \{/,
    });
    expect(links.map((link) => link.getAttribute('href'))).toEqual(
      [1, 2, 3, 4].map(
        (i) => `/inspect?vault=team%2Fharbor&note=berths.md&line=m${String(i)}-0#evidence`,
      ),
    );
    expect(screen.getByText(/"copy_of":"digest"/)).toBeVisible();
    for (const [i, write] of memory.writes.reverse().entries())
      write.t = `2026-12-25T02:00:0${String(i)}Z`;
    await userEvent.click(button('Read the recap again'));
    await waitFor(() => expect(screen.getAllByRole('article')[0]).toHaveAccessibleName(/agent:m7/));
    expect(screen.getByText(summary)).toBeVisible();
    expect(screen.getByText(/job-17 · pass · 4 reports/)).toBeVisible();
    expect(screen.getByText(/job-18 · fail · 1 report/)).toBeVisible();
    expect(seenAt()).toBeNull();
  });

  it('keeps dissent on the same receipt visible, without grouping similar wording or a bad citation', async () => {
    const messages = reports.replace(
      '"report":"watch","run":"job-17","result":"pass"',
      '"report":"watch","run":"job-17","result":"fail"',
    );
    const memory = await factory(runs, messages);
    memory.records['m4-0'] = { sources: [{ target: 'Reports', at: 'm3', resolved: true }] };
    memory.writes.push(
      written('extra', '2026-12-25T03:00:00Z', SCOUT, 'berths.md', [
        'Guard closes. Job-17 passed.',
      ]),
    );
    visit(memory);
    await userEvent.click(await find('Group by receipt'));
    expect(
      screen.getByText('7 reports · 2 distinct visible runs · 3 with unknown origin'),
    ).toBeVisible();
    expect(screen.getByText('job-17 · pass · 3 reports · Also reported fail')).toBeVisible();
    expect(screen.getByText('Unknown origin · relay reported pass')).toBeVisible();
    await userEvent.click(button('Group by receipt'));
    await userEvent.click(button('Show 3 more: Agent writes'));
    expect(screen.getByText('Guard closes. Job-17 passed.')).toBeVisible();
  });

  it.each(['author', 'line', 'write'])(
    'retains dissent but marks a cut %s as partial',
    async (part) => {
      const memory = await factory();
      const last = memory.writes.at(-1);
      if (!last?.lines[0]) throw new Error('Missing rerun');
      // A burst of its own in the replay: among the other six its name goes under "4 more".
      last.t = '2026-12-25T02:00:00Z';
      if (part === 'line') last.lines[0].cut = true;
      else {
        last.author.actor = 'agent:withheld';
        if (part === 'author') last.author.cut = true;
        else last.cut = true;
      }
      visit(memory);
      await userEvent.click(await find('Group by receipt'));
      expect(
        screen.getByText(
          'Partial count · 7 reports · 1 distinct visible run · 3 with unknown origin',
        ),
      ).toBeVisible();
      expect(screen.getByText('Unknown origin · rerun reported fail')).toBeVisible();
      expect(document.body.innerHTML).not.toContain('withheld');
      await userEvent.click(button('Watch your brain grow'));
      const replay = document.querySelector('[data-recap-replay]');
      if (!(replay instanceof HTMLElement)) throw new Error('Missing replay');
      // In words: the observation stays, with a name only where its card shows one.
      const named = part === 'line';
      expect(
        within(replay)
          .getAllByRole('listitem')
          .map((burst) => burst.querySelector('p')?.textContent),
      ).toEqual([
        'Dec 25, 01:00: 6 observations, by agent:m1, agent:m2, agent:m3 and 3 more',
        `Dec 25, 02:00: 1 observation${named ? ', by agent:m7' : ''}`,
      ]);
      expect(replay).toHaveTextContent(
        `7 observations by ${named ? '7' : '6'} contributors, Dec 25, 01:00 to 02:00.`,
      );
      expect(within(replay).queryAllByText('1 change without a named contributor.')).toHaveLength(
        named ? 0 : 1,
      );
      expect(replay.innerHTML).not.toContain('withheld');
      expect(document.body.innerHTML).not.toContain('withheld');
    },
  );

  it('warns beside the counts when another Activity page is missing', async () => {
    const memory = await factory();
    const read = memory.override;
    memory.override = (route, args) =>
      route === 'activity'
        ? { writes: memory.writes.slice(0, 6), more: true }
        : read?.(route, args);
    visit(memory);
    await userEvent.click(await find('Group by receipt'));
    expect(screen.getByText(/Other reports and outcomes may be missing/)).toBeVisible();
    expect(
      screen.getByText(
        'Partial count · 6 reports · 1 distinct visible run · 2 with unknown origin',
      ),
    ).toBeVisible();
  });

  it('traces a late report to a source message from before the seen mark', async () => {
    const memory = await factory();
    const bench = memory.writes.find((write) => write.write_id === 'm1');
    const digest = memory.writes.find((write) => write.write_id === 'm3');
    if (!bench || !digest) throw new Error('Missing reports');
    bench.t = '2026-12-24T20:00:00Z';
    memory.writes = [bench];
    const evening = visit(memory, EVENING);
    await userEvent.click(await find('Mark as seen'));
    evening.unmount();
    digest.t = '2026-12-24T20:59:00Z';
    memory.writes.push(digest);
    visit(memory);
    await userEvent.click(await find('Group by receipt'));
    expect(
      screen.getByText('1 report · 1 distinct visible run · 0 with unknown origin'),
    ).toBeVisible();
    await userEvent.click(screen.getByText('job-17 · pass · 1 report'));
    expect(screen.getByText('Arrived late')).toBeVisible();
    expect(screen.getByText(/"copy_of":"bench"/)).toBeVisible();
    expect(screen.queryByText(/"report":"bench"/)).toBeNull();
    expect(counts()[1]).toBe('0');
  });

  it('rejects a changed receipt source and an unresolved citation', async () => {
    const memory = await factory();
    memory.records['m7-0'] = { sources: [{ target: 'Reports', at: 'm7', resolved: false }] };
    visit(memory);
    await userEvent.click(await find('Group by receipt'));
    expect(
      screen.getByText('7 reports · 1 distinct visible run · 3 with unknown origin'),
    ).toBeVisible();
    expect(screen.getByText('Unknown origin · rerun reported fail')).toBeVisible();
    const read = memory.override;
    memory.override = (route, args) => {
      const answer = read?.(route, args);
      if (args.note === 'sources/runs.md' && answer && typeof answer === 'object')
        return { ...answer, text: runs.replace('pass', 'fail') };
      return answer;
    };
    await userEvent.click(button('Read the recap again'));
    expect(
      await screen.findByText('7 reports · 0 distinct visible runs · 7 with unknown origin'),
    ).toBeVisible();
  });

  it('leaves copy cycles and conflicting receipt IDs unknown', async () => {
    const memory = await factory(
      runs +
        runs
          .trim()
          .slice(runs.trim().lastIndexOf('\n') + 1)
          .replace('fail', 'pass') +
        '\n',
      reports.replace('"copy_of":"bench"', '"copy_of":"relay"'),
    );
    visit(memory);
    await userEvent.click(await find('Group by receipt'));
    expect(
      screen.getByText('7 reports · 1 distinct visible run · 5 with unknown origin'),
    ).toBeVisible();
    expect(screen.getByText('Unknown origin · rerun reported fail')).toBeVisible();
    expect(screen.getByText('Conflicting receipts for job-18 · fail, pass')).toBeVisible();
  });

  it('keeps unavailable receipts unknown and never borrows a hidden writer or error', async () => {
    const memory = await factory();
    memory.writes.push(
      written('secret', '2026-12-25T01:00:00Z', 'agent:secret', 'diary.md', ['private'], PRIVATE),
    );
    const read = memory.override;
    memory.override = (route, args) =>
      args.note === 'sources/runs.md'
        ? new ApiError(404, 'not_found', 'agent:secret')
        : read?.(route, args);
    visit(memory);
    await userEvent.click(await find('Group by receipt'));
    expect(
      screen.getByText('7 reports · 0 distinct visible runs · 7 with unknown origin'),
    ).toBeVisible();
    expect(text()).not.toContain('secret');
    expect(document.body.innerHTML).not.toContain('secret');
    expect(memory.calls.some(({ args }) => JSON.stringify(args).includes(PRIVATE))).toBe(false);
    expect(screen.getAllByText(/Unknown origin · /)).toHaveLength(7);
  });
});

describe('unresolved only', () => {
  const toggle = async () => userEvent.click(await find('Unresolved only'));
  const decision = 'abcdef123456';

  function ask(memory: NightMemory, id: string, words: string, category = 'question') {
    const write = written(id, '2026-12-25T06:00:00Z', SCOUT, 'tides.md', [words]);
    for (const line of write.lines) line.category = category;
    memory.writes.push(write);
    return write;
  }

  function dispute(memory: NightMemory) {
    const plan = written('plan', '2026-12-20T11:00:00Z', SCOUT, 'berths.md', [
      'Use the east berth.',
    ]);
    for (const line of plan.lines) line.line_id = decision;
    memory.byHand.push(plan);
    ask(
      memory,
      'dispute',
      'The east berth is closed. [[Berth plan#^abcdef123456]]',
      'contradiction',
    );
    memory.records['dispute-0'] = {
      pointers: [{ type: 'contradicts', target: 'Berth plan', line_id: decision, resolved: true }],
      sources: [{ target: 'Notice', resolved: true }],
    };
  }

  const due = '2026-12-28';
  async function defer() {
    fireEvent.change(screen.getByLabelText('Defer until'), { target: { value: due } });
    await userEvent.click(button('Defer'));
    expect(screen.getByText('Deferred until 2026-12-28')).toBeVisible();
  }

  it('shows a late correction while collapsed and preserves the seen mark and deferral on expansion', async () => {
    const memory = await factory();
    const evening = visit(memory, EVENING);
    await userEvent.click(await find('Mark as seen'));
    evening.unmount();
    ask(memory, 'ask', 'When can we dock?');
    visit(memory);
    await toggle();
    await defer();
    const saved = localStorage.getItem(storageKey(viewerOf(memory.viewer)));
    await userEvent.click(button('Group by receipt'));
    memory.writes.push(
      written('fix', '2026-12-24T20:59:00Z', SCOUT, 'berths.md', ['The guard failed on retry.']),
    );
    memory.replacedBy['m1-0'] = ['fix-0'];
    await userEvent.click(button('Read the recap again'));
    expect(
      await screen.findByRole('link', { name: 'Open replacement: The guard failed on retry.' }),
    ).toBeVisible();
    const pass = screen.getByText(/job-17 · pass · 4 reports/);
    await userEvent.click(pass);
    await userEvent.click(pass);
    expect(seenAt()).toBe(EVENING);
    expect(localStorage.getItem(storageKey(viewerOf(memory.viewer)))).toBe(saved);
    await toggle();
    expect(screen.getByText('Deferred until 2026-12-28')).toBeVisible();
  });

  it('briefing-1: a deferred question survives a seen mark and restart, then returns at local midnight', async () => {
    const memory = eveningMemory();
    ask(memory, 'ask', 'When can we dock?');
    const first = visit(memory);
    await toggle();
    await defer();
    expect(seenAt()).toBeNull();
    const entry = localStorage.getItem(storageKey(viewerOf(ALICE)));
    expect(entry).toContain('ask-0');
    expect(entry).not.toContain('When can we dock?');
    expect(screen.queryByText('Unanswered question')).toBeNull();
    await toggle();
    await userEvent.click(button('Mark as seen'));
    first.unmount();

    visit(memory, new Date(2026, 11, 27, 23, 59).getTime());
    await toggle();
    expect(counts()[1]).toBe('0');
    expect(screen.queryByText('Unanswered question')).toBeNull();
    expect(screen.getByText('Deferred until 2026-12-28')).toBeVisible();
    vi.setSystemTime(new Date(2026, 11, 28));
    fireEvent(document, new Event('visibilitychange'));
    expect(screen.getByText('Due today')).toBeVisible();
    expect(screen.getByText('Unanswered question')).toBeVisible();
    expect(seenAt()).toBe(MORNING);
    expect(new Set(memory.calls.map(({ tool }) => tool))).toEqual(
      new Set(['activity', 'graph', 'read', 'links']),
    );
  });

  it('checks the exact linked decision for a new rebuttal before the due date', async () => {
    const memory = eveningMemory();
    dispute(memory);
    const first = visit(memory);
    await toggle();
    await defer();
    first.unmount();
    memory.override = (tool, args) =>
      tool === 'links' && args['line_id'] === decision
        ? {
            more: false,
            edges: [
              {
                kind: 'relation',
                name: 'contradicts',
                depth: 1,
                from: {
                  vault: HARBOR,
                  note: 'cranes/east.md',
                  line_id: 'abcdef999999',
                  checksum: 'b',
                },
                to: { vault: HARBOR, note: 'berths.md', line_id: decision, checksum: 'a' },
              },
            ],
          }
        : undefined;
    visit(memory, new Date(2026, 11, 27).getTime());
    expect(await screen.findByText(/Deferred items need attention/)).toBeVisible();
    await toggle();
    expect(screen.getByText('Evidence changed')).toBeVisible();
    expect(screen.getByText('Disagreement')).toBeVisible();
    await userEvent.click(button('Undo defer'));
    expect(screen.queryByText('Evidence changed')).toBeNull();
    expect(screen.getByText('Disagreement')).toBeVisible();
    expect(seenAt()).toBeNull();
  });

  it('brings a deferred item back when linked validity ends at midnight without a fetch', async () => {
    const memory = eveningMemory();
    dispute(memory);
    memory.records[decision] = { valid: { from: '2026-12-20', to: '2026-12-27' } };
    visit(memory);
    await toggle();
    await defer();
    const calls = memory.calls.length;
    vi.setSystemTime(new Date(2026, 11, 27));
    fireEvent(document, new Event('visibilitychange'));
    expect(screen.getByText('Evidence changed')).toBeVisible();
    expect(screen.getByText('Disagreement')).toBeVisible();
    expect(memory.calls).toHaveLength(calls);
  });

  it('checks a carried line directly when a partial graph omits its note', async () => {
    const memory = eveningMemory();
    ask(memory, 'ask', 'When can we dock?');
    const first = visit(memory);
    await toggle();
    await defer();
    first.unmount();
    memory.override = (tool, args) =>
      tool === 'graph' && args['vault'] === HARBOR
        ? {
            vaults: [{ id: HARBOR, notes: 3, folders: [] }],
            edges: [],
            reefs: [],
            ticks: [],
            cut: true,
            more: false,
          }
        : undefined;
    visit(memory, new Date(2026, 11, 27).getTime());
    await toggle();
    expect(text()).toContain('The list may be incomplete');
    expect(text()).not.toContain('Question unavailable');
    const active = screen.getByRole('region', { name: /^What still needs a decision/ });
    expect(within(active).getByRole('link')).toHaveAttribute(
      'href',
      '/inspect?vault=team%2Fharbor&note=tides.md&line=ask-0#evidence',
    );
    expect(button('Undo defer')).toBeVisible();
    expect(memory.calls.some(({ tool }) => tool === 'note_append')).toBe(false);
  });

  it('keeps a readable reminder inspectable when a different vault denies access', async () => {
    const memory = eveningMemory();
    dispute(memory);
    const first = visit(memory);
    await toggle();
    await defer();
    first.unmount();
    memory.override = (tool, args) =>
      tool === 'graph' && args['vault'] === PRIVATE
        ? new ApiError(404, 'not_found', 'not readable')
        : undefined;
    visit(memory, new Date(2026, 11, 27).getTime());
    await toggle();
    expect(text()).toContain('The list may be incomplete');
    expect(screen.getByRole('heading', { name: 'Use the east berth.' })).toBeVisible();
    expect(screen.getByText('Disagreement')).toBeVisible();
    expect(text()).not.toMatch(/No verified decision link|Resolution not checked/);
    expect(button('Undo defer')).toBeVisible();
  });

  it('never resolves a decision title from a cut listing of that vault', async () => {
    const memory = eveningMemory();
    dispute(memory);
    memory.override = (route, { vault }) =>
      route === 'graph' && vault === HARBOR
        ? { ...graphOf(memory, { vault: HARBOR }), cut: true }
        : undefined;
    visit(memory);
    await toggle();
    expect(text()).toContain('No verified decision link');
    expect(text()).toContain('Resolution not checked');
    expect(text()).not.toContain('Use the east berth.');
  });

  it('does not try a saved path after the graph denies its vault', async () => {
    const memory = eveningMemory();
    ask(memory, 'ask', 'When can we dock?');
    const first = visit(memory);
    await toggle();
    await defer();
    first.unmount();
    memory.calls.length = 0;
    memory.override = (tool, args) =>
      tool === 'graph' && args['vault'] === HARBOR
        ? new ApiError(404, 'not_found', 'not readable')
        : undefined;
    visit(memory, new Date(2026, 11, 27).getTime());
    await toggle();
    expect(text()).toContain('The list may be incomplete');
    expect(text()).not.toMatch(/When can we dock|Undo defer|Question unavailable/);
    expect(memory.calls.some(({ tool }) => tool === 'read' || tool === 'links')).toBe(false);
  });

  it('keeps a verified deferral through an unrelated gap in detailed records', async () => {
    const memory = eveningMemory();
    ask(memory, 'ask', 'When can we dock?');
    const first = visit(memory);
    await toggle();
    await defer();
    first.unmount();
    ask(memory, 'other', 'Which crane?').note = 'cranes/east.md';
    memory.override = (tool, args) =>
      tool === 'read' && args['note'] === 'cranes/east.md'
        ? new ApiError(503, 'network', 'try again')
        : undefined;
    visit(memory);
    await toggle();
    expect(text()).toContain('The list may be incomplete');
    expect(screen.getByText('Resolution not checked')).toBeVisible();
    expect(screen.getByText('Deferred until 2026-12-28')).toBeVisible();
    expect(screen.queryByText('Unanswered question')).toBeNull();
  });

  it('keeps a complete question list when only a prospective deferral check fails', async () => {
    const memory = eveningMemory();
    ask(memory, 'ask', 'When can we dock?');
    memory.override = (tool) => (tool === 'links' ? { more: true, edges: [] } : undefined);
    visit(memory);
    await toggle();
    expect(text()).not.toContain('The list may be incomplete');
    expect(screen.getByText('Unanswered question')).toBeVisible();
    expect(text()).toContain('Cannot defer until the evidence can be checked');
    expect(screen.queryByRole('button', { name: 'Defer' })).toBeNull();
  });

  it('shows the current record when a carried line no longer has a question category', async () => {
    const memory = eveningMemory();
    const original = ask(memory, 'ask', 'When can we dock?');
    const first = visit(memory);
    await toggle();
    await defer();
    first.unmount();
    for (const line of original.lines) {
      line.category = 'fact';
      line.text = 'Dock at noon.';
    }
    visit(memory, new Date(2026, 11, 27).getTime());
    await toggle();
    expect(text()).not.toMatch(/Question unavailable|When can we dock|Unanswered question/);
    expect(screen.getByText('Line changed')).toBeVisible();
    expect(screen.getByRole('link', { name: 'Inspect source: Dock at noon.' })).toBeVisible();
  });

  it('reports a failed Briefing forget and retries removing the deferrals', async () => {
    const memory = eveningMemory();
    ask(memory, 'ask', 'When can we dock?');
    visit(memory);
    await toggle();
    await defer();
    const viewer = viewerOf(ALICE);
    vi.spyOn(Storage.prototype, 'removeItem')
      .mockImplementationOnce(() => undefined)
      .mockImplementationOnce(() => {
        throw new Error('refused');
      });
    act(() => {
      expect(forgetBriefingRecap(viewer)).toBe(false);
    });
    expect(screen.getByRole('alert')).toHaveTextContent('could not clear your deferrals');
    expect(localStorage.getItem(storageKey(viewer))).not.toBeNull();
    await userEvent.click(button('Clear deferrals'));
    expect(localStorage.getItem(storageKey(viewer))).toBeNull();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('keeps another project separate and never restores a revoked question from storage', async () => {
    const memory = eveningMemory();
    const hidden = ask(memory, 'secret', 'Private question?');
    hidden.vault = PRIVATE;
    hidden.note = 'diary.md';
    const first = visit(memory);
    await toggle();
    await defer();
    first.unmount();
    ask(memory, 'other', 'Public question?');
    memory.viewer = { ...ALICE, vaults: { read: [HARBOR], write: [] } };
    memory.calls.length = 0;
    const second = visit(memory);
    await toggle();
    expect(text()).toContain('Public question?');
    expect(text()).not.toMatch(/Private question|diary|Deferred until|Undo defer/);
    expect(JSON.stringify(memory.calls)).not.toContain('diary');
    second.unmount();
    memory.viewer = ALICE;
    visit(memory);
    await toggle();
    expect(text()).toContain('Private question?');
    expect(button('Undo defer')).toBeVisible();
    expect(screen.getByText('Deferred until 2026-12-28')).toBeVisible();
  });

  it('keeps the item visible when the evidence check is partial', async () => {
    const memory = eveningMemory();
    ask(memory, 'ask', 'When can we dock?');
    const first = visit(memory);
    await toggle();
    await defer();
    first.unmount();
    memory.override = (tool) => (tool === 'links' ? { more: true, edges: [] } : undefined);
    visit(memory);
    await toggle();
    expect(text()).toContain('The list may be incomplete');
    expect(screen.getByText('Unanswered question')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Defer' })).toBeNull();
  });

  it('defers only one copy of a line in two projects, for this viewer alone', async () => {
    const memory = eveningMemory();
    ask(memory, 'ask', 'When can we dock?');
    const first = visit(memory);
    await toggle();
    await defer();
    first.unmount();
    const copy = ask(memory, 'copy', 'When can we dock?');
    copy.note = 'cranes/east.md';
    for (const line of copy.lines) line.line_id = 'ask-0';
    const other = ask(memory, 'other', 'When can we dock?');
    other.vault = PRIVATE;
    for (const line of other.lines) line.line_id = 'ask-0';
    const personal = memory.vaults[PRIVATE];
    if (!personal) throw new Error('missing personal vault');
    personal.notes['tides.md'] = 'Other tides';
    const second = visit(memory);
    await toggle();
    const active = screen.getByRole('region', { name: /^What still needs a decision/ });
    expect(
      within(active)
        .getAllByRole('link')
        .map((link) => link.getAttribute('href'))
        .sort(),
    ).toEqual([
      '/inspect?vault=person%2Falice&note=tides.md&line=ask-0#evidence',
      '/inspect?vault=team%2Fharbor&note=cranes%2Feast.md&line=ask-0#evidence',
    ]);
    expect(screen.getByText('Deferred until 2026-12-28')).toBeVisible();
    second.unmount();
    memory.viewer = {
      ...ALICE,
      caller: { ...ALICE.caller, actor: 'person:bob', chain: ['person:bob'] },
    };
    visit(memory);
    await toggle();
    expect(screen.getAllByText('Unanswered question')).toHaveLength(3);
    expect(screen.queryByRole('button', { name: 'Undo defer' })).toBeNull();
  });

  it('keeps unrelated deferrals when another project has missing support or incomplete links', async () => {
    const memory = eveningMemory();
    ask(memory, 'ask', 'When can we dock?');
    const first = visit(memory);
    await toggle();
    await defer();
    first.unmount();
    const other = ask(memory, 'other', 'Find the source?');
    other.vault = PRIVATE;
    other.note = 'diary.md';
    memory.records['other-0'] = { sources: [{ target: 'Notice', resolved: false }] };
    const second = visit(memory);
    await toggle();
    expect(screen.getByText('Deferred until 2026-12-28')).toBeVisible();
    expect(text()).toContain('Missing support. A citation could not be verified.');
    expect(text()).not.toContain('The list may be incomplete');
    second.unmount();
    memory.override = (tool, args) =>
      tool === 'links' && args['vault'] === PRIVATE ? { more: true } : undefined;
    visit(memory);
    await toggle();
    expect(text()).toContain('The list may be incomplete');
    expect(screen.getByText('Deferred until 2026-12-28')).toBeVisible();
    expect(screen.getByText('Unanswered question')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Defer' })).toBeNull();
  });

  it('checks a deferral made in another tab before the seen cutoff, and handles Forget separately', async () => {
    const memory = eveningMemory();
    ask(memory, 'ask', 'When can we dock?');
    const first = visit(memory);
    await toggle();
    await defer();
    await toggle();
    await userEvent.click(button('Mark as seen'));
    first.unmount();
    const key = storageKey(viewerOf(ALICE));
    const entry = localStorage.getItem(key);
    if (!entry) throw new Error('missing deferral');
    localStorage.removeItem(key);
    visit(memory, MORNING + 60_000);
    await toggle();
    expect(text()).toContain('No open questions');
    localStorage.setItem(key, entry);
    fireEvent(window, new StorageEvent('storage', { key, newValue: entry }));
    expect(text()).not.toContain('Question unavailable');
    expect(await screen.findByText('Deferred until 2026-12-28')).toBeVisible();
    await userEvent.click(screen.getByText('What the recap counts, and what it keeps'));
    await userEvent.click(button('Forget the last recap'));
    expect(seenAt()).toBeNull();
    expect(localStorage.getItem(key)).toBe(entry);
  });

  it('checks source checksums independently of unrelated writes to the same note', async () => {
    const memory = eveningMemory();
    ask(memory, 'ask', 'When can we dock?');
    memory.records['ask-0'] = { sources: [{ target: 'Pilot call', resolved: true }] };
    let checksum = 'original';
    memory.override = (tool) =>
      tool === 'links'
        ? {
            more: false,
            edges: [
              {
                name: 'src',
                kind: 'relation',
                depth: 1,
                from: {
                  vault: HARBOR,
                  note: 'tides.md',
                  line_id: 'ask-0',
                  checksum: String(memory.writes.length),
                },
                to: { vault: HARBOR, note: 'sources/pilot-call.md', checksum },
              },
            ],
          }
        : undefined;
    const first = visit(memory);
    await toggle();
    await defer();
    first.unmount();
    memory.writes.push(written('extra', '2026-12-25T06:30:00Z', SCOUT, 'tides.md', ['Routine']));
    visit(memory);
    await toggle();
    expect(screen.getByText('Deferred until 2026-12-28')).toBeVisible();
    checksum = 'revised';
    await userEvent.click(button('Read the recap again'));
    expect(await screen.findByText('Evidence changed')).toBeVisible();
  });

  it('resurfaces on a live refresh when code cited by a decision is gone', async () => {
    const memory = eveningMemory();
    dispute(memory);
    memory.records[decision] = {
      anchors: [{ anchor: 'code://repo/main.rs', line: 1, basis: 'blob', drift: 'none' }],
    };
    visit(memory);
    await toggle();
    await defer();
    memory.records[decision] = {
      anchors: [{ anchor: 'code://repo/main.rs', line: 1, basis: 'blob', drift: 'gone' }],
    };
    fireEvent(window, new Event('focus'));
    expect(await screen.findByText('Evidence changed')).toBeVisible();
    expect(text()).not.toContain('The list may be incomplete');
  });

  it('reports bad storage and failure to clear it without losing an open question', async () => {
    const memory = eveningMemory();
    ask(memory, 'ask', 'When can we dock?');
    const key = storageKey(viewerOf(ALICE));
    localStorage.setItem(key, '{');
    visit(memory);
    await toggle();
    expect(screen.getByRole('alert')).toHaveTextContent('could not read your deferrals');
    expect(screen.getByText('Unanswered question')).toBeVisible();
    vi.spyOn(Storage.prototype, 'removeItem').mockImplementationOnce(() => {
      throw new Error('disabled');
    });
    await userEvent.click(button('Clear deferrals'));
    expect(screen.getByRole('alert')).toHaveTextContent('could not clear');
    await userEvent.click(button('Clear deferrals'));
    expect(localStorage.getItem(key)).toBeNull();
    expect(button('Defer')).toBeDisabled();
  });

  it('shows an unavailable older question without replaying its words and lets Briefing forget it', async () => {
    const memory = eveningMemory();
    ask(memory, 'ask', 'When can we dock?');
    const first = visit(memory);
    await toggle();
    await defer();
    first.unmount();
    memory.writes = [];
    visit(memory, new Date(2026, 11, 27).getTime());
    await toggle();
    expect(text()).toContain('The list may be incomplete');
    expect(text()).not.toMatch(/When can we dock|No open questions/);
    expect(screen.getByText('Question unavailable')).toBeVisible();
    act(() => {
      expect(forgetBriefingRecap(viewerOf(ALICE))).toBe(true);
    });
    expect(screen.queryByRole('button', { name: 'Undo defer' })).toBeNull();
    expect(localStorage).toHaveLength(0);
  });

  it('rejects past days and leaves a question open when the browser refuses to store it', async () => {
    const memory = eveningMemory();
    ask(memory, 'ask', 'When can we dock?');
    visit(memory);
    await toggle();
    const field = screen.getByLabelText('Defer until');
    fireEvent.change(field, { target: { value: '2026-12-23' } });
    expect(button('Defer')).toBeDisabled();
    fireEvent.change(field, { target: { value: due } });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('full');
    });
    await userEvent.click(button('Defer'));
    expect(screen.getByRole('alert')).toHaveTextContent('could not save');
    expect(screen.getByText('Unanswered question')).toBeVisible();
    expect(localStorage).toHaveLength(0);
  });

  it('reports a verified answer outside the window separately from unresolved work', async () => {
    const memory = eveningMemory();
    ask(memory, 'ask', 'When can we dock?');
    const first = visit(memory);
    await toggle();
    await defer();
    first.unmount();
    memory.byHand.push(written('answer', '2026-12-25T07:00:00Z', SCOUT, 'berths.md', ['Noon.']));
    memory.replacedBy['ask-0'] = ['answer-0'];
    visit(memory, new Date(2026, 11, 27).getTime());
    await toggle();
    expect(screen.getByText('No longer open')).toBeVisible();
    expect(screen.queryByText('Unanswered question')).toBeNull();
    expect(button('Undo defer')).toBeVisible();
  });

  it('briefing-1: finds one question after 100 routine writes without advancing the recap', async () => {
    const memory = eveningMemory();
    const { unmount } = visit(memory, EVENING);
    await userEvent.click(await find('Mark as seen'));
    unmount();
    for (let i = 0; i < 100; i++)
      memory.writes.push(
        written(String(i), '2026-12-25T04:00:00Z', SCOUT, 'berths.md', ['Routine']),
      );
    ask(memory, 'ask', 'When can we dock?');
    visit(memory);
    await screen.findAllByText('Routine');
    const stored = JSON.stringify(localStorage);
    const calls = memory.calls.length;
    await toggle();
    expect(button('Unresolved only')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.queryByRole('button', { name: 'Mark as seen' })).not.toBeInTheDocument();
    expect(text()).not.toContain('Routine');
    expect(screen.getByText('Unanswered question')).toBeVisible();
    expect(screen.getByRole('link', { name: 'Inspect source: When can we dock?' })).toHaveAttribute(
      'href',
      '/inspect?vault=team%2Fharbor&note=tides.md&line=ask-0#evidence',
    );
    await toggle();
    expect(screen.getAllByText('Routine')).toHaveLength(5);
    expect(button('Mark as seen')).toBeVisible();
    expect(seenAt()).toBe(EVENING);
    expect(JSON.stringify(localStorage)).toBe(stored);
    expect(memory.calls).toHaveLength(calls);
  });

  it('groups on the cited line, distinguishing disagreement from missing support and keeping late arrivals', async () => {
    const memory = eveningMemory();
    await sleep(memory);
    dispute(memory);
    ask(memory, 'ask', 'Can we dock? [[Berth plan#^abcdef123456]]').t = '2026-12-24T20:59:00Z';
    memory.records['ask-0'] = { sources: [{ target: 'Notice', resolved: false }] };
    visit(memory);
    await toggle();
    const group = screen.getByRole('article', { name: 'Use the east berth.' });
    expect(group).toHaveTextContent('Disagreement');
    expect(group).toHaveTextContent('Missing support. A citation could not be verified.');
    expect(group).toHaveTextContent('Arrived late');
    expect(within(group).getAllByRole('link')).toHaveLength(3);
    expect(
      within(group).getByRole('link', { name: 'Inspect source: Use the east berth.' }),
    ).toHaveAttribute(
      'href',
      '/inspect?vault=team%2Fharbor&note=berths.md&line=abcdef123456#evidence',
    );
    expect(seenAt()).toBe(EVENING);
  });

  it('leaves an ambiguous citation ungrouped and does not guess a resolution', async () => {
    const memory = eveningMemory();
    dispute(memory);
    const harbor = memory.vaults[HARBOR];
    if (!harbor) throw new Error('missing fixture vault');
    harbor.notes['other.md'] = 'Berth plan';
    visit(memory);
    await toggle();
    expect(text()).toContain('No verified decision link');
    expect(text()).toContain('Resolution not checked');
    expect(text()).not.toContain('Use the east berth.');
    expect(screen.getAllByRole('link')).toHaveLength(1);
  });

  it('checks each disputed target once and leaves a standalone disagreement open', async () => {
    const memory = eveningMemory();
    dispute(memory);
    const objection = memory.writes[0]?.lines[0];
    if (!objection) throw new Error('missing dispute');
    objection.text += ' See [[Berth plan#^abcdef123456]] again.';
    ask(memory, 'other', 'The tide table disagrees.', 'contradiction');
    memory.byHand.push(
      written('answer', '2026-12-25T07:00:00Z', SCOUT, 'berths.md', ['Dock elsewhere.']),
    );
    memory.replacedBy[decision] = ['answer-0'];
    visit(memory);
    await toggle();
    expect(text()).not.toMatch(/east berth|incomplete|Resolution not checked/);
    expect(text()).toContain('The tide table disagrees.');
    expect(screen.getByText('Disagreement')).toBeVisible();
  });

  it('does not settle a dispute if another disputed line still stands', async () => {
    const memory = eveningMemory();
    dispute(memory);
    const objection = memory.writes[0]?.lines[0];
    if (!objection) throw new Error('missing dispute');
    objection.text += ' Also [[Berth plan#^abcdef123457]].';
    memory.records['dispute-0']?.pointers?.push({
      type: 'contradicts',
      target: 'Berth plan',
      line_id: 'abcdef123457',
      resolved: true,
    });
    const other = written('other', '2026-12-20T12:00:00Z', SCOUT, 'berths.md', ['Unload at dawn.']);
    for (const line of other.lines) line.line_id = 'abcdef123457';
    memory.byHand.push(
      other,
      written('answer', '2026-12-25T07:00:00Z', SCOUT, 'berths.md', ['Dock elsewhere.']),
    );
    memory.replacedBy[decision] = ['answer-0'];
    visit(memory);
    await toggle();
    expect(screen.getByRole('article', { name: 'Unload at dawn.' })).toHaveTextContent(
      'Disagreement',
    );
    expect(text()).not.toContain('incomplete');
  });

  it('keeps a stale citation local to the question when the whole note was read', async () => {
    const memory = eveningMemory();
    overnight(memory);
    ask(memory, 'ask', 'Can we dock? [[Berth plan#^deadbeef1234]]');
    visit(memory);
    await find('Unresolved only');
    expect(text()).not.toContain('Not every line below was checked');
    await toggle();
    expect(text()).toContain('No verified decision link');
    expect(text()).toContain('The list may be incomplete');
  });

  it('reports missing lines in a late write even when interval counts are complete', async () => {
    const memory = eveningMemory();
    await sleep(memory);
    memory.writes.push(written('gone', '2026-12-24T20:59:00Z', SCOUT, 'tides.md', []));
    visit(memory);
    await toggle();
    expect(text()).toContain('The list may be incomplete');
    expect(text()).not.toContain('No open questions');
  });

  it('honors a verified answer even when a later correction was unavailable', async () => {
    const memory = eveningMemory();
    ask(memory, 'ask', 'When can we dock?');
    memory.byHand.push(
      written('answer', '2026-12-25T07:00:00Z', SCOUT, 'berths.md', ['At noon.']),
      written('later', '2026-12-25T07:01:00Z', SCOUT, 'cranes/east.md', ['At one.']),
    );
    memory.replacedBy['ask-0'] = ['answer-0'];
    memory.replacedBy['answer-0'] = ['later-0'];
    memory.override = (route, { note }) =>
      route === 'read' && note === 'cranes/east.md'
        ? new ApiError(503, 'network', 'busy')
        : undefined;
    visit(memory);
    await toggle();
    expect(text()).toContain('The list may be incomplete');
    expect(text()).not.toContain('When can we dock?');
  });

  it('keeps the question with an unknown status when the evidence read fails', async () => {
    const memory = eveningMemory();
    ask(memory, 'ask', 'When can we dock?');
    memory.override = (route) =>
      route === 'read' ? new ApiError(503, 'network', 'busy') : undefined;
    visit(memory);
    await toggle();
    expect(text()).toContain('The list may be incomplete');
    expect(text()).toContain('Resolution not checked');
    expect(text()).toContain('When can we dock?');
    expect(text()).not.toMatch(/No open questions|Missing support|Unanswered question/);
  });

  it('keeps a dispute until the cited decision is replaced and drops a directly answered question', async () => {
    const memory = eveningMemory();
    await sleep(memory);
    dispute(memory);
    ask(memory, 'ask', 'When can we dock?');
    memory.byHand.push(
      written('answer', '2026-12-25T07:00:00Z', SCOUT, 'berths.md', [
        'Use the west berth.',
        'At noon.',
      ]),
    );
    memory.replacedBy[decision] = ['answer-0'];
    memory.replacedBy['ask-0'] = ['answer-1'];
    memory.records['answer-0'] = { valid: { from: '2026-12-26' } };
    visit(memory);
    await toggle();
    expect(text()).toContain('Disagreement');
    expect(text()).not.toContain('When can we dock?');
    vi.setSystemTime(MORNING + 2 * 86_400_000);
    await userEvent.click(button('Read the recap again'));
    await screen.findByText(/No open questions or disagreements/);
    expect(text()).not.toContain('The east berth is closed.');
  });

  it('withholds denied vaults and never reports an empty result for a partial reading', async () => {
    const memory = eveningMemory();
    const hidden = ask(memory, 'secret', 'Private question?');
    hidden.vault = PRIVATE;
    hidden.note = 'diary.md';
    memory.override = (route, { vault }) =>
      route === 'graph' && vault === PRIVATE
        ? new ApiError(404, 'not_found', 'not readable')
        : undefined;
    visit(memory);
    await toggle();
    expect(text()).toContain('The list may be incomplete');
    expect(text()).not.toMatch(/Private question|diary|No open questions/);
    expect(memory.calls.some(({ tool }) => tool === 'read')).toBe(false);
  });
});

describe('a line that a later one replaced', () => {
  /** The row of a line, by its own words. */
  const row = async (words: string) => {
    const source = await screen.findByRole('link', { name: `Inspect source: ${words}` });
    const item = source.closest('li');
    if (!item) throw new Error(`no row for ${words}`);
    return item;
  };
  const mark = (item: Element) => item.querySelector('[data-mark="superseded"]');

  it.each([0, 4, 12, 40])(
    'is marked, with its correction beside it, when that comes after %i other writes',
    async (later) => {
      const memory = eveningMemory();
      corrected(memory, later);
      visit(memory);
      const old = await row(THURSDAY);
      expect(mark(old)).toHaveTextContent(/^superseded$/);
      expect(screen.getAllByRole('article')[0]).toContainElement(old);
      expect(within(old).getByText(THURSDAY).parentElement).toHaveClass('line-through');
      expect(old).toHaveTextContent('Replaced by');
      expect(within(old).getByText(FRIDAY)).toBeVisible();
      expect(
        within(old).getByRole('link', { name: `Open replacement: ${FRIDAY}` }),
      ).toHaveAttribute('href', '/inspect?vault=team%2Fharbor&note=kestrel.md&line=new-0');
      // Nothing else is marked: not the correction, and no line that still holds.
      expect(document.querySelectorAll('[data-mark="superseded"]')).toHaveLength(1);
      expect(text()).not.toContain('Not checked');
      expect(counts()[1]).toBe(String(later + 2));
    },
  );

  it('names a correction that a person wrote, which no agent write shows', async () => {
    const memory = eveningMemory();
    memory.writes.push(written('old', '2026-12-25T01:00:00Z', SCOUT, 'tides.md', [THURSDAY]));
    memory.byHand.push(written('hand', '2026-12-25T03:00:00Z', SCOUT, 'berths.md', [FRIDAY]));
    memory.replacedBy['old-0'] = ['hand-0'];
    visit(memory);
    const old = await row(THURSDAY);
    expect(mark(old)).toBeVisible();
    // It is in another note, so the note is named.
    expect(old).toHaveTextContent('Replaced in Berth plan by');
    expect(old).toHaveTextContent(FRIDAY);
    expect(screen.getAllByRole('article')).toHaveLength(1);
  });

  it('marks a write that arrived late as well', async () => {
    const memory = eveningMemory();
    const { unmount } = visit(memory, EVENING);
    await userEvent.click(await find('Mark as seen'));
    unmount();
    memory.writes.push(
      written('old', '2026-12-24T20:59:00Z', SCOUT, 'tides.md', [THURSDAY]),
      written('new', '2026-12-25T03:00:00Z', SCOUT, 'tides.md', [FRIDAY]),
    );
    memory.replacedBy['old-0'] = ['new-0'];
    visit(memory);
    const old = await row(THURSDAY);
    expect(await screen.findByRole('region', { name: /^Arrived late/ })).toContainElement(old);
    expect(mark(old)).toBeVisible();
    expect(old).toHaveTextContent(FRIDAY);
  });

  it('is not marked before the day its replacement starts, and is from then on', async () => {
    const memory = eveningMemory();
    corrected(memory, 0);
    // Days enough for every time zone: it is the 24th in some while it is the 25th in others.
    memory.records['old-0'] = { valid: { from: '2026-12-25', to: '2026-12-28' } };
    memory.records['new-0'] = { valid: { from: '2026-12-28' } };
    visit(memory);
    const old = await row(THURSDAY);
    expect(mark(old)).toBeNull();
    expect(old).toHaveTextContent('Will be replaced from 2026-12-28 by');
    expect(old).toHaveTextContent(FRIDAY);
    vi.setSystemTime(MORNING + 5 * 86_400_000);
    act(() => {
      document.dispatchEvent(new Event('visibilitychange'));
    });
    expect(mark(await row(THURSDAY))).toBeVisible();
    expect(await row(THURSDAY)).not.toHaveTextContent('Will be');
  });

  it('counts replacements that disagree and names each of the first three', async () => {
    const memory = eveningMemory();
    corrected(memory, 0);
    const days = ['Monday', 'Tuesday', 'Wednesday', 'Sunday'];
    memory.writes.push(written('more', '2026-12-25T04:00:00Z', LEDGER, 'kestrel.md', days));
    memory.replacedBy['old-0'] = days.map((_, i) => `more-${String(i)}`);
    visit(memory);
    const old = await row(THURSDAY);
    expect(mark(old)).toHaveTextContent('superseded ×4');
    expect(within(old).getAllByRole('link', { name: /^Open replacement: / })).toHaveLength(3);
    expect(old).toHaveTextContent('And 1 more line: see the source.');
  });

  it('is marked, with a way to its replacement, when that could not be read', async () => {
    const memory = eveningMemory();
    memory.writes.push(written('old', '2026-12-25T01:00:00Z', SCOUT, 'tides.md', [THURSDAY]));
    memory.byHand.push(written('hand', '2026-12-25T03:00:00Z', SCOUT, 'berths.md', [FRIDAY]));
    memory.replacedBy['old-0'] = ['hand-0'];
    memory.override = (route, { note }) =>
      route === 'read' && note === 'berths.md' ? new ApiError(503, 'network', 'busy') : undefined;
    visit(memory);
    const old = await row(THURSDAY);
    expect(mark(old)).toBeVisible();
    expect(old).toHaveTextContent('Replaced in Berth plan by a line that was not read');
    expect(within(old).getByRole('link', { name: 'Open replacement' })).toHaveAttribute(
      'href',
      '/inspect?vault=team%2Fharbor&note=berths.md&line=hand-0',
    );
  });

  it('says of a line it could not check that it did not, and why', async () => {
    const memory = eveningMemory();
    corrected(memory, 0);
    let down = true;
    memory.override = (route) =>
      down && route === 'read' ? new ApiError(503, 'network', 'busy') : undefined;
    visit(memory);
    const old = await row(THURSDAY);
    expect(old).toHaveTextContent('Not checked for a replacement');
    expect(mark(old)).toBeNull();
    expect(
      screen.getByText(/^Not every line below was checked .*: the server did not give the whole/),
    ).toBeVisible();
    // The counts are whole, so the recap can be marked as seen all the same.
    expect(text()).toContain('Complete: every agent write');
    expect(text()).not.toContain('Incomplete');
    expect(button('Mark as seen')).toBeVisible();
    down = false;
    await userEvent.click(button('Read the recap again'));
    await screen.findByText('Replaced by');
    expect(text()).not.toMatch(/Not checked|Not every line/);
  });

  it('checks more notes when asked, once the limit on reads left some out', async () => {
    const memory = eveningMemory();
    for (let i = 0; i < 70; i += 1) {
      const note = `n${String(i).padStart(2, '0')}.md`;
      const id = `n${String(i)}`;
      Object.assign(memory.vaults[HARBOR]?.notes ?? {}, { [note]: `Note ${String(i)}` });
      memory.writes.push(
        written(id, '2026-12-25T01:00:00Z', SCOUT, note, [`Old ${id}`, `New ${id}`]),
      );
      memory.replacedBy[`${id}-0`] = [`${id}-1`];
    }
    visit(memory);
    expect(await screen.findByText(/more notes than one reading reads/)).toBeVisible();
    // What is in sight first was read first.
    expect(text()).not.toContain('Not checked');
    expect(document.querySelectorAll('[data-mark="superseded"]')).toHaveLength(5);
    await userEvent.click(button('Read further'));
    await waitFor(() => {
      expect(text()).not.toContain('Not every line');
    });
    await userEvent.click(button('Show 50 more: Agent writes'));
    await userEvent.click(button('Show 15 more: Agent writes'));
    expect(document.querySelectorAll('[data-mark="superseded"]')).toHaveLength(70);
  });
});

describe('a replay and the readings after it', () => {
  it('starts closed with each reading, also after one with nothing to play', async () => {
    const memory = eveningMemory();
    await sleep(memory);
    visit(memory);
    await userEvent.click(await find('Watch your brain grow'));
    expect(await find('Pause')).toBeVisible();
    await userEvent.click(button('Mark as seen'));
    vi.setSystemTime(MORNING + 60_000);
    await userEvent.click(button('Read the recap again'));
    expect(await screen.findByText('Nothing changed while you were away.')).toBeVisible();
    memory.writes.push(written('w9', '2026-12-25T07:31:30Z', SCOUT, 'tides.md', ['High at noon']));
    vi.setSystemTime(MORNING + 120_000);
    await userEvent.click(button('Read the recap again'));
    expect(await find('Watch your brain grow')).toBeVisible();
    expect(screen.queryByRole('slider')).not.toBeInTheDocument();
  });

  it('forgets a press when Skip follows before the answer', async () => {
    const memory = eveningMemory();
    await sleep(memory);
    visit(memory);
    await userEvent.click(await find('Watch your brain grow'));
    await find('Pause');
    let answer = () => {};
    memory.session = () =>
      new Promise((resolve) => {
        answer = () => {
          resolve(memory.viewer);
        };
      });
    await userEvent.click(button('Replay'));
    await userEvent.click(button('Skip the replay'));
    await act(async () => {
      answer();
      await Promise.resolve();
    });
    expect(screen.queryByRole('slider')).not.toBeInTheDocument();
    expect(button('Watch your brain grow')).toHaveFocus();
  });
});

describe('a recap that could not be read whole', () => {
  it('says why the lines are unknown when a write has none left', async () => {
    const memory = eveningMemory();
    await sleep(memory);
    memory.writes.push(written('gone', '2026-12-25T03:00:00Z', SCOUT, 'tides.md', []));
    visit(memory);
    expect(
      await screen.findByText(/^Observations are unknown: lines of at least one/),
    ).toBeVisible();
    expect(counts()).toEqual(['1', 'Unknown', '2', '2']);
    const write = screen.getByRole('article', { name: `${SCOUT} wrote to Tide table` });
    expect(write).toHaveTextContent('The note no longer holds what this write added.');
    expect(write.querySelector('ul')).toBeNull();
  });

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
    expect(screen.getByText(/^Not marked as seen yet/)).toHaveFocus();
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

  it.each<[string, Session]>([
    ['the list of vaults', { ...ALICE, vaults: { ...ALICE.vaults, cut: true } }],
    ['the caller', { ...ALICE, caller: { ...ALICE.caller, cut: true } }],
    ['the session', { ...ALICE, cut: true }],
  ])('says when the server shortened %s, and reads once it is whole', async (_, cut) => {
    const memory = eveningMemory();
    memory.viewer = cut;
    visit(memory);
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The server shortened its answer on what you can read',
    );
    memory.viewer = ALICE;
    await userEvent.click(button('Try again'));
    await find('Mark as seen');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('says that the clock is behind, and keeps the last recap', async () => {
    const memory = eveningMemory();
    await sleep(memory);
    visit(memory, EVENING - 1000);
    expect(await screen.findByRole('alert')).toHaveTextContent('This browser’s clock is behind');
    expect(seenAt()).toBe(EVENING);
    // A clock that ran ahead when the recap was marked leaves a way out.
    await userEvent.click(button('Forget the last recap'));
    expect(await screen.findByText(/^The 24 hours up to /)).toBeVisible();
    expect(screen.getByRole('heading', { name: 'While you were away' })).toHaveFocus();
    expect(seenAt()).toBeNull();
  });

  it('gives the year of a last recap that is not of this one', async () => {
    const memory = eveningMemory();
    await sleep(memory);
    visit(memory, MORNING + 30 * 86_400_000);
    expect(await screen.findByText(/^From Dec 2\d, 2026, .* to Jan 2[34], \d\d:/)).toBeVisible();
  });
});

describe('access that is taken away', () => {
  let last = MORNING;
  /** The window comes back to the front, which is a reason to look again. */
  const comeBack = () => {
    // Later than any reading before it, in this test or another: the app spaces them apart.
    vi.setSystemTime((last += 60_000));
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

  it('drops the recap when a new reading finds the access changed, though the server then fails', async () => {
    const memory = await withPrivate();
    visit(memory);
    await find('Mark as seen');
    // The check at the press fails, the reading's own finds the change, and later ones fail.
    let calls = 0;
    memory.session = () =>
      ++calls === 2
        ? Promise.resolve({ ...ALICE, vaults: { read: [HARBOR], write: [] } })
        : Promise.reject(new ApiError(503, 'network', 'busy'));
    await userEvent.click(button('Read the recap again'));
    expect(await screen.findByRole('alert')).toHaveTextContent('What you can read changed');
    expect(calls).toBe(3);
    expect(text()).not.toMatch(/private thought|Private diary|diary\.md/);
    expect(screen.queryByRole('article')).not.toBeInTheDocument();
  });

  it('shows nothing to a tab whose viewer the server now says is somebody else', async () => {
    const memory = await withPrivate();
    visit(memory);
    await find('Mark as seen');
    memory.viewer = { ...ALICE, caller: { ...ALICE.caller, actor: 'person:bea' } };
    comeBack();
    expect(await screen.findByRole('alert')).toHaveTextContent('What you can read changed');
    expect(text()).not.toMatch(/private thought|Private diary|diary\.md|Berth plan/);
    // And when it is the same one again, so is the recap.
    memory.viewer = ALICE;
    await userEvent.click(button('Try again'));
    await find('Mark as seen');
    expect(text()).toContain('A private thought');
  });

  it('takes the same vaults in another order for the same access', async () => {
    const memory = await withPrivate();
    visit(memory);
    const watch = await find('Watch your brain grow');
    memory.viewer = { ...ALICE, vaults: { read: [PRIVATE, HARBOR], write: [PRIVATE] } };
    await userEvent.click(watch);
    expect(await find('Pause')).toBeVisible();
  });

  it('plays nothing before the server said that the access still stands', async () => {
    const memory = await withPrivate();
    visit(memory);
    const watch = await find('Watch your brain grow');
    const answers: (() => void)[] = [];
    memory.session = () =>
      new Promise((resolve) => {
        answers.push(() => {
          resolve(memory.viewer);
        });
      });
    memory.viewer = { ...ALICE, vaults: { read: [HARBOR], write: [] } };
    await userEvent.click(watch);
    expect(answers).toHaveLength(1);
    expect(screen.queryByRole('slider')).not.toBeInTheDocument();
    act(() => {
      answers[0]?.();
    });
    await waitFor(() => {
      expect(text()).not.toContain('A private thought');
    });
    expect(screen.queryByRole('slider')).not.toBeInTheDocument();
  });

  it('does not play when the access cannot be checked, and says so until it can', async () => {
    const memory = await withPrivate();
    visit(memory);
    const watch = await find('Watch your brain grow');
    const { session } = memory;
    memory.session = () => Promise.reject(new ApiError(503, 'network', 'busy'));
    await userEvent.click(watch);
    expect(await screen.findByRole('alert')).toHaveTextContent('The replay did not start');
    expect(screen.queryByRole('slider')).not.toBeInTheDocument();
    memory.session = session;
    await userEvent.click(watch);
    expect(await find('Pause')).toBeVisible();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    // Skip takes the message of a refused replay away as well.
    memory.session = () => Promise.reject(new ApiError(503, 'network', 'busy'));
    await userEvent.click(button('Replay'));
    expect(await screen.findByRole('alert')).toBeVisible();
    await userEvent.click(button('Skip the replay'));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('shows nothing of a vault taken away while the notes were read for replacements', async () => {
    const memory = await withPrivate();
    memory.replacedBy['p-0'] = ['w1-0'];
    memory.override = (route) => {
      if (route === 'read') memory.viewer = { ...ALICE, vaults: { read: [HARBOR], write: [] } };
      return undefined;
    };
    visit(memory);
    expect(await screen.findByText(/vaults you can read have changed since then/)).toBeVisible();
    expect(text()).not.toMatch(/private thought|diary/i);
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
