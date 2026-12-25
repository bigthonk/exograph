// The card as a person meets it, over what a real server answered for the Lantern club
// (testing.ts). The day is the reader's, so the clock is set and the time zone is named.

import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../../api/client';
import type { LinksArgs, ReadArgs, ReadResult } from '../../api/generated';
import { loadProject, type Loaded } from '../load';
import { RediscoveryCard, type RediscoveryCardProps } from './RediscoveryCard';
import { RediscoverySettings } from './RediscoverySettings';
import {
  REDISCOVERY_KEY,
  dismiss,
  rememberShown,
  resetRediscovery,
  setExcluded,
  snooze,
  updateRediscovery,
} from './state';
import {
  ALICE,
  EVENINGS,
  LANTERN,
  LENDING,
  LINE,
  PROJECT,
  ROOMS,
  VAULT,
  VOLUNTEERS,
  answersFor,
  lanternClient,
  lineAt,
  reading,
  storedEntries,
  type Call,
} from './testing';

const LOANS = 'Loans run for 21 days, with one renewal';
const CLOSING = 'The reading room closes at 20:00';
const MORNING = new Date('2026-12-10T08:00:00Z');

let club: Loaded;

beforeEach(async () => {
  vi.stubEnv('TZ', 'Europe/Paris');
  // Only the clock: what waits for an answer or for a click runs as it does in a browser.
  vi.useFakeTimers({ toFake: ['Date'], now: MORNING });
  resetRediscovery();
  club = await loadProject(lanternClient(), PROJECT);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
});

function card(props: Partial<RediscoveryCardProps> = {}) {
  return (
    <MemoryRouter>
      <RediscoveryCard
        api={props.api ?? lanternClient()}
        viewer={ALICE}
        readable={LANTERN.session.vaults.read}
        loaded={club}
        {...props}
      />
    </MemoryRouter>
  );
}

const shown = (words: string | RegExp) => screen.findByRole('heading', { name: words, level: 3 });
const memory = () => screen.queryByRole('region', { name: 'A memory for today' });
/** Lets every answer on its way arrive. */
const settle = () => act(() => new Promise<void>((resolve) => setTimeout(resolve, 20)));
/** The page was away and is shown again, `at` another time. */
async function comeBack(at?: Date) {
  if (at) vi.setSystemTime(at);
  act(() => {
    document.dispatchEvent(new Event('visibilitychange'));
  });
  await settle();
}
const kept = () =>
  storedEntries()
    .filter(([key]) => key.startsWith(REDISCOVERY_KEY))
    .map((entry) => entry.join(' '))
    .join('\n');
const refuse = (note: string) => (call: Call) =>
  call.route === 'read' && (call.args as ReadArgs).note === note
    ? Promise.reject(new ApiError(404, 'not_found', 'no such note'))
    : undefined;

const readLine = ({ note = '', lines }: ReadArgs) =>
  Object.values(LANTERN.lines).find(
    ({ loc }) => 'note' in loc && loc.note === note && loc.lines?.[0] === lines?.[0],
  );
const linksOf = ({ note = '', line_id = '' }: LinksArgs) => LANTERN.links[`${note}\n${line_id}`];

