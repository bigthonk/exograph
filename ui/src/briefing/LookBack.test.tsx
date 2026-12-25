// The two optional parts of the briefing as a person meets them, over what a real server
// answered for the Tern ferry (discover/testing.ts), in the whole page.

import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { lazy } from 'react';
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import { STORAGE_KEY as MILESTONES_KEY, viewerKey } from '../activity/milestones/memory';
import { SessionContext } from '../app/session-context';
import { KeyboardContext } from '../keyboard/context';
import '../test/views';
import type { DiscoveryCard } from '../recap/morning';
import { ThemeProvider } from '../theme/theme';
import BriefingPage from './BriefingPage';
import {
  ALICE,
  EAST_QUAY,
  LINE,
  NO_NOTES,
  PAGE_SESSION,
  PROJECT,
  TODAY,
  VAULT,
  WORDS,
  refused,
  ternClient,
  wholePage,
  type Override,
} from './discover/testing';
import { STORAGE_KEY as BRIEFING_KEY, resetMemory } from './memory';
import {
  REDISCOVERY_KEY,
  rememberShown,
  resetRediscovery,
  setExcluded,
  updateRediscovery,
} from './rediscovery/state';
import {
  STORAGE_KEY as THEMES_KEY,
  excludeTopic,
  forgetChoices,
  updateChoices,
} from './themes/choices';
import { termOf } from './themes/words';

const TERN_BRIEFING = '/briefing?vault=team%2Ftern&since=2026-12-07';
const KEYS = {
  characterKeys: true,
  setCharacterKeys: () => undefined,
  overlayOpen: false,
  openKeyboardMap: () => undefined,
};

let where = '';
let goTo: ReturnType<typeof useNavigate>;
function Where() {
  const { pathname, search } = useLocation();
  const navigate = useNavigate();
  // eslint-disable-next-line react-hooks/globals -- a test reads the address of the last render
  [where, goTo] = [`${pathname}${search}`, navigate];
  return null;
}

function open(path = TERN_BRIEFING, override?: Override, page = <BriefingPage />) {
  const api = ternClient(wholePage(override));
  const view = render(
    <ThemeProvider>
      <SessionContext.Provider
        value={{
          state: { status: 'ready', session: PAGE_SESSION },
          api: api,
          signIn: () => undefined,
          signOut: () => undefined,
          retry: () => undefined,
        }}
      >
        <KeyboardContext.Provider value={KEYS}>
          <MemoryRouter initialEntries={['/before', path]} initialIndex={1}>
            <Where />
            <Routes>
              <Route path="/briefing" element={page} />
              <Route path="*" element={<p>Elsewhere</p>} />
            </Routes>
          </MemoryRouter>
        </KeyboardContext.Provider>
      </SessionContext.Provider>
    </ThemeProvider>,
  );
  return { api, ...view };
}

const button = (name: string | RegExp) => screen.getByRole('button', { name });
const discover = () => button('Rediscover something older');
const review = () => button('Review a week or a year');
const part = () => {
  const box = document.getElementById(discover().getAttribute('aria-controls') ?? '');
  if (!box) throw new Error('no place for a part');
  return box;
};
const older = () => screen.findByRole('region', { name: 'An older line that may matter now' });
const recap = () => screen.findByRole('heading', { name: 'Weekly recap' });
const settle = () => act(() => new Promise<void>((resolve) => setTimeout(resolve, 30)));
const read = () => screen.findByRole('list', { name: 'Changes' });
const kept = () => Object.keys(window.localStorage).sort();

let minutes = 0;
beforeEach(() => {
  vi.stubEnv('TZ', 'Europe/Paris');
  // Views read again at most once a second (live/changes.ts), also from one test to the next.
  minutes += 1;
  vi.useFakeTimers({ toFake: ['Date'], now: Date.parse(`${TODAY}T08:00:00Z`) + minutes * 60_000 });
  resetMemory();
  resetRediscovery();
  forgetChoices(ALICE);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
  resetMemory();
  resetRediscovery();
});

