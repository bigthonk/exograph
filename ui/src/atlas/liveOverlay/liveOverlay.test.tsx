// Live on the Atlas behind the frame's real trace and drawer, fed by hand: two agents that
// write and one that reads, a burst, a break in the stream, another session, a replay,
// reduced motion, and Live turned off in the middle of it all.

import { StrictMode } from 'react';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { SessionProvider } from '../../app/session';
import { useSession } from '../../app/session-context';
import { KeyboardContext } from '../../keyboard/context';
import * as bus from '../../live/bus';
import { LiveHost } from '../../live/LiveHost';
import * as liveState from '../../live/state';
import type { LiveEvent, LiveSource, StreamHandlers } from '../../live/types';
import { fakeClient, SESSION } from '../../test/fixtures';
import { MOTION_KEY } from '../../theme/initial';
import { ThemeProvider } from '../../theme/theme';
import { subscribeAtlas, type AtlasSignal } from '../firing';
import { forgetEvidence } from '../live/evidence';
import type { Scene } from '../model';
import { answers } from '../resonance/testing';
import { NEWS } from '../resonance/words';
import { LiveOverlay, LiveStory } from '.';
import { MARK_MS, Markers } from './Markers';
import { weigh } from './reinforce';
import {
  call,
  CAMERA,
  CLAIM,
  COPIED,
  mapOf,
  memoryApi,
  NO_FILTERS,
  OTHER,
  projectOf,
  read,
  READER,
  REINFORCED,
  REPO,
  SHED,
  VAULT,
  VISIT,
  write,
  WRITER,
} from './testing';

const NOTES = ['pump.md', 'digest.md', 'scout.md', 'beds.md', 'visit.md'];

let handlers: StreamHandlers | null = null;
let starts = 0;
const source: LiveSource = {
  start(next, signal) {
    starts += 1;
    handlers = next;
    signal.addEventListener('abort', () => {
      if (handlers === next) handlers = null;
    });
  },
};

beforeEach(() => {
  forgetEvidence();
  handlers = null;
  starts = 0;
});
afterEach(() => {
  vi.restoreAllMocks();
});

const KEYBOARD = {
  characterKeys: true,
  setCharacterKeys: () => undefined,
  overlayOpen: false,
  openKeyboardMap: () => undefined,
  registerOverlay: () => () => undefined,
};

interface MapProps {
  live?: boolean;
  scene?: Scene;
  asOf?: string | null;
  covered?: boolean;
}

/** The frame with its drawer, and the overlay where the canvas would mount it. */
async function openMap(first: MapProps = {}, memory = memoryApi(REINFORCED)) {
  const user = userEvent.setup();
  const client = { ...fakeClient({}, SESSION), call: memory.api.call };
  const story = new LiveStory();
  const camera = { ...CAMERA, revealNote: vi.fn(), revealVault: vi.fn() };
  const scene = mapOf(NOTES);
  function Ready(props: MapProps) {
    if (useSession().state.status !== 'ready') return null;
    return (
      <>
        {(props.live ?? true) && (
          <LiveOverlay
            story={story}
            scene={props.scene ?? scene}
            filters={NO_FILTERS}
            focusedVault={null}
            asOf={props.asOf ?? null}
            camera={camera}
            covered={props.covered ?? false}
          />
        )}
        <LiveHost source={source} />
      </>
    );
  }
  const page = (props: MapProps) => (
    <StrictMode>
      <ThemeProvider>
        <SessionProvider client={client}>
          <MemoryRouter initialEntries={['/atlas']}>
            <KeyboardContext.Provider value={KEYBOARD}>
              <Ready {...props} />
            </KeyboardContext.Provider>
          </MemoryRouter>
        </SessionProvider>
      </ThemeProvider>
    </StrictMode>
  );
  const view = render(page(first));
  await waitFor(() => {
    expect(handlers).not.toBeNull();
  });
  act(() => handlers?.onOpen());
  return {
    user,
    camera,
    story,
    ...memory,
    ...view,
    show: (props: MapProps) => {
      view.rerender(page(props));
    },
  };
}

/** The stream gives these calls in one turn. */
function send(...events: LiveEvent[]) {
  act(() => {
    for (const event of events) handlers?.onEvent(event);
  });
}

const frames = (ms = 60) => act(() => new Promise((go) => setTimeout(go, ms)));
const marks = () =>
  [...document.querySelectorAll<SVGGElement>('[data-testid=live-overlay] [data-kind]')].map(
    ({ dataset }) => `${dataset['kind'] ?? ''} ${dataset['shape'] ?? ''}`,
  );
const badges = () => [...document.querySelectorAll('[data-presence-marker]')];
const button = () => screen.getByRole('button', { name: /^Live: / });
const visit = () => write(OTHER, 'visit.md', VISIT.id);

