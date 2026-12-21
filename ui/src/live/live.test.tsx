// The trace drawer in the signed-in frame: design spec 8.6, 9, 11 and 13.8.

import { useEffect, useState, type ReactNode } from 'react';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation, useNavigate } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { SessionProvider } from '../app/session';
import { subscribeAtlas, type AtlasSignal } from '../atlas/firing';
import { isTraceStepState } from '../atlas/live/pulse';
import { KeyboardContext, useKeyboard } from '../keyboard/context';
import { useCharacterKeys } from '../keyboard/useCharacterKeys';
import { useOverlay } from '../keyboard/useOverlay';
import { fakeClient } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';
import { createFixtureSource, finishedCall, FIXTURE_EVENTS } from './fixture';
import { subscribeLiveEvents } from './bus';
import { LiveHost } from './LiveHost';
import type { LiveEvent, LiveSource } from './types';

/** The signed-in viewer's chain (the session fixture's person): their own calls carry it. */
const OWN = ['person:alice'];

/** The frame quiets character keys while a registered overlay is open. */
function FrameKeyboard({ children }: { children: ReactNode }) {
  const [overlays, setOverlays] = useState(0);
  return (
    <KeyboardContext.Provider
      value={{
        characterKeys: true,
        setCharacterKeys: () => undefined,
        overlayOpen: overlays > 0,
        openKeyboardMap: () => undefined,
        registerOverlay: () => {
          setOverlays((n) => n + 1);
          return () => {
            setOverlays((n) => n - 1);
          };
        },
      }}
    >
      {children}
    </KeyboardContext.Provider>
  );
}

/**
 * A view behind the drawer, as the atlas is: a character key of its own, an Escape that
 * clears its selection, and a dialog it can open.
 */