describe('the memory of the day', () => {
  it('says what it is, why it matters today, when it is from, and leads to its source', async () => {
    const api = lanternClient();
    render(card({ api }));
    await shown(LOANS);
    const region = within(memory() as HTMLElement);
    expect(region.getByText('On this day')).toBeInTheDocument();
    expect(
      region.getByText('It was said or observed on this day, one year ago.'),
    ).toBeInTheDocument();
    expect(
      region.getByText(
        'A line of “Winter evenings”, written down on 2026-12-05, links to this note.',
      ),
    ).toBeInTheDocument();
    expect(region.getByText('Said or observed 2025-12-10, 1 year ago')).toBeInTheDocument();
    expect(region.getByRole('link', { name: 'Lantern meeting 2025-12-10' })).toHaveAttribute(
      'href',
      '/inspect?vault=team%2Flantern&note=sources%2Fmeetings%2Flantern-meeting-2025-12-10.md',
    );
    expect(region.getByRole('link', { name: 'Open' })).toHaveAttribute(
      'href',
      `/inspect?vault=team%2Flantern&note=decisions%2Flantern-lending.md&line=${LINE.loans}`,
    );
    // Reads only: the client fails the test on anything else.
    expect(new Set(api.calls.map(({ route }) => route))).toEqual(
      new Set(['read', 'links', 'graph']),
    );
  });

  it('is one, and stays the same however often the page is read again', async () => {
    // The project is read again, and now holds a line with more to say for itself.
    const better = lineAt({
      note: 'notes/new.md',
      raw: '- [decision] The shop opens at nine #stated',
      record: { category: 'decision', valid: { from: '2025-12-10', to: '2026-12-12' } },
    });
    better.record.date = better.record.written = '2025-12-10';
    const more = reading(better);
    const grown = {
      ...club,
      listed: [...club.listed, ...more.listed],
      notes: [...more.notes, ...club.notes],
    };
    const api = lanternClient({ override: answersFor(better, 'sources/talk.md') });
    // A day that starts with this reading has the new line.
    const fresh = render(card({ api, loaded: grown }));
    await shown('The shop opens at nine');
    fresh.unmount();
    window.localStorage.clear();
    const { rerender, unmount } = render(card({ api }));
    await shown(LOANS);
    for (let i = 0; i < 3; i += 1) {
      rerender(card({ api, loaded: { ...grown } }));
      await settle();
      expect(screen.getAllByRole('heading', { level: 3 })).toHaveLength(1);
      expect(screen.getByRole('heading', { name: LOANS, level: 3 })).toBeInTheDocument();
    }
    unmount();
    // The page is loaded again: nothing is left but what the browser stored.
    resetRediscovery();
    render(card({ api, loaded: grown }));
    await shown(LOANS);
    expect(kept()).not.toMatch(/21 days|Lantern lending|Winter/);
  });

  it('is another one after midnight, and the same again for a reader who flies west', async () => {
    render(card());
    await shown(LOANS);
    // 23:59:59 in Paris is still the 10th.
    await comeBack(new Date('2026-12-10T22:59:59Z'));
    expect(screen.getByRole('heading', { name: LOANS, level: 3 })).toBeInTheDocument();
    await comeBack(new Date('2026-12-10T23:00:00Z'));
    await shown(CLOSING);
    expect(screen.getByText('It applies for 7 days more: it ends on 2026-12-18.')).toBeVisible();
    expect(screen.queryByText(LOANS)).not.toBeInTheDocument();
    // In New York it is still the 10th, which has its line.
    vi.stubEnv('TZ', 'America/New_York');
    await comeBack();
    await shown(LOANS);
  });

  it('does not bring a snoozed line back a second time for a reader who flies west', async () => {
    const reference = { note: LENDING, line: LINE.loans };
    updateRediscovery(ALICE, (s) => snooze(s, VAULT, reference, '2026-12-17'));
    // 00:30 on the 18th in Paris, 23:30 on the 17th in London.
    vi.setSystemTime(new Date('2026-12-17T23:30:00Z'));
    render(card());
    await shown(LOANS);
    expect(screen.getByText('Back from snooze')).toBeVisible();
    // A refresh of that day still has it, for the same reason.
    await comeBack();
    expect(screen.getByText('Back from snooze')).toBeVisible();
    vi.stubEnv('TZ', 'Europe/London');
    await comeBack();
    expect(screen.queryByText(LOANS)).not.toBeInTheDocument();
    vi.stubEnv('TZ', 'Europe/Paris');
    await comeBack();
    await shown(LOANS);
    expect(screen.getByText('Back from snooze')).toBeVisible();
  });

  it('forgets the days of a project nobody opens any more', async () => {
    const other = { vault: 'org', folder: null };
    updateRediscovery(ALICE, (s) =>
      rememberShown(s, other, '2026-11-09', { note: 'old-plans.md', line: LINE.boxes }),
    );
    expect(kept()).toContain('old-plans.md');
    render(card({ loaded: reading() }));
    await settle();
    expect(kept()).not.toContain('old-plans.md');
  });

  it('is nothing at all when nothing is worth it', async () => {
    const api = lanternClient();
    const { container } = render(card({ api, loaded: reading(lineAt(), lineAt()) }));
    await settle();
    expect(memory()).toBeNull();
    expect(container).toHaveTextContent('');
    expect(api.calls).toEqual([]);
    expect(kept()).toBe('');
  });
});