async function openWords(user: ReturnType<typeof userEvent.setup>) {
  await user.click(button());
  return screen.getByRole('region', { name: 'Live activity' });
}

async function openDrawer(user: ReturnType<typeof userEvent.setup>) {
  const drawer = document.querySelector<HTMLElement>('[data-trace-drawer]');
  if (!drawer) throw new Error('no drawer');
  const [toggle] = within(drawer).getAllByRole('button');
  if (toggle) await user.click(toggle);
}

/** The calls listed, oldest first. */
function listed() {
  const calls = screen.getByRole('region', { name: 'Observed calls' });
  return within(calls)
    .queryAllByRole('listitem')
    .map((item) => item.textContent);
}

describe('two writers and a reader', () => {
  it('are each on the map once, in the words, and in one badge each', async () => {
    const signals: AtlasSignal[] = [];
    const stop = subscribeAtlas((signal) => signals.push(signal));
    const { user } = await openMap();
    send(write(WRITER, 'digest.md', 'd19e57000001'), visit(), read(READER, 'beds.md'));
    await frames();
    expect(marks().sort()).toEqual(['read ring', 'write ring', 'write ring']);
    expect(badges()).toHaveLength(3);
    expect(button()).toHaveTextContent('Live: 3 recent agents');
    // Nothing else paints the same calls.
    expect(signals.filter(({ type }) => type === 'pulse')).toEqual([]);
    stop();

    const words = await openWords(user);
    const agents = within(words).getByRole('list', { name: 'Recent agent activity' });
    for (const { chain } of [WRITER, OTHER, READER]) {
      expect(agents).toHaveTextContent(chain[1] ?? '');
    }
    expect(listed()).toHaveLength(3);
  });

  it('show a read as a read: no write, no claim, no call to the server', async () => {
    const { asked } = await openMap();
    send(read(READER, 'pump.md'));
    await frames();
    expect(marks()).toEqual(['read ring']);
    expect(asked).toEqual([]);
    expect(screen.queryByTestId('reinforced-mark')).toBeNull();
  });
});

describe('a claim that a live write reinforces', () => {
  it('is marked on the map once, said once, and explained in the words', async () => {
    const { user } = await openMap();
    send(visit());
    expect(await screen.findByTestId('reinforced-mark')).toBeInTheDocument();
    expect(screen.getAllByText(NEWS)).toHaveLength(1);
    await openWords(user);
    const claims = screen.getByRole('region', { name: 'Reinforced claims' });
    const claim = within(claims).getByRole('button', { name: /Reinforced by 2 separate origins/ });
    expect(claim).toHaveTextContent(`pump.md in ${VAULT}`);
    expect(claim).toHaveAttribute('aria-expanded', 'false');
    await user.click(claim);
    expect(claim).toHaveAttribute('aria-expanded', 'true');
    expect(claims).toHaveTextContent('It does not show that the claim is true');
  });

  it('is not marked for a write the stream brings late', async () => {
    const { asked } = await openMap();
    send(read(READER, 'beds.md'));
    act(() => handlers?.onLost());
    act(() => handlers?.onOpen());
    send({ ...visit(), t: new Date(Date.now() - 60_000).toISOString() });
    await frames(150);
    expect(screen.queryByTestId('reinforced-mark')).toBeNull();
    expect(screen.queryByText(NEWS)).toBeNull();
    // The words say what it wrote and what it had read.
    expect(asked.every(({ args }) => args.kind?.join() === 'evidence')).toBe(true);
  });

  it('keeps its mark on the map for seconds, and its words longer', async () => {
    const links = answers(REINFORCED).links;
    const found = await weigh(
      memoryApi(REINFORCED).api,
      CLAIM,
      { lines: [{ ...CLAIM, note: 'visit.md', line_id: VISIT.id }], links },
      new AbortController().signal,
    );
    if (!found) throw new Error('not judged');
    const at = performance.now() - MARK_MS + 150;
    const claim = { ...found, id: 1, at, read: new Date() };
    render(<Markers rows={[]} claim={claim} project={projectOf(mapOf(NOTES))} />, {
      wrapper: ThemeProvider,
    });
    await frames(30);
    expect(screen.getByTestId('reinforced-mark')).toBeInTheDocument();
    const drawn = vi.spyOn(window, 'requestAnimationFrame');
    await frames(200);
    expect(screen.queryByTestId('reinforced-mark')).toBeNull();
    drawn.mockClear();
    await frames(60);
    expect(drawn).not.toHaveBeenCalled();
  });

  it('is not claimed for a copy, nor on a past day', async () => {
    const copied = await openMap({}, memoryApi(COPIED));
    send(write(WRITER, 'digest.md', 'd19e57000001'));
    await frames(150);
    expect(screen.queryByTestId('reinforced-mark')).toBeNull();
    copied.unmount();
    forgetEvidence();
    const past = await openMap({ asOf: '2026-12-01' });
    send(visit());
    await frames(150);
    expect(screen.queryByTestId('reinforced-mark')).toBeNull();
    // The write's own evidence, and nothing about a claim.
    expect(past.asked.every(({ args }) => args.kind?.join() === 'evidence')).toBe(true);
  });

  it('goes with the vault it is in, when that can no longer be read', async () => {
    const { show, user } = await openMap();
    send(visit(), read(READER, 'a.md', SHED));
    await screen.findByTestId('reinforced-mark');
    await openWords(user);
    show({ scene: mapOf([], [], [SHED]) });
    await frames();
    expect(screen.queryByTestId('reinforced-mark')).toBeNull();
    expect(screen.queryByRole('region', { name: 'Reinforced claims' })).toBeNull();
    expect(badges()).toHaveLength(0);
    const words = screen.getByRole('region', { name: 'Live activity' });
    expect(words).not.toHaveTextContent('pump.md');
    expect(words).not.toHaveTextContent('visit.md');
  });
});