function View({ onKey, onEscape }: { onKey: () => void; onEscape: () => void }) {
  const { overlayOpen } = useKeyboard();
  const [dialog, setDialog] = useState(false);
  useOverlay(dialog);
  useCharacterKeys({
    l: onKey,
    d: () => {
      setDialog(true);
    },
  });
  useEffect(() => {
    if (overlayOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      event.preventDefault();
      onEscape();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [overlayOpen, onEscape]);
  return (
    <>
      <p>{overlayOpen ? 'overlay open' : 'no overlay'}</p>
      <div data-atlas-keys="">
        <button type="button">Vault tree</button>
      </div>
      {/* Like the inspector's line list: a React handler that ignores defaultPrevented. */}
      <button
        type="button"
        onKeyDown={(event) => {
          if (event.key === 'Escape') onEscape();
        }}
      >
        Selected line
      </button>
      {dialog ? <div role="dialog" aria-modal="true" aria-label="A view dialog" /> : null}
    </>
  );
}

/** Shows the router's path, to see a step open the atlas, and leaves for Search. */
function Where() {
  const navigate = useNavigate();
  const location = useLocation();
  return (
    <>
      <p data-testid="where">{location.pathname}</p>
      <p data-testid="opened-for-step">{isTraceStepState(location.state) ? 'yes' : 'no'}</p>
      <button type="button" onClick={() => void navigate('/search')}>
        Go to Search
      </button>
      <button type="button" onClick={() => void navigate('/atlas')}>
        Go to Atlas
      </button>
    </>
  );
}

/** A source with one read of a note, for click-to-focus. */
function readSource() {
  return createFixtureSource({
    events: [
      finishedCall({
        seq: 1,
        tool: 'read',
        args_summary: 'handbook.md',
        subject: { kind: 'note', vault: 'org', note: 'handbook.md' },
      }),
    ],
    delayMs: 0,
    gapMs: 0,
  });
}

function renderHost(
  source: LiveSource | null = createFixtureSource({ delayMs: 0, gapMs: 0 }),
  path = '/atlas',
  view?: ReactNode,
) {
  render(
    <ThemeProvider>
      <SessionProvider client={fakeClient()}>
        <MemoryRouter initialEntries={[path]}>
          <FrameKeyboard>
            {view}
            <LiveHost {...(source ? { source } : {})} />
          </FrameKeyboard>
        </MemoryRouter>
      </SessionProvider>
    </ThemeProvider>,
  );
  return source;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('the live trace drawer', () => {
  it('starts collapsed, with the latest visible call on the handle', async () => {
    renderHost();
    const handle = await screen.findByRole('button', { name: /trace/i });
    expect(handle).toHaveAttribute('aria-expanded', 'false');
    await waitFor(() => {
      expect(handle).toHaveTextContent('cursor-ada');
      expect(handle).toHaveTextContent('note_append');
    });
  });

  it('opens as a log named Live trace, newest at the bottom', async () => {
    const user = userEvent.setup();
    renderHost();
    await user.click(await screen.findByRole('button', { name: /trace/i }));
    const log = await screen.findByRole('log', { name: 'Live trace' });
    expect(log).toHaveAttribute('aria-live', 'off');
    await waitFor(() => {
      expect(within(log).getAllByRole('listitem')).toHaveLength(FIXTURE_EVENTS.length);
    });
    const rows = within(log).getAllByRole('button');
    expect(rows[0]).toHaveTextContent('search');
    expect(rows[rows.length - 1]).toHaveTextContent('note_append');
    expect(screen.getByRole('button', { name: 'Pause the live trace' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Replay this session' })).toBeInTheDocument();
  });

  it('shows a finished call in the drawer in under 500 ms', async () => {
    const source = createFixtureSource({ events: [], delayMs: 10_000 });
    renderHost(source);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /trace/i }));
    const started = performance.now();
    source.emit(
      finishedCall({
        tool: 'search',
        args_summary: 'refund',
        counts: { hits: 4 },
      }),
    );
    const log = await screen.findByRole('log', { name: 'Live trace' });
    await waitFor(() => {
      expect(log).toHaveTextContent('search');
      expect(log).toHaveTextContent('4 hits');
    });
    expect(performance.now() - started).toBeLessThan(500);
  });

  it('pauses following and counts steps that arrive while paused', async () => {
    const source = createFixtureSource({
      events: FIXTURE_EVENTS.slice(0, 1),
      delayMs: 0,
      gapMs: 0,
    });
    renderHost(source);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /trace/i }));
    await screen.findByRole('log', { name: 'Live trace' });
    await user.click(screen.getByRole('button', { name: 'Pause the live trace' }));
    source.emit(finishedCall({ seq: 9, tool: 'read', args_summary: 'Refund window' }));
    expect(await screen.findByText(/1 waiting/)).toBeInTheDocument();
    expect(screen.getByRole('log', { name: 'Live trace' })).toHaveTextContent('Refund window');
    await user.click(screen.getByRole('button', { name: 'Resume the live trace' }));
    expect(screen.queryByText(/waiting/)).not.toBeInTheDocument();
  });

  it("hides the viewer's own UI calls until Show my own calls is on", async () => {
    const own = finishedCall({
      seq: 1,
      tool: 'search',
      via: 'ui',
      chain: OWN,
      args_summary: 'refund',
    });
    renderHost(createFixtureSource({ events: [own], delayMs: 0 }));
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /trace/i }));
    expect(
      await screen.findByText('No calls yet. Live firing starts when an agent uses this memory.'),
    ).toBeInTheDocument();
    await user.click(screen.getByLabelText('Show my own calls'));
    const log = await screen.findByRole('log', { name: 'Live trace' });
    expect(log).toHaveTextContent('search');
  });

  it('always shows an agent’s calls through the API, and hides only the viewer’s own', async () => {
    // Both came through /api/<tool> (via ui); only one with the viewer's chain (spec 8.6).
    const agents = finishedCall({
      seq: 1,
      tool: 'search',
      via: 'ui',
      chain: ['person:alice', 'agent:alice-bot'],
      args_summary: 'from the bot',
    });
    const own = finishedCall({ seq: 2, tool: 'read', via: 'ui', chain: OWN, args_summary: 'mine' });
    renderHost(createFixtureSource({ events: [agents, own], delayMs: 0 }));
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /trace/i }));
    const log = await screen.findByRole('log', { name: 'Live trace' });
    await waitFor(() => {
      expect(log).toHaveTextContent('from the bot');
    });
    expect(log).not.toHaveTextContent('mine');
    expect(within(log).getAllByRole('listitem')).toHaveLength(1);
  });

  it('names each step by its agent, and colours a person’s and agents’ steps apart', async () => {
    const step = (seq: number, chain: string[], args: string) =>
      finishedCall({ seq, tool: 'search', chain, args_summary: args });
    renderHost(
      createFixtureSource({
        events: [
          step(1, ['person:ada', 'agent:cursor-ada'], 'one'),
          step(2, ['person:ada', 'agent:claude-ada'], 'two'),
          step(3, ['person:ada'], 'three'),
        ],
        delayMs: 0,
      }),
    );
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /trace/i }));
    const log = await screen.findByRole('log', { name: 'Live trace' });
    await waitFor(() => {
      expect(within(log).getAllByRole('listitem')).toHaveLength(3);
    });
    const rows = within(log).getAllByRole('listitem');
    const dot = (row: HTMLElement) => row.querySelector('span[aria-hidden="true"]')?.className;
    expect(rows.map((row) => row.textContent)).toEqual([
      expect.stringMatching(/^cursor-ada/),
      expect.stringMatching(/^claude-ada/),
      expect.stringMatching(/^ada/),
    ]);
    expect(dot(rows[2] as HTMLElement)).toContain('bg-author-human');
    expect(dot(rows[0] as HTMLElement)).not.toContain('bg-author-human');
    expect(dot(rows[1] as HTMLElement)).not.toContain('bg-author-human');
    // Two agents side by side do not share a colour.
    expect(dot(rows[0] as HTMLElement)).not.toEqual(dot(rows[1] as HTMLElement));
  });

  it('says when the live connection is lost, and Retry reconnects', async () => {
    const user = userEvent.setup();
    let starts = 0;
    const source: LiveSource = {
      start(handlers) {
        starts += 1;
        handlers.onOpen();
        if (starts === 1) handlers.onLost();
        else handlers.onEvent(finishedCall({ seq: 1, tool: 'search', args_summary: 'refund' }));
      },
    };
    renderHost(source);
    await user.click(await screen.findByRole('button', { name: /trace/i }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Live connection lost');
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    const log = await screen.findByRole('log', { name: 'Live trace' });
    expect(log).toHaveTextContent('search');
  });

  it('opens and closes with t, and Escape closes the open drawer', async () => {
    const user = userEvent.setup();
    renderHost(undefined, '/atlas', <View onKey={() => undefined} onEscape={() => undefined} />);
    await screen.findByRole('button', { name: /trace/i });
    screen.getByRole('button', { name: 'Vault tree' }).focus();
    await user.keyboard('t');
    expect(await screen.findByRole('log', { name: 'Live trace' })).toBeInTheDocument();
    await user.keyboard('t');
    expect(screen.queryByRole('log', { name: 'Live trace' })).not.toBeInTheDocument();
    await user.keyboard('t');
    expect(await screen.findByRole('log', { name: 'Live trace' })).toBeInTheDocument();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('log', { name: 'Live trace' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /trace/i })).toBeInTheDocument();
  });

  it('toggles with t only from the atlas tree or toolbar, as every atlas key', async () => {
    const user = userEvent.setup();
    renderHost(undefined, '/atlas', <View onKey={() => undefined} onEscape={() => undefined} />);
    await screen.findByRole('button', { name: /trace/i });
    screen.getByRole('button', { name: 'Selected line' }).focus();
    await user.keyboard('t');
    expect(screen.queryByRole('log', { name: 'Live trace' })).not.toBeInTheDocument();
  });

  it('takes Escape from a focused control of the view, whose own handler does not run', async () => {
    const user = userEvent.setup();
    const onEscape = vi.fn();
    renderHost(undefined, '/atlas', <View onKey={() => undefined} onEscape={onEscape} />);
    await user.click(await screen.findByRole('button', { name: /trace/i }));
    await screen.findByRole('log', { name: 'Live trace' });
    screen.getByRole('button', { name: 'Selected line' }).focus();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('log', { name: 'Live trace' })).not.toBeInTheDocument();
    expect(onEscape).not.toHaveBeenCalled();
  });

  it('is not a dialog, so a route change from inside it focuses the new view (spec 7)', async () => {
    const user = userEvent.setup();
    renderHost();
    await user.click(await screen.findByRole('button', { name: /trace/i }));
    await screen.findByRole('log', { name: 'Live trace' });
    const panel = document.querySelector('[data-trace-panel]');
    expect(panel).not.toBeNull();
    // The e2e journeys find the drawer by this marker: it names one element.
    expect(document.querySelectorAll('[data-trace-drawer]')).toHaveLength(1);
    expect(panel?.closest('[role="dialog"]')).toBeNull();
    expect(panel?.querySelector('[role="dialog"]')).toBeNull();
    expect(panel).toContainElement(document.activeElement as HTMLElement);
  });

  it('leaves the view keys working while open: it is docked, not a dialog', async () => {
    const user = userEvent.setup();
    const onKey = vi.fn();
    const onEscape = vi.fn();
    renderHost(undefined, '/atlas', <View onKey={onKey} onEscape={onEscape} />);
    await user.click(await screen.findByRole('button', { name: /trace/i }));
    expect(await screen.findByRole('log', { name: 'Live trace' })).toBeInTheDocument();
    expect(screen.getByText('no overlay')).toBeInTheDocument();
    await user.keyboard('l');
    expect(onKey).toHaveBeenCalledTimes(1);
  });

  it('takes Escape before the view behind it, with focus anywhere', async () => {
    const user = userEvent.setup();
    const onEscape = vi.fn();
    renderHost(undefined, '/atlas', <View onKey={() => undefined} onEscape={onEscape} />);
    await user.click(await screen.findByRole('button', { name: /trace/i }));
    await screen.findByRole('log', { name: 'Live trace' });
    (document.activeElement as HTMLElement | null)?.blur();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('log', { name: 'Live trace' })).not.toBeInTheDocument();
    expect(onEscape).not.toHaveBeenCalled();
    await user.keyboard('{Escape}');
    expect(onEscape).toHaveBeenCalledTimes(1);
  });

  it('leaves Escape to a dialog open above it', async () => {
    const user = userEvent.setup();
    renderHost(undefined, '/atlas', <View onKey={() => undefined} onEscape={() => undefined} />);
    await user.click(await screen.findByRole('button', { name: /trace/i }));
    await screen.findByRole('log', { name: 'Live trace' });
    (document.activeElement as HTMLElement | null)?.blur();
    await user.keyboard('d');
    expect(await screen.findByRole('dialog', { name: 'A view dialog' })).toBeInTheDocument();
    await user.keyboard('{Escape}');
    expect(screen.getByRole('log', { name: 'Live trace' })).toBeInTheDocument();
  });

  it('focuses a step’s places on the open atlas when the step is clicked', async () => {
    const heard: AtlasSignal[] = [];
    const unsubscribe = subscribeAtlas((signal) => {
      heard.push(signal);
    });
    try {
      const user = userEvent.setup();
      renderHost(readSource(), '/atlas', <Where />);
      await user.click(await screen.findByRole('button', { name: /trace/i }));
      const log = await screen.findByRole('log', { name: 'Live trace' });
      await user.click(await within(log).findByRole('button', { name: /handbook/ }));
      expect(heard).toEqual([{ type: 'focus', places: [{ vault: 'org', note: 'handbook.md' }] }]);
      expect(screen.getByTestId('where')).toHaveTextContent('/atlas');
    } finally {
      unsubscribe();
    }
  });

  it('opens the atlas from another view, then focuses the step once it listens', async () => {
    const user = userEvent.setup();
    renderHost(readSource(), '/search', <Where />);
    await user.click(await screen.findByRole('button', { name: /trace/i }));
    const log = await screen.findByRole('log', { name: 'Live trace' });
    await user.click(await within(log).findByRole('button', { name: /handbook/ }));
    expect(screen.getByTestId('where')).toHaveTextContent('/atlas');
    // The atlas replaces this entry when it names the note: one click, one entry.
    expect(screen.getByTestId('opened-for-step')).toHaveTextContent('yes');
    // The atlas loads lazily: it starts listening a little later.
    const heard: AtlasSignal[] = [];
    const unsubscribe = subscribeAtlas((signal) => {
      heard.push(signal);
    });
    try {
      await waitFor(() => {
        expect(heard).toEqual([{ type: 'focus', places: [{ vault: 'org', note: 'handbook.md' }] }]);
      });
    } finally {
      unsubscribe();
    }
  });

  it('neither follows nor replays onto the atlas a lookup loaded from history', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const published: Array<{ event: LiveEvent; replayed: boolean }> = [];
    const unsubscribe = subscribeLiveEvents((event, meta) => {
      published.push({ event, replayed: meta.replayed });
    });
    try {
      const agentCall = finishedCall({
        seq: 2,
        t: '2026-12-21T10:00:00Z',
        session: 'sess-agent',
        tool: 'search',
        args_summary: 'agent',
      });
      // The viewer's own search, older than the agent's call.
      const ownCall = finishedCall({
        seq: 1,
        t: '2026-12-21T09:59:59Z',
        session: 'sess-me',
        tool: 'search',
        via: 'ui',
        chain: OWN,
        args_summary: 'mine',
      });
      // A lookup of an earlier page load, newest in the history: nothing asked in this tab.
      const lookup = finishedCall({
        seq: 3,
        t: '2026-12-21T10:00:05Z',
        session: 'sess-me',
        tool: 'links',
        via: 'ui',
        chain: OWN,
        args_summary: 'lookup',
        subject: { kind: 'note', vault: 'org', note: 'handbook.md', line_id: 'l1' },
      });
      // As the server does: the viewer's own calls come only once asked for, when the
      // stream starts again with "Show my own calls" on.
      let starts = 0;
      const source: LiveSource = {
        start(handlers) {
          starts += 1;
          if (starts > 1) handlers.onEvent(ownCall);
          handlers.onEvent(agentCall);
          if (starts > 1) handlers.onEvent(lookup);
          handlers.onOpen();
        },
      };
      const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
      renderHost(source);
      await user.click(await screen.findByRole('button', { name: /trace/i }));
      await user.click(await screen.findByRole('checkbox', { name: 'Show my own calls' }));
      const log = await screen.findByRole('log', { name: 'Live trace' });
      const listed = () =>
        within(log)
          .getAllByRole('listitem')
          .map((li) => li.textContent);
      // Following: the agent's session, not the newer lookup's.
      await waitFor(() => {
        expect(listed()).toEqual([expect.stringContaining('agent')]);
      });
      // The viewer's session replays its own search, but not the lookup.
      await user.selectOptions(screen.getByRole('combobox', { name: 'Session' }), 'sess-me');
      expect(listed()).toEqual([
        expect.stringContaining('mine'),
        expect.stringContaining('lookup'),
      ]);
      await user.click(screen.getByRole('button', { name: 'Replay this session' }));
      act(() => {
        vi.advanceTimersByTime(2000);
      });
      expect(published.filter((p) => p.replayed).map((p) => p.event)).toEqual([ownCall]);
    } finally {
      unsubscribe();
      vi.useRealTimers();
    }
  });

  it('never follows a lookup’s session: not as it arrives, on resume or following again', async () => {
    let handlers: Parameters<LiveSource['start']>[0] | null = null;
    const source: LiveSource = {
      start(next) {
        handlers = next;
        next.onOpen();
      },
    };
    const user = userEvent.setup();
    renderHost(source);
    await user.click(await screen.findByRole('button', { name: /trace/i }));
    await user.click(await screen.findByRole('checkbox', { name: 'Show my own calls' }));
    const lookup = (seq: number) =>
      finishedCall({
        seq,
        session: 'sess-me',
        tool: 'links',
        via: 'ui',
        chain: OWN,
        args_summary: 'lookup',
        subject: { kind: 'note', vault: 'org', note: 'handbook.md', line_id: 'l1' },
      });
    act(() => {
      handlers?.onEvent(
        finishedCall({ seq: 1, session: 'sess-agent', tool: 'search', args_summary: 'agent' }),
      );
      handlers?.onEvent(lookup(2));
    });
    const log = screen.getByRole('log', { name: 'Live trace' });
    const listed = () =>
      within(log)
        .getAllByRole('listitem')
        .map((li) => li.textContent);
    expect(listed()).toEqual([expect.stringContaining('agent')]);
    await user.click(screen.getByRole('button', { name: 'Pause the live trace' }));
    act(() => {
      handlers?.onEvent(lookup(3));
    });
    await user.click(screen.getByRole('button', { name: 'Resume the live trace' }));
    expect(listed()).toEqual([expect.stringContaining('agent')]);
    const chooser = screen.getByRole('combobox', { name: 'Session' });
    await user.selectOptions(chooser, 'sess-me');
    expect(listed()).toEqual([
      expect.stringContaining('lookup'),
      expect.stringContaining('lookup'),
    ]);
    await user.selectOptions(chooser, '');
    expect(listed()).toEqual([expect.stringContaining('agent')]);
  });

  it('replays the atlas’s evidence lookups in the list without painting them', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const published: Array<{ event: LiveEvent; replayed: boolean }> = [];
    const unsubscribe = subscribeLiveEvents((event, meta) => {
      published.push({ event, replayed: meta.replayed });
    });
    try {
      const agentCall = finishedCall({ seq: 2, tool: 'search', args_summary: 'agent' });
      // In the same session, so the replay plays it.
      const lookup = finishedCall({
        seq: 3,
        tool: 'links',
        via: 'ui',
        chain: OWN,
        args_summary: 'lookup',
        subject: { kind: 'note', vault: 'org', note: 'handbook.md', line_id: 'l1' },
      });
      let handlers: Parameters<LiveSource['start']>[0] | null = null;
      const source: LiveSource = {
        start(next) {
          handlers = next;
          next.onOpen();
        },
      };
      const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
      renderHost(source);
      await user.click(await screen.findByRole('button', { name: /trace/i }));
      await user.click(await screen.findByRole('checkbox', { name: 'Show my own calls' }));
      act(() => {
        handlers?.onEvent(agentCall);
        handlers?.onEvent(lookup);
      });
      const log = screen.getByRole('log', { name: 'Live trace' });
      expect(within(log).getAllByRole('listitem')).toHaveLength(2);
      await user.click(screen.getByRole('button', { name: 'Replay this session' }));
      act(() => {
        vi.advanceTimersByTime(2000);
      });
      expect(
        within(screen.getByRole('log', { name: 'Live trace' })).getAllByRole('listitem'),
      ).toHaveLength(2);
      expect(published.filter((p) => p.replayed).map((p) => p.event)).toEqual([agentCall]);
    } finally {
      unsubscribe();
      vi.useRealTimers();
    }
  });

  it('keeps the drawer on the agent’s session, and paints nothing, for the atlas’s evidence lookups', async () => {
    const published: LiveEvent[] = [];
    const unsubscribe = subscribeLiveEvents((event) => {
      published.push(event);
    });
    try {
      let handlers: Parameters<LiveSource['start']>[0] | null = null;
      const source: LiveSource = {
        start(next) {
          handlers = next;
          next.onOpen();
        },
      };
      const user = userEvent.setup();
      renderHost(source);
      await user.click(await screen.findByRole('button', { name: /trace/i }));
      await user.click(await screen.findByRole('checkbox', { name: 'Show my own calls' }));
      const agentCall = finishedCall({
        seq: 2,
        tool: 'search',
        args_summary: 'agent',
        session: 'sess-agent',
      });
      const lookup = finishedCall({
        seq: 3,
        tool: 'links',
        via: 'ui',
        chain: OWN,
        session: 'sess-ui',
        args_summary: 'lookup',
        subject: { kind: 'note', vault: 'org', note: 'handbook.md', line_id: 'l1' },
      });
      act(() => {
        handlers?.onEvent(agentCall);
        handlers?.onEvent(lookup);
      });
      // The drawer stays on the agent's session; the lookup paints nothing.
      const log = screen.getByRole('log', { name: 'Live trace' });
      expect(
        within(log)
          .getAllByRole('listitem')
          .map((li) => li.textContent),
      ).toEqual([expect.stringContaining('agent')]);
      expect(published).toEqual([agentCall]);
    } finally {
      unsubscribe();
    }
  });

  it('hands the atlas its live calls: not the history, nor hidden calls of the viewer', async () => {
    const published: LiveEvent[] = [];
    const unsubscribe = subscribeLiveEvents((event) => {
      published.push(event);
    });
    try {
      const history = finishedCall({ seq: 1, tool: 'search', args_summary: 'history' });
      const live = finishedCall({ seq: 2, tool: 'read', args_summary: 'live call' });
      const own = finishedCall({
        seq: 3,
        tool: 'search',
        args_summary: 'mine',
        via: 'ui',
        chain: OWN,
      });
      const source: LiveSource = {
        start(handlers) {
          handlers.onEvent(history);
          handlers.onOpen();
          handlers.onEvent(live);
          handlers.onEvent(own);
          // A retry loads the same history again; nothing is handed over twice.
          handlers.onEvent(live);
        },
      };
      renderHost(source);
      await screen.findByRole('button', { name: /trace/i });
      await waitFor(() => {
        expect(published).toEqual([live]);
      });
    } finally {
      unsubscribe();
    }
  });

  describe('the session chosen in the drawer', () => {
    // The steps below are of 2026-12-21: "today", so their options show no date.
    beforeEach(() => {
      vi.useFakeTimers({ now: new Date('2026-12-21T12:00:00Z'), toFake: ['Date'] });
    });
    afterEach(() => {
      vi.useRealTimers();
    });

    const ada = (seq: number, t: string) =>
      finishedCall({
        seq,
        t,
        session: 'sess-ada',
        tool: 'search',
        args_summary: `ada ${String(seq)}`,
      });
    const bo = (seq: number, t: string) =>
      finishedCall({
        seq,
        t,
        session: 'sess-bo',
        tool: 'read',
        args_summary: `bo ${String(seq)}`,
        chain: ['person:bo', 'agent:claude-bo'],
        client: 'claude-bo',
      });

    /** A source whose calls the test sends after it opened, and its reset. */
    function liveSource() {
      let handlers: Parameters<LiveSource['start']>[0] | null = null;
      const source: LiveSource = {
        start(next) {
          handlers = next;
          next.onEvent(ada(1, '2026-12-21T10:00:00Z'));
          next.onEvent(bo(2, '2026-12-21T10:00:01Z'));
          next.onOpen();
        },
      };
      const send = (event: LiveEvent) => {
        act(() => {
          handlers?.onEvent(event);
        });
      };
      const sendMany = (list: readonly LiveEvent[]) => {
        act(() => {
          for (const event of list) handlers?.onEvent(event);
        });
      };
      const reset = () => {
        act(() => {
          handlers?.onReset();
        });
      };
      return { source, send, sendMany, reset };
    }

    async function openDrawer(source: LiveSource, user = userEvent.setup()) {
      renderHost(source);
      await user.click(await screen.findByRole('button', { name: /trace/i }));
      const log = await screen.findByRole('log', { name: 'Live trace' });
      const chooser = screen.getByRole('combobox', { name: 'Session' });
      return { user, log, chooser };
    }

    const steps = (log: HTMLElement) =>
      within(log)
        .getAllByRole('listitem')
        .map((item) => item.textContent);

    it('lists the sessions by agent and start, newest first, and follows the latest by default', async () => {
      const { log, chooser } = await openDrawer(liveSource().source);
      expect(chooser).toHaveValue('');
      expect(
        within(chooser)
          .getAllByRole('option')
          .map((o) => o.textContent),
      ).toEqual([
        'Follow the latest',
        expect.stringMatching(/^claude-bo · from \d\d:\d\d:\d\d$/),
        expect.stringMatching(/^cursor-ada · from \d\d:\d\d:\d\d$/),
      ]);
      // Following, the drawer shows the latest call's session.
      expect(steps(log)).toEqual([expect.stringContaining('bo 2')]);
    });

    it('shows only the chosen session, and Follow the latest lets it go', async () => {
      const { source, send } = liveSource();
      const { user, log, chooser } = await openDrawer(source);
      await user.selectOptions(chooser, 'sess-ada');
      expect(steps(log)).toEqual([expect.stringContaining('ada 1')]);
      send(bo(3, '2026-12-21T10:00:02Z'));
      // Another session's call does not take the drawer from the chosen one.
      expect(chooser).toHaveValue('sess-ada');
      expect(steps(log)).toEqual([expect.stringContaining('ada 1')]);
      await user.selectOptions(chooser, '');
      expect(steps(log)).toEqual([
        expect.stringContaining('bo 2'),
        expect.stringContaining('bo 3'),
      ]);
    });

    it('paints on the atlas only the chosen session’s calls, and every call while following', async () => {
      const published: LiveEvent[] = [];
      const unsubscribe = subscribeLiveEvents((event) => {
        published.push(event);
      });
      try {
        const { source, send } = liveSource();
        const { user, chooser } = await openDrawer(source);
        await user.selectOptions(chooser, 'sess-ada');
        const adaCall = ada(3, '2026-12-21T10:00:02Z');
        const boCall = bo(4, '2026-12-21T10:00:03Z');
        send(adaCall);
        send(boCall);
        expect(published).toEqual([adaCall]);
        await user.selectOptions(chooser, '');
        const boNext = bo(5, '2026-12-21T10:00:04Z');
        const adaNext = ada(6, '2026-12-21T10:00:05Z');
        send(boNext);
        send(adaNext);
        expect(published).toEqual([adaCall, boNext, adaNext]);
      } finally {
        unsubscribe();
      }
    });

    it('follows the latest again when the trace starts over', async () => {
      const published: LiveEvent[] = [];
      const unsubscribe = subscribeLiveEvents((event) => {
        published.push(event);
      });
      try {
        const { source, send, reset } = liveSource();
        const { user, chooser } = await openDrawer(source);
        await user.selectOptions(chooser, 'sess-ada');
        reset();
        const boCall = bo(1, '2026-12-21T11:00:00Z');
        send(boCall);
        expect(published).toEqual([boCall]);
        const log = screen.getByRole('log', { name: 'Live trace' });
        expect(steps(log)).toEqual([expect.stringContaining('bo 1')]);
        expect(screen.getByRole('combobox', { name: 'Session' })).toHaveDisplayValue(
          'Follow the latest',
        );
      } finally {
        unsubscribe();
      }
    });

    it('ends a replay when another session is chosen', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true });
      const published: LiveEvent[] = [];
      const unsubscribe = subscribeLiveEvents((event) => {
        published.push(event);
      });
      try {
        const { source, send } = liveSource();
        const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
        const { chooser } = await openDrawer(source, user);
        for (let seq = 3; seq <= 6; seq += 1) send(bo(seq, `2026-12-21T10:00:0${String(seq)}Z`));
        await user.click(screen.getByRole('button', { name: 'Replay this session' }));
        expect(screen.getByRole('button', { name: 'Stop replay' })).toBeInTheDocument();
        await user.selectOptions(chooser, 'sess-ada');
        expect(screen.getByRole('button', { name: 'Replay this session' })).toBeInTheDocument();
        const after = published.length;
        act(() => {
          vi.advanceTimersByTime(3000);
        });
        expect(published).toHaveLength(after);
      } finally {
        unsubscribe();
        vi.useRealTimers();
      }
    });

    it('starts the waiting count over when another session is chosen while paused', async () => {
      const { source, send } = liveSource();
      const { user, chooser } = await openDrawer(source);
      await user.selectOptions(chooser, 'sess-ada');
      await user.click(screen.getByRole('button', { name: 'Pause the live trace' }));
      send(ada(3, '2026-12-21T10:00:02Z'));
      send(ada(4, '2026-12-21T10:00:03Z'));
      expect(screen.getByText(/2 waiting/)).toBeInTheDocument();
      await user.selectOptions(chooser, 'sess-bo');
      expect(screen.queryByText(/waiting/)).not.toBeInTheDocument();
      send(ada(5, '2026-12-21T10:00:04Z'));
      send(bo(6, '2026-12-21T10:00:05Z'));
      expect(screen.getByText(/1 waiting/)).toBeInTheDocument();
    });

    it('says on the handle which session it holds once closed', async () => {
      const { source } = liveSource();
      const { user, chooser } = await openDrawer(source);
      await user.selectOptions(chooser, 'sess-ada');
      await user.click(screen.getByRole('button', { name: 'Close' }));
      const handle = screen.getByRole('button', { name: /trace/i });
      expect(handle).toHaveTextContent('cursor-ada session');
      await user.click(handle);
      await user.selectOptions(screen.getByRole('combobox', { name: 'Session' }), '');
      await user.click(screen.getByRole('button', { name: 'Close' }));
      expect(screen.getByRole('button', { name: /trace/i })).not.toHaveTextContent(/session/);
    });

    it('counts as waiting, while paused, only the chosen session’s calls, and announces only them', async () => {
      const { source, send } = liveSource();
      const { user, chooser } = await openDrawer(source);
      await user.selectOptions(chooser, 'sess-ada');
      await user.click(screen.getByRole('button', { name: 'Pause the live trace' }));
      send(bo(3, '2026-12-21T10:00:02Z'));
      send(bo(4, '2026-12-21T10:00:03Z'));
      expect(screen.queryByText(/waiting/)).not.toBeInTheDocument();
      send(ada(5, '2026-12-21T10:00:04Z'));
      expect(screen.getByText(/1 waiting/)).toBeInTheDocument();
      const polite = document.querySelector('[aria-live="polite"]');
      expect(polite).toHaveTextContent('ada 5');
      expect(polite).not.toHaveTextContent('bo ');
    });

    it('follows the latest again when the chosen session leaves the list', async () => {
      const mine = finishedCall({
        seq: 7,
        t: '2026-12-21T10:00:02Z',
        session: 'sess-me',
        tool: 'search',
        args_summary: 'mine',
        via: 'ui',
        chain: OWN,
        client: 'exograph-ui',
      });
      const source: LiveSource = {
        start(handlers) {
          handlers.onEvent(
            finishedCall({
              seq: 1,
              t: '2026-12-21T10:00:00Z',
              session: 'sess-ada',
              tool: 'search',
              args_summary: 'ada 1',
            }),
          );
          handlers.onEvent(mine);
          handlers.onOpen();
        },
      };
      const { user, chooser } = await openDrawer(source);
      await user.click(screen.getByRole('checkbox', { name: 'Show my own calls' }));
      await user.selectOptions(chooser, 'sess-me');
      expect(steps(screen.getByRole('log', { name: 'Live trace' }))).toEqual([
        expect.stringContaining('mine'),
      ]);
      await user.click(screen.getByRole('button', { name: 'Replay this session' }));
      expect(screen.getByText('Replaying')).toBeInTheDocument();
      // Hiding own calls takes sess-me out of the list: the drawer follows the latest,
      // and the replay of sess-me ends.
      await user.click(screen.getByRole('checkbox', { name: 'Show my own calls' }));
      expect(screen.queryByText('Replaying')).not.toBeInTheDocument();
      await waitFor(() => {
        expect(screen.getByRole('combobox', { name: 'Session' })).toHaveDisplayValue(
          'Follow the latest',
        );
      });
      expect(steps(screen.getByRole('log', { name: 'Live trace' }))).toEqual([
        expect.stringContaining('ada 1'),
      ]);
    });

    it('keeps a chosen quiet session through a busy one, and each option as it was', async () => {
      const { source, sendMany } = liveSource();
      const { user, log, chooser } = await openDrawer(source);
      await user.selectOptions(chooser, 'sess-ada');
      const options = () => [...chooser.querySelectorAll('option')].map((o) => o.textContent);
      const before = options();
      expect(before).toEqual([
        'Follow the latest',
        expect.stringMatching(/^claude-bo · from /),
        expect.stringMatching(/^cursor-ada · from /),
      ]);
      // The trace keeps 1,000 calls: bo's own first step goes, ada's only one stays.
      const busy = Array.from({ length: 1000 }, (_, i) =>
        bo(10 + i, new Date(Date.UTC(2026, 11, 21, 10, 1, 0, i)).toISOString()),
      );
      sendMany(busy);
      expect(chooser).toHaveValue('sess-ada');
      expect(log.querySelectorAll('li')).toHaveLength(1);
      expect(log).toHaveTextContent('ada 1');
      // Both options still name the start they were listed with.
      expect(options()).toEqual(before);
    });

    it('keeps the list in place while paused when the choice is let go', async () => {
      const { source } = liveSource();
      const { user, log, chooser } = await openDrawer(source);
      await user.selectOptions(chooser, 'sess-ada');
      await user.click(screen.getByRole('button', { name: 'Pause the live trace' }));
      await user.selectOptions(chooser, '');
      expect(steps(log)).toEqual([expect.stringContaining('ada 1')]);
      await user.click(screen.getByRole('button', { name: 'Resume the live trace' }));
      expect(steps(screen.getByRole('log', { name: 'Live trace' }))).toEqual([
        expect.stringContaining('bo 2'),
      ]);
    });

    it('tells sessions apart that would read the same', async () => {
      const at = '2026-12-21T10:00:00Z';
      const source: LiveSource = {
        start(handlers) {
          handlers.onEvent(finishedCall({ seq: 1, t: at, session: 'run-aaaa', tool: 'search' }));
          handlers.onEvent(finishedCall({ seq: 2, t: at, session: 'run-bbbb', tool: 'search' }));
          handlers.onOpen();
        },
      };
      const { chooser } = await openDrawer(source);
      const options = [...chooser.querySelectorAll('option')].map((o) => o.textContent);
      expect(options).toHaveLength(3);
      expect(new Set(options).size).toBe(3);
      expect(options.slice(1).sort()).toEqual([
        expect.stringMatching(/ · …aaaa$/),
        expect.stringMatching(/ · …bbbb$/),
      ]);
    });

    it('dates a session that started on another day', async () => {
      const source: LiveSource = {
        start(handlers) {
          handlers.onEvent(
            finishedCall({ seq: 1, t: '2026-12-20T10:00:00Z', session: 'old', tool: 'search' }),
          );
          handlers.onOpen();
        },
      };
      const { chooser } = await openDrawer(source);
      expect([...chooser.querySelectorAll('option')].map((o) => o.textContent)).toEqual([
        'Follow the latest',
        'cursor-ada · from 2026-12-20 10:00:00',
      ]);
    });

    it('keeps focus on the chooser when the trace starts over', async () => {
      const { source, reset } = liveSource();
      const { user, chooser } = await openDrawer(source);
      await user.selectOptions(chooser, 'sess-ada');
      chooser.focus();
      reset();
      const now = screen.getByRole('combobox', { name: 'Session' });
      expect(now).toHaveFocus();
      expect([...now.querySelectorAll('option')].map((o) => o.textContent)).toEqual([
        'Follow the latest',
      ]);
    });

    it('ends a replay when the trace starts over', async () => {
      const { source, send, reset } = liveSource();
      const { user } = await openDrawer(source);
      for (let seq = 3; seq <= 6; seq += 1) send(bo(seq, `2026-12-21T10:00:0${String(seq)}Z`));
      await user.click(screen.getByRole('button', { name: 'Replay this session' }));
      expect(screen.getByText('Replaying')).toBeInTheDocument();
      reset();
      expect(screen.queryByText('Replaying')).not.toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'Replay this session' })).toBeInTheDocument();
    });
  });

  it('redraws replayed steps on the atlas too', async () => {
    const published: LiveEvent[] = [];
    const unsubscribe = subscribeLiveEvents((event) => {
      published.push(event);
    });
    try {
      const user = userEvent.setup();
      renderHost(createFixtureSource({ delayMs: 0, gapMs: 0 }));
      await user.click(await screen.findByRole('button', { name: /trace/i }));
      const log = await screen.findByRole('log', { name: 'Live trace' });
      await waitFor(() => {
        expect(within(log).getAllByRole('listitem')).toHaveLength(FIXTURE_EVENTS.length);
      });
      const before = published.length;
      await user.click(screen.getByRole('button', { name: 'Replay this session' }));
      await waitFor(() => {
        expect(published.length).toBeGreaterThan(before);
      });
      expect(published[before]).toEqual(FIXTURE_EVENTS[0]);
    } finally {
      unsubscribe();
    }
  });

  it('drops the step when the person leaves the atlas before it listened', async () => {
    const user = userEvent.setup();
    renderHost(readSource(), '/search', <Where />);
    await user.click(await screen.findByRole('button', { name: /trace/i }));
    const log = await screen.findByRole('log', { name: 'Live trace' });
    await user.click(await within(log).findByRole('button', { name: /handbook/ }));
    expect(screen.getByTestId('where')).toHaveTextContent('/atlas');
    await user.click(screen.getByRole('button', { name: 'Go to Search' }));
    await user.click(screen.getByRole('button', { name: 'Go to Atlas' }));
    const heard: AtlasSignal[] = [];
    const unsubscribe = subscribeAtlas((signal) => {
      heard.push(signal);
    });
    try {
      await new Promise((resolve) => setTimeout(resolve, 100));
      expect(heard).toEqual([]);
    } finally {
      unsubscribe();
    }
  });

  it('keeps the latest session when older calls belong to another one', async () => {
    const older = finishedCall({
      seq: 1,
      session: 'sess-old',
      tool: 'search',
      args_summary: 'old',
    });
    const newer = finishedCall({
      seq: 2,
      session: 'sess-new',
      tool: 'read',
      args_summary: 'Refund window',
    });
    renderHost(createFixtureSource({ events: [older, newer], delayMs: 0, gapMs: 0 }));
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /trace/i }));
    const log = await screen.findByRole('log', { name: 'Live trace' });
    await waitFor(() => {
      expect(log).toHaveTextContent('Refund window');
    });
    expect(log).not.toHaveTextContent('old');
  });

  it('replays the session without calling the tools again', async () => {
    const user = userEvent.setup();
    renderHost(createFixtureSource({ delayMs: 0, gapMs: 0 }));
    await user.click(await screen.findByRole('button', { name: /trace/i }));
    const log = await screen.findByRole('log', { name: 'Live trace' });
    await waitFor(() => {
      expect(within(log).getAllByRole('listitem')).toHaveLength(FIXTURE_EVENTS.length);
    });
    await user.click(screen.getByRole('button', { name: 'Replay this session' }));
    expect(screen.getByText('Replaying')).toBeInTheDocument();
    await waitFor(
      () => {
        expect(screen.queryByText('Replaying')).not.toBeInTheDocument();
      },
      { timeout: 4000 },
    );
    expect(
      within(screen.getByRole('log', { name: 'Live trace' })).getAllByRole('listitem'),
    ).toHaveLength(FIXTURE_EVENTS.length);
  });

  it('shows the connecting state before the first event', async () => {
    renderHost(createFixtureSource({ events: [], delayMs: 10_000 }));
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /trace/i }));
    expect(screen.getByRole('status')).toHaveTextContent('Connecting to live activity');
  });

  it('returns focus to the handle after the drawer closes', async () => {
    const user = userEvent.setup();
    renderHost();
    const handle = await screen.findByRole('button', { name: /trace/i });
    await user.click(handle);
    await screen.findByRole('log', { name: 'Live trace' });
    await user.click(screen.getByRole('button', { name: 'Close' }));
    expect(screen.getByRole('button', { name: /trace/i })).toHaveFocus();
  });

  it('does not toggle with t away from the atlas', async () => {
    const user = userEvent.setup();
    renderHost(
      createFixtureSource({ delayMs: 0, gapMs: 0 }),
      '/search',
      <View onKey={() => undefined} onEscape={() => undefined} />,
    );
    await screen.findByRole('button', { name: /trace/i });
    screen.getByRole('button', { name: 'Vault tree' }).focus();
    await user.keyboard('t');
    expect(screen.queryByRole('log', { name: 'Live trace' })).not.toBeInTheDocument();
  });

  it('shows the drawer once the activity routes are served', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => new Promise(() => undefined)),
    );
    renderHost(null);
    expect(await screen.findByRole('button', { name: /trace/i })).toBeInTheDocument();
  });

  it('keeps the paused session when another session arrives', async () => {
    const source = createFixtureSource({
      events: [finishedCall({ seq: 1, session: 'sess-a', tool: 'search', args_summary: 'alpha' })],
      delayMs: 0,
    });
    renderHost(source);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /trace/i }));
    await screen.findByRole('log', { name: 'Live trace' });
    await user.click(screen.getByRole('button', { name: 'Pause the live trace' }));
    source.emit(finishedCall({ seq: 2, session: 'sess-b', tool: 'read', args_summary: 'bravo' }));
    expect(screen.getByRole('log', { name: 'Live trace' })).toHaveTextContent('alpha');
    expect(screen.getByRole('log', { name: 'Live trace' })).not.toHaveTextContent('bravo');
  });

  it('spaces replayed steps 400 ms apart', async () => {
    const user = userEvent.setup();
    renderHost(
      createFixtureSource({
        events: FIXTURE_EVENTS.slice(0, 2),
        delayMs: 0,
        gapMs: 0,
      }),
    );
    await user.click(await screen.findByRole('button', { name: /trace/i }));
    const log = await screen.findByRole('log', { name: 'Live trace' });
    await waitFor(() => {
      expect(within(log).getAllByRole('listitem')).toHaveLength(2);
    });
    await user.click(screen.getByRole('button', { name: 'Replay this session' }));
    expect(
      within(screen.getByRole('log', { name: 'Live trace' })).getAllByRole('listitem'),
    ).toHaveLength(1);
    const started = performance.now();
    await waitFor(() => {
      expect(
        within(screen.getByRole('log', { name: 'Live trace' })).getAllByRole('listitem'),
      ).toHaveLength(2);
    });
    expect(performance.now() - started).toBeGreaterThanOrEqual(350);
  });

  it('does not announce or count a hidden UI call', async () => {
    const source = createFixtureSource({ events: [], delayMs: 10_000 });
    renderHost(source);
    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /trace/i }));
    await user.click(screen.getByRole('button', { name: 'Pause the live trace' }));
    source.emit(
      finishedCall({
        seq: 3,
        tool: 'search',
        via: 'ui',
        chain: OWN,
        args_summary: 'secret',
      }),
    );
    expect(screen.queryByText(/waiting/)).not.toBeInTheDocument();
    expect(screen.queryByText(/secret/)).not.toBeInTheDocument();
  });
});