describe('who may see it', () => {
  it('shows nothing of a saved line once its note may not be read', async () => {
    const { unmount } = render(card());
    await shown(LOANS);
    unmount();
    // The reading of the project is an old one and still has the words.
    const { container } = render(card({ api: lanternClient({ override: refuse(LENDING) }) }));
    await settle();
    expect(container).toHaveTextContent('');
    // Nor is another line put in its place: the day had its one.
    expect(memory()).toBeNull();
  });

  it('takes the line away when access ends while the page is open', async () => {
    let revoked = false;
    const api = lanternClient({
      override: (call) => (revoked ? refuse(LENDING)(call) : undefined),
    });
    const { container } = render(card({ api }));
    await shown(LOANS);
    screen.getByRole('link', { name: 'Open' }).focus();
    revoked = true;
    await comeBack();
    expect(container).toHaveTextContent('');
    // The focus stays where the card was, and does not fall to the top of the page.
    expect(document.activeElement).toBe(container.querySelector('[data-rediscovery]'));
  });

  it('looks again before it shows a line that was out of reach for a while', async () => {
    const now: { answer?: Promise<unknown> } = {};
    let refuseNow: (error: Error) => void = () => undefined;
    const api = lanternClient({ override: () => now.answer });
    const { rerender, container } = render(card({ api }));
    await shown(LOANS);
    now.answer = new Promise((_, reject) => {
      refuseNow = reject;
    });
    rerender(card({ api, readable: ['org'] }));
    expect(container).toHaveTextContent('');
    rerender(card({ api }));
    await settle();
    // The server has not said yet whether it may be read.
    expect(container).toHaveTextContent('');
    refuseNow(new ApiError(404, 'not_found', 'no'));
    await settle();
    expect(container).toHaveTextContent('');
  });

  it('does not spend the day’s line on a page that was left before the answer came', async () => {
    let answer: () => void = () => undefined;
    const wait = new Promise<undefined>((resolve) => {
      answer = () => {
        resolve(undefined);
      };
    });
    const api = lanternClient({
      override: ({ route, args }) =>
        wait.then(() =>
          route === 'read'
            ? readLine(args as ReadArgs)
            : route === 'graph'
              ? LANTERN.graph[0]
              : linksOf(args as LinksArgs),
        ),
    });
    const { container } = render(card({ api }));
    const hidden = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
    answer();
    await settle();
    expect(container).toHaveTextContent('');
    expect(kept()).toBe('');
    hidden.mockRestore();
    await comeBack();
    await shown(LOANS);
    expect(kept()).toContain(LENDING);
  });

  it('looks again when the project could not be read again, and keeps no line it is refused', async () => {
    const now: { refusal?: ApiError } = {};
    const api = lanternClient({
      override: () => (now.refusal ? Promise.reject(now.refusal) : undefined),
    });
    // What useProject gives after a failure: the reading before it, and the error.
    const { rerender, container } = render(card({ api, error: undefined }));
    await shown(LOANS);
    now.refusal = new ApiError(403, 'not_found', 'no');
    rerender(card({ api, error: now.refusal }));
    await settle();
    expect(container).toHaveTextContent('');
  });

  it('shows a saved line on return only after a look of that moment', async () => {
    const first = render(card());
    await shown(LOANS);
    first.unmount();
    // Loaded again, and left before the answer came. Then access ends.
    const now: { wait?: Promise<never> } = {};
    const api = lanternClient({ override: () => now.wait });
    const { container } = render(card({ api }));
    const hidden = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
    await settle();
    now.wait = new Promise<never>(() => undefined);
    hidden.mockRestore();
    await comeBack();
    expect(container).toHaveTextContent('');
  });

  it('tries again on return after three refusals', async () => {
    let refusing = true;
    const lines = Array.from({ length: 3 }, (_, i) =>
      lineAt({ note: `n${String(i)}.md`, record: { category: 'decision' } }),
    );
    const api = lanternClient({
      override: (call) =>
        refusing
          ? Promise.reject(new ApiError(404, 'not_found', 'no'))
          : lines.map((at) => answersFor(at, 'sources/talk.md')(call)).find((one) => one),
    });
    render(card({ api, loaded: reading(...lines) }));
    await settle();
    expect(api.calls).toHaveLength(3);
    refusing = false;
    await comeBack();
    expect(memory()).not.toBeNull();
  });

  it('shows nothing of a vault the session no longer reads, and asks for nothing', async () => {
    const api = lanternClient();
    const { container } = render(card({ api, readable: ['org'] }));
    await settle();
    expect(container).toBeEmptyDOMElement();
    expect(api.calls).toEqual([]);
  });

  it('tries the next line when the first may not be read, and stops after three', async () => {
    const first = render(card({ api: lanternClient({ override: refuse(LENDING) }) }));
    // The stipend is a year old today as well.
    await shown('The evening volunteers get a stipend of 40 euros');
    first.unmount();
    window.localStorage.clear();
    resetRediscovery();
    const lines = Array.from({ length: 6 }, (_, i) =>
      lineAt({ note: `n${String(i)}.md`, record: { category: 'decision' } }),
    );
    const api = lanternClient({
      override: () => Promise.reject(new ApiError(404, 'not_found', 'no')),
    });
    render(card({ api, loaded: reading(...lines) }));
    await settle();
    expect(api.calls).toHaveLength(3);
    expect(memory()).toBeNull();
    expect(kept()).toBe('');
  });

  it('shows nothing while the server cannot say, and asks again when the page returns', async () => {
    let offline = true;
    const api = lanternClient({
      override: () => (offline ? Promise.reject(new ApiError(0, 'network', 'offline')) : undefined),
    });
    const { container } = render(card({ api }));
    await settle();
    expect(container).toHaveTextContent('');
    // Not one line after another: a server that does not answer refuses none of them.
    expect(api.calls).toHaveLength(1);
    offline = false;
    await comeBack();
    await shown(LOANS);
  });

  it('gives the line of today as it is now, not as it was read', async () => {
    const api = lanternClient({
      override: ({ route, args }) => {
        if (route !== 'read' || (args as ReadArgs).note !== LENDING) return undefined;
        const read = structuredClone(LANTERN.lines[`${LENDING}\n${LINE.loans}`]) as ReadResult;
        for (const line of read.lines ?? []) line.superseded_by = [{ ...line.loc }];
        return read;
      },
    });
    render(card({ api }));
    await settle();
    expect(screen.queryByText(LOANS)).not.toBeInTheDocument();
  });

  it('does not show one person what another was allowed to see, not even for a moment', async () => {
    const { rerender, container } = render(card());
    await shown(LOANS);
    rerender(card({ viewer: 'person:bob', api: lanternClient({ override: refuse(LENDING) }) }));
    expect(container).toHaveTextContent('');
    await settle();
    expect(screen.queryByText(LOANS)).not.toBeInTheDocument();
  });

  it('keeps nothing on the page of another project, or of another person', async () => {
    const other = reading();
    const { rerender, container } = render(card());
    await shown(LOANS);
    rerender(card({ loaded: { ...other, scope: { vault: 'org', folder: null } } }));
    expect(container).toHaveTextContent('');
    rerender(card());
    await shown(LOANS);
    await userEvent.setup().click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(screen.queryByText(LOANS)).not.toBeInTheDocument();
    // Bob did not dismiss it.
    rerender(card({ viewer: 'person:bob' }));
    await shown(LOANS);
    expect(screen.queryByText(/Dismissed/)).not.toBeInTheDocument();
  });
});