it('never names or places a note of a vault the viewer does not read', async () => {
  const { user } = await openMap();
  send(read(READER, 'secret-plan.md', 'team/closed'));
  await frames();
  await openWords(user);
  const words = screen.getByRole('region', { name: 'Live activity' });
  expect(words).toHaveTextContent('Read: 1 place you may not read');
  expect(words).not.toHaveTextContent('secret-plan');
  expect(words).not.toHaveTextContent('team/closed');
  expect(badges()).toHaveLength(0);
  expect(marks().filter((mark) => mark.includes('stroke'))).toEqual([]);
});

it('takes the badge of a repository away with the repository', async () => {
  const { show } = await openMap();
  const code = { kind: 'code' as const, repo: REPO };
  send(call(READER, 'map', { subject: code, touched: [code] }));
  await frames();
  expect(badges()).toHaveLength(1);
  show({ scene: mapOf(NOTES, [], [VAULT, SHED], []) });
  await frames();
  expect(badges()).toHaveLength(0);
  send(call(READER, 'map', { subject: code, touched: [code] }));
  await frames();
  expect(button()).toHaveTextContent('Live: no recent agent');
});

it('takes a burst: the newest are listed, and the map stays within its limits', async () => {
  const { user, asked } = await openMap();
  const at = performance.now();
  send(...Array.from({ length: 300 }, (_, i) => read(READER, NOTES[i % NOTES.length] ?? '')));
  expect(performance.now() - at).toBeLessThan(2_000);
  await frames();
  expect(marks().length).toBeLessThanOrEqual(NOTES.length);
  expect(badges()).toHaveLength(1);
  await openWords(user);
  expect(listed()).toHaveLength(24);
  expect(asked).toEqual([]);
});

describe('a stream that breaks', () => {
  it('says so, drops who was here, and goes on with what is new', async () => {
    const { user } = await openMap();
    send(read(READER, 'pump.md'));
    await frames();
    expect(badges()).toHaveLength(1);
    act(() => handlers?.onLost());
    expect(button()).toHaveTextContent('Live: connection lost');
    expect(badges()).toHaveLength(0);

    act(() => handlers?.onOpen());
    const missed = { ...read(WRITER, 'beds.md'), t: new Date(Date.now() - 60_000).toISOString() };
    send(missed, read(READER, 'scout.md'));
    await frames();
    expect(button()).toHaveTextContent('Live: 1 recent agent');
    // Two reads were seen as they happened. The one missed is listed only.
    expect(marks()).toEqual(['read ring', 'read ring']);
    await openWords(user);
    expect(listed()).toHaveLength(3);
  });

  it('is one stream, with or without the map', async () => {
    const { show } = await openMap();
    const before = starts;
    show({ live: false });
    show({ live: true });
    await frames();
    expect(starts).toBe(before);
  });
});

describe('another session', () => {
  it('chosen in the drawer clears the map and lets only its calls in', async () => {
    const { user, asked } = await openMap();
    send(write(WRITER, 'digest.md', 'd19e57000001'), read(READER, 'beds.md'));
    await frames();
    expect(badges()).toHaveLength(2);
    await openDrawer(user);
    await user.selectOptions(screen.getByRole('combobox'), READER.session);
    await frames();
    expect(marks()).toEqual([]);
    expect(badges()).toHaveLength(0);
    const before = asked.length;
    send(visit(), read(READER, 'scout.md'));
    await frames(150);
    expect(marks()).toEqual(['read ring']);
    expect(badges()).toHaveLength(1);
    expect(asked).toHaveLength(before);
  });
});

