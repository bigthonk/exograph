import '../../test/classic-atlas';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { publishLiveEvent } from '../../live/bus';
import * as source from '../../live/source';
import { readLiveState, subscribeLiveState } from '../../live/state';
import type { StreamHandlers } from '../../live/types';
import { SESSION } from '../../test/fixtures';
import * as palette from '../sonification';
import { answerFromWorld, makeFixtureWorld } from '../fixture';
import { subscribeActivity } from './stream';
import { codeServer, REPO } from '../code/test-server';
import { fakePage } from '../display/testing';
import { graphClient, quietCanvas, renderApp } from '../test-helpers';
import { AmbientCanvas, IDLE_MS } from '../ambient';
import { ambientScene, restingInputs } from '../ambient/fixture';
import { TrailOverlay } from '../trails';
import { FROST, linkedOnMap, projectOnMap } from '../trails/example/session';
import { TIMING } from '../trails/painter';
import { evidenceOf, handClock } from '../trails/testing';

const world = makeFixtureWorld(['team/orchard'], 60);
const hit = {
  tool: 'search',
  ok: true,
  t: '2026-12-01T00:00:00Z',
  seq: 1,
  session: 'orchard',
  ms: 1,
  touched: [{ kind: 'note', vault: 'team/orchard', note: world.vaults[0]?.notes[0]?.path ?? '' }],
};
const button = (name: string) => screen.getByRole('button', { name });
let feed: StreamHandlers;
let page: ReturnType<typeof fakePage>;
const streams = new Set<AbortSignal>();
beforeEach(() => {
  quietCanvas();
  page = fakePage();
  vi.spyOn(source, 'resolveLiveSource').mockReturnValue({
    start(handlers, signal) {
      feed = handlers;
      streams.add(signal);
      signal.addEventListener('abort', () => streams.delete(signal));
      handlers.onOpen();
    },
  });
});
afterEach(() => {
  cleanup();
  streams.clear();
  vi.restoreAllMocks();
});

async function open(cut = false, live = false) {
  let project = world;
  const client = graphClient({
    answer: (query) => {
      const graph = answerFromWorld(project, query);
      return cut && query.vault ? { ...graph, cut: true as const } : graph;
    },
    session: { ...SESSION, vaults: { read: ['team/orchard'], write: [] } },
  });
  const router = renderApp(client, '/atlas?vault=team%2Forchard' + (live ? '&live=1' : ''));
  const user = userEvent.setup();
  const opener = await screen.findByRole('button', { name: 'Display and sound' });
  opener.focus();
  await user.keyboard('{Enter}');
  await waitFor(() =>
    expect(document.querySelector('[data-atlas-held]')).toHaveAttribute('data-atlas-held', '60'),
  );
  return {
    user,
    router,
    opener,
    grow: () => {
      project = makeFixtureWorld(['team/orchard'], 220);
    },
  };
}

it('returns to the same Atlas view after a quiet keyboard presentation', async () => {
  const { user, router, opener } = await open(false, true);
  const overlay = screen.getByTestId('live-overlay');
  await user.click(button('Done'));
  const live = within(overlay).getByRole('button', { name: /^Live:/ });
  await user.click(live);
  expect(live).toHaveAttribute('aria-expanded', 'true');
  await user.click(opener);
  const original = router.state.location;
  expect(screen.queryByText(/Preview growth/)).toBeNull();
  expect(screen.queryByTestId('atlas-ambient')).toBeNull();
  expect(button('Atlas sound')).toHaveAttribute('aria-pressed', 'false');
  await user.click(screen.getByLabelText('Idle motion'));
  await user.click(button('Open display'));
  expect(overlay).not.toBeVisible();
  const display = within(screen.getByRole('dialog', { name: 'Graph display' }));
  expect(display.getByText('Illustration, not your graph')).toBeVisible();
  expect(screen.queryByTestId('atlas-ambient')).toBeNull();
  expect(display.getByRole('button', { name: /wallpaper/ })).toBeVisible();
  expect(display.queryByRole('button', { name: 'Sound' })).toBeNull();
  await user.keyboard('f');
  expect(display.getByRole('status')).toHaveTextContent('refused full screen');
  await user.click(button('Show my graph'));
  expect(button('Sound')).toHaveAttribute('aria-pressed', 'false');
  expect(display.queryByRole('button', { name: /wallpaper/ })).toBeNull();
  await waitFor(() => expect(display.getByText(/^Your graph · 60 notes/)).toBeVisible());
  act(() => feed.onLost());
  expect(display.getByText(/disconnected/)).toBeVisible();
  act(() => feed.onOpen());
  expect(display.queryByText(/disconnected/)).toBeNull();
  expect(streams.size).toBe(1);
  await user.keyboard('c{Escape}');
  expect(button('Uncover')).toHaveFocus();
  await user.keyboard('{Enter}');
  expect(display.getByText('Illustration, not your graph')).toBeVisible();
  await user.click(button('Show my graph'));
  await display.findByText(/Loaded notes matching Atlas filters/);
  act(() => page.hide());
  act(() => page.show());
  expect(display.getByText('Illustration, not your graph')).toBeVisible();
  await user.keyboard('{Escape}');
  expect(opener).toHaveFocus();
  expect(screen.getByTestId('atlas-ambient')).toBeInTheDocument();
  expect(router.state.location).toBe(original);
  expect(overlay).toBeVisible();
  expect(live).toHaveAttribute('aria-expanded', 'true');
  fireEvent.click(opener);
  await user.click(screen.getByLabelText('Idle motion'));
  expect(screen.queryByTestId('atlas-ambient')).toBeNull();
});