describe('what a person can do with it', () => {
  it('dismisses it for good, with the keyboard, and can take that back', async () => {
    const user = userEvent.setup();
    const { container } = render(card());
    await shown(LOANS);
    screen.getByRole('button', { name: 'Dismiss' }).focus();
    await user.keyboard('{Enter}');
    expect(memory()).toBeNull();
    expect(screen.getByRole('status')).toHaveTextContent(
      'Dismissed. This line is not offered again.',
    );
    expect(document.activeElement).toBe(container.querySelector('[data-rediscovery]'));
    // One a day: no other line takes its place.
    await comeBack();
    expect(memory()).toBeNull();
    await user.tab();
    expect(screen.getByRole('button', { name: 'Undo' })).toHaveFocus();
    await user.keyboard('{Enter}');
    await shown(LOANS);
    await user.click(screen.getByRole('button', { name: 'Dismiss' }));
    // A year on it is two years old to the day, and stays away.
    await comeBack(new Date('2027-12-10T08:00:00Z'));
    expect(screen.queryByText(LOANS)).not.toBeInTheDocument();
  });

  it('takes back only what it did, and says so when that is gone', async () => {
    const user = userEvent.setup();
    render(card());
    await shown(LOANS);
    await user.click(screen.getByRole('button', { name: 'Snooze for a week' }));
    // In another tab the line is dismissed for good.
    act(() => {
      updateRediscovery(ALICE, (s) => dismiss(s, VAULT, { note: LENDING, line: LINE.loans }));
    });
    await user.click(screen.getByRole('button', { name: 'Undo' }));
    expect(screen.getByRole('status')).toHaveTextContent('It was changed since then');
    await settle();
    expect(memory()).toBeNull();
  });

  it('takes back its own snooze, and not what another tab decided just before', async () => {
    const user = userEvent.setup();
    render(card());
    await shown(LOANS);
    // The other tab dismisses the line, and its event has not arrived here.
    const name = JSON.stringify(['dismissed', VAULT, LENDING, LINE.loans]);
    const key = `${REDISCOVERY_KEY}:${JSON.stringify(ALICE)}:${name}`;
    window.localStorage.setItem(key, 'yes theirs');
    expect(memory()).not.toBeNull();
    await user.click(screen.getByRole('button', { name: 'Snooze for a week' }));
    await user.click(screen.getByRole('button', { name: 'Undo' }));
    expect(screen.getByRole('status')).toHaveTextContent('Taken back.');
    await settle();
    expect(memory()).toBeNull();
    expect(window.localStorage.getItem(key)).toBe('yes theirs');
    expect(kept()).not.toContain('snoozed');
    await comeBack();
    expect(memory()).toBeNull();
  });

  it('gives back the snooze another tab made just before a dismissal here', async () => {
    const user = userEvent.setup();
    render(card());
    await shown(LOANS);
    const name = JSON.stringify(['snoozed', VAULT, LENDING, LINE.loans]);
    const key = `${REDISCOVERY_KEY}:${JSON.stringify(ALICE)}:${name}`;
    window.localStorage.setItem(key, '2026-12-17 theirs');
    await user.click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(window.localStorage.getItem(key)).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Undo' }));
    await settle();
    expect(memory()).toBeNull();
    expect(window.localStorage.getItem(key)).toBe('2026-12-17 theirs');
    expect(kept()).not.toContain('dismissed');
  });

  it('stops saying that it is back from snooze once Forget took the snooze', async () => {
    const user = userEvent.setup();
    const api = lanternClient();
    render(card({ api }));
    await shown(LOANS);
    await user.click(screen.getByRole('button', { name: 'Snooze for a week' }));
    await comeBack(new Date('2026-12-17T08:00:00Z'));
    await shown(LOANS);
    expect(screen.getByText('Back from snooze')).toBeVisible();
    const before = api.calls.length;
    await user.click(screen.getByText('What may be offered'));
    await user.click(screen.getByRole('button', { name: /Forget all of it/ }));
    // At once, without a look: the line stays, for the reason it still has.
    expect(screen.getByRole('heading', { name: LOANS, level: 3 })).toBeInTheDocument();
    expect(screen.queryByText('Back from snooze')).not.toBeInTheDocument();
    expect(screen.queryByText(/You asked to see it again/)).not.toBeInTheDocument();
    expect(screen.getByText('Linked from recent work')).toBeVisible();
    await settle();
    expect(api.calls).toHaveLength(before);
    // The next look says the same.
    await comeBack();
    expect(screen.getByRole('heading', { name: LOANS, level: 3 })).toBeInTheDocument();
    expect(screen.getByText('Linked from recent work')).toBeVisible();
  });

  it('leaves when Forget takes the only reason that the last look had confirmed', async () => {
    const user = userEvent.setup();
    const old = lineAt();
    const recent = lineAt({
      note: 'notes/new.md',
      raw: '- [fact] See [[Old]] #stated',
      record: { date: '2026-12-05', written: '2026-12-05' },
    });
    updateRediscovery(ALICE, (s) =>
      snooze(s, VAULT, { note: old.note, line: old.id }, '2026-12-10'),
    );
    // The line that links to it was read with the project, and may not be read any more.
    const api = lanternClient({
      override: (call) => refuse(recent.note)(call) ?? answersFor(old, 'sources/talk.md')(call),
    });
    render(card({ api, loaded: reading(old, recent) }));
    await shown('The lamp is green');
    expect(screen.getByText('Back from snooze')).toBeVisible();
    expect(screen.queryByText(/links to this note/)).not.toBeInTheDocument();
    await user.click(screen.getByText('What may be offered'));
    await user.click(screen.getByRole('button', { name: /Forget all of it/ }));
    expect(memory()).toBeNull();
    await comeBack();
    expect(memory()).toBeNull();
  });

  it('stays the line of the day after Forget, also when another would come first', async () => {
    const user = userEvent.setup();
    vi.setSystemTime(new Date('2026-12-09T08:00:00Z'));
    const api = lanternClient();
    render(
      <>
        {card({ api })}
        <RediscoverySettings viewer={ALICE} vault={VAULT} />
      </>,
    );
    await shown(CLOSING);
    await comeBack(new Date('2026-12-11T08:00:00Z'));
    const price = /^A lost book costs its price in the shop/;
    await shown(price);
    // The closing time no longer rests, and has the stronger reason.
    const forget = screen.getAllByRole('button', { name: /Forget all of it/ }).at(-1);
    if (!forget) throw new Error('no Forget');
    const before = api.calls.length;
    await user.click(forget);
    await settle();
    // It did not even leave for a moment: nothing was looked at.
    expect(api.calls).toHaveLength(before);
    expect(kept()).toContain(LENDING);
    await comeBack();
    expect(screen.getByRole('heading', { name: price, level: 3 })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Dismiss' }));
    await settle();
    expect(memory()).toBeNull();
  });

  it('takes back no exclusion that another tab lifted and made again', async () => {
    const user = userEvent.setup();
    render(card());
    await shown(LOANS);
    await user.click(screen.getByText('What may be offered'));
    await user.click(screen.getByRole('button', { name: 'Leave out the folder decisions' }));
    act(() => {
      for (const out of [false, true]) {
        updateRediscovery(ALICE, (s) => setExcluded(s, VAULT, 'folders', 'decisions', out));
      }
    });
    await user.click(screen.getByRole('button', { name: 'Undo' }));
    expect(screen.getByRole('status')).toHaveTextContent('It was changed since then');
    expect(kept()).toContain('"folder","team/lantern","decisions"');
  });

  it('gives a day no second line when Forget takes the only reason of the first', async () => {
    const user = userEvent.setup();
    const boxes = 'The cellar holds 400 boxes';
    const reference = { note: ROOMS, line: LINE.boxes };
    updateRediscovery(ALICE, (s) => snooze(s, VAULT, reference, '2027-01-21'));
    vi.setSystemTime(new Date('2027-01-21T08:00:00Z'));
    const { unmount } = render(card());
    await shown(boxes);
    await user.click(screen.getByText('What may be offered'));
    await user.click(screen.getByRole('button', { name: /Forget all of it/ }));
    await settle();
    expect(memory()).toBeNull();
    unmount();
    // The page is loaded again on that day, with other lines that could be offered.
    render(card());
    await settle();
    expect(memory()).toBeNull();
    await comeBack(new Date('2027-01-22T08:00:00Z'));
    expect(memory()).not.toBeNull();
  });

  it('snoozes it for a week', async () => {
    const user = userEvent.setup();
    render(card());
    await shown(LOANS);
    await user.click(screen.getByRole('button', { name: 'Snooze for a week' }));
    expect(memory()).toBeNull();
    expect(screen.getByRole('status')).toHaveTextContent('It may come back from 2026-12-17.');
    await comeBack(new Date('2026-12-16T08:00:00Z'));
    expect(screen.queryByText(LOANS)).not.toBeInTheDocument();
    await comeBack(new Date('2026-12-17T08:00:00Z'));
    await shown(LOANS);
    expect(screen.getByText('You asked to see it again from 2026-12-17.')).toBeVisible();
    // Undo gives it back with the only reason it may have: that the snooze is over.
    await user.click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(memory()).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Undo' }));
    await shown(LOANS);
    expect(screen.getByText('You asked to see it again from 2026-12-17.')).toBeVisible();
    // And it is still there on a refresh of that day.
    await comeBack();
    expect(screen.getByRole('heading', { name: LOANS, level: 3 })).toBeInTheDocument();
  });

  it('turns the card off, which stops every read, and on again', async () => {
    const user = userEvent.setup();
    const api = lanternClient();
    render(card({ api }));
    await shown(LOANS);
    await user.click(screen.getByText('What may be offered'));
    await user.click(screen.getByRole('checkbox', { name: /Offer me an older memory/ }));
    expect(memory()).toBeNull();
    const before = api.calls.length;
    await comeBack(new Date('2026-12-11T08:00:00Z'));
    expect(memory()).toBeNull();
    expect(api.calls).toHaveLength(before);
    await user.click(screen.getByRole('button', { name: 'Turn it on' }));
    await shown(CLOSING);
  });

  it('leaves out a folder from now on, and lets it in again from the settings', async () => {
    const user = userEvent.setup();
    render(
      <>
        {card()}
        <RediscoverySettings viewer={ALICE} vault={VAULT} />
      </>,
    );
    await shown(LOANS);
    const settings = within(memory() as HTMLElement);
    await user.click(settings.getByText('What may be offered'));
    await user.click(settings.getByRole('button', { name: 'Leave out the folder decisions' }));
    expect(memory()).toBeNull();
    // Tomorrow's line is from another folder.
    await comeBack(new Date('2026-12-11T08:00:00Z'));
    await shown('The evening volunteers get a stipend of 40 euros');
    // The settings stand apart from the card too: they are there when it is not.
    const [, apart] = screen.getAllByRole('button', {
      name: 'Offer lines of the folder decisions again',
    });
    if (!apart) throw new Error('no settings beside the card');
    await user.click(apart);
    await comeBack(new Date('2026-12-12T08:00:00Z'));
    await shown(CLOSING);
  });

  it('honours what the app excludes, at once and also as a new object each time', async () => {
    const api = lanternClient();
    function App() {
      const [words, setWords] = useState<string[]>([]);
      return (
        <>
          <button
            onClick={() => {
              setWords(['renewal']);
            }}
          >
            exclude
          </button>
          {card({ api, exclusions: { words } })}
        </>
      );
    }
    const { rerender } = render(<App />);
    await shown(LOANS);
    const before = api.calls.length;
    rerender(<App />);
    await settle();
    expect(api.calls).toHaveLength(before);
    await userEvent.setup().click(screen.getByRole('button', { name: 'exclude' }));
    expect(screen.queryByText(LOANS)).not.toBeInTheDocument();
    await settle();
    expect(memory()).toBeNull();
  });

  it('forgets everything it kept', async () => {
    const user = userEvent.setup();
    render(
      <>
        {card()}
        <RediscoverySettings viewer={ALICE} vault={VAULT} />
      </>,
    );
    await shown(LOANS);
    await user.click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(kept()).toContain(LENDING);
    expect(screen.getByText(/dismissed \(1 in this vault\)/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /Forget all of it/ }));
    expect(kept()).not.toContain('dismissed');
    // The dismissal went with the rest, so the line is there again.
    await shown(LOANS);
    // Forgotten while it is on the page, it is still the one of the day: no other follows.
    const again = screen.getAllByRole('button', { name: /Forget all of it/ }).at(-1);
    if (!again) throw new Error('no Forget');
    await user.click(again);
    await settle();
    await user.click(screen.getByRole('button', { name: 'Dismiss' }));
    await settle();
    expect(memory()).toBeNull();
  });
});

