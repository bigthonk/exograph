import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { Session } from '../api/generated';
import { SessionContext } from '../app/session-context';
import { AtlasCanvas } from '../atlas/AtlasCanvas';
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
import type { Scene } from '../atlas/model';
import { Mount } from '../atlas/onboarding/example/Mount';
import {
  EMPTY,
  LocalMemory,
  NOTE,
  SESSION as NEW_MEMORY,
  WRITTEN,
} from '../atlas/onboarding/testing';
import { subscribeActivity } from '../atlas/presentation/stream';
import { quietCanvas, recordingContext, withPath2D } from '../atlas/test-helpers';
import { KeyboardContext } from '../keyboard/context';
import { fakeClient, SESSION } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';
import { subscribeLiveEvents } from './bus';
import { finishedCall } from './fixture';
import { LiveHost } from './LiveHost';
import { UNAVAILABLE } from './source';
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

function host(
  source?: LiveSource,
  overlay?: ReactNode,
  api = fakeClient(),
  signedIn: Session = SESSION,
) {
  const session = vi.spyOn(api, 'session');
  const signOut = vi.fn();
  let shown = signedIn;
  const tree = (current: Session, over = overlay) => (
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
            {over}
            <LiveHost {...(source ? { source } : {})} />
          </KeyboardContext.Provider>
        </MemoryRouter>
      </SessionContext.Provider>
    </ThemeProvider>
  );
  const view = render(tree(signedIn));
  return {
    session,
    signOut,
    change: (next: Session) => {
      shown = next;
      view.rerender(tree(next));
    },
    /** The same frame and session around another map. */
    over: (next: ReactNode) => view.rerender(tree(shown, next)),
  };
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

  it.each(['a narrower answer', 'a refusal', 'another viewer'])(
    'takes the names of a first write off an empty Atlas on %s, before the map has the note',
    async (reason) => {
      quietCanvas();
      const streams: StreamHandlers[] = [];
      const { session, change } = host(
        {
          start(handlers) {
            streams.push(handlers);
            handlers.onOpen();
          },
        },
        // The map answers that it is empty throughout: the note is never indexed.
        <Mount source={new LocalMemory()} session={NEW_MEMORY} />,
        fakeClient({}, NEW_MEMORY),
        NEW_MEMORY,
      );
      const stream = streams[0];
      if (!stream) throw new Error('No live stream');
      const empty = { name: 'No notes on the map yet' };
      await screen.findByRole('heading', empty);
      const written = { ...WRITTEN, t: new Date().toISOString() };
      act(() => stream.onEvent(written));
      expect(await screen.findByRole('heading', { name: 'Saved in person/alice' })).toBeVisible();
      expect(document.querySelector('[data-onboarding]')).toHaveTextContent(NOTE);
      const named = /Saved in|fernhill-picnic/;
      const fewer = { ...NEW_MEMORY, vaults: { read: ['org'], write: [] } };
      const pending = deferred<Session>();
      session.mockReturnValueOnce(pending.promise);
      await act(async () => {
        if (reason === 'another viewer') {
          change({ ...NEW_MEMORY, caller: { ...NEW_MEMORY.caller, actor: 'person:bob' } });
        } else if (reason === 'a refusal') stream.onLost('Access refused', true);
        else fireEvent(window, new Event('focus'));
        await Promise.resolve();
      });
      // While the answer is awaited, and so before anything says that the vault is gone.
      expect(document.body).not.toHaveTextContent(named);
      if (reason === 'a narrower answer') await pending.settle(fewer);
      expect(document.body).not.toHaveTextContent(named);
      // The call of the old stream comes again, late.
      act(() => stream.onEvent({ ...written, seq: written.seq + 1 }));
      await act(() => new Promise((done) => setTimeout(done, 60)));
      expect(document.body).not.toHaveTextContent(named);
      // The map's own answer is all that is said: nothing is on it.
      expect(screen.getByRole('heading', empty)).toBeVisible();
    },
  );

  it.each([null, 'a narrower answer', 'a refusal'])(
    'in the smaller host, after %s, the first note is pointed out only as a call still names it',
    async (reason) => {
      quietCanvas();
      const memory = new LocalMemory();
      const answers = memory.graph;
      let list = () => {};
      const listed = new Promise<void>((resolve) => {
        list = resolve;
      });
      let asked = false;
      // The listing that has the note is still on its way when access is withdrawn.
      vi.spyOn(memory, 'graph').mockImplementation(async (query, ...rest) => {
        const answer = await answers(query, ...rest);
        if (query.vault === undefined || answer === EMPTY) return answer;
        asked = true;
        await listed;
        return answer;
      });
      const streams: StreamHandlers[] = [];
      const { session } = host(
        {
          start(handlers) {
            streams.push(handlers);
            handlers.onOpen();
          },
        },
        <Mount source={memory} session={NEW_MEMORY} />,
        fakeClient({}, NEW_MEMORY),
        NEW_MEMORY,
      );
      const stream = streams[0];
      if (!stream) throw new Error('No live stream');
      await screen.findByRole('heading', { name: 'No notes on the map yet' });
      memory.indexed = Date.now();
      act(() => stream.onEvent({ ...WRITTEN, t: new Date().toISOString() }));
      const named = `The first note is on the map: ${NOTE}, in person/alice.`;
      await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent(named), {
        timeout: 5000,
      });
      await waitFor(() => expect(asked).toBe(true));
      if (reason !== null) {
        const pending = deferred<Session>();
        session.mockReturnValueOnce(pending.promise);
        await act(async () => {
          if (reason === 'a refusal') stream.onLost('Access refused', true);
          else fireEvent(window, new Event('focus'));
          await Promise.resolve();
        });
        expect(screen.getByRole('status')).not.toHaveTextContent(NOTE);
        if (reason === 'a narrower answer') {
          await pending.settle({ ...NEW_MEMORY, vaults: { read: ['org'], write: [] } });
        }
      }
      await act(async () => {
        list();
        await listed;
      });
      // The map lists the note as its own answer has it, whoever may read the trace.
      const note = await screen.findByText('Fernhill picnic, in person/alice');
      await act(() => new Promise((done) => setTimeout(done, 60)));
      if (reason === null) {
        expect(note).toHaveAttribute('aria-current', 'true');
        expect(screen.getByRole('status')).toHaveTextContent(named);
        return;
      }
      expect(note).not.toHaveAttribute('aria-current');
      expect(screen.getByRole('status')).toHaveTextContent(
        'The first note is on the map, in person/alice.',
      );
    },
  );

  it('hands on no name of a first write when the trace is refused between a render and its effects', async () => {
    quietCanvas();
    const memory = new LocalMemory();
    const streams: StreamHandlers[] = [];
    const onFirstMemory = vi.fn();
    host(
      {
        start(handlers) {
          streams.push(handlers);
          handlers.onOpen();
        },
      },
      <Mount source={memory} session={NEW_MEMORY} onFirstMemory={onFirstMemory} />,
      fakeClient({}, NEW_MEMORY),
      NEW_MEMORY,
    );
    const stream = streams[0];
    if (!stream) throw new Error('No live stream');
    await screen.findByRole('heading', { name: 'No notes on the map yet' });
    // The map has the note before its call comes: only the vault is told.
    memory.indexed = 0;
    click('Check again');
    await screen.findByText('Fernhill picnic, in person/alice');
    await waitFor(() => expect(onFirstMemory.mock.calls).toEqual([[{ vault: 'person/alice' }]]));
    // As in a browser, where nothing waits for the effects of a render: the call comes, the
    // name is rendered, and the refusal arrives before the effects of that render have run.
    const react = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean };
    const status = screen.getByRole('status');
    let rendered = false;
    const watch = new MutationObserver(() => {
      if (rendered || !status.textContent.includes(NOTE)) return;
      rendered = true;
      stream.onLost('Access refused', true);
    });
    watch.observe(document.body, { subtree: true, childList: true, characterData: true });
    react.IS_REACT_ACT_ENVIRONMENT = false;
    try {
      stream.onEvent({ ...WRITTEN, t: new Date().toISOString() });
      await new Promise((done) => setTimeout(done, 100));
    } finally {
      react.IS_REACT_ACT_ENVIRONMENT = true;
      watch.disconnect();
    }
    expect(rendered).toBe(true);
    expect(onFirstMemory.mock.calls).toEqual([[{ vault: 'person/alice' }]]);
    expect(status).not.toHaveTextContent(NOTE);
    expect(screen.getByText('Fernhill picnic, in person/alice')).not.toHaveAttribute(
      'aria-current',
    );
  });

  it.each([
    { reason: 'a narrower answer', when: 'before the map has the note', early: true },
    { reason: 'a narrower answer', when: 'while its growth is drawn', early: false },
    { reason: 'a refusal', when: 'before the map has the note', early: true },
    { reason: 'a refusal', when: 'while its growth is drawn', early: false },
  ])(
    'draws no actor of an earlier write on the canvas after $reason, $when',
    async ({ reason, early }) => {
      withPath2D();
      const recorded = recordingContext();
      vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(recorded.ctx);
      vi.spyOn(Element.prototype, 'getBoundingClientRect').mockReturnValue(
        new DOMRect(0, 0, 800, 600),
      );
      const noop = () => undefined;
      const map = (scene: Scene) => (
        <AtlasCanvas
          live={false}
          scene={scene}
          selected={null}
          focusedVault={null}
          completeVaults={new Set([VAULT])}
          neighbourhood={null}
          filters={NO_FILTERS}
          asOf={null}
          treeFocus={null}
          lineMarks={null}
          extraEdges={[]}
          counts={new Map()}
          onSelectNote={noop}
          onFocusVault={noop}
          onFocusNote={noop}
          onOpenNote={noop}
          onView={noop}
        />
      );
      const notes = ['pump.md', 'scout.md', 'beds.md'];
      const streams: StreamHandlers[] = [];
      const { session, over } = host(
        {
          start(handlers) {
            streams.push(handlers);
            handlers.onOpen();
          },
        },
        map(mapOf(notes, [])),
      );
      const stream = streams[0];
      if (!stream) throw new Error('No live stream');
      const frames = () => act(() => new Promise((done) => setTimeout(done, 60)));
      /** What the canvas wrote from the `from`th call on. */
      const written = (from = 0) =>
        recorded.calls
          .slice(from)
          .filter(({ name }) => name === 'fillText')
          .map(({ args }) => String(args[0]));
      // The map reads the new note a while after the call that wrote it.
      const index = () => {
        act(() => {
          over(map(mapOf([...notes, 'digest.md'], [])));
        });
      };
      await frames();
      act(() =>
        stream.onEvent(
          write({ session: 'private-session', chain: ['agent:private-worker'] }, 'digest.md'),
        ),
      );
      if (!early) {
        index();
        await frames();
        expect(written()).toContain('agent:private-worker   ·   +1 note');
      }
      const pending = deferred<Session>();
      session.mockReturnValueOnce(pending.promise);
      await act(async () => {
        if (reason === 'a refusal') stream.onLost('Access refused', true);
        else fireEvent(window, new Event('focus'));
        await Promise.resolve();
      });
      const from = recorded.calls.length;
      if (early) index();
      await frames();
      // The map's own answer is still told: the note is new, and nobody is named.
      expect(written(from)).toContain('+1 note');
      expect(written(from).join('\n')).not.toMatch(/private-/);
      if (reason === 'a narrower answer') await pending.settle(narrow);
      await frames();
      expect(written(from).join('\n')).not.toMatch(/private-/);
    },
  );

  it.each([
    { answer: 'no trace (404)', gone: true },
    { answer: 'an empty page', gone: false },
  ])('after hiding a populated trace, a confirmed session and then $answer', async ({ gone }) => {
    let returned = false;
    const fetch = vi.fn<typeof globalThis.fetch>((input) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (!url.includes('/api/trace')) return new Promise(() => undefined);
      if (!returned) return Promise.resolve(Response.json({ events: [first], newest: 'ab-41' }));
      return Promise.resolve(
        gone ? new Response('', { status: 404 }) : Response.json({ events: [] }),
      );
    });
    vi.stubGlobal('fetch', fetch);
    const { session } = host();
    await screen.findByText(/private timetable/);
    fireEvent(window, new Event('pagehide'));
    expectClear();
    returned = true;
    session.mockClear();
    fireEvent(window, new PageTransitionEvent('pageshow', { persisted: true }));
    const none = 'No calls yet';
    const handle = await screen.findByRole('button', { name: /Trace/ });
    await waitFor(() => {
      expect(handle).toHaveTextContent(gone ? UNAVAILABLE : none);
    });
    expect(session).toHaveBeenCalledTimes(1);
    fireEvent.click(handle);
    if (!gone) {
      // Only a page that holds no call says that there were none.
      expect(await screen.findByText(new RegExp(none))).toBeVisible();
      expect(screen.queryByRole('alert')).toBeNull();
      expect(readLiveState().status).toBe('live');
      return;
    }
    expect(await screen.findByRole('alert')).toHaveTextContent(UNAVAILABLE);
    expect(document.body).not.toHaveTextContent(new RegExp(none));
    expect(readLiveState()).toMatchObject({ status: 'lost', session: false });
    expect(document.body.innerHTML).not.toMatch(/private-|timetable|deadbeef1234/);
    // Asking again can find it: unavailable is no verdict on what the trace holds.
    returned = false;
    click('Try again');
    expect(await screen.findByText(/private timetable/)).toBeVisible();
  });
});
