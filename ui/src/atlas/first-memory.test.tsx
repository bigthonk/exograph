import '../test/classic-atlas';
// The panel for an empty map on the Atlas itself: whom it is shown to, what ends it, and
// that a failure is told once. The panel alone is tested in onboarding/, and the same way
// on a real server in e2e/first-five-minutes/.

import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import { publishLiveEvent } from '../live/bus';
import { publishMemoryChange } from '../live/changes';
import { STATUS } from '../test/fixtures';
import { EMPTY, LocalMemory, NOTE, SESSION, WRITTEN } from './onboarding/testing';
import { graphClient, quietCanvas, renderApp } from './test-helpers';
import type { GraphQuery } from './types';

const NOTHING = {
  ...STATUS,
  vault: { ...STATUS.vault, notes: 0, lines: 0, skipped: { unreadable: 0, oversize: 0 } },
  totals: { ...STATUS.totals, repos: 0 },
  repos: [],
};
/** The same, made with `exograph init --repo`. */
const WITH_CODE = { ...NOTHING, totals: STATUS.totals, repos: STATUS.repos };
const STEPS = 'No notes on the map yet';
const SEEDING = /Ask your assistant to save one|Copy prompt|See a sample decision/;

beforeEach(quietCanvas);
afterEach(() => {
  vi.unstubAllGlobals();
});

const panel = () => document.querySelector<HTMLElement>('[data-onboarding]');
const kind = () => panel()?.dataset['onboarding'];

function open(
  path: string,
  answer: (query: GraphQuery) => ReturnType<LocalMemory['graph']>,
  status: unknown = NOTHING,
  session = SESSION,
) {
  const client = graphClient({
    answer,
    session,
    tools: { status: status as typeof STATUS },
  });
  return { client, router: renderApp(client, path) };
}

/** Makes `status` count what `notes` gives; resolves when an answer with `n` was given. */
function counting(client: ReturnType<typeof graphClient>, notes: () => number) {
  const call = client.call.bind(client);
  const given: number[] = [];
  client.call = (async (tool: string, ...rest: [never]) => {
    if (tool !== 'status') return call(tool as never, ...rest);
    await Promise.resolve();
    const n = notes();
    given.push(n);
    return { ...NOTHING, vault: { ...NOTHING.vault, notes: n } };
  }) as typeof client.call;
  return (n: number) => waitFor(() => expect(given).toContain(n), { timeout: 5000 });
}
const pause = (ms: number) => act(() => new Promise((resolve) => setTimeout(resolve, ms)));

/** The vault of the first note was listed, so its note is on the map. */
async function drawn() {
  await waitFor(() => {
    const vault = screen.getByRole('treeitem', { name: /^person\/alice, 1 note/ });
    expect(vault).not.toHaveAttribute('aria-busy');
  });
  await pause(50);
}

/** Which of the bars around the map can be seen, and the line under the heading. */
const bars = () => ({
  toolbar: screen.queryByRole('group', { name: 'Atlas controls' }) !== null,
  search: screen.queryByRole('search', { name: 'Search notes on this map' }) !== null,
  sources: screen.queryByRole('button', { name: /^Sources/ }) !== null,
  dates: screen.queryByRole('slider', { name: 'View the brain as of' }) !== null,
  about: screen.queryByText(/^(Every vault you can read|The notes of )/) !== null,
});
const ALL = { toolbar: true, search: true, sources: true, dates: true, about: true };
const NONE = { toolbar: false, search: false, sources: false, dates: false, about: false };

/** Turns on a filter that still lets the notes of person/alice through. */
async function hideOrg(user: ReturnType<typeof userEvent.setup>) {
  const filters = screen.getByRole('region', { name: 'Atlas filters' });
  const vaults = within(filters).getByRole('group', { name: 'Vault' });
  await user.click(within(vaults).getByRole('checkbox', { name: 'org' }));
  expect(kind()).toBe('filtered');
}

/** A note is saved and indexed later: nothing tells of a first one, and nothing opens it. */
async function leavesALiveWriteAlone(memory: LocalMemory) {
  const kinds = new Set([kind()]);
  const watch = new MutationObserver(() => kinds.add(kind()));
  watch.observe(document.body, { subtree: true, childList: true, attributes: true });
  act(() => {
    memory.save(600);
  });
  await pause(300);
  expect(screen.queryByRole('heading', { name: 'Saved in person/alice' })).toBeNull();
  await screen.findByRole('treeitem', { name: /^person\/alice, 1 note/ }, { timeout: 5000 });
  await drawn();
  watch.disconnect();
  expect([...kinds].filter((name) => name !== undefined)).toEqual(['filtered']);
  expect(panel()).toBeNull();
  expect(screen.queryByText(/The first note is on the map|Saved in/)).toBeNull();
  expect(screen.queryByRole('complementary', { name: 'Fernhill picnic' })).toBeNull();
}