it('waits for a delayed evidence trail to fade before starting idle motion', async () => {
  vi.useFakeTimers();
  try {
    const view = vi.fn(() => null);
    const { clock, pass } = handClock();
    render(
      <div>
        <AmbientCanvas
          {...restingInputs(ambientScene(['org'], 60))}
          enabled
          replaying={false}
          view={view}
        />
        <TrailOverlay
          steps={[evidenceOf([FROST], clock.now())]}
          project={projectOnMap()}
          linked={linkedOnMap}
          still={false}
          clock={clock}
        />
      </div>,
    );
    vi.advanceTimersByTime(IDLE_MS - 100);
    act(() => pass(100));
    await Promise.resolve(); // Let the idle layer observe the new marks.
    vi.advanceTimersByTime(TIMING.evidence.last - 100);
    expect(view).not.toHaveBeenCalled();
    act(() => pass(TIMING.evidence.last));
    await Promise.resolve();
    vi.advanceTimersByTime(IDLE_MS);
    expect(view).toHaveBeenCalledOnce();
  } finally {
    vi.useRealTimers();
  }
});

it('offers a static public band only for a confirmed current selection', async () => {
  const { user } = await open();
  await user.click(button('Show anonymous size ring'));
  const display = screen.getByRole('dialog', { name: 'Graph display' });
  expect(display).toHaveTextContent('50–199 selected notes');
  expect(display).toHaveTextContent('Size and changes between exports');
  expect(display.innerHTML).not.toContain('orchard');
  expect(within(display).queryByRole('button', { name: 'Show my graph' })).toBeNull();
  act(() => feed.onLost());
  act(() => feed.onOpen());
  expect(display).toHaveTextContent('Illustration, not your graph');
  expect(display).not.toHaveTextContent('50–199');
  expect(within(display).getByRole('status')).toHaveTextContent('The size ring ended');
  await user.click(button('Show my graph'));
  await user.click(button('Hide my graph'));
  expect(display).not.toHaveTextContent('The size ring ended');
});

it('rejects synthetic sound clicks on both surfaces', async () => {
  const { user } = await open();
  const audio = vi.fn();
  vi.stubGlobal('AudioContext', audio);
  try {
    await user.click(button('Atlas sound'));
    expect(button('Atlas sound')).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByText(/Sound unavailable/)).toBeVisible();
    await user.click(button('Open display'));
    await user.click(button('Show my graph'));
    await user.click(button('Sound'));
    expect(button('Sound')).toHaveAttribute('aria-pressed', 'false');
    const display = within(screen.getByRole('dialog', { name: 'Graph display' }));
    expect(display.getByRole('status')).toHaveTextContent('Sound unavailable');
    expect(audio).not.toHaveBeenCalled();
  } finally {
    vi.unstubAllGlobals();
  }
});