describe('the way to it on the map', () => {
  it('goes a step at a time, tells the app each place, and ends on the Atlas', async () => {
    const user = userEvent.setup();
    const onMapStep = vi.fn();
    const onOpen = vi.fn();
    render(card({ onMapStep, onOpen }));
    await shown(LOANS);
    const toggle = screen.getByRole('button', { name: 'Show on map' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    toggle.focus();
    await user.keyboard('{Enter}');
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    const map = within(screen.getByRole('group', { name: 'Map of the project' }));
    expect(
      map.getByRole('img', { name: 'This is team/lantern, with its 4 notes.' }),
    ).toBeInTheDocument();
    expect(map.getByRole('button', { name: 'Back' })).toHaveAttribute('aria-disabled', 'true');
    // Past Snooze, Dismiss and Back.
    for (let i = 0; i < 4; i += 1) await user.tab();
    expect(map.getByRole('button', { name: 'Next' })).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(map.getByRole('img')).toHaveAccessibleName(/in the folder decisions/);
    await user.keyboard('{Enter}');
    expect(map.getByRole('img')).toHaveAccessibleName(/line of “Lantern lending”/);
    expect(map.getByText('Step 3 of 3')).toBeInTheDocument();
    // The button at the end keeps the focus and does nothing more.
    await user.keyboard('{Enter}');
    expect(map.getByRole('button', { name: 'Next' })).toHaveFocus();
    expect(onMapStep.mock.calls.map(([step]) => (step as { kind: string }).kind)).toEqual([
      'folder',
      'note',
    ]);
    const atlas = map.getByRole('link', { name: 'Open on the Atlas' });
    expect(atlas).toHaveAttribute(
      'href',
      `/atlas?vault=team%2Flantern&folder=decisions&note=decisions%2Flantern-lending.md&line=${LINE.loans}`,
    );
    await user.click(atlas);
    expect(onOpen).toHaveBeenCalledWith(expect.objectContaining({ line: LINE.loans }), 'atlas');
  });

  it('moves only where motion is allowed', async () => {
    const user = userEvent.setup();
    render(card());
    await shown(LOANS);
    await user.click(screen.getByRole('button', { name: 'Show on map' }));
    // Every class that moves something is behind `motion-safe:`, which the Motion switch
    // and the system's setting turn off (styles.css).
    const moving = [...document.querySelectorAll('[class]')].flatMap((element) =>
      (element.getAttribute('class') ?? '')
        .split(/\s+/)
        .filter((name) => /(?:transition-transform|animate-)/.test(name)),
    );
    expect(moving.length).toBeGreaterThan(1);
    expect(moving.filter((name) => !name.startsWith('motion-safe:'))).toEqual([]);
  });

  it('does not name a note the person left out', async () => {
    const user = userEvent.setup();
    render(card({ exclusions: { notes: [EVENINGS, VOLUNTEERS] } }));
    await shown(LOANS);
    await user.click(screen.getByRole('button', { name: 'Show on map' }));
    expect(screen.getByText('This is team/lantern, with 2 of its notes.')).toBeInTheDocument();
    expect(document.body).not.toHaveTextContent('Winter evenings');
  });
});