describe('a memory with nothing in it', () => {
  it('has the steps behind Open Atlas, and the first note takes their place', async () => {
    const user = userEvent.setup();
    const memory = new LocalMemory();
    const { client, router } = open('/', memory.graph);
    const call = client.call.bind(client);
    // The count for the list of repositories, which the Atlas asks for next, never comes.
    client.call = (tool: string, args: object, ...rest: [never]) =>
      tool === 'status' && 'verbosity' in args
        ? new Promise(() => undefined)
        : call(tool as never, args as never, ...rest);
    await user.click(await screen.findByRole('button', { name: 'Open Atlas' }));
    // At once, with nothing else said in between.
    expect(screen.getByRole('heading', { name: STEPS })).toBeVisible();
    expect(panel()).toHaveTextContent('vaults/person/alice/');
    screen.getByRole('button', { name: 'Check again' }).focus();

    act(() => {
      memory.save(300);
    });
    expect(await screen.findByRole('heading', { name: 'Saved in person/alice' })).toBeVisible();
    // The count can have the note before the map does: it is no source.
    client.call = ((tool: string, ...rest: [never]) =>
      tool === 'status'
        ? Promise.resolve({ ...NOTHING, vault: { ...NOTHING.vault, notes: 1 } })
        : call(tool as never, ...rest)) as typeof client.call;
    await waitFor(() => expect(panel()).toBeNull(), { timeout: 5000 });
    expect(screen.queryByText(/ready to search/)).toBeNull();
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).get('note')).toBe(NOTE);
    });
    expect(await screen.findByRole('complementary', { name: 'Fernhill picnic' })).toBeVisible();
    expect(screen.getByRole('heading', { level: 1, name: 'Atlas' })).toHaveFocus();
    expect(router.state.historyAction).toBe('REPLACE');
  }, 15_000);

  it('leaves the map uncovered on a phone when the first note comes', async () => {
    vi.stubGlobal('innerWidth', 390);
    const memory = new LocalMemory();
    const { router } = open('/atlas?live=1', memory.graph);
    await screen.findByRole('heading', { name: STEPS });
    act(() => {
      memory.save();
    });
    await waitFor(() => expect(panel()).toBeNull(), { timeout: 5000 });
    expect(await screen.findByText(/The first note is on the map/)).toBeInTheDocument();
    await drawn();
    expect(router.state.location.search).toBe('?live=1');
    expect(screen.queryByRole('complementary', { name: 'Fernhill picnic' })).toBeNull();
  });

  it('lets go of the first note once the person has gone to another day', async () => {
    const memory = new LocalMemory();
    let list = () => {};
    const listed = new Promise<void>((resolve) => {
      list = resolve;
    });
    const { client, router } = open('/atlas?live=1', async (query) => {
      const answer = await memory.graph(query);
      if (query.vault !== undefined && query.as_of === undefined) await listed;
      return answer;
    });
    await screen.findByRole('heading', { name: STEPS });
    act(() => {
      memory.save();
    });
    // The count has the note, and its vault is still being listed.
    await waitFor(() => expect(panel()).toBeNull(), { timeout: 5000 });
    await waitFor(() => expect(client.graphCalls).toContainEqual({ vault: 'person/alice' }));
    await act(() => router.navigate('/atlas?as_of=2026-01-01'));
    expect(
      await screen.findByRole('heading', { name: 'No notes on the map at this date' }),
    ).toBeVisible();
    expect(document.body).not.toHaveTextContent(SEEDING);
    list();
    await act(() => router.navigate('/atlas'));
    await drawn();
    await pause(50);
    expect(router.state.location.search).toBe('');
  });

  it('stays where the person went while the first note was being listed', async () => {
    const memory = new LocalMemory();
    let list = () => {};
    const listed = new Promise<void>((resolve) => {
      list = resolve;
    });
    const { client, router } = open('/atlas?live=1', async (query) => {
      const answer = await memory.graph(query);
      if (query.vault === 'person/alice') await listed;
      return answer;
    });
    await screen.findByRole('heading', { name: STEPS });
    act(() => {
      memory.save();
    });
    await waitFor(() => expect(client.graphCalls).toContainEqual({ vault: 'person/alice' }), {
      timeout: 5000,
    });
    await userEvent.click(within(screen.getByRole('tree')).getByText('org'));
    expect(new URLSearchParams(router.state.location.search).get('vault')).toBe('org');
    await act(async () => {
      list();
      await new Promise((resolve) => setTimeout(resolve, 100));
    });
    await drawn();
    expect(new URLSearchParams(router.state.location.search).get('vault')).toBe('org');
    expect(new URLSearchParams(router.state.location.search).has('note')).toBe(false);
  });

  it('leaves it uncovered too when the window became a phone’s while it was listed', async () => {
    const memory = new LocalMemory();
    let list = () => {};
    const listed = new Promise<void>((resolve) => {
      list = resolve;
    });
    const { client, router } = open('/atlas?live=1', async (query) => {
      const answer = await memory.graph(query);
      if (query.vault === 'person/alice') await listed;
      return answer;
    });
    await screen.findByRole('heading', { name: STEPS });
    act(() => {
      memory.save();
    });
    await waitFor(() => expect(client.graphCalls).toContainEqual({ vault: 'person/alice' }), {
      timeout: 5000,
    });
    vi.stubGlobal('innerWidth', 390);
    act(() => {
      window.dispatchEvent(new Event('resize'));
    });
    list();
    await drawn();
    await pause(50);
    expect(router.state.location.search).toBe('?live=1');
  });

  it('has its first note on the map from the welcome page, with no step opened', async () => {
    const memory = new LocalMemory();
    const { router } = open('/', memory.graph);
    await screen.findByRole('button', { name: 'Open Atlas' });
    act(() => {
      memory.save();
    });
    await waitFor(
      () => {
        expect(new URLSearchParams(router.state.location.search).get('note')).toBe(NOTE);
      },
      { timeout: 5000 },
    );
    expect(await screen.findByText(/The first note is on the map/)).toBeInTheDocument();
    expect(await screen.findByRole('complementary', { name: 'Fernhill picnic' })).toBeVisible();
    expect(panel()).toBeNull();
  });

  // A map read just after the write has the note before the live event of the write came.
  it.each([
    ['the steps', '/atlas?live=1'],
    ['the welcome page', '/'],
  ])('selects a first note that was on the map before its event, from %s', async (from, path) => {
    const memory = new LocalMemory();
    const { router } = open(path, memory.graph);
    if (from === 'the steps') await screen.findByRole('heading', { name: STEPS });
    else await screen.findByRole('button', { name: 'Open Atlas' });
    memory.indexed = 0;
    act(() => {
      publishMemoryChange('look');
    });
    expect(
      await screen.findByText(
        'The first note is on the map, in person/alice.',
        {},
        { timeout: 5000 },
      ),
    ).toBeInTheDocument();
    await drawn();
    const chosen = () => new URLSearchParams(router.state.location.search).get('note');
    expect(chosen()).toBeNull();
    act(() => {
      publishLiveEvent(WRITTEN);
    });
    await waitFor(() => expect(chosen()).toBe(NOTE));
    expect(await screen.findByRole('complementary', { name: 'Fernhill picnic' })).toBeVisible();
    expect(
      screen.getByText(`The first note is on the map: ${NOTE}, in person/alice.`),
    ).toBeInTheDocument();
  });

  it('stays where the person went between the first note and its event', async () => {
    const memory = new LocalMemory();
    const { router } = open('/atlas?live=1', memory.graph);
    await screen.findByRole('heading', { name: STEPS });
    memory.indexed = 0;
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(() => expect(panel()).toBeNull(), { timeout: 5000 });
    await drawn();
    await userEvent.click(within(screen.getByRole('tree')).getByText('org'));
    act(() => {
      publishLiveEvent(WRITTEN);
    });
    await pause(50);
    expect(new URLSearchParams(router.state.location.search).get('vault')).toBe('org');
    expect(new URLSearchParams(router.state.location.search).has('note')).toBe(false);
  });

  it.each([
    ['the note itself', `/atlas?vault=person%2Falice&folder=projects&note=${NOTE}`],
    ['another vault', '/atlas?vault=org'],
  ])('leaves Back from %s where it led, when the event comes after it', async (_, to) => {
    const memory = new LocalMemory();
    const { router } = open('/atlas?live=1', memory.graph);
    await screen.findByRole('heading', { name: STEPS });
    memory.indexed = 0;
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(() => expect(panel()).toBeNull(), { timeout: 5000 });
    await drawn();
    const before = router.state.location;
    await act(() => router.navigate(to));
    const there = router.state.location;
    await pause(50);
    await act(() => router.navigate(-1));
    await waitFor(() => expect(router.state.location.key).toBe(before.key));
    act(() => {
      publishLiveEvent(WRITTEN);
    });
    // Told of, and not opened.
    await screen.findByText(/The first note is on the map: /);
    await pause(50);
    expect(router.state.location).toEqual(before);
    await act(() => router.navigate(1));
    await waitFor(() => expect(router.state.location).toEqual(there));
  });

  it.each([
    ['looked at another day', false],
    ['waited for another day', true],
  ])('selects no first note whose event came while the person %s', async (_, waits) => {
    const memory = new LocalMemory();
    let answer = () => {};
    const answered = new Promise<void>((resolve) => (answer = resolve));
    const { client, router } = open('/atlas?live=1', async (query) => {
      if (waits && query.as_of !== undefined) await answered;
      return memory.graph(query);
    });
    await screen.findByRole('heading', { name: STEPS });
    // The note is on the map of that day too.
    memory.indexed = 0;
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(() => expect(panel()).toBeNull(), { timeout: 5000 });
    await drawn();
    await act(() => router.navigate('/atlas?as_of=2099-01-01'));
    const day = () => screen.findByText(/^Viewing lines valid on 2099-01-01/);
    if (waits)
      await waitFor(() => expect(client.graphCalls).toContainEqual({ as_of: '2099-01-01' }));
    else await day();
    act(() => {
      publishLiveEvent(WRITTEN);
    });
    answer();
    await day();
    expect(screen.queryByText(/The first note is on the map: /)).toBeNull();
    await act(() => router.navigate('/atlas'));
    await waitFor(() => expect(screen.queryByText(/^Viewing lines valid on/)).toBeNull());
    await drawn();
    expect(router.state.location.search).toBe('');
    expect(screen.queryByText(/The first note is on the map: /)).toBeNull();
  });

  it('shows no step when the welcome page gives way by itself', async () => {
    let cut = false;
    open('/', () => Promise.resolve(cut ? { ...EMPTY, cut } : EMPTY));
    await screen.findByRole('button', { name: 'Open Atlas' });
    const kinds = new Set<string | undefined>();
    const watch = new MutationObserver(() => kinds.add(kind()));
    watch.observe(document.body, { subtree: true, childList: true, attributes: true });
    cut = true;
    act(() => {
      publishMemoryChange('look');
    });
    await screen.findByRole('heading', { name: 'No notes on the map yet.' }, { timeout: 5000 });
    watch.disconnect();
    expect([...kinds]).toEqual([undefined]);
  });

  it('shows no step after a count that failed, when the map comes back cut', async () => {
    let cut = false;
    const { client } = open('/atlas?as_of=2026-01-01', () =>
      Promise.resolve(cut ? { ...EMPTY, cut } : EMPTY),
    );
    await screen.findByRole('heading', { name: 'No notes on the map at this date' });
    // The list of repositories has its count; the one for the welcome page is refused.
    const call = client.call.bind(client);
    client.call = (tool: string, args: object, ...rest: [never]) =>
      tool === 'status' && !('verbosity' in args)
        ? Promise.reject(new ApiError(500, 'internal', 'The count failed.'))
        : call(tool as never, args as never, ...rest);
    await userEvent.click(
      within(panel() as HTMLElement).getByRole('button', { name: 'Back to now' }),
    );
    await screen.findByText(/The count failed/);
    expect(panel()).toBeNull();
    cut = true;
    act(() => {
      publishMemoryChange('look');
    });
    await screen.findByRole('heading', { name: 'No notes on the map yet.' }, { timeout: 5000 });
    expect(panel()).toBeNull();
  }, 15_000);

  it('calls a first note no source when the count has it before the map does', async () => {
    let notes = 0;
    let cut = false;
    const { client } = open('/', () => Promise.resolve(cut ? { ...EMPTY, cut } : EMPTY));
    const counted = counting(client, () => notes);
    await screen.findByRole('button', { name: 'Open Atlas' });
    // The welcome page gives way by itself, and the note is written then.
    cut = true;
    act(() => {
      publishMemoryChange('look');
    });
    await screen.findByRole('heading', { name: 'No notes on the map yet.' }, { timeout: 5000 });
    notes = 1;
    act(() => {
      publishLiveEvent(WRITTEN);
      publishMemoryChange('write');
    });
    await counted(1);
    expect(await screen.findByRole('heading', { name: 'Saved in person/alice' })).toBeVisible();
    expect(screen.queryByText(/ready to search/)).toBeNull();
  }, 15_000);

  it('stays where the person went before the first note was counted', async () => {
    const memory = new LocalMemory();
    const { client, router } = open('/atlas?live=1', memory.graph);
    await screen.findByRole('heading', { name: STEPS });
    act(() => {
      memory.save(300);
    });
    expect(await screen.findByRole('heading', { name: 'Saved in person/alice' })).toBeVisible();
    await userEvent.click(within(screen.getByRole('tree')).getByText('org'));
    expect(kind()).toBe('first-write');
    await waitFor(() => expect(panel()).toBeNull(), { timeout: 5000 });
    await waitFor(() => expect(client.graphCalls).toContainEqual({ vault: 'person/alice' }));
    await drawn();
    await pause(50);
    expect(new URLSearchParams(router.state.location.search).get('vault')).toBe('org');
    expect(new URLSearchParams(router.state.location.search).has('note')).toBe(false);
  });

  it('knows of a write from before the steps were opened', async () => {
    const user = userEvent.setup();
    const memory = new LocalMemory();
    const { router } = open('/', memory.graph);
    const steps = await screen.findByRole('button', { name: 'Open Atlas' });
    act(() => {
      publishLiveEvent(WRITTEN);
    });
    await user.click(steps);
    expect(await screen.findByRole('heading', { name: 'Saved in person/alice' })).toBeVisible();
    act(() => {
      memory.save();
    });
    await waitFor(
      () => {
        expect(new URLSearchParams(router.state.location.search).get('note')).toBe(NOTE);
      },
      { timeout: 5000 },
    );
  });

  it('asks for no note with a filter on, and leaves a first note that it hides', async () => {
    const user = userEvent.setup();
    const memory = new LocalMemory();
    const { router } = open('/atlas?live=1', memory.graph);
    await screen.findByRole('heading', { name: STEPS });
    const filters = screen.getByRole('region', { name: 'Atlas filters' });
    await user.click(within(filters).getByRole('checkbox', { name: 'Drifted code anchors' }));
    expect(screen.getByRole('heading', { name: 'No notes match these filters' })).toBeVisible();
    expect(document.body).not.toHaveTextContent(SEEDING);
    act(() => {
      memory.save();
    });
    // Its write is told of all the same.
    expect(await screen.findByRole('heading', { name: 'Saved in person/alice' })).toBeVisible();
    expect(
      await screen.findByRole(
        'heading',
        { name: 'No notes match these filters' },
        { timeout: 5000 },
      ),
    ).toBeVisible();
    await pause(50);
    expect(router.state.location.search).toBe('?live=1');
    await user.click(within(panel() as HTMLElement).getByRole('button', { name: 'Clear filters' }));
    expect(panel()).toBeNull();
    await drawn();
  });

  it('leads to Search once sources were brought in while the page was open', async () => {
    const user = userEvent.setup();
    let sources = 0;
    const { client } = open('/atlas?live=1', () => Promise.resolve(EMPTY));
    const counted = counting(client, () => sources);
    await screen.findByRole('heading', { name: STEPS });
    await user.click(screen.getByRole('button', { name: 'Check again' }));
    sources = 1;
    act(() => {
      publishMemoryChange('look');
    });
    // Not at once: it may be the first note, which the map does not have yet.
    await counted(1);
    await pause(300);
    expect(kind()).toBe('empty');
    expect(
      await screen.findByRole(
        'heading',
        { name: '1 note in sources/ is ready to search.' },
        { timeout: 6000 },
      ),
    ).toBeVisible();
    expect(screen.getByRole('link', { name: 'Open Search' })).toBeVisible();
    expect(panel()).toBeNull();
    expect(screen.getByRole('heading', { level: 1, name: 'Atlas' })).toHaveFocus();
  }, 10_000);

  it('finds sources when asked to check again, with no word of a change', async () => {
    const user = userEvent.setup();
    let sources = 0;
    const { client } = open('/atlas?live=1', () => Promise.resolve(EMPTY));
    const counted = counting(client, () => sources);
    await screen.findByRole('heading', { name: STEPS });
    sources = 2;
    await user.click(screen.getByRole('button', { name: 'Check again' }));
    await counted(2);
    expect(
      await screen.findByRole(
        'heading',
        { name: '2 notes in sources/ are ready to search.' },
        { timeout: 6000 },
      ),
    ).toBeVisible();
  }, 10_000);

  it('gives way to sources in time, however often it is asked to check again', async () => {
    const user = userEvent.setup();
    let sources = 0;
    const { client } = open('/atlas?live=1', () => Promise.resolve(EMPTY));
    const counted = counting(client, () => sources);
    await screen.findByRole('heading', { name: STEPS });
    sources = 1;
    await user.click(screen.getByRole('button', { name: 'Check again' }));
    await counted(1);
    for (let i = 0; i < 4 && panel(); i++) {
      await pause(1000);
      if (panel()) await user.click(screen.getByRole('button', { name: 'Check again' }));
    }
    expect(panel()).toBeNull();
    expect(screen.getByRole('link', { name: 'Open Search' })).toBeVisible();
  }, 10_000);

  it('finds the sources that came while the server was away', async () => {
    const user = userEvent.setup();
    const memory = new LocalMemory();
    let sources = 0;
    const { client } = open('/atlas?live=1', memory.graph);
    counting(client, () => {
      if (memory.failure) throw memory.failure;
      return sources;
    });
    await screen.findByRole('heading', { name: STEPS });
    memory.failure = new ApiError(0, 'network', 'The Exograph server could not be reached.');
    await user.click(screen.getByRole('button', { name: 'Check again' }));
    await screen.findByRole('heading', { name: 'Not connected to Exograph' });
    sources = 2;
    memory.failure = null;
    await user.click(within(panel() as HTMLElement).getByRole('button', { name: 'Try again' }));
    const words = '2 notes in sources/ are ready to search.';
    expect(await screen.findByRole('heading', { name: words }, { timeout: 6000 })).toBeVisible();
  }, 10_000);

  it('finds sources on Check again after the first count had failed', async () => {
    const user = userEvent.setup();
    const memory = new LocalMemory();
    const { client } = open('/', memory.graph);
    const steps = await screen.findByRole('button', { name: 'Open Atlas' });
    let down = true;
    let failed = 0;
    counting(client, () => {
      if (!down) return 2;
      failed++;
      throw new ApiError(500, 'internal', 'Broken');
    });
    await user.click(steps);
    await screen.findByRole('heading', { name: STEPS });
    await waitFor(() => expect(failed).toBeGreaterThan(0));
    down = false;
    await user.click(screen.getByRole('button', { name: 'Check again' }));
    const words = '2 notes in sources/ are ready to search.';
    expect(await screen.findByRole('heading', { name: words }, { timeout: 6000 })).toBeVisible();
  }, 10_000);

  it.each([429, 503])(
    'asks for a count refused with %i again once the wait it asked for is over',
    async (code) => {
      const user = userEvent.setup();
      const memory = new LocalMemory();
      const { client } = open('/', memory.graph);
      const steps = await screen.findByRole('button', { name: 'Open Atlas' });
      let busy = true;
      let asked = 0;
      counting(client, () => {
        asked++;
        if (busy) throw new ApiError(code, 'refused', 'Busy.', undefined, undefined, 2);
        return 2;
      });
      await user.click(steps);
      await screen.findByRole('heading', { name: STEPS });
      await waitFor(() => expect(asked).toBe(1));
      const refused = Date.now();
      busy = false;
      // Two sources are there by now, but the server asked for two seconds.
      const check = screen.getByRole('button', { name: 'Check again' });
      await user.click(check);
      await pause(300);
      await user.click(check);
      await pause(300);
      expect(Date.now() - refused).toBeLessThan(2000);
      expect(asked).toBe(1);
      expect(kind()).toBe('empty');
      await pause(2100 - (Date.now() - refused));
      expect(asked).toBe(1);
      await user.click(check);
      await waitFor(() => expect(asked).toBe(2));
      const words = '2 notes in sources/ are ready to search.';
      expect(await screen.findByRole('heading', { name: words }, { timeout: 6000 })).toBeVisible();
      expect(screen.getByRole('link', { name: 'Open Search' })).toBeVisible();
      expect(document.body).not.toHaveTextContent(SEEDING);
    },
    15_000,
  );

  it.each(['/', '/atlas?live=1'])(
    'is no new memory any more once sources were counted, opened at %s',
    async (path) => {
      const user = userEvent.setup();
      const memory = new LocalMemory();
      let sources = 0;
      const { client, router } = open(path, memory.graph);
      const counted = counting(client, () => sources);
      if (path === '/') await screen.findByRole('button', { name: 'Open Atlas' });
      else await screen.findByRole('heading', { name: STEPS });
      sources = 3;
      if (path === '/') await user.click(screen.getByRole('button', { name: 'Open Atlas' }));
      act(() => {
        publishMemoryChange('look');
      });
      await counted(3);
      const words = '3 notes in sources/ are ready to search.';
      expect(await screen.findByRole('heading', { name: words }, { timeout: 6000 })).toBeVisible();
      const before = router.state.location.search;
      await hideOrg(user);
      await leavesALiveWriteAlone(memory);
      expect(router.state.location.search).toBe(before);
    },
    20_000,
  );

  it('never takes a first note that is late on the map for a source', async () => {
    let notes = 0;
    const { client } = open('/atlas?live=1', () => Promise.resolve(EMPTY));
    const counted = counting(client, () => notes);
    await screen.findByRole('heading', { name: STEPS });
    notes = 1;
    act(() => {
      publishLiveEvent(WRITTEN);
      publishMemoryChange('write');
    });
    await counted(1);
    // Longer than something that is only counted is waited for.
    await pause(3500);
    expect(screen.getByRole('heading', { name: 'Saved in person/alice' })).toBeVisible();
    expect(screen.queryByText(/ready to search/)).toBeNull();
  }, 10_000);

  it('tells of a failure in one place, and recovers from there', async () => {
    const user = userEvent.setup();
    const memory = new LocalMemory();
    open('/atlas?live=1', memory.graph);
    await screen.findByRole('heading', { name: STEPS });
    memory.failure = new ApiError(0, 'network', 'The Exograph server could not be reached.');
    await user.click(screen.getByRole('button', { name: 'Check again' }));
    expect(await screen.findByRole('heading', { name: 'Not connected to Exograph' })).toBeVisible();
    expect(screen.getAllByRole('alert')).toHaveLength(1);
    expect(panel()?.contains(document.activeElement)).toBe(true);
    expect(document.body).not.toHaveTextContent(SEEDING);
    memory.failure = null;
    await user.click(within(panel() as HTMLElement).getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('heading', { name: STEPS })).toBeVisible();
    expect(screen.queryByRole('alert')).toBeNull();
  });
});