it('uses one sound path across a burst, replay, a private view and teardown', async () => {
  const play = vi.fn();
  const teardown = vi.fn();
  const configure = vi.fn();
  const unlock = vi.fn<(event: MouseEvent) => Promise<boolean>>().mockResolvedValue(true);
  vi.spyOn(palette, 'createGraphSound').mockReturnValue({
    play,
    unlock,
    teardown,
    configure,
    stop: vi.fn(),
  });
  const { user } = await open();
  act(() => feed.onEvent(hit));
  expect(play).not.toHaveBeenCalled();
  await user.click(button('Atlas sound'));
  expect(unlock).toHaveBeenCalledWith(expect.any(MouseEvent));
  expect(button('Display and sound, Atlas sound on')).toBeVisible();
  await user.click(screen.getByLabelText('Quiet mode'));
  expect(configure).toHaveBeenCalledWith({ quiet: true });
  expect(screen.getByLabelText('Layer busy moments')).toBeDisabled();
  act(() => {
    feed.onEvent({ ...hit, seq: 2 });
    feed.onEvent({ ...hit, seq: 2 });
    publishLiveEvent(hit, { replayed: true });
    feed.onEvent({
      ...hit,
      seq: 3,
      touched: [{ kind: 'note', vault: 'team/hidden', note: 'secret.md' }],
    });
    page.hide();
    publishLiveEvent(hit);
    page.show();
  });
  expect(play.mock.calls).toEqual([[{ kind: 'discovery', replayed: false }]]);
  await user.click(button('Open display'));
  expect(teardown).toHaveBeenCalledTimes(1);
  await user.click(button('Show my graph'));
  await screen.findByText(/^Your graph · 60 notes/);
  await user.click(button('Sound'));
  expect(unlock).toHaveBeenCalledTimes(2);
  act(() => {
    for (let seq = 4; seq < 104; seq++) feed.onEvent({ ...hit, seq });
  });
  await waitFor(() => expect(play).toHaveBeenCalledTimes(4));
  expect(streams.size).toBe(1);
  await user.keyboard('c');
  expect(teardown).toHaveBeenCalledTimes(2);
  act(() => publishLiveEvent(hit));
  expect(play).toHaveBeenCalledTimes(4);
});

it('reports activity before filtering without forwarding a hidden call', async () => {
  const { user } = await open();
  const poke = vi.fn();
  const stop = subscribeActivity(poke);
  const states: boolean[] = [];
  const release = subscribeLiveState(({ replaying }) => states.push(replaying));
  try {
    await user.click(button('Done'));
    act(() => feed.onEvent({ ...hit, chain: ['person:alice'], via: 'ui' }));
    expect(poke).toHaveBeenCalledTimes(1);
    act(() => feed.onEvent({ ...hit, seq: 2 }));
    await user.click(document.querySelector('[data-trace-drawer] button') as HTMLButtonElement);
    await user.click(screen.getByRole('button', { name: /^Replay/ }));
    expect(readLiveState().replaying).toBe(true);
    await waitFor(() => expect(states.slice(-2)).toEqual([true, false]));
  } finally {
    stop();
    release();
  }
});

it('refuses a size ring for a partial or stale vault', async () => {
  const { user } = await open(true);
  act(() => feed.onLost());
  expect(button('Show anonymous size ring')).toBeDisabled();
  act(() => feed.onOpen());
  await user.click(button('Show anonymous size ring'));
  expect(screen.getByText('No size ring available for this selection.')).toBeVisible();
  expect(screen.queryByRole('dialog', { name: 'Graph display' })).toBeNull();
});

it('keeps the example available on an unloaded multi-vault overview and explains how to get notes', async () => {
  const client = graphClient();
  renderApp(client);
  const user = userEvent.setup();
  await screen.findByRole('treeitem', { name: /^eng, / });
  await user.click(button('Display and sound'));
  expect(button('Atlas sound')).toBeDisabled();
  expect(screen.getByText(/Open a vault and clear/)).toBeVisible();
  await user.click(button('Open display'));
  expect(screen.getByText('Illustration, not your graph')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Show my graph' })).toBeNull();
  expect(client.graphCalls.every((query) => !query.vault)).toBe(true);
});

it('tears down pending sound even when a denied older token leaves Atlas open', async () => {
  const teardown = vi.fn();
  vi.spyOn(palette, 'createGraphSound').mockReturnValue({
    play: vi.fn(),
    unlock: vi.fn(() => new Promise<boolean>(() => {})),
    teardown,
    configure: vi.fn(),
    stop: vi.fn(),
  });
  const { user } = await open();
  await user.click(button('Atlas sound'));
  act(() => feed.onDenied('refused', 'older'));
  expect(teardown).toHaveBeenCalledOnce();
  expect(button('Atlas sound')).toHaveAttribute('aria-pressed', 'false');
});

it('drops a confirmed size ring when the project changes during a stream gap', async () => {
  const { user, grow } = await open();
  await user.click(button('Show anonymous size ring'));
  const display = screen.getByRole('dialog', { name: 'Graph display' });
  expect(display).toHaveTextContent('50–199 selected notes');
  grow();
  act(() => feed.onGap());
  await within(display).findByText('Illustration, not your graph', {}, { timeout: 3000 });
  expect(display).not.toHaveTextContent('50–199');
});

it('lets the command palette take focus over settings and returns to the same control', async () => {
  const { user } = await open();
  const settings = screen.getByRole('dialog', { name: 'Display and sound' });
  const idle = within(settings).getByLabelText('Idle motion');
  expect(idle).toHaveFocus();
  await user.keyboard('{Control>}k{/Control}');
  const palette = screen.getByRole('dialog', { name: 'Command palette' });
  expect(within(palette).getByRole('combobox')).toHaveFocus();
  expect(settings.closest('[inert]')).not.toBeNull();
  expect(palette.closest('[inert]')).toBeNull();
  await user.keyboard('{Escape}');
  expect(settings.closest('[inert]')).toBeNull();
  expect(idle).toHaveFocus();
});

it('explains initial loading without asking the viewer to change the date', async () => {
  const client = graphClient({ answer: () => new Promise(() => {}) });
  renderApp(client);
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: 'Display and sound' }));
  expect(button('Atlas sound')).toBeDisabled();
  expect(screen.getByText(/Wait for Atlas to load/)).toBeVisible();
  expect(screen.queryByText(/Return to Now/)).toBeNull();
});