describe('the optional parts of the briefing', () => {
  it('briefing-6: opens an older line only when asked, and closes it again', async () => {
    const user = userEvent.setup();
    const { api } = open();
    await read();
    await settle();
    expect(discover()).toHaveAttribute('aria-expanded', 'false');
    expect(review()).toHaveAttribute('aria-expanded', 'false');
    expect(part()).toBeEmptyDOMElement();
    // Nothing was looked for, and no line was offered to the day.
    expect(kept()).toEqual([BRIEFING_KEY]);
    expect(api.calls.some(({ route }) => route === 'links')).toBe(false);

    await user.click(discover());
    expect(discover()).toHaveAttribute('aria-expanded', 'true');
    expect(discover()).toHaveFocus();
    expect(within(await older()).getByText(WORDS.lowWater)).toBeVisible();
    expect(part()).toContainElement(await older());
    expect(where).toBe(`${TERN_BRIEFING}&show=discover`);
    // What the briefing is for is still under it.
    expect(await read()).toBeVisible();

    await user.click(discover());
    expect(part()).toBeEmptyDOMElement();
    expect(where).toBe(TERN_BRIEFING);
    // Opening and closing are no steps of Back.
    act(() => void goTo(-1));
    expect(where).toBe('/before');
  });

  it('opens a part at once, and says so until its code has come', async () => {
    const user = userEvent.setup();
    let arrive: (() => void) | undefined;
    const code = new Promise<{ default: DiscoveryCard }>((resolve) => {
      arrive = () => {
        resolve({ default: () => <p>The older line</p> });
      };
    });
    const Held = lazy(() => code);
    open(TERN_BRIEFING, undefined, <BriefingPage discovery={Held} />);
    await read();
    const opening = () => {
      expect(discover()).toHaveAttribute('aria-expanded', 'true');
      expect(within(part()).getByRole('status')).toHaveTextContent('Opening');
    };
    await user.click(discover());
    opening();
    expect(discover()).toHaveFocus();
    // The rest of the page stays as it was.
    expect(await read()).toBeVisible();
    // It closes too, and gives way to the other part, before its code has come.
    await user.click(discover());
    expect(discover()).toHaveAttribute('aria-expanded', 'false');
    expect(part()).toBeEmptyDOMElement();
    await user.click(discover());
    await user.click(review());
    expect(discover()).toHaveAttribute('aria-expanded', 'false');
    expect(review()).toHaveAttribute('aria-expanded', 'true');
    await recap();
    // From a part that is open, too.
    await user.click(discover());
    opening();
    expect(screen.queryByRole('heading', { name: 'Weekly recap' })).toBeNull();
    act(() => arrive?.());
    expect(await within(part()).findByText('The older line')).toBeVisible();
    expect(within(part()).queryByRole('status')).toBeNull();
  });

  it('briefing-7: shows the private recap of the week and of the year, from the lines read', async () => {
    const user = userEvent.setup();
    const { api } = open();
    await read();
    await settle();
    const before = api.calls.length;
    await user.click(review());
    await recap();
    expect(within(part()).getByText(WORDS.sailing)).toBeVisible();
    expect(within(part()).getByText(/^2026-12-07 – 2026-12-13/)).toBeVisible();
    await user.click(screen.getByRole('radio', { name: 'Year' }));
    expect(screen.getByRole('heading', { name: 'Annual review · 2026' })).toBeVisible();
    // Only who may read what was asked; nothing was looked up, written or exported.
    await settle();
    expect(new Set(api.calls.slice(before).map(({ route }) => route))).toEqual(
      new Set(['session']),
    );
    expect(screen.queryByRole('heading', { name: 'Make a public picture' })).toBeNull();
  });

  it('shows one part at a time, and finds it open on Back', async () => {
    const user = userEvent.setup();
    open();
    await read();
    await user.click(review());
    await recap();
    await user.click(discover());
    const card = await older();
    expect(screen.queryByRole('heading', { name: 'Weekly recap' })).toBeNull();
    await user.click(within(card).getByRole('link', { name: 'Inspect “East quay”' }));
    expect(where).toBe(
      `/inspect?vault=team%2Ftern&note=quays%2Feast-quay.md&line=${LINE.lowWater}`,
    );
    act(() => void goTo(-1));
    expect(within(await older()).getByText(WORDS.lowWater)).toBeVisible();
    expect(discover()).toHaveAttribute('aria-expanded', 'true');
  });

  it('says nothing much on a day without an older line', async () => {
    updateRediscovery(ALICE, (s) =>
      setExcluded(
        setExcluded(
          setExcluded(
            setExcluded(s, VAULT, 'folders', 'quays', true),
            VAULT,
            'folders',
            'crew',
            true,
          ),
          VAULT,
          'folders',
          'safety',
          true,
        ),
        VAULT,
        'folders',
        'questions',
        true,
      ),
    );
    open(`${TERN_BRIEFING}&show=discover`);
    await read();
    await settle();
    expect(within(part()).queryByRole('region', { name: /older line|memory/ })).toBeNull();
    expect(within(part()).queryAllByRole('heading')).toEqual([]);
    expect(within(part()).queryByRole('alert')).toBeNull();
    expect(within(part()).getByText(/On a day without one, none is shown/)).toBeVisible();
  });

  it.each([
    ['fails', new ApiError(500, 'internal', 'The server stumbled.')],
    ['is refused', refused()],
  ])('does not call it a quiet day when the reading %s', async (_, error) => {
    open(`${TERN_BRIEFING}&show=discover`, ({ route, args }) =>
      route === 'graph' && args['vault'] === VAULT ? error : undefined,
    );
    expect((await screen.findAllByRole('alert')).length).toBeGreaterThan(0);
    await settle();
    expect(screen.queryByText(/none is shown/)).toBeNull();
    expect(screen.queryByText(/Reading the project first/)).toBeNull();
  });

  it('leaves no card behind on another vault', async () => {
    const user = userEvent.setup();
    let holds: (() => void) | undefined;
    const held = new Promise<void>((resolve) => (holds = resolve));
    open(`${TERN_BRIEFING}&show=discover`, ({ route, args }) =>
      route === 'graph' && args['vault'] === 'org' ? held.then(() => NO_NOTES) : undefined,
    );
    await older();
    await user.selectOptions(screen.getByLabelText('Vault'), 'org');
    // Not while the other vault is still read, and not after it.
    expect(where).toBe('/briefing?vault=org&since=2026-12-07&show=discover');
    expect(part()).not.toHaveTextContent(WORDS.lowWater);
    expect(part()).toHaveTextContent('Reading the project first…');
    act(() => holds?.());
    await waitFor(() => {
      expect(part()).not.toHaveTextContent('Reading the project first…');
    });
    await settle();
    expect(part()).not.toHaveTextContent(/quay/i);
    await user.click(review());
    await recap();
    expect(part()).toHaveTextContent('No supported highlights for this period.');
    expect(part()).not.toHaveTextContent(WORDS.sailing);
    // And the period starts afresh on the way back, with the picture's form closed.
    await user.click(button('Earlier week'));
    await user.selectOptions(screen.getByLabelText('Vault'), VAULT);
    expect(await within(part()).findByText(WORDS.sailing)).toBeVisible();
  });

  it('holds the review to what was left out of the discoveries', async () => {
    const user = userEvent.setup();
    open(`${TERN_BRIEFING}&show=review`);
    await recap();
    expect(within(part()).getByText(WORDS.sailing)).toBeVisible();
    // Another tab leaves the folder out, then takes that back and leaves out a topic.
    const folder = (on: boolean) => {
      act(() => {
        updateRediscovery(ALICE, (s) => setExcluded(s, VAULT, 'folders', 'timetable', on));
      });
    };
    folder(true);
    expect(part()).not.toHaveTextContent(WORDS.sailing);
    await recap();
    await settle();
    expect(part()).not.toHaveTextContent(WORDS.sailing);
    expect(part()).toHaveTextContent('What you left out');
    await user.click(button(/public picture/));
    expect(await screen.findByText(/Your exclusions \(1 folder\)/)).toBeVisible();
    await user.click(button('Back to the recap'));
    folder(false);
    expect(await within(part()).findByText(WORDS.sailing)).toBeVisible();
    // Nothing is left out any more, so a week that is over is covered whole again.
    await user.click(button('Earlier week'));
    expect(part()).not.toHaveTextContent('Partial coverage');
    folder(true);
    await settle();
    expect(part()).toHaveTextContent('Partial coverage');
    folder(false);
    await settle();
    expect(part()).not.toHaveTextContent('Partial coverage');
    await user.click(button('Later week'));
    act(() => {
      updateChoices(ALICE, VAULT, (choices) =>
        excludeTopic(choices, { key: termOf('sailing'), label: 'sailing' }),
      );
    });
    await recap();
    await settle();
    expect(part()).not.toHaveTextContent(WORDS.sailing);
  });

  it('keeps the period, and sources hidden, while the project is read again', async () => {
    const user = userEvent.setup();
    updateRediscovery(ALICE, (s) => setExcluded(s, VAULT, 'folders', 'stores', true));
    let titles: Promise<void> | undefined;
    const { api } = open(`${TERN_BRIEFING}&show=review`, ({ route, args }) =>
      // A queue that cannot be read makes the briefing offer to read the project again.
      route === 'review'
        ? new ApiError(500, 'internal', 'The queue could not be read.')
        : route === 'graph' && args['as_of'] !== undefined && titles
          ? titles.then(() => undefined)
          : undefined,
    );
    await waitFor(() => {
      expect(part()).toHaveTextContent(WORDS.sailing);
    });
    await user.click(screen.getByRole('checkbox', { name: /Hide sources/ }));
    await user.click(screen.getByRole('radio', { name: 'Year' }));
    let arrive: (() => void) | undefined;
    titles = new Promise((resolve) => (arrive = resolve));
    const reads = () => api.calls.filter(({ route }) => route === 'read').length;
    const before = reads();
    await user.click(button('Read again'));
    await waitFor(() => {
      expect(reads()).toBeGreaterThan(before);
    });
    await settle();
    const unchanged = () => {
      expect(screen.getByRole('radio', { name: 'Year' })).toBeChecked();
      expect(screen.getByRole('checkbox', { name: /Hide sources/ })).toBeChecked();
      expect(within(part()).getByText(WORDS.sailing)).toBeVisible();
      expect(within(part()).queryByRole('button', { name: /Inspect sources/ })).toBeNull();
    };
    unchanged();
    // What is left out meanwhile goes at once, by the titles known so far.
    act(() => {
      updateRediscovery(ALICE, (s) => setExcluded(s, VAULT, 'folders', 'timetable', true));
    });
    expect(part()).not.toHaveTextContent(WORDS.sailing);
    act(() => {
      updateRediscovery(ALICE, (s) => setExcluded(s, VAULT, 'folders', 'timetable', false));
    });
    titles = undefined;
    act(() => arrive?.());
    await settle();
    unchanged();
  });

  it('makes a public picture only when asked, and nothing of it on the way back', async () => {
    const user = userEvent.setup();
    const { api } = open(`${TERN_BRIEFING}&show=review`);
    await recap();
    await settle();
    const before = api.calls.length;
    await user.click(button(/public picture/));
    expect(await screen.findByRole('checkbox', { name: /^team\/tern/ })).not.toBeChecked();
    // Only this project is offered, and none of its words is on the form.
    expect(screen.queryByRole('checkbox', { name: /^org/ })).toBeNull();
    expect(part()).not.toHaveTextContent(WORDS.sailing);
    expect(button(/^Approve these notes/)).toBeDisabled();
    expect(api.calls.slice(before).every(({ route }) => ['session', 'graph'].includes(route))).toBe(
      true,
    );
    await user.click(button('Back to the recap'));
    expect(button(/public picture/)).toHaveFocus();
    expect(within(part()).getByText(WORDS.sailing)).toBeVisible();
  });

  it.each(['discover', 'review'])('takes %s away with the vault', async (show) => {
    const access = { read: PAGE_SESSION.vaults.read };
    open(`${TERN_BRIEFING}&show=${show}`, ({ route }) =>
      route === 'session'
        ? { ...PAGE_SESSION, vaults: { read: access.read, write: [] } }
        : access.read.includes(VAULT) || route === 'activity'
          ? undefined
          : refused(),
    );
    const words = show === 'discover' ? WORDS.lowWater : WORDS.sailing;
    await waitFor(() => {
      expect(part()).toHaveTextContent(words);
    });
    access.read = ['org'];
    act(() => {
      window.dispatchEvent(new Event('focus'));
    });
    await waitFor(() => {
      expect(document.body).not.toHaveTextContent(/quay/i);
    });
    await settle();
    expect(document.body).not.toHaveTextContent(/quay|sailing/i);
  });

  it('asks who may read what when a part is opened', async () => {
    const access = { read: PAGE_SESSION.vaults.read };
    open(TERN_BRIEFING, ({ route }) =>
      route === 'session'
        ? { ...PAGE_SESSION, vaults: { read: access.read, write: [] } }
        : undefined,
    );
    await read();
    access.read = ['org'];
    await userEvent.click(review());
    await waitFor(() => {
      expect(document.body).not.toHaveTextContent(/quay/i);
    });
  });

  it('is of the same day in both parts, also after midnight', async () => {
    const user = userEvent.setup();
    open(`${TERN_BRIEFING}&show=review`);
    await recap();
    expect(part()).toHaveTextContent('2026-12-07 – 2026-12-13');
    vi.setSystemTime(new Date('2026-12-14T08:00:00Z'));
    act(() => {
      document.dispatchEvent(new Event('visibilitychange'));
    });
    // The week that was open stays open, and the new one is there to go to.
    const later = button('Later week');
    await waitFor(() => {
      expect(later).toHaveAttribute('aria-disabled', 'false');
    });
    await user.click(later);
    expect(part()).toHaveTextContent('2026-12-14 – 2026-12-20');
    await user.click(discover());
    await settle();
    // The panel is of today, and not a view of an earlier day.
    expect(part()).not.toHaveTextContent(/as of|earlier day/i);
  });

  it('forgets all the parts keep, and closes the one that is open', async () => {
    const user = userEvent.setup();
    open(`${TERN_BRIEFING}&show=discover`);
    await older();
    await user.click(review());
    await recap();
    await user.click(screen.getByRole('radio', { name: 'Year' }));
    act(() => {
      updateChoices(ALICE, VAULT, (choices) => excludeTopic(choices, { key: 'fog', label: 'fog' }));
    });
    const entries = () => kept().filter((key) => key.startsWith(REDISCOVERY_KEY));
    expect(entries()).toHaveLength(1);
    expect(window.localStorage.getItem(THEMES_KEY)).toContain('fog');
    window.localStorage.setItem(
      MILESTONES_KEY,
      JSON.stringify({
        v: 1,
        viewers: { 'person:zed': { sizes: true }, [viewerKey(PAGE_SESSION)]: { sizes: true } },
      }),
    );
    await user.click(screen.getByText('Kept in this browser'));
    await user.click(button('Forget what this browser keeps'));
    await settle();
    expect(where).toBe(TERN_BRIEFING);
    expect(part()).toBeEmptyDOMElement();
    expect(entries()).toEqual([]);
    expect(window.localStorage.getItem(THEMES_KEY) ?? '').not.toContain('fog');
    // Another person's is theirs to forget.
    expect(JSON.parse(window.localStorage.getItem(MILESTONES_KEY) ?? 'null')).toEqual({
      v: 1,
      viewers: { 'person:zed': { sizes: true } },
    });
  });

  it('reads the note of the day’s older line among the first', async () => {
    updateRediscovery(ALICE, (s) =>
      rememberShown(s, PROJECT, TODAY, { note: EAST_QUAY, line: LINE.lowWater }),
    );
    const { api } = open();
    await read();
    const [first] = api.calls.filter(({ route }) => route === 'read');
    expect(first?.args['note']).toBe(EAST_QUAY);
  });
});