describe('the bars around the map', () => {
  it('leave their room to the first steps, and are back with the first note', async () => {
    const memory = new LocalMemory();
    const { router } = open('/', memory.graph);
    await userEvent.click(await screen.findByRole('button', { name: 'Open Atlas' }));
    expect(kind()).toBe('empty');
    expect(bars()).toEqual(NONE);
    // The way to the vaults, the repositories and the filters stays.
    expect(screen.getByRole('tree')).toBeVisible();
    expect(screen.getByRole('region', { name: 'Atlas filters' })).toBeVisible();
    act(() => {
      memory.save(300);
    });
    expect(await screen.findByRole('heading', { name: 'Saved in person/alice' })).toBeVisible();
    expect(bars()).toEqual(NONE);
    await waitFor(() => expect(panel()).toBeNull(), { timeout: 5000 });
    expect(bars()).toEqual(ALL);
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).get('note')).toBe(NOTE);
    });
    // The note is gone again. No first note is waited for any more.
    await act(() => router.navigate('/atlas?vault=org'));
    memory.indexed = Infinity;
    act(() => {
      publishMemoryChange('write');
    });
    await waitFor(() => expect(kind()).toBe('empty'), { timeout: 5000 });
    expect(bars()).toEqual(ALL);
  }, 15_000);

  it('stay away through a failure, and are there under a filter and on a past date', async () => {
    const user = userEvent.setup();
    const memory = new LocalMemory();
    const { router } = open('/atlas?vault=org', memory.graph);
    await screen.findByRole('heading', { name: STEPS });
    expect(bars()).toEqual(NONE);
    const filters = screen.getByRole('region', { name: 'Atlas filters' });
    await user.click(within(filters).getByRole('checkbox', { name: 'Drifted code anchors' }));
    expect(kind()).toBe('filtered');
    expect(bars()).toEqual(ALL);
    await user.click(within(panel() as HTMLElement).getByRole('button', { name: 'Clear filters' }));
    expect(bars()).toEqual(NONE);
    memory.failure = new ApiError(0, 'network', 'The Exograph server could not be reached.');
    await user.click(screen.getByRole('button', { name: 'Check again' }));
    await screen.findByRole('heading', { name: 'Not connected to Exograph' });
    expect(bars()).toEqual(NONE);
    memory.failure = null;
    await user.click(within(panel() as HTMLElement).getByRole('button', { name: 'Try again' }));
    await screen.findByRole('heading', { name: STEPS });
    await act(() => router.navigate('/atlas?as_of=2026-01-01'));
    await screen.findByRole('heading', { name: 'No notes on the map at this date' });
    expect(bars()).toEqual(ALL);
    // A link to a note that is not there, with the comparison that opens from the dates.
    await act(() => router.navigate('/atlas?vault=person%2Falice&note=gone.md&compare=1'));
    await screen.findByRole('heading', { name: STEPS });
    expect(bars()).toEqual(ALL);
  });

  it.each([
    ['a date the server refuses', '/atlas?as_of=2026-01-02', /That is no date/],
    ['open code', '/atlas?repo=example.test%2Fkestrel', /kestrel/],
  ])('are there with %s in a new memory', async (_, address, words) => {
    const memory = new LocalMemory();
    const { router } = open('/atlas?vault=org', (query) =>
      query.as_of === '2026-01-02'
        ? Promise.reject(new ApiError(400, 'invalid_argument', 'That is no date here.'))
        : memory.graph(query),
    );
    await screen.findByRole('heading', { name: STEPS });
    expect(bars().dates).toBe(false);
    await act(() => router.navigate(address));
    await screen.findAllByText(words);
    await waitFor(() => expect(bars().dates).toBe(true));
  });

  it('stay while Live firing is on, which is turned off there', async () => {
    const { router } = open('/atlas?vault=org&live=1', () => Promise.resolve(EMPTY));
    await screen.findByRole('heading', { name: STEPS });
    expect(bars()).toEqual(ALL);
    await userEvent.click(screen.getByRole('button', { name: 'Live firing' }));
    expect(router.state.location.search).toBe('?vault=org');
    expect(screen.getByRole('button', { name: 'Live firing' })).toHaveFocus();
  });

  it('are there over the list of sources, which a link to one opens', async () => {
    open('/atlas?vault=org&source=sources%2Fplan.md', () => Promise.resolve(EMPTY));
    await screen.findByRole('heading', { name: STEPS });
    expect(screen.getByRole('button', { name: /^Sources/ })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(bars()).toEqual(ALL);
  });

  it('are back when the server has left some of the map out', async () => {
    let cut = false;
    open('/atlas?vault=org', () => Promise.resolve(cut ? { ...EMPTY, cut } : EMPTY));
    await screen.findByRole('heading', { name: STEPS });
    expect(bars()).toEqual(NONE);
    cut = true;
    await userEvent.click(screen.getByRole('button', { name: 'Check again' }));
    await screen.findByText(/left out part of this map/);
    expect(bars()).toEqual(ALL);
  });

  it('stay where the person was in one of them before the server had counted', async () => {
    const user = userEvent.setup();
    let count = () => {};
    const counted = new Promise<void>((resolve) => {
      count = resolve;
    });
    const { client } = open('/atlas?vault=org', () => Promise.resolve(EMPTY));
    const call = client.call.bind(client);
    client.call = async (tool: string, ...rest: [never]) => {
      if (tool === 'status') await counted;
      return call(tool as never, ...rest);
    };
    const field = await screen.findByRole('textbox', { name: 'Search notes on this map' });
    await user.type(field, 'kest');
    act(count);
    await screen.findByRole('heading', { name: STEPS });
    expect(field).toHaveFocus();
    expect(field).toHaveValue('kest');
    expect(bars()).toEqual(ALL);
  });

  it('are away behind the welcome page, whatever had the focus before it', async () => {
    const user = userEvent.setup();
    let count = () => {};
    const counted = new Promise<void>((resolve) => {
      count = resolve;
    });
    const { client } = open('/', () => Promise.resolve(EMPTY));
    const call = client.call.bind(client);
    client.call = async (tool: string, ...rest: [never]) => {
      if (tool === 'status') await counted;
      return call(tool as never, ...rest);
    };
    await user.click(await screen.findByRole('textbox', { name: 'Search notes on this map' }));
    act(count);
    await user.click(await screen.findByRole('button', { name: 'Open Atlas' }));
    expect(kind()).toBe('empty');
    expect(bars()).toEqual(NONE);
  });

  it('stay in a memory that has only sources', async () => {
    const status = { ...NOTHING, vault: { ...NOTHING.vault, notes: 3 } };
    open('/atlas?vault=org', () => Promise.resolve(EMPTY), status);
    await screen.findByRole('heading', { name: '3 notes in sources/ are ready to search.' });
    expect(bars()).toEqual(ALL);
  });
});