describe('a replay', () => {
  it('is labelled, asks nothing, marks no agent as here, and stops at once', async () => {
    const { user, asked } = await openMap();
    send(read(WRITER, 'pump.md'), visit(), read(OTHER, 'beds.md'));
    await screen.findByTestId('reinforced-mark');
    // Past the second in which the map plays no more pulses in one place.
    await frames(1_000);
    await openDrawer(user);
    const before = asked.length;
    await user.click(screen.getByRole('button', { name: 'Replay this session' }));
    expect(await screen.findByText('Replay of recorded calls')).toBeVisible();
    await waitFor(() => {
      expect(marks()).not.toEqual([]);
    });
    expect(badges()[0]?.closest('[hidden]')).not.toBeNull();
    expect(screen.getByTestId('reinforced-mark').closest('[hidden]')).not.toBeNull();
    await openWords(user);
    expect(listed().some((words) => words.includes('(replay)'))).toBe(true);
    await user.click(screen.getByRole('button', { name: 'Stop replay' }));
    await frames();
    expect(marks()).toEqual([]);
    expect(screen.queryByText('Replay of recorded calls')).toBeNull();
    expect(listed().some((words) => words.includes('(replay)'))).toBe(false);
    expect(asked).toHaveLength(before);
  });
});

describe('reduced motion', () => {
  it('marks the same events, still', async () => {
    window.localStorage.setItem(MOTION_KEY, 'reduce');
    await openMap();
    send(visit(), read(READER, 'beds.md'));
    await frames(100);
    const shapes = () =>
      [...document.querySelectorAll('[data-testid=live-overlay] [data-kind] path')].map((path) =>
        path.getAttribute('d'),
      );
    const before = shapes();
    expect(before.length).toBeGreaterThan(0);
    await frames(120);
    expect(shapes()).toEqual(before);
    const mark = await screen.findByTestId('reinforced-mark');
    expect(document.documentElement).toHaveAttribute('data-motion', 'reduce');
    expect(mark.querySelector('animate')).toBeNull();
  });
});

describe('turned off in the middle', () => {
  it('leaves no mark, listener, frame or call behind', async () => {
    // Counts who listens, whatever for.
    let listening = 0;
    const count = (stop: () => void) => {
      let on = true;
      listening += 1;
      return () => {
        if (on) listening -= 1;
        on = false;
        stop();
      };
    };
    const [hear, watch] = [bus.subscribeLiveEvents, liveState.subscribeLiveState];
    vi.spyOn(bus, 'subscribeLiveEvents').mockImplementation((to) => count(hear(to)));
    vi.spyOn(liveState, 'subscribeLiveState').mockImplementation((to) => count(watch(to)));
    const { show, asked, container, story } = await openMap();
    send(visit(), read(READER, 'beds.md'));
    await frames(30);
    expect(marks()).not.toEqual([]);
    expect(listening).toBeGreaterThan(3);
    const requested = vi.spyOn(window, 'requestAnimationFrame');
    show({ live: false });
    expect(screen.queryByTestId('live-overlay')).toBeNull();
    expect(listening).toBe(0);
    expect(story.playing()).toEqual([]);
    const before = asked.length;
    requested.mockClear();
    send(visit(), read(READER, 'pump.md'));
    await frames(150);
    expect(requested).not.toHaveBeenCalled();
    expect(asked).toHaveLength(before);
    expect(asked.every(({ signal }) => signal?.aborted)).toBe(true);
    expect(container.querySelector('[data-kind]')).toBeNull();
    // On again it starts empty: nothing is played late.
    show({ live: true });
    await frames();
    expect(marks()).toEqual([]);
    expect(badges()).toHaveLength(0);
  });
});

describe('the words', () => {
  it('open and close by keyboard, and give the focus back', async () => {
    const { user } = await openMap();
    button().focus();
    await user.keyboard('{Enter}');
    expect(button()).toHaveAttribute('aria-expanded', 'true');
    await user.tab();
    expect(button()).not.toHaveFocus();
    await user.keyboard('{Escape}');
    expect(button()).toHaveAttribute('aria-expanded', 'false');
    expect(button()).toHaveFocus();
  });

  it('move the map only when asked to follow', async () => {
    const { user, camera } = await openMap();
    send(read(READER, 'beds.md'), read(WRITER, 'a.md', SHED));
    await openWords(user);
    expect(camera.revealNote).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: /Follow agent:kim-helper/ }));
    expect(camera.revealNote).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole('button', { name: /Follow agent:ada-helper/ }));
    expect(camera.revealVault).toHaveBeenCalledExactlyOnceWith(SHED);
  });

  it('are out of reach while a note covers the map, which then draws nothing', async () => {
    const { show } = await openMap();
    send(read(READER, 'beds.md'));
    await frames();
    show({ covered: true });
    await frames();
    expect(marks()).toEqual([]);
    // Nor does it follow the camera for nobody.
    const requested = vi.spyOn(window, 'requestAnimationFrame');
    await frames();
    expect(requested).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: /^Live: / })).toBeNull();
  });
});
