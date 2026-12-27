import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Session } from '../api/generated';
import { SessionContext } from '../app/session-context';
import { subscribeAtlas } from '../atlas/firing';
import { evidenceFor } from '../atlas/live/evidence';
import { LiveOverlay, LiveStory } from '../atlas/liveOverlay';
import {
  CAMERA,
  mapOf,
  memoryApi,
  NO_FILTERS,
  OTHER,
  REINFORCED,
  VAULT,
  VISIT,
  write,
} from '../atlas/liveOverlay/testing';
import { subscribeActivity } from '../atlas/presentation/stream';
import { KeyboardContext } from '../keyboard/context';
import { fakeClient, SESSION } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';
import { subscribeLiveEvents } from './bus';
import { finishedCall } from './fixture';
import { LiveHost } from './LiveHost';
import { readLiveState } from './state';
import type { LiveSource, StreamHandlers } from './types';

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return {
    promise,
    settle: (value: T) =>
      act(async () => {
        resolve(value);
        await promise;
      }),
  };
}

const narrow: Session = { ...SESSION, vaults: { read: ['shared'], write: [] } };
const other: Session = { ...narrow, caller: { ...SESSION.caller, actor: 'person:bob' } };
const first = finishedCall({
  seq: 41,
  session: 'private-session',
  tool: 'search',
  chain: ['agent:private-worker'],
  args_summary: 'private timetable',
  touched: [{ kind: 'note', vault: 'eng', note: 'timetable.md', line_id: 'deadbeef1234' }],
});
const second = { ...first, seq: 42, session: 'private-second' };
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }));
const choose = (value: string) =>
  fireEvent.change(screen.getByRole('combobox'), { target: { value } });