describe('a memory with a repository and nothing else', () => {
  /** Beside the map, and not over it. */
  const beside = () => panel()?.className.includes('min-[1100px]:w-96');

  it.each(['/', '/atlas?live=1'])(
    'has the steps on its Atlas at once, beside the map, opened at %s',
    async (path) => {
      open(path, () => Promise.resolve(EMPTY), WITH_CODE);
      expect(await screen.findByRole('heading', { name: STEPS })).toBeVisible();
      expect(screen.getByRole('heading', { level: 1, name: 'Atlas' })).toBeVisible();
      const steps = within(panel() as HTMLElement);
      expect(steps.getByRole('textbox', { name: 'Prompt for your assistant' })).toBeVisible();
      expect(steps.getByRole('button', { name: 'Copy prompt' })).toBeVisible();
      expect(steps.getByRole('link', { name: 'Open Setup' })).toHaveAttribute('href', '/setup');
      expect(steps.getByRole('link', { name: 'See a sample decision' })).toBeVisible();
      expect(steps.getByText('Choose a repository to explore its code.')).toBeVisible();
      expect(beside()).toBe(true);
      expect(screen.getByTestId('atlas-canvas').closest('.min-\\[1100px\\]\\:right-96')).not.toBe(
        null,
      );
      expect(screen.queryByRole('button', { name: 'New note' })).toBeNull();
    },
  );

  it('goes from loading to the steps with nothing else said, and stays beside the map', async () => {
    const seen = new Set<string>();
    const watch = new MutationObserver(() => {
      for (const { textContent } of document.querySelectorAll('h2'))
        if (/^No notes/.test(textContent)) seen.add(`${textContent} ${String(beside())}`);
    });
    watch.observe(document.body, { subtree: true, childList: true, attributes: true });
    open('/', () => Promise.resolve(EMPTY), WITH_CODE);
    await screen.findByRole('heading', { name: STEPS });
    await pause(100);
    watch.disconnect();
    expect([...seen]).toEqual([`${STEPS} true`]);
  });

  it('selects the first note once it lands, as in any new memory', async () => {
    const memory = new LocalMemory();
    const { router } = open('/', memory.graph, WITH_CODE);
    await screen.findByRole('heading', { name: STEPS });
    act(() => {
      memory.save(300);
    });
    expect(await screen.findByRole('heading', { name: 'Saved in person/alice' })).toBeVisible();
    expect(beside()).toBe(true);
    await waitFor(
      () => {
        expect(new URLSearchParams(router.state.location.search).get('note')).toBe(NOTE);
      },
      { timeout: 5000 },
    );
    expect(panel()).toBeNull();
    expect(screen.getByText(/The first note is on the map/)).toBeInTheDocument();
    expect(await screen.findByRole('complementary', { name: 'Fernhill picnic' })).toBeVisible();
  });

  it('stays beside the map while the count has the first note and the map does not', async () => {
    let notes = 0;
    const { client } = open('/', () => Promise.resolve(EMPTY), WITH_CODE);
    const call = client.call.bind(client);
    let counted = 0;
    client.call = (async (tool: string, ...rest: [never]) => {
      if (tool !== 'status') return call(tool as never, ...rest);
      await Promise.resolve();
      counted = notes;
      return { ...WITH_CODE, vault: { ...NOTHING.vault, notes } };
    }) as typeof client.call;
    await screen.findByRole('heading', { name: STEPS });
    notes = 1;
    act(() => {
      publishLiveEvent(WRITTEN);
      publishMemoryChange('write');
    });
    await waitFor(() => expect(counted).toBe(1), { timeout: 5000 });
    await pause(50);
    expect(screen.getByRole('heading', { name: 'Saved in person/alice' })).toBeVisible();
    expect(beside()).toBe(true);
  });

  it('keeps the steps as they were left when it reads again, and on the way back', async () => {
    const user = userEvent.setup();
    const { client, router } = open('/', () => Promise.resolve(EMPTY), WITH_CODE);
    await user.click(await screen.findByRole('button', { name: 'Hide the steps' }));
    const check = screen.getByRole('button', { name: 'Check again' });
    await user.click(check);
    expect(await screen.findByText('Checked. Nothing new yet.')).toBeVisible();
    act(() => {
      publishMemoryChange('look');
    });
    await pause(300);
    expect(check).toBeInTheDocument();
    expect(check).toHaveFocus();
    await user.click(within(screen.getByRole('tree')).getByText('org'));
    expect(router.state.location.search).not.toBe('');
    await act(() => router.navigate(-1));
    await pause(50);
    expect(router.state.location.search).toBe('');
    expect(check).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Show how to save the first one' })).toBeVisible();
    const asked = client.calls.filter(
      ({ tool, args }) => tool === 'status' && !('verbosity' in (args as object)),
    );
    expect(asked).toHaveLength(1);
  });

  it('leaves the person in the code they opened when the first note lands', async () => {
    const memory = new LocalMemory();
    const { router } = open('/', memory.graph, WITH_CODE);
    await screen.findByRole('heading', { name: STEPS });
    const list = screen.getByRole('list', { name: /^Repositories/ });
    await userEvent.click(within(list).getAllByRole('button')[0] as HTMLElement);
    const place = router.state.location.search;
    expect(new URLSearchParams(place).has('repo')).toBe(true);
    act(() => {
      memory.save();
    });
    await screen.findByRole('treeitem', { name: /^person\/alice, 1 note/ }, { timeout: 5000 });
    await drawn();
    expect(router.state.location.search).toBe(place);
  });

  it('has the way back from a past date, and gives way to sources', async () => {
    const user = userEvent.setup();
    let notes = 0;
    const { client } = open('/atlas?as_of=2026-01-01', () => Promise.resolve(EMPTY), WITH_CODE);
    const call = client.call.bind(client);
    client.call = (async (tool: string, ...rest: [never]) =>
      tool === 'status'
        ? { ...WITH_CODE, vault: { ...NOTHING.vault, notes } }
        : call(tool as never, ...rest)) as typeof client.call;
    const past = 'No notes on the map at this date';
    expect(await screen.findByRole('heading', { name: past })).toBeVisible();
    expect(document.body).not.toHaveTextContent(SEEDING);
    await user.click(screen.getByRole('button', { name: 'Back to now' }));
    expect(await screen.findByRole('heading', { name: STEPS })).toBeVisible();
    notes = 2;
    await user.click(screen.getByRole('button', { name: 'Check again' }));
    const words = '2 notes in sources/ are ready to search.';
    expect(await screen.findByRole('heading', { name: words }, { timeout: 6000 })).toBeVisible();
    expect(screen.getByText(/Choose a repository to explore its code\./)).toBeVisible();
    expect(panel()).toBeNull();
  }, 10_000);

  it('tells of a map that never came in the middle, and is beside it once it is there', async () => {
    const user = userEvent.setup();
    const memory = new LocalMemory();
    memory.failure = new ApiError(500, 'internal', 'Broken');
    const { client } = open('/', memory.graph, WITH_CODE);
    await screen.findByRole('heading', { name: 'The map could not be read' });
    await waitFor(() =>
      expect(client.calls).toContainEqual({ tool: 'status', args: { verbosity: 'detailed' } }),
    );
    await pause(50);
    expect(beside()).toBe(false);
    memory.failure = null;
    await user.click(within(panel() as HTMLElement).getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('heading', { name: STEPS })).toBeVisible();
    expect(beside()).toBe(true);
  });

  it('has the room of the bars too, and they are there over open code', async () => {
    open('/', () => Promise.resolve(EMPTY), WITH_CODE);
    await screen.findByRole('heading', { name: STEPS });
    expect(bars()).toEqual(NONE);
    const list = screen.getByRole('list', { name: /^Repositories/ });
    await userEvent.click(within(list).getAllByRole('button')[0] as HTMLElement);
    expect(bars()).toMatchObject({ search: true, dates: true, about: true });
  });

  it('asks someone who can only read for no note', async () => {
    const reader = { ...SESSION, vaults: { ...SESSION.vaults, write: [] } };
    open('/', () => Promise.resolve(EMPTY), WITH_CODE, reader);
    expect(await screen.findByRole('heading', { name: STEPS })).toBeVisible();
    expect(panel()).toHaveTextContent('You can read here but not write.');
    expect(panel()).toHaveTextContent('Choose a repository to explore its code.');
    expect(screen.queryByRole('button', { name: 'Copy prompt' })).toBeNull();
  });
});

