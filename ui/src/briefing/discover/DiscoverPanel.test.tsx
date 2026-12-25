// The panel as a person meets it, over what a real server answered for the Tern ferry
// (testing.ts). The day is the reader's, so the clock is set and the time zone is named.

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../../api/client';
import type { Graph, LinksResult, ReadResult } from '../../api/generated';
import { onCaptureRequest } from '../../compose/capture-request';
import { ThemeProvider } from '../../theme/theme';
import type { Loaded } from '../load';
import {
  REDISCOVERY_KEY,
  dismiss,
  forgetRediscovery,
  rememberShown,
  resetRediscovery,
  setExcluded,
  shownOn,
  updateRediscovery,
  type RediscoveryState,
} from '../rediscovery/state';
import { scopeKey } from '../scope';
import { STORAGE_KEY, excludeTopic, updateChoices } from '../themes/choices';
import { topicsOf, wordsOf } from '../themes/words';
import { DiscoverPanel, forgetDiscoveries, type DiscoverPanelProps } from './index';
import {
  ALICE,
  BEFORE,
  EAST_QUAY,
  FOG,
  LINE,
  NIGHT_SHIFT,
  PROJECT,
  RAMP_LAMPS,
  SAILINGS,
  SURVEY,
  TERN,
  TODAY,
  VAULT,
  WORDS,
  captured,
  edited,
  refused,
  sessionOf,
  ternClient,
  ternProject,
  type Override,
} from './testing';

const MORNING = new Date(`${TODAY}T08:00:00Z`);
/** All the panel calls: none of these can write. */
const READS = ['session', 'graph', 'links', 'read'];
const REASON = /644 days after the one in “East quay”/;

let project: Loaded;

beforeEach(async () => {
  vi.stubEnv('TZ', 'Europe/Paris');
  // Only the clock: what waits for an answer or for a click runs as it does in a browser.
  vi.useFakeTimers({ toFake: ['Date'], now: MORNING });
  resetRediscovery();
  project = await ternProject();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
});

function Where() {
  const { pathname, search } = useLocation();
  return <output data-testid="where">{`${pathname}${search}`}</output>;
}

const tree = (props: Partial<DiscoverPanelProps> = {}) => (
  <ThemeProvider>
    <MemoryRouter>
      <DiscoverPanel
        api={props.api ?? ternClient()}
        viewer={ALICE}
        readable={TERN.session.vaults.read}
        loaded={project}
        {...props}
      />
      <Where />
    </MemoryRouter>
  </ThemeProvider>
);
/** Renders the panel; one client for its life, as the app has. */
function show(props: Partial<DiscoverPanelProps> = {}, override?: Override) {
  const api = ternClient(override);
  const view = render(tree({ api, ...props }));
  return {
    api,
    again: (next: Partial<DiscoverPanelProps>) => {
      view.rerender(tree({ api, ...props, ...next }));
    },
    unmount: view.unmount,
  };
}
/** Lets every answer on its way arrive. */
const settle = () => act(() => new Promise<void>((resolve) => setTimeout(resolve, 30)));
const card = () => screen.queryByRole('region', { name: 'An older line that may matter now' });
const memory = () => screen.queryByRole('region', { name: 'A memory for today' });
const found = () => screen.findByRole('region', { name: 'An older line that may matter now' });
const button = (name: string | RegExp) => screen.getByRole('button', { name });
/** The follow-up of a question. Themes and gaps can have an entry of its own for it. */
const followup = (name: string) =>
  screen
    .queryAllByRole('article', { name })
    .find((item) => within(item).queryByRole('button', { name: 'Resume' }) !== null);
const theFollowup = (name: string) => {
  const item = followup(name);
  if (!item) throw new Error(`no follow-up: ${name}`);
  return item;
};
const where = () => screen.getByTestId('where').textContent;
const panel = () => document.querySelector('[data-discover-panel]');
/** Whether anything of the panel can be seen. */
const seen = () => {
  const root = panel();
  return root?.childElementCount !== 0 && root?.getAttribute('style') !== 'visibility: hidden;';
};
async function comeBack() {
  act(() => {
    document.dispatchEvent(new Event('visibilitychange'));
  });
  await settle();
}
/** The links of the note with the older line, as the last look asks for them. */
const eastQuay = {
  vault: VAULT,
  note: EAST_QUAY,
  kind: ['relation'],
  direction: 'both',
  limit: 100,
  verbosity: 'concise',
};
const change = (how: (state: RediscoveryState) => RediscoveryState) => {
  act(() => {
    updateRediscovery(ALICE, how);
  });
};
/** Refuses the last look at any line, so that no connection is found. */
const noConnection: Override = ({ route, args }) =>
  route === 'graph' && args['as_of'] !== undefined ? refused() : undefined;