it('explains a slow vault listing even when the overview is already loaded', async () => {
  const client = graphClient({
    answer: (query) => (query.vault ? new Promise(() => {}) : answerFromWorld(world, query)),
    session: { ...SESSION, vaults: { read: ['team/orchard'], write: [] } },
  });
  renderApp(client, '/atlas?vault=team%2Forchard');
  const user = userEvent.setup();
  await waitFor(() => expect(client.graphCalls.some((query) => query.vault)).toBe(true));
  await user.click(button('Display and sound'));
  expect(button('Atlas sound')).toBeDisabled();
  expect(screen.getByText(/Wait for Atlas to load/)).toBeVisible();
});

it('releases settings shortcuts when Back returns to a repository', async () => {
  const server = codeServer();
  const client = graphClient();
  client.call = (tool, args) => Promise.resolve().then(() => server.answer(tool, args));
  const router = renderApp(client, '/atlas?repo=' + encodeURIComponent(REPO));
  const user = userEvent.setup();
  await screen.findByRole('list', { name: 'In ' + REPO });
  await user.keyboard('{Escape}');
  await waitFor(() => expect(router.state.location.search).not.toContain('repo='));
  await user.click(button('Display and sound'));
  expect(screen.getByLabelText('Idle motion')).toBeVisible();
  await act(() => router.navigate(-1));
  await screen.findByRole('navigation', { name: 'Code path' });
  expect(screen.queryByLabelText('Idle motion')).toBeNull();
  await user.keyboard('{Escape}');
  await waitFor(() => expect(router.state.location.search).not.toContain('repo='));
  expect(screen.queryByLabelText('Idle motion')).toBeNull();
});

it('keeps the palette closed while display makes the frame inert', async () => {
  const { user, opener } = await open();
  const root = opener.closest('body > div');
  if (!(root instanceof HTMLElement)) throw new Error('No app frame');
  root.id = 'root';
  await user.click(button('Open display'));
  expect(root.inert).toBe(true);
  await user.keyboard('{Control>}k{/Control}{Escape}');
  expect(root.inert).toBe(false);
  expect(screen.queryByRole('dialog', { name: 'Command palette' })).toBeNull();
  await waitFor(() => expect(opener).toHaveFocus());
});

it.each([
  ['map', 'before'],
  ['display', 'before'],
  ['map', 'after'],
  ['display', 'after'],
])('keeps the %s backlog silent with one call %s sound starts', async (where, when) => {
  const play = vi.fn();
  vi.spyOn(palette, 'createGraphSound').mockReturnValue({
    play,
    unlock: vi.fn().mockResolvedValue(true),
    teardown: vi.fn(),
    configure: vi.fn(),
    stop: vi.fn(),
  });
  const { user } = await open();
  // The agent's clock is two minutes behind the browser.
  const now = Date.now() - 120_000;
  const call = (seq: number, offset: number) =>
    feed.onEvent({ ...hit, seq, t: new Date(now + offset).toISOString() });
  if (when === 'before') act(() => call(1, 0));
  if (where === 'display') {
    await user.click(button('Open display'));
    await user.click(button('Show my graph'));
    await screen.findByText(/^Your graph · 60 notes/);
    await user.click(button('Sound'));
  } else {
    await user.click(button('Atlas sound'));
  }
  if (when === 'after') {
    act(() => call(1, 0));
    await waitFor(() => expect(play).toHaveBeenCalledTimes(1));
  } else expect(play).not.toHaveBeenCalled();
  act(() => {
    feed.onLost();
    const wall = vi.spyOn(Date, 'now').mockReturnValue(now + 120_000 + 600_000);
    feed.onOpen();
    call(2, 60_000);
    call(3, 300_000);
    call(4, 600_000);
    wall.mockRestore();
  });
  await waitFor(() => expect(play).toHaveBeenCalledTimes(when === 'before' ? 1 : 2));
});