describe('a memory that was there before', () => {
  it.each([
    ['sources', { ...NOTHING, vault: { ...NOTHING.vault, notes: 3 } }],
    ['sources and a repository', { ...WITH_CODE, vault: { ...NOTHING.vault, notes: 3 } }],
    [
      'a file that cannot be read',
      { ...NOTHING, vault: { ...NOTHING.vault, skipped: { unreadable: 1, oversize: 0 } } },
    ],
    [
      'a file that is too big',
      { ...NOTHING, vault: { ...NOTHING.vault, skipped: { unreadable: 0, oversize: 1 } } },
    ],
  ])('keeps its Atlas with only %s, without the steps', async (_, status) => {
    const { client } = open('/atlas?live=1', () => Promise.resolve(EMPTY), status);
    expect(await screen.findByRole('button', { name: 'New note' })).toBeVisible();
    await waitFor(() =>
      expect(client.calls).toContainEqual({ tool: 'status', args: { verbosity: 'detailed' } }),
    );
    await pause(50);
    expect(panel()).toBeNull();
    expect(document.body).not.toHaveTextContent(SEEDING);
  });

  it.each([
    ['sources', { ...NOTHING, vault: { ...NOTHING.vault, notes: 3 } }],
    ['sources and a repository', { ...WITH_CODE, vault: { ...NOTHING.vault, notes: 3 } }],
  ])('has no first note with only %s, also under a filter that shows it', async (_, status) => {
    const user = userEvent.setup();
    const memory = new LocalMemory();
    const { router } = open('/atlas?live=1', memory.graph, status);
    await screen.findByRole('button', { name: 'New note' });
    await hideOrg(user);
    await leavesALiveWriteAlone(memory);
    expect(router.state.location.search).toBe('?live=1');
  });

  it('has its sources and Search on a past date too', async () => {
    const status = { ...NOTHING, vault: { ...NOTHING.vault, notes: 3 } };
    open('/atlas?as_of=2026-01-01', () => Promise.resolve(EMPTY), status);
    const words = '3 notes in sources/ are ready to search.';
    expect(await screen.findByRole('heading', { name: words })).toBeVisible();
    expect(screen.getByRole('link', { name: 'Open Search' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'New note' })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    expect(panel()).toBeNull();
  });

  it('is not asked for a note under a filter either, and has its own words without', async () => {
    const user = userEvent.setup();
    const status = { ...NOTHING, vault: { ...NOTHING.vault, notes: 3 } };
    open('/atlas?live=1', () => Promise.resolve(EMPTY), status);
    const words = '3 notes in sources/ are ready to search.';
    expect(await screen.findByRole('heading', { name: words })).toBeVisible();
    const filters = screen.getByRole('region', { name: 'Atlas filters' });
    await user.click(within(filters).getByRole('checkbox', { name: 'Drifted code anchors' }));
    expect(screen.getByRole('heading', { name: 'No notes match these filters' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'New note' })).toBeNull();
    await user.click(within(panel() as HTMLElement).getByRole('button', { name: 'Clear filters' }));
    expect(screen.getByRole('heading', { name: words })).toBeVisible();
    expect(screen.getByRole('heading', { level: 1, name: 'Atlas' })).toHaveFocus();
  });

  it('is not asked for a note while a vault is listed under a filter', async () => {
    const user = userEvent.setup();
    const status = { ...NOTHING, vault: { ...NOTHING.vault, notes: 3 } };
    const { client } = open(
      '/atlas?live=1',
      ({ vault }) => (vault === undefined ? Promise.resolve(EMPTY) : new Promise(() => undefined)),
      status,
    );
    await screen.findByRole('heading', { name: '3 notes in sources/ are ready to search.' });
    const filters = screen.getByRole('region', { name: 'Atlas filters' });
    await user.click(within(filters).getByRole('checkbox', { name: 'Drifted code anchors' }));
    await user.click(within(screen.getByRole('tree')).getByText('org'));
    await waitFor(() => expect(client.graphCalls).toContainEqual({ vault: 'org' }));
    expect(screen.getByRole('heading', { name: 'No notes match these filters' })).toBeVisible();
    expect(document.body).not.toHaveTextContent(SEEDING);
  });

  it('tells of a failure over open code, where the map and its panel are out of sight', async () => {
    const memory = new LocalMemory();
    memory.failure = new ApiError(0, 'network', 'The Exograph server could not be reached.');
    const repo = STATUS.repos[0]?.repo ?? '';
    open(`/atlas?repo=${encodeURIComponent(repo)}`, memory.graph, {
      ...WITH_CODE,
    });
    const words = await screen.findByText(/The Exograph server could not be reached/);
    const alert = words.closest<HTMLElement>('[role=alert]');
    expect(alert).toBeVisible();
    expect(within(alert as HTMLElement).getByRole('button', { name: 'Try again' })).toBeVisible();
    expect(panel()).toBeNull();
  });

  it('keeps the focus when a retry finds only sources', async () => {
    const user = userEvent.setup();
    const memory = new LocalMemory();
    memory.failure = new ApiError(0, 'network', 'The Exograph server could not be reached.');
    const status = { ...NOTHING, vault: { ...NOTHING.vault, notes: 3 } };
    open('/atlas?live=1', memory.graph, status);
    await screen.findByRole('heading', { name: 'Not connected to Exograph' });
    memory.failure = null;
    await user.click(within(panel() as HTMLElement).getByRole('button', { name: 'Try again' }));
    const words = '3 notes in sources/ are ready to search.';
    expect(await screen.findByRole('heading', { name: words })).toBeVisible();
    expect(panel()).toBeNull();
    expect(screen.getByRole('heading', { level: 1, name: 'Atlas' })).toHaveFocus();
  });

  it('offers another try when the server is away, also to someone who reads no vault', async () => {
    const user = userEvent.setup();
    const memory = new LocalMemory();
    memory.failure = new ApiError(0, 'network', 'The Exograph server could not be reached.');
    const nobody = { ...SESSION, vaults: { read: [], write: [] } };
    open('/atlas?live=1', memory.graph, NOTHING, nobody);
    await screen.findByRole('heading', { name: 'Not connected to Exograph' });
    memory.failure = null;
    await user.click(within(panel() as HTMLElement).getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('heading', { name: 'You can’t see this map' })).toBeVisible();
    expect(document.body).not.toHaveTextContent(SEEDING);
  });

  it('is not taken for a new one when the server left some of it out', async () => {
    open('/atlas?live=1', () => Promise.resolve({ ...EMPTY, cut: true }));
    expect(await screen.findByRole('heading', { name: 'No notes on the map yet.' })).toBeVisible();
    await pause(100);
    expect(panel()).toBeNull();
  });

  it('is not taken for a new one when the server cannot count', async () => {
    const client = graphClient({ answer: () => EMPTY, session: SESSION });
    vi.spyOn(client, 'call').mockRejectedValue(new ApiError(500, 'internal', 'Broken'));
    renderApp(client, '/atlas?live=1');
    expect(await screen.findByRole('heading', { name: 'No notes on the map yet.' })).toBeVisible();
    await pause(50);
    expect(panel()).toBeNull();
  });

  it('shows no steps when notes are hidden by a filter or arrive while the page is open', async () => {
    const user = userEvent.setup();
    const memory = new LocalMemory();
    memory.indexed = 0;
    open('/atlas', memory.graph, STATUS);
    await drawn();
    expect(panel()).toBeNull();
    act(() => {
      publishLiveEvent(WRITTEN);
      publishMemoryChange('write');
    });
    expect(panel()).toBeNull();
    const filters = screen.getByRole('region', { name: 'Atlas filters' });
    await user.click(within(filters).getByRole('checkbox', { name: 'Drifted code anchors' }));
    expect(
      await screen.findByRole('heading', { name: 'No notes match these filters' }),
    ).toBeVisible();
    expect(kind()).toBe('filtered');
    expect(document.body).not.toHaveTextContent(SEEDING);
    await user.click(within(panel() as HTMLElement).getByRole('button', { name: 'Clear filters' }));
    expect(panel()).toBeNull();
    expect(screen.getByRole('heading', { level: 1, name: 'Atlas' })).toHaveFocus();
  });
});