function expectClear() {
  expect(document.body.innerHTML).not.toMatch(/private-|timetable|deadbeef1234|request #4[12]/i);
  expect(screen.queryByRole('region', { name: 'Request comparison' })).toBeNull();
  const { status, session } = readLiveState();
  expect(session).toBe(status === 'idle' ? false : null);
}

function host(source?: LiveSource, overlay?: ReactNode, api = fakeClient()) {
  const session = vi.spyOn(api, 'session');
  const signOut = vi.fn();
  const tree = (current: Session) => (
    <ThemeProvider>
      <SessionContext.Provider
        value={{
          api,
          state: { status: 'ready', session: current },
          signOut,
          signIn: vi.fn(),
          retry: vi.fn(),
        }}
      >
        <MemoryRouter>
          <KeyboardContext.Provider
            value={{
              characterKeys: true,
              setCharacterKeys: vi.fn(),
              overlayOpen: false,
              openKeyboardMap: vi.fn(),
            }}
          >
            {overlay}
            <LiveHost {...(source ? { source } : {})} />
          </KeyboardContext.Provider>
        </MemoryRouter>
      </SessionContext.Provider>
    </ThemeProvider>
  );
  const view = render(tree(SESSION));
  return { session, signOut, change: (next: Session) => view.rerender(tree(next)) };
}

async function comparing() {
  const streams: { old: StreamHandlers; signal: AbortSignal }[] = [];
  const view = host({
    start(handlers, request) {
      streams.push({ old: handlers, signal: request });
      if (streams.length === 1) {
        handlers.onOpen();
        handlers.onEvent(first);
        handlers.onEvent(second);
      }
    },
  });
  click(/Trace/);
  await screen.findByRole('button', { name: 'Inspect request #42' });
  choose(first.session);
  const inspect = await screen.findByRole('button', { name: 'Inspect request #41' });
  inspect.focus();
  fireEvent.click(inspect);
  const compare = await screen.findByText('Compare across sessions');
  expect(screen.getByRole('button', { name: 'Inspect request #41' })).toHaveFocus();
  fireEvent.click(compare);
  await screen.findByText(/Selected #41/);
  choose(second.session);
  fireEvent.click(await screen.findByRole('button', { name: 'Inspect request #42' }));
  fireEvent.click(await screen.findByText('Compare with #41'));
  expect(await screen.findByRole('region', { name: 'Request comparison' })).toHaveTextContent(
    'deadbeef1234',
  );
  const initial = streams[0];
  if (!initial) throw new Error('No live stream');
  return { ...view, ...initial };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('the trace access boundary', () => {
  it.each([
    { changeTo: 'another viewer', next: other },
    { changeTo: 'fewer vaults', next: narrow },
    { changeTo: 'fewer tools', next: { ...SESSION, tools: ['read'] } },
  ])('discards an open comparison when the frame switches to $changeTo', async ({ next }) => {
    const { change, signal, old, signOut } = await comparing();
    change(next);
    expectClear();
    expect(signal.aborted).toBe(true);
    act(() => {
      old.onOpen();
      old.onEvent({ ...first, seq: 43 });
      old.onDenied('old refusal');
    });
    expectClear();
    expect(signOut).not.toHaveBeenCalled();
  });

  it('hides the comparison on return and drops it if the same caller lost a vault', async () => {
    const { session, signal } = await comparing();
    const pending = deferred<Session>();
    session.mockReturnValueOnce(pending.promise);
    fireEvent(window, new Event('focus'));
    expect(document.body.innerHTML).not.toMatch(/private-|timetable|deadbeef1234/);
    await pending.settle(narrow);
    expectClear();
    expect(signal.aborted).toBe(true);
    expect(screen.getByRole('alert')).toHaveTextContent(/access/i);
  });

  it('restores the same comparison only once the scope is confirmed', async () => {
    const { session } = await comparing();
    const pending = deferred<Session>();
    session.mockReturnValueOnce(pending.promise);
    fireEvent(window, new Event('focus'));
    expect(document.body.innerHTML).not.toMatch(/private-|timetable|deadbeef1234/);
    await pending.settle(SESSION);
    expect(screen.getByRole('region', { name: 'Request comparison' })).toHaveTextContent(
      'deadbeef1234',
    );
    expect(readLiveState().session).toBe(second.session);
  });

  it.each(['focus', 'hidden', 'identity', 'refusal'])(
    'clears existing Atlas marks and observed calls on %s',
    async (reason) => {
      const streams: StreamHandlers[] = [];
      const { session, change } = host(
        {
          start(handlers) {
            streams.push(handlers);
            handlers.onOpen();
          },
        },
        <LiveOverlay
          story={new LiveStory()}
          scene={mapOf(['timetable.md', 'pump.md', 'visit.md'])}
          filters={NO_FILTERS}
          focusedVault={null}
          asOf={null}
          camera={{ ...CAMERA, revealNote: vi.fn(), revealVault: vi.fn() }}
          covered={false}
        />,
        { ...fakeClient(), ...memoryApi(REINFORCED).api },
      );
      const stream = streams[0];
      if (!stream) throw new Error('No live stream');
      act(() =>
        stream.onEvent({
          ...first,
          t: new Date().toISOString(),
          touched: [{ ...first.touched?.[0], kind: 'note', vault: VAULT, note: 'timetable.md' }],
        }),
      );
      act(() => stream.onEvent(write(OTHER, 'visit.md', VISIT.id)));
      await screen.findByTestId('reinforced-mark');
      click(/^Live: /);
      expect(screen.getByRole('region', { name: 'Reinforced claims' })).toHaveTextContent(
        'pump.md',
      );
      expect(screen.getByRole('region', { name: 'Observed calls' })).toHaveTextContent(
        'timetable.md',
      );
      const overlay = screen.getByTestId('live-overlay');
      await waitFor(() => expect(overlay.querySelector('[data-kind]')).not.toBeNull());
      expect(overlay.querySelector('[data-presence-marker]')).not.toBeNull();
      expect(overlay).toHaveTextContent('private-worker');
      const pending = deferred<Session>();
      session.mockReturnValueOnce(pending.promise);
      await act(async () => {
        if (reason === 'identity') change(other);
        else if (reason === 'refusal') stream.onLost('Access refused', true);
        else fireEvent(window, new Event(reason === 'hidden' ? 'pagehide' : 'focus'));
        await Promise.resolve();
      });
      if (reason === 'identity') expect(streams).toHaveLength(2);
      expect(overlay).not.toHaveTextContent(/private-|timetable|pump.md|visit.md/);
      expect(screen.queryByTestId('reinforced-mark')).toBeNull();
      expect(overlay.querySelector('[data-presence-marker]')).toBeNull();
      // TrailOverlay draws the current set of steps on each animation frame.
      await new Promise((done) => requestAnimationFrame(done));
      expect(overlay.querySelector('[data-kind]')).toBeNull();
      if (reason === 'focus') {
        await pending.settle(narrow);
        expectClear();
      }
    },
  );

  it('drops cached Atlas evidence for a shared write when the same viewer loses a vault', async () => {
    const api = fakeClient({
      links: { edges: [{ kind: 'evidence', to: { vault: 'eng', note: 'timetable.md' } }] },
    });
    const { change } = host({ start: () => undefined }, null, api);
    const write = finishedCall({
      seq: 5,
      tool: 'note_append',
      write: { vault: 'shared', note: 'report.md', line_ids: ['deadbeef1234'] },
    });
    const options = { viewer: '', signal: new AbortController().signal };
    expect(await evidenceFor(write, api, { ...options, replayed: false })).toMatchObject({
      places: [{ vault: 'eng', note: 'timetable.md' }],
    });
    await act(async () => {
      change(narrow);
      await Promise.resolve();
    });
    expect(await evidenceFor(write, api, { ...options, replayed: true })).toBeNull();
    expect(api.calls).toHaveLength(1);
  });

  it('withholds live calls and pending step focus from the Atlas during a check', async () => {
    const { session, old } = await comparing();
    click('Clear comparison');
    const pending = deferred<Session>();
    session.mockReturnValueOnce(pending.promise);
    click(/private timetable/);
    fireEvent(window, new Event('focus'));
    const heard = vi.fn();
    const unsubscribe = subscribeAtlas(heard);
    const release = subscribeLiveEvents(heard);
    const stopActivity = subscribeActivity(heard);
    try {
      act(() => old.onEvent({ ...second, seq: 43 }));
      await new Promise((done) => requestAnimationFrame(done));
      expect(heard).not.toHaveBeenCalled();
      await pending.settle(narrow);
      expectClear();
    } finally {
      unsubscribe();
      release();
      stopActivity();
    }
  });

  it('focuses a pending step only after the same access is confirmed', async () => {
    const { session } = await comparing();
    click('Clear comparison');
    const pending = deferred<Session>();
    session.mockReturnValueOnce(pending.promise);
    click(/private timetable/);
    fireEvent(window, new Event('focus'));
    const heard = vi.fn();
    const unsubscribe = subscribeAtlas(heard);
    try {
      await new Promise((done) => requestAnimationFrame(done));
      expect(heard).not.toHaveBeenCalled();
      await pending.settle(SESSION);
      await vi.waitFor(() => {
        expect(heard).toHaveBeenCalledWith({
          type: 'focus',
          places: [{ vault: 'eng', note: 'timetable.md' }],
        });
      });
    } finally {
      unsubscribe();
    }
  });

  it('fails closed on an unverifiable disclosure and ignores an earlier successful check', async () => {
    const { session } = await comparing();
    click('Clear comparison');
    const pending = deferred<Session>();
    session.mockReturnValueOnce(pending.promise).mockRejectedValueOnce(new Error('private-error'));
    click('Inspect request #42');
    expect(document.body.innerHTML).not.toMatch(/private-|timetable|deadbeef1234/);
    fireEvent(document, new Event('visibilitychange'));
    await screen.findByRole('alert');
    await pending.settle(SESSION);
    expectClear();
    expect(screen.getByRole('alert')).not.toHaveTextContent(/No calls|0 hits/);
  });

  it('does not bring back a collapsed summary or paused replay during a reopen check', async () => {
    const { session } = await comparing();
    click('Clear comparison');
    click('Pause the live trace');
    session.mockClear();
    click('Replay this session');
    await screen.findByText('Replaying');
    expect(session).not.toHaveBeenCalled();
    click('Close');
    const pending = deferred<Session>();
    session.mockReturnValueOnce(pending.promise);
    click(/Trace/);
    expect(document.body.innerHTML).not.toMatch(/private-|timetable|deadbeef1234/);
    expect(readLiveState().replaying).toBe(false);
    await pending.settle({ ...SESSION, cut: true });
    expectClear();
  });

  it('clears retained history on manual reconnect and lets the source retry while offline', async () => {
    const { session, old, signal } = await comparing();
    click('Clear comparison');
    act(() => old.onLost());
    session.mockClear();
    click('Try again');
    expect(signal.aborted).toBe(true);
    expect(session).not.toHaveBeenCalled();
    expectClear();
    expect(await screen.findByRole('status')).toHaveTextContent('Connecting');
  });

  it('discards the stream while hidden and waits for a fresh check before starting over', async () => {
    const { session, signal } = await comparing();
    const pending = deferred<Session>();
    session.mockReturnValueOnce(pending.promise);
    fireEvent(window, new Event('pagehide'));
    expect(signal.aborted).toBe(true);
    expectClear();
    fireEvent(window, new PageTransitionEvent('pageshow', { persisted: true }));
    expectClear();
    expect(readLiveState().status).toBe('idle');
    await pending.settle(SESSION);
    expect(readLiveState().status).toBe('connecting');
    expectClear();
  });

  it('allows a retry after an outage but never restores the discarded comparison', async () => {
    const { session } = await comparing();
    session.mockRejectedValueOnce(new Error('unavailable'));
    fireEvent(window, new Event('focus'));
    await screen.findByRole('alert');
    expectClear();
    click('Try again');
    await screen.findByRole('button', { name: /Trace/ });
    expectClear();
  });

  it('drops a late history response even when fetch ignores abort and the new file has the same cursor', async () => {
    const late = deferred<Response>();
    const fetch = vi
      .fn<typeof globalThis.fetch>()
      .mockReturnValueOnce(late.promise)
      .mockResolvedValueOnce(
        Response.json({
          events: [
            {
              ...first,
              args_summary: 'shared query',
              chain: ['person:bob'],
              touched: [],
              session: 'shared',
            },
          ],
          newest: 'ab-41',
        }),
      )
      .mockReturnValue(new Promise(() => undefined));
    vi.stubGlobal('fetch', fetch);
    const { change } = host();
    change(other);
    await late.settle(Response.json({ events: [first], newest: 'ab-41', older: 'ab-41' }));
    expectClear();
    await screen.findByText(/shared query/);
    expect(
      fetch.mock.calls.some(([url]) => typeof url === 'string' && url.includes('before=')),
    ).toBe(false);
  });
});