describe('the one surprise of a day', () => {
  it('shows a connection with its reason, its days, its doubt and its sources', async () => {
    const { api } = show();
    const region = within(await found());
    expect(region.getByText(WORDS.lowWater)).toBeVisible();
    expect(region.getByText(WORDS.sailing)).toBeVisible();
    expect(region.getByText('644 days apart')).toBeVisible();
    expect(region.getByText(REASON)).toBeVisible();
    expect(region.getByText(/uncertain\. This is a suggestion/)).toBeVisible();
    const href = (name: string) => region.getByRole('link', { name }).getAttribute('href');
    expect(href('Inspect “East quay”')).toBe(
      `/inspect?vault=team%2Ftern&note=quays%2Feast-quay.md&line=${LINE.lowWater}`,
    );
    expect(href('Tide survey')).toBe('/inspect?vault=team%2Ftern&note=sources%2Ftide-survey.md');
    // One at most: the daily memory has something to say today, and does not.
    expect(memory()).toBeNull();
    // And only the button for the rest.
    expect(button('Follow-ups, themes and gaps')).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('heading', { name: 'Themes and gaps' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Revisit unfinished work' })).toBeNull();
    // Reads only: a write or a write session would be a call of another name.
    await settle();
    expect(new Set(api.calls.map(({ route }) => route))).toEqual(
      new Set(['session', 'graph', 'links', 'read']),
    );
  });

  it('shows the daily memory when no connection is good enough', async () => {
    show({}, noConnection);
    expect(await screen.findByRole('region', { name: 'A memory for today' })).toBeVisible();
    expect(card()).toBeNull();
  });

  it('leaves the turn to the daily memory when only a popular source is shared', async () => {
    show({ exclusions: { notes: [SURVEY] } });
    expect(await screen.findByRole('region', { name: 'A memory for today' })).toBeVisible();
    expect(card()).toBeNull();
  });

  it('says nothing when neither has anything good, and leaves the button', async () => {
    show({ exclusions: { folders: ['quays', 'crew', 'safety', 'questions'] } });
    await settle();
    expect(card()).toBeNull();
    expect(memory()).toBeNull();
    expect(screen.queryAllByRole('heading')).toEqual([]);
    expect(button('Follow-ups, themes and gaps')).toBeVisible();
  });

  it('does not show a memory while it still looks for a connection', async () => {
    let answer: () => void = () => undefined;
    const waits = new Promise<void>((resolve) => {
      answer = resolve;
    });
    show({}, ({ route, args }) =>
      route === 'graph' && args['as_of'] !== undefined
        ? waits.then(() => captured('graph', args))
        : undefined,
    );
    await settle();
    expect(memory()).toBeNull();
    answer();
    await found();
  });

  it('is the same line on every visit of the day, and rests after it', async () => {
    const first = show();
    await found();
    const state = () => {
      let now: RediscoveryState | undefined;
      updateRediscovery(ALICE, (s) => (now = s));
      return now as RediscoveryState;
    };
    expect(shownOn(state(), scopeKey(PROJECT), TODAY)).toMatchObject({
      note: EAST_QUAY,
      line: LINE.lowWater,
    });
    first.unmount();
    show();
    await found();
    expect(screen.getByText(WORDS.lowWater)).toBeVisible();
    // The next day the line has been seen: another takes its turn.
    vi.setSystemTime(new Date('2026-12-11T08:00:00Z'));
    first.unmount();
    document.body.innerHTML = '';
    show({}, ({ route, args }) =>
      route === 'graph' && args['as_of'] === '2026-12-11'
        ? captured('graph', { vault: VAULT, as_of: TODAY })
        : undefined,
    );
    await found();
    expect(screen.getByText(WORDS.nightShift)).toBeVisible();
    expect(screen.queryByText(WORDS.lowWater)).toBeNull();
  });

  it('keeps to the line another tab gave the day', async () => {
    updateRediscovery(ALICE, (s) =>
      rememberShown(s, PROJECT, TODAY, { note: NIGHT_SHIFT, line: LINE.nightShift }),
    );
    show();
    await found();
    expect(screen.getByText(WORDS.nightShift)).toBeVisible();
  });

  it('stays a memory for the day once it was one', async () => {
    let online = false;
    const { again } = show({}, (call) => (online ? undefined : noConnection(call)));
    await screen.findByRole('region', { name: 'A memory for today' });
    const line = within(memory() as HTMLElement).getAllByRole('heading', { level: 3 })[0]
      ?.textContent;
    online = true;
    again({ loaded: await ternProject() });
    await settle();
    // It may be told as a connection now, but it is no other line.
    expect(screen.getAllByText(line ?? 'none')[0]).toBeVisible();
    expect(screen.getAllByRole('region', { name: /memory for today|may matter now/ })).toHaveLength(
      1,
    );
  });

  it.each([undefined, { folders: ['sources/private'] }])(
    'is off when the person turned the daily memory off',
    async (exclusions) => {
      change((s) => ({ ...s, off: true }));
      const { api } = show({ exclusions });
      await settle();
      expect(card()).toBeNull();
      expect(api.calls.map(({ route }) => route)).toEqual(['session']);
      await userEvent.click(button('Turn it on'));
      await found();
    },
  );
});

describe('what a person does with it', () => {
  it('dismisses it, offers nothing in its place, and takes that back', async () => {
    const user = userEvent.setup();
    const { api } = show();
    within(await found());
    button('Dismiss').focus();
    await user.keyboard('{Enter}');
    expect(card()).toBeNull();
    expect(panel()).toHaveFocus();
    expect(screen.getByText('Dismissed. The older line is not offered again.')).toBeVisible();
    await settle();
    expect(card()).toBeNull();
    expect(memory()).toBeNull();
    await user.click(button('Undo'));
    expect(await found()).toBeVisible();
    expect(api.calls.every(({ route }) => READS.includes(route))).toBe(true);
  });

  it('snoozes it for a week', async () => {
    const user = userEvent.setup();
    const { unmount } = show();
    await found();
    await user.click(button('Snooze for a week'));
    expect(screen.getByText(/may come back from 2026-12-17/)).toBeVisible();
    expect(card()).toBeNull();
    unmount();
    vi.setSystemTime(new Date('2026-12-17T08:00:00Z'));
    show({}, ({ route, args }) =>
      route === 'graph' && args['as_of'] !== undefined
        ? captured('graph', { vault: VAULT, as_of: TODAY })
        : undefined,
    );
    await found();
    expect(screen.getByText(WORDS.lowWater)).toBeVisible();
  });

  it('leaves out its folder, for every part of the panel', async () => {
    const user = userEvent.setup();
    show();
    await found();
    await user.click(screen.getByText('Leave out'));
    await user.click(button('Leave out the folder quays'));
    await settle();
    expect(card()).toBeNull();
    await user.click(button('Follow-ups, themes and gaps'));
    expect(screen.getByText(/What you left out is not counted here/)).toBeVisible();
    await user.click(button('Revisit unfinished work'));
    expect(followup(WORDS.howManyLamps)).toBeUndefined();
    expect(theFollowup(WORDS.whoCancels)).toBeVisible();
    await user.click(button('Undo'));
    expect(await found()).toBeVisible();
  });

  it('does not let the memory take the day while a connection is looked for', async () => {
    let answer: () => void = () => undefined;
    const waits = new Promise<void>((resolve) => {
      answer = resolve;
    });
    let slow = false;
    const { again } = show(
      { exclusions: { folders: ['quays', 'crew', 'safety', 'questions'] } },
      ({ route, args }) =>
        slow && route === 'graph' && args['as_of'] !== undefined
          ? waits.then(() => captured('graph', args))
          : undefined,
    );
    await settle();
    slow = true;
    again({ exclusions: undefined });
    await settle();
    expect(memory()).toBeNull();
    answer();
    await found();
    expect(screen.getByText(WORDS.lowWater)).toBeVisible();
  });

  it('does not let the memory take the day while a new reading is searched', async () => {
    let answer: () => void = () => undefined;
    const waits = new Promise<void>((resolve) => {
      answer = resolve;
    });
    const { again } = show({ loaded: { ...project, notes: [] } }, ({ route, args }) =>
      route === 'graph' && args['as_of'] !== undefined
        ? waits.then(() => captured('graph', args))
        : undefined,
    );
    await settle();
    again({ loaded: project });
    await settle();
    expect(memory()).toBeNull();
    answer();
    await found();
    expect(screen.getByText(WORDS.lowWater)).toBeVisible();
  });

  it('does not offer as a memory what was found to be disputed', async () => {
    let disputed = false;
    let broken = false;
    show({}, ({ route, args }) => {
      if (broken && route === 'graph' && args['as_of']) {
        return new ApiError(500, 'internal', 'broken');
      }
      if (!disputed || route !== 'links' || args['direction'] !== 'both') return undefined;
      const links = captured<LinksResult>('links', args);
      const [edge] = links.edges ?? [];
      if (args['note'] === EAST_QUAY && edge && 'note' in edge.from) {
        const from = { ...edge.from, line_id: 'cccccccccccc' };
        links.edges?.push({ ...edge, name: 'contradicts', from, to: edge.from });
      }
      return links;
    });
    await found();
    disputed = true;
    await comeBack();
    expect(card()).toBeNull();
    expect(screen.queryByText(WORDS.lowWater)).toBeNull();
    // Nor when a later look cannot say it again.
    broken = true;
    await comeBack();
    expect(screen.queryByText(WORDS.lowWater)).toBeNull();
    // Once a look finds it undisputed it may be shown, and also as a memory from then on.
    broken = disputed = false;
    await comeBack();
    expect(card()).toBeVisible();
    broken = true;
    await comeBack();
    expect(card()).toBeNull();
    expect(screen.getByRole('region', { name: 'A memory for today' })).toBeVisible();
  });

  it('hears of a dispute that rules a pair out before the last look', async () => {
    let disputed = false;
    show({}, ({ route, args }) => {
      if (!disputed || route !== 'links' || args['note'] !== SAILINGS) return undefined;
      const links = captured<LinksResult>('links', args);
      const [edge] = links.edges ?? [];
      if (edge && 'note' in edge.from) {
        const from = { ...edge.from, line_id: 'cccccccccccc' };
        const to = { ...edge.from, note: EAST_QUAY, line_id: LINE.lowWater };
        links.edges?.push({ ...edge, name: 'contradicts', from, to });
      }
      return links;
    });
    await found();
    disputed = true;
    await comeBack();
    expect(card()).toBeNull();
    expect(screen.queryByText(WORDS.lowWater)).toBeNull();
  });

  /** With a contradiction in `from`, written since the reading, that points at the older line in `to`. */
  const against = (links: LinksResult, from: string, to: string) => {
    const [edge] = links.edges ?? [];
    if (!edge || !('note' in edge.from)) throw new Error('no link');
    links.edges?.push({
      ...edge,
      name: 'contradicts',
      from: { ...edge.from, note: from, line_id: 'cccccccccccc' },
      to: { ...edge.from, note: to, line_id: LINE.lowWater },
    });
    return links;
  };
  /**
   * Whether these are the links the last look asks for. The daily memory asks for those that
   * lead out of its line, and learns of no contradiction in another note.
   */
  const isLastLook = ({ route, args }: Parameters<Override>[0]) =>
    route === 'links' && args['note'] === EAST_QUAY && args['direction'] === 'both';
  /** Gives the day its line, so that the memory has it to show when there is no connection. */
  const storeLowWater = () => {
    updateRediscovery(ALICE, (s) =>
      rememberShown(s, PROJECT, TODAY, { note: EAST_QUAY, line: LINE.lowWater }),
    );
  };

  it('offers no line, also not as a memory, when a copy of it is disputed', async () => {
    storeLowWater();
    let disputed = false;
    show({}, ({ route, args }) =>
      disputed && route === 'links' && args['note'] === SAILINGS
        ? against(captured<LinksResult>('links', args), SAILINGS, 'archive/east-quay.md')
        : undefined,
    );
    await found();
    disputed = true;
    await comeBack();
    expect(card()).toBeNull();
    expect(screen.queryByText(WORDS.lowWater)).toBeNull();
  });

  it.each<[string, (links: LinksResult, args: Record<string, unknown>) => unknown]>([
    [
      'whose second page fails',
      (links, { cursor }) =>
        cursor === undefined
          ? { ...links, more: true, cursor: 'next' }
          : new ApiError(500, 'internal', 'broken'),
    ],
    [
      'whose second page is cut',
      (links, { cursor }) =>
        cursor === undefined
          ? { ...links, more: true, cursor: 'next' }
          : { ...links, edges: [], cut: true },
    ],
    ['that is cut', (links) => ({ ...links, cut: true })],
  ])('keeps a dispute from a list of links %s', async (_, broken) => {
    storeLowWater();
    let disputed = false;
    show({}, (call) => {
      if (!isLastLook(call)) return undefined;
      const links = captured<LinksResult>('links', eastQuay);
      return broken(disputed ? against(links, RAMP_LAMPS, EAST_QUAY) : links, call.args);
    });
    await settle();
    // Without a dispute there is no connection either, and the day's line is the memory.
    expect(card()).toBeNull();
    expect(memory()).toBeVisible();
    expect(screen.getByText(WORDS.lowWater)).toBeVisible();
    disputed = true;
    await comeBack();
    expect(card()).toBeNull();
    expect(screen.queryByText(WORDS.lowWater)).toBeNull();
  });

  it('waits for what the links say of a dispute when another call has failed', async () => {
    storeLowWater();
    let answer: () => void = () => undefined;
    show({}, (call) => {
      if (isLastLook(call)) {
        return new Promise((resolve) => {
          answer = () => {
            resolve(against(captured('links', eastQuay), RAMP_LAMPS, EAST_QUAY));
          };
        });
      }
      return call.route === 'read' && call.args['note'] === SAILINGS
        ? new ApiError(500, 'internal', 'broken')
        : undefined;
    });
    await settle();
    expect(screen.queryByText(WORDS.lowWater)).toBeNull();
    answer();
    await settle();
    expect(screen.queryByText(WORDS.lowWater)).toBeNull();
  });

  it.each<[string, () => unknown]>([
    ['is on its way', () => new Promise(() => undefined)],
    ['cannot be had', () => new ApiError(500, 'internal', 'broken')],
  ])('pairs nothing by the title of two notes while the vault’s list %s', async (_, list) => {
    const user = userEvent.setup();
    const { again } = show({}, ({ route, args }) =>
      route === 'graph' && args['as_of'] ? list() : undefined,
    );
    await user.click(button('Follow-ups, themes and gaps'));
    await user.click(button('Revisit unfinished work'));
    expect(followup('Who may cancel a sailing in fog?')).toBeDefined();
    const [first] = project.listed;
    if (!first) throw new Error('no listing');
    const other = { ...first, path: 'archive/fog.md', title: 'Fog' };
    again({ loaded: { ...project, listed: [...project.listed, other] } });
    await settle();
    expect(followup('Who may cancel a sailing in fog?')).toBeUndefined();
    expect(followup('How many lamps does the ramp need?')).toBeUndefined();
  });

  it('has no memory of a line with a citation that nobody can place', async () => {
    const override = edited(EAST_QUAY, LINE.lowWater, (read, at) => {
      read.lines?.[at]?.sources.push({ target: 'Private survey', resolved: false });
    });
    const loaded = await ternProject(ternClient(override));
    updateRediscovery(ALICE, (s) =>
      rememberShown(s, PROJECT, TODAY, { note: EAST_QUAY, line: LINE.lowWater }),
    );
    const { again } = show({ loaded, exclusions: { folders: ['sources/private'] } }, override);
    await settle();
    expect(screen.queryByText(WORDS.lowWater)).toBeNull();
    again({ exclusions: undefined });
    await settle();
    expect(screen.getByText(WORDS.lowWater)).toBeVisible();
  });

  it('leaves out behind the button what cites a source of an excluded folder', async () => {
    const user = userEvent.setup();
    show({ exclusions: { folders: ['sources'] } });
    await user.click(button('Follow-ups, themes and gaps'));
    expect(screen.queryByText(/skipper on duty/)).toBeNull();
    await settle();
    expect(screen.getByText(/What you left out is not counted here/)).toBeVisible();
    expect(screen.queryByText(/skipper on duty/)).toBeNull();
    expect(screen.queryByRole('button', { name: 'Revisit unfinished work' })).toBeNull();
  });

  it('does not judge a new reading by an earlier list of the sources', async () => {
    const user = userEvent.setup();
    let slow = false;
    const { again } = show({ exclusions: { folders: ['sources/private'] } }, ({ route, args }) =>
      slow && route === 'graph' && args['as_of'] ? new Promise(() => undefined) : undefined,
    );
    await user.click(button('Follow-ups, themes and gaps'));
    await user.click(button('Revisit unfinished work'));
    expect(theFollowup(WORDS.whoCancels)).toBeVisible();
    slow = true;
    again({ loaded: { ...project } });
    expect(followup(WORDS.whoCancels)).toBeUndefined();
    expect(screen.getByText('Checking what you left out…')).toBeVisible();
  });

  it('shows nothing behind the button before it is known what is left out', async () => {
    const user = userEvent.setup();
    let answer: () => void = () => undefined;
    const waits = new Promise<void>((resolve) => {
      answer = resolve;
    });
    let cut = false;
    const { again } = show({ exclusions: { folders: ['sources'] } }, ({ route, args }) => {
      if (route !== 'graph' || args['as_of'] === undefined) return undefined;
      return waits.then(() => ({ ...captured<Graph>('graph', args), cut }));
    });
    await user.click(button('Follow-ups, themes and gaps'));
    expect(screen.getByText('Checking what you left out…')).toBeVisible();
    expect(screen.queryByRole('heading', { name: 'Themes and gaps' })).toBeNull();
    // A list that is not whole cannot tell: what cites a source stays out.
    cut = true;
    answer();
    await settle();
    expect(screen.getByRole('heading', { name: 'Themes and gaps' })).toBeVisible();
    again({ exclusions: { folders: ['elsewhere'] } });
    await settle();
    expect(screen.queryByRole('button', { name: 'Revisit unfinished work' })).toBeNull();
  });

  it('keeps the way back on the daily memory’s own card', async () => {
    const user = userEvent.setup();
    show({}, noConnection);
    await screen.findByRole('region', { name: 'A memory for today' });
    await user.click(within(memory() as HTMLElement).getByText('What may be offered'));
    await user.click(button('Leave out this note'));
    await settle();
    await user.click(button('Undo'));
    expect(await screen.findByRole('region', { name: 'A memory for today' })).toBeVisible();
  });

  it('says so when every follow-up was dismissed', async () => {
    const user = userEvent.setup();
    show();
    await found();
    await user.click(button('Follow-ups, themes and gaps'));
    await user.click(button('Revisit unfinished work'));
    for (const name of [WORDS.whoCancels, WORDS.howManyLamps]) {
      await user.click(within(theFollowup(name)).getByRole('button', { name: 'Dismiss' }));
    }
    expect(screen.getByText(/You dismissed every follow-up/)).toBeVisible();
    expect(screen.queryByText(/No open question that was read/)).toBeNull();
  });

  it('keeps no word of a note in the browser', async () => {
    const user = userEvent.setup();
    show();
    await found();
    await user.click(button('Snooze for a week'));
    await user.click(button('Follow-ups, themes and gaps'));
    await user.click(button('Revisit unfinished work'));
    const article = theFollowup(WORDS.whoCancels);
    await user.click(within(article).getByRole('button', { name: 'Dismiss' }));
    const kept = JSON.stringify(Object.entries(window.localStorage));
    expect(kept).toContain(REDISCOVERY_KEY);
    for (const words of Object.values(WORDS)) expect(kept).not.toContain(words);
    forgetDiscoveries(ALICE);
    expect(JSON.stringify(Object.keys(window.localStorage))).not.toContain(REDISCOVERY_KEY);
  });
});

describe('the evidence journey', () => {
  it('opens in place by keyboard, and gives the focus back on Escape', async () => {
    const user = userEvent.setup();
    show();
    await found();
    const explore = button('Explore the connection');
    explore.focus();
    await user.keyboard('{Enter}');
    expect(explore).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('heading', { name: 'How these ideas connect' })).toHaveFocus();
    expect(screen.getByText('2 established links.')).toBeInTheDocument();
    expect(where()).toBe('/');
    await user.keyboard('{Escape}{Escape}');
    await waitFor(() => {
      expect(explore).toHaveAttribute('aria-expanded', 'false');
    });
    expect(explore).toHaveFocus();
  });

  it('gives the focus to its button where a press gives a button none, as in Safari', async () => {
    show();
    await found();
    fireEvent.click(button('Explore the connection'));
    fireEvent.click(button('Close'));
    expect(button('Explore the connection')).toHaveFocus();
  });

  it('does not play by itself with reduced motion, and every step can be reached', async () => {
    const matchMedia = vi.spyOn(window, 'matchMedia').mockImplementation(
      (media) =>
        ({
          media,
          matches: media.includes('reduced-motion'),
          addEventListener: () => undefined,
          removeEventListener: () => undefined,
        }) as unknown as MediaQueryList,
    );
    try {
      const user = userEvent.setup();
      show();
      await found();
      await user.click(button('Explore the connection'));
      expect(screen.queryByRole('button', { name: /^(Play|Pause)/ })).toBeNull();
      const said: string[] = [];
      for (let i = 0; i < 4; i += 1) {
        await user.click(button('Next'));
        const box = document.querySelector('[data-discover-journey]') as HTMLElement;
        said.push(within(box).getByRole('status').textContent);
      }
      expect(said[1]).toMatch(/^Step 1 of 2\. Established/);
      expect(said[2]).toMatch(/^Step 2 of 2\. Established/);
      expect(said[3]).toMatch(/^The whole route/);
    } finally {
      matchMedia.mockRestore();
    }
  });

  it('inspects a source, and dismisses with the focus kept on the page', async () => {
    const user = userEvent.setup();
    show();
    await found();
    await user.click(button('Explore the connection'));
    await user.click(button('Inspect note: East quay'));
    expect(where()).toBe(
      `/inspect?vault=team%2Ftern&note=quays%2Feast-quay.md&line=${LINE.lowWater}`,
    );
    const box = within(document.querySelector('[data-discover-journey]') as HTMLElement);
    await user.click(box.getByRole('button', { name: 'Dismiss' }));
    expect(card()).toBeNull();
    expect(panel()).toHaveFocus();
  });

  it('saves nothing by itself: a review is the host’s, or leads to the line', async () => {
    const user = userEvent.setup();
    const onReview = vi.fn();
    const { api, again } = show({ onReview });
    await found();
    await user.click(button('Explore the connection'));
    expect(onReview).not.toHaveBeenCalled();
    await user.click(button('Review suggestion'));
    expect(onReview).toHaveBeenCalledOnce();
    expect(onReview.mock.calls[0]?.[0]).toMatchObject({ older: { line: LINE.lowWater } });
    again({ onReview: undefined });
    await user.click(button('Review suggestion'));
    expect(where()).toContain(`line=${LINE.sailing}`);
    expect(api.calls.every(({ route }) => READS.includes(route))).toBe(true);
  });
});

describe('when access or the project changes', () => {
  it('shows nothing of a vault that may not be read any more', async () => {
    const user = userEvent.setup();
    const { again } = show();
    await found();
    await user.click(button('Follow-ups, themes and gaps'));
    again({ readable: [] });
    expect(panel()).toBeEmptyDOMElement();
    expect(panel()).toHaveFocus();
    expect(panel()).not.toHaveAttribute('role');
  });

  it.each([401, 403, 404])('shows nothing once the project is refused with %i', async (status) => {
    const { again } = show();
    await found();
    again({ error: new ApiError(status, 'not_found', 'no') });
    expect(panel()).toBeEmptyDOMElement();
  });

  it('looks again when the page comes back, and drops a line that is refused then', async () => {
    let closed = false;
    show({}, ({ route, args }) =>
      closed && route === 'read' && args['note'] === EAST_QUAY ? refused() : undefined,
    );
    await found();
    closed = true;
    await comeBack();
    expect(card()).toBeNull();
    expect(screen.queryByText(WORDS.lowWater)).toBeNull();
  });

  it.each([
    ['refuses every call', refused()],
    ['no longer lists the vault', { ...TERN.session, vaults: { read: ['org'], write: [] } }],
    ['knows another person', { ...TERN.session, caller: { actor: 'person:bob' } }],
  ])('hides all it read once the server %s, until it may show it again', async (_, session) => {
    const user = userEvent.setup();
    let closed = false;
    show({}, ({ route }) => {
      if (!closed) return undefined;
      return session instanceof Error || route === 'session' ? session : undefined;
    });
    await found();
    await user.click(button('Follow-ups, themes and gaps'));
    await user.click(button('Revisit unfinished work'));
    closed = true;
    await comeBack();
    expect(panel()).toBeEmptyDOMElement();
    expect(panel()).toHaveFocus();
    closed = false;
    await comeBack();
    expect(card()).toBeVisible();
  });

  it.each([
    ['refuses', () => refused()],
    ['does not answer', () => new ApiError(500, 'internal', 'broken')],
  ])('hides all when a search is refused and the session then %s', async (_, then) => {
    const user = userEvent.setup();
    let closed = false;
    let sessions = 0;
    show({}, ({ route }) => {
      if (!closed) return undefined;
      if (route !== 'session') return new ApiError(403, 'not_found', 'no');
      sessions += 1;
      // The access ends right after the first answer.
      return sessions === 1 ? undefined : then();
    });
    await found();
    await user.click(button('Follow-ups, themes and gaps'));
    closed = true;
    await comeBack();
    await waitFor(() => {
      expect(panel()).toBeEmptyDOMElement();
    });
  });

  it('shows nothing while a refusal is looked into, and gives the focus back', async () => {
    const user = userEvent.setup();
    let closed = false;
    let answer: () => void = () => undefined;
    show({}, ({ route }) => {
      if (!closed) return undefined;
      if (route !== 'session') return refused();
      return new Promise((resolve) => {
        answer = () => {
          resolve(TERN.session);
        };
      });
    });
    await found();
    await user.click(button('Follow-ups, themes and gaps'));
    expect(seen()).toBe(true);
    closed = true;
    await comeBack();
    // The session does not answer, for as long as it likes.
    expect(seen()).toBe(false);
    expect(panel()).toHaveAttribute('inert');
    // A browser takes the focus from what is inert; React gives it back once, in jsdom.
    act(() => {
      (document.activeElement as HTMLElement).blur();
    });
    closed = false;
    answer();
    await settle();
    expect(seen()).toBe(true);
    expect(panel()).not.toHaveAttribute('inert');
    expect(button('Follow-ups, themes and gaps')).toHaveFocus();
  });

  it('remembers a refusal of one vault while another is looked at', async () => {
    let session: unknown = TERN.session;
    const { again } = show({ readable: ['org', VAULT] }, ({ route }) =>
      route === 'session' ? session : undefined,
    );
    await found();
    session = { ...TERN.session, vaults: { read: ['org'], write: [] } };
    await comeBack();
    expect(panel()).toBeEmptyDOMElement();
    // Also when the other one was in doubt for a while.
    const gone = { kind: 'note' as const, note: FOG, title: 'Fog', error: refused() };
    const org = { ...project, scope: { vault: 'org', folder: null }, notes: [], gaps: [gone] };
    again({ loaded: org });
    await settle();
    expect(seen()).toBe(true);
    // Back, with the reading of before and a server that takes its time.
    session = new Promise(() => undefined);
    again({ loaded: project });
    await settle();
    expect(panel()).toBeEmptyDOMElement();
    // A doubt says less than a refusal, and takes none of it back.
    again({ loaded: { ...project, gaps: [gone] } });
    await settle();
    expect(panel()).toBeEmptyDOMElement();
  });

  it.each([
    ['confirms the access', () => TERN.session, true],
    ['fails', () => new ApiError(500, 'internal', 'broken'), false],
  ])(
    'waits, when a part of the reading was refused, until the session %s',
    async (_, then, open) => {
      let answer: (value: unknown) => void = () => undefined;
      change((s) => ({ ...s, off: true }));
      const error = new ApiError(403, 'not_found', 'no');
      const gaps = [{ kind: 'note' as const, note: FOG, title: 'Fog', error }];
      show({ loaded: { ...project, gaps } }, ({ route }) =>
        route === 'session' ? new Promise((resolve) => (answer = resolve)) : undefined,
      );
      expect(seen()).toBe(false);
      await settle();
      expect(seen()).toBe(false);
      answer(then());
      await settle();
      expect(seen()).toBe(open);
    },
  );

  it('asks anew for another person, also about a reading that was confirmed before', async () => {
    const gaps = [{ kind: 'note' as const, note: FOG, title: 'Fog', error: refused() }];
    const loaded = { ...project, gaps };
    let session: unknown = TERN.session;
    const { again } = show({ loaded }, ({ route }) => (route === 'session' ? session : undefined));
    await settle();
    expect(seen()).toBe(true);
    let answer: (value: unknown) => void = () => undefined;
    session = new Promise((resolve) => (answer = resolve));
    // The caller has not heard yet: the same reading, and the vaults of the person before.
    again({ viewer: 'person:bob' });
    expect(seen()).toBe(false);
    await settle();
    expect(seen()).toBe(false);
    expect(screen.queryByRole('button', { name: 'Follow-ups, themes and gaps' })).toBeNull();
    answer(sessionOf('person:bob'));
    await settle();
    expect(seen()).toBe(true);
  });

  it.each([
    ['ends the access', [VAULT], false],
    ['confirms the access', ['org', VAULT], true],
  ])('hears that the session %s, whatever is refused late elsewhere', async (_, read, open) => {
    const org = { ...project, scope: { vault: 'org', folder: null }, notes: [] };
    let late: (value: unknown) => void = () => undefined;
    let answer: (value: unknown) => void = () => undefined;
    let away = false;
    let sessions = 0;
    const { again } = show({ readable: ['org', VAULT] }, ({ route, args }) => {
      if (route === 'session') {
        if (!away) return undefined;
        sessions += 1;
        return new Promise((resolve) => (answer = resolve));
      }
      if (route !== 'graph') return undefined;
      return new Promise((resolve) => {
        if (args['vault'] === VAULT) late = resolve;
      });
    });
    await settle();
    away = true;
    again({ loaded: org });
    await settle();
    late(refused());
    await settle();
    // Nothing about the other project is asked while this one is on the screen.
    expect(sessions).toBe(1);
    answer({ ...TERN.session, vaults: { read, write: [] } });
    await settle();
    expect(panel()?.childElementCount !== 0).toBe(open);
    // What was refused is still in doubt when its project is shown again.
    again({ loaded: project });
    expect(seen()).toBe(false);
  });

  it('confirms the reading on the screen when a call about the one before is refused', async () => {
    let late: (value: unknown) => void = () => undefined;
    let first = true;
    const { again } = show({}, ({ route, args }) => {
      if (route !== 'graph' || !args['as_of'] || !first) return undefined;
      return new Promise((resolve) => (late = resolve));
    });
    await settle();
    first = false;
    const gaps = [{ kind: 'note' as const, note: FOG, title: 'Fog', error: refused() }];
    again({ loaded: { ...project, gaps } });
    late(refused());
    await settle();
    expect(seen()).toBe(true);
  });

  it('spends no line of a day while nothing of the panel can be seen', async () => {
    let closed = true;
    show({}, ({ route, args }) => {
      if (route === 'session') return closed ? new Promise(() => undefined) : undefined;
      return route === 'graph' && args['as_of'] ? refused() : undefined;
    });
    await settle();
    expect(seen()).toBe(false);
    expect(window.localStorage).toHaveLength(0);
    closed = false;
    await comeBack();
    expect(await screen.findByRole('region', { name: 'A memory for today' })).toBeVisible();
    expect(window.localStorage).not.toHaveLength(0);
  });

  it('spends no line on the daily memory either, before all that it needs is known', async () => {
    // Nothing recent: the memory has its turn at once, while the list of the vault waits.
    const quiet = { ...project, notes: project.notes.filter(({ path }) => path !== SAILINGS) };
    let answer: (value: unknown) => void = () => undefined;
    const slow: Override = ({ route, args }) =>
      route === 'graph' && args['as_of'] ? new Promise((resolve) => (answer = resolve)) : undefined;
    show({ loaded: quiet, exclusions: { folders: ['sources/private'] } }, slow);
    await settle();
    expect(memory()).toBeNull();
    expect(window.localStorage).toHaveLength(0);
    answer(captured('graph', { vault: VAULT, as_of: TODAY }));
    expect(await screen.findByRole('region', { name: 'A memory for today' })).toBeVisible();
  });

  it('spends no line on a reading that was refused in part, before it is confirmed', async () => {
    const gaps = [{ kind: 'note' as const, note: FOG, title: 'Fog', error: refused() }];
    show({ loaded: { ...project, gaps } }, ({ route }) =>
      route === 'session' ? new Promise(() => undefined) : undefined,
    );
    await settle();
    expect(seen()).toBe(false);
    expect(window.localStorage).toHaveLength(0);
  });

  it('is not opened again by a call that is refused after the session was', async () => {
    let session: unknown = TERN.session;
    let late: (value: unknown) => void = () => undefined;
    show({}, ({ route, args }) => {
      if (route === 'session') return session;
      return session !== TERN.session && route === 'graph' && args['as_of']
        ? new Promise((resolve) => (late = resolve))
        : undefined;
    });
    await found();
    session = refused();
    await comeBack();
    expect(panel()).toBeEmptyDOMElement();
    session = new Promise(() => undefined);
    late(refused());
    await settle();
    expect(panel()).toBeEmptyDOMElement();
  });

  it('asks for the sources once a page that opened unseen is shown', async () => {
    const hidden = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
    const quiet = { ...project, notes: project.notes.filter(({ path }) => path !== SAILINGS) };
    show({ loaded: quiet, exclusions: { folders: ['sources/private'] } });
    await settle();
    expect(memory()).toBeNull();
    hidden.mockReturnValue('visible');
    await comeBack();
    expect(await screen.findByRole('region', { name: 'A memory for today' })).toBeVisible();
  });

  it('hides all when it is the daily memory that is refused', async () => {
    const quiet = { ...project, notes: project.notes.filter(({ path }) => path !== SAILINGS) };
    let closed = false;
    let sessions = 0;
    show({ loaded: quiet }, ({ route, args }) => {
      if (route === 'session') return closed && (sessions += 1) > 1 ? refused() : undefined;
      // Only what the memory asks for: the search for a connection has nothing to ask.
      return closed && route === 'read' && args['lines'] ? refused() : undefined;
    });
    await screen.findByRole('region', { name: 'A memory for today' });
    closed = true;
    await comeBack();
    await waitFor(() => {
      expect(panel()).toBeEmptyDOMElement();
    });
  });

  it('hides all when it is the list of the vault that is refused', async () => {
    let closed = false;
    let sessions = 0;
    show({}, ({ route }) => {
      if (route === 'session') return closed && (sessions += 1) > 1 ? refused() : undefined;
      return closed && route === 'graph' ? refused() : undefined;
    });
    await found();
    closed = true;
    await comeBack();
    await waitFor(() => {
      expect(panel()).toBeEmptyDOMElement();
    });
  });

  it('hears a refusal behind another failure', async () => {
    let closed = false;
    let sessions = 0;
    show({}, async ({ route, args }) => {
      if (!closed) return undefined;
      if (route === 'session') return (sessions += 1) > 1 ? refused() : undefined;
      if (route === 'read') return new ApiError(500, 'internal', 'broken');
      if (route !== 'links' || args['note'] !== EAST_QUAY) return undefined;
      await new Promise((resolve) => setTimeout(resolve, 5));
      return refused();
    });
    await found();
    closed = true;
    await comeBack();
    await waitFor(() => {
      expect(panel()).toBeEmptyDOMElement();
    });
  });

  it('keeps what stands behind the button when a call merely fails', async () => {
    let broken = false;
    show({}, () => (broken ? new ApiError(500, 'internal', 'broken') : undefined));
    await found();
    broken = true;
    await comeBack();
    expect(card()).toBeNull();
    expect(button('Follow-ups, themes and gaps')).toBeVisible();
  });

  it('shows nothing of an earlier answer when discovery is turned on again', async () => {
    let closed = false;
    show({}, ({ route, args }) =>
      closed && route === 'graph' && args['as_of'] !== undefined
        ? new Promise(() => undefined)
        : undefined,
    );
    await found();
    change((s) => ({ ...s, off: true }));
    closed = true;
    change((s) => ({ ...s, off: false }));
    expect(card()).toBeNull();
    await settle();
    expect(card()).toBeNull();
  });

  it('looks again when the project could not be read again', async () => {
    let closed = false;
    const { again } = show({}, ({ route }) =>
      closed && route === 'links' ? refused() : undefined,
    );
    await found();
    closed = true;
    again({ error: new ApiError(500, 'internal', 'broken') });
    await settle();
    expect(card()).toBeNull();
    await userEvent.click(button('Follow-ups, themes and gaps'));
    expect(screen.getByText(/could not be read again/)).toBeVisible();
  });

  it('carries nothing over to another project or person', async () => {
    const user = userEvent.setup();
    let actor = ALICE;
    const { again } = show({}, ({ route }) => (route === 'session' ? sessionOf(actor) : undefined));
    await found();
    await user.click(button('Dismiss'));
    await user.click(button('Follow-ups, themes and gaps'));
    actor = 'person:bob';
    again({ viewer: actor });
    expect(screen.queryByText(/^Dismissed/)).toBeNull();
    expect(button('Follow-ups, themes and gaps')).toHaveAttribute('aria-expanded', 'false');
    // Bob dismissed nothing.
    expect(await found()).toBeVisible();
  });

  it('drops it as soon as another tab dismisses it or leaves it out', async () => {
    show();
    await found();
    change((s) => dismiss(s, VAULT, { note: EAST_QUAY, line: LINE.lowWater }));
    expect(card()).toBeNull();
    change((s) => ({ ...s, vaults: {} }));
    expect(card()).toBeVisible();
    change((s) => setExcluded(s, VAULT, 'notes', SAILINGS, true));
    expect(card()).toBeNull();
  });

  it('stays the line of the day after Forget', async () => {
    show();
    await found();
    act(() => {
      forgetRediscovery(ALICE);
    });
    await settle();
    expect(card()).toBeVisible();
    expect(JSON.stringify(Object.keys(window.localStorage))).toContain(LINE.lowWater);
  });

  it('spends no line on a page nobody sees', async () => {
    const hidden = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
    const { api } = show();
    await settle();
    expect(api.calls).toEqual([]);
    expect(window.localStorage).toHaveLength(0);
    hidden.mockReturnValue('visible');
    await comeBack();
    expect(card()).toBeVisible();
  });
});

describe('topics excluded in Themes and gaps', () => {
  it('count for the surprise as well', async () => {
    updateChoices(ALICE, VAULT, (c) => excludeTopic(c, { key: 'quay', label: 'quay' }));
    show();
    await settle();
    expect(screen.queryByText(WORDS.lowWater)).toBeNull();
    expect(screen.queryByText(/quay/)).toBeNull();
    expect(JSON.stringify(Object.keys(window.localStorage))).toContain(STORAGE_KEY);
  });
});

describe('topics and the daily memory', () => {
  it('leave out what the memory would have said', async () => {
    const first = show({}, noConnection);
    await screen.findByRole('region', { name: 'A memory for today' });
    const words = within(memory() as HTMLElement).getAllByRole('heading', { level: 3 })[0]
      ?.textContent;
    const [topic] = topicsOf(wordsOf(words ?? ''));
    if (!words || !topic) throw new Error('no memory');
    first.unmount();
    window.localStorage.clear();
    resetRediscovery();
    updateChoices(ALICE, VAULT, (c) => excludeTopic(c, { key: topic, label: topic }));
    show({}, noConnection);
    await settle();
    expect(screen.queryByText(words)).toBeNull();
  });
});

describe('what stands behind the button', () => {
  it('has the follow-ups with their conflict, the themes and the gaps', async () => {
    const user = userEvent.setup();
    show();
    await found();
    await user.click(button('Follow-ups, themes and gaps'));
    expect(screen.getByRole('heading', { name: 'Themes and gaps' })).toBeVisible();
    expect(screen.getByRole('article', { name: 'ramp' })).toBeVisible();
    await user.click(button('Revisit unfinished work'));
    const lamps = theFollowup(WORDS.howManyLamps);
    expect(lamps).toHaveTextContent('Conflicting answers');
    expect(lamps).toHaveTextContent('Four lamps leave the foot of the ramp dark');
    expect(theFollowup(WORDS.whoCancels)).toHaveTextContent('Candidate answer');
  });

  it('reviews in the Inspector, and resumes in the form that a person saves', async () => {
    const user = userEvent.setup();
    const { api } = show();
    await found();
    await user.click(button('Follow-ups, themes and gaps'));
    await user.click(button('Revisit unfinished work'));
    const question = () => within(theFollowup(WORDS.whoCancels));
    const asked = vi.fn();
    const stop = onCaptureRequest(asked);
    await user.click(question().getByRole('button', { name: 'Resume' }));
    stop();
    expect(asked).toHaveBeenCalledExactlyOnceWith({
      mode: 'correct',
      line: { vault: VAULT, note: FOG, line_id: LINE.whoCancels },
    });
    expect(where()).toBe('/');
    await user.click(question().getByRole('button', { name: 'Review' }));
    expect(where()).toBe(
      `/inspect?vault=team%2Ftern&note=questions%2Ffog.md&line=${LINE.whoCancels}`,
    );
    expect(api.calls.every(({ route }) => READS.includes(route))).toBe(true);
  });

  it('dismisses a follow-up with a way back, and keeps the focus', async () => {
    const user = userEvent.setup();
    show();
    await found();
    await user.click(button('Follow-ups, themes and gaps'));
    await user.click(button('Revisit unfinished work'));
    const article = theFollowup(WORDS.whoCancels);
    await user.click(within(article).getByRole('button', { name: 'Dismiss' }));
    expect(followup(WORDS.whoCancels)).toBeUndefined();
    expect(panel()).toHaveFocus();
    await user.click(button('Undo'));
    expect(theFollowup(WORDS.whoCancels)).toBeVisible();
  });
});

describe('a view of an earlier day', () => {
  it('shows nothing written after it, and no daily memory', async () => {
    const user = userEvent.setup();
    const { api } = show({ cutoff: BEFORE });
    await settle();
    expect(card()).toBeNull();
    expect(memory()).toBeNull();
    expect(api.calls.filter(({ route }) => route === 'graph').map(({ args }) => args)).toEqual(
      api.calls.some(({ route }) => route === 'graph') ? [{ vault: VAULT, as_of: BEFORE }] : [],
    );
    expect(window.localStorage).toHaveLength(0);
    await user.click(button('Follow-ups, themes and gaps'));
    expect(screen.getByText(/As of 2026-12-07/)).toBeVisible();
    expect(document.body).not.toHaveTextContent(WORDS.sailing);
  });

  it.each(['Review', 'Resume'])('opens a question in that day’s view on %s', async (name) => {
    const user = userEvent.setup();
    show({ cutoff: BEFORE });
    await user.click(button('Follow-ups, themes and gaps'));
    await user.click(button('Revisit unfinished work'));
    expect(where()).toBe('/');
    // The form for a new line is of the present, and open to no view of an earlier day.
    const asked = vi.fn();
    const stop = onCaptureRequest(asked);
    await user.click(within(theFollowup(WORDS.whoCancels)).getByRole('button', { name }));
    stop();
    expect(asked).not.toHaveBeenCalled();
    expect(where()).toContain(`line=${LINE.whoCancels}&as_of=${BEFORE}`);
  });

  it('does not count a link whose line may be from after that day', async () => {
    // A fourth note cites the survey by now. That is one too many, but not on that day.
    show({ cutoff: '2026-12-09' }, ({ route, args }) => {
      if (route === 'graph' && args['as_of']) {
        return captured('graph', { vault: VAULT, as_of: TODAY });
      }
      if (route !== 'links' || args['note'] !== SURVEY) return undefined;
      const links = captured<LinksResult>('links', args);
      const [edge] = links.edges ?? [];
      if (edge && 'note' in edge.from) {
        const from = { ...edge.from, note: 'crew/radio.md', line_id: 'dddddddddddd' };
        links.edges?.push({ ...edge, from });
      }
      return links;
    });
    expect(await found()).toBeVisible();
  });

  it('is not held to the line of today', async () => {
    updateRediscovery(ALICE, (s) =>
      rememberShown(s, PROJECT, TODAY, { note: NIGHT_SHIFT, line: LINE.nightShift }),
    );
    show({ cutoff: '2026-12-09' }, ({ route, args }) =>
      route === 'graph' && args['as_of'] === '2026-12-09'
        ? captured('graph', { vault: VAULT, as_of: TODAY })
        : undefined,
    );
    await found();
    expect(screen.getByText(WORDS.lowWater)).toBeVisible();
  });

  it('shows a connection of that day without making it the line of today', async () => {
    show({ cutoff: '2026-12-09' }, ({ route, args }) =>
      route === 'graph' && args['as_of'] === '2026-12-09'
        ? captured('graph', { vault: VAULT, as_of: TODAY })
        : undefined,
    );
    const region = within(await found());
    expect(region.getByRole('link', { name: 'Inspect “East quay”' })).toHaveAttribute(
      'href',
      expect.stringContaining('as_of=2026-12-09'),
    );
    await settle();
    expect(window.localStorage).toHaveLength(0);
  });

  it('is today for a later day, and nothing for what is no day', async () => {
    const { again } = show({ cutoff: '2027-01-01' });
    await found();
    again({ cutoff: 'soon' });
    expect(panel()).toBeEmptyDOMElement();
  });
});

it('draws nothing before the project was read', () => {
  show({ loaded: undefined });
  expect(panel()).toBeEmptyDOMElement();
});

it('takes a line’s words from the last look, not from the reading', async () => {
  show({}, ({ route, args }) => {
    if (route !== 'read' || args['note'] !== SAILINGS || !args['lines']) return undefined;
    const read = captured<ReadResult>('read', args);
    return { ...read, lines: [] };
  });
  await settle();
  expect(card()).toBeNull();
});
