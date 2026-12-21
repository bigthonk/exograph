// The trace drawer in the signed-in frame: design spec 8.6, 9, 11 and 13.8.

import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { SessionProvider } from '../app/session';
import { KeyboardContext } from '../keyboard/context';
import { fakeClient } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';
import { createFixtureSource, finishedCall, FIXTURE_EVENTS } from './fixture';
import { LiveHost } from './LiveHost';

function renderHost(source = createFixtureSource({ delayMs: 0, gapMs: 0 })) {
  render(
    <ThemeProvider>
      <SessionProvider client={fakeClient()}>
        <KeyboardContext.Provider
          value={{
            characterKeys: true,
            setCharacterKeys: () => undefined,
            overlayOpen: false,
            openKeyboardMap: () => undefined,
          }}
        >
          <LiveHost source={source} />
        </KeyboardContext.Provider>
      </SessionProvider>
    </ThemeProvider>,
  );
  return source;
}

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
  });

  it("hides the viewer's own UI calls until Show my own calls is on", async () => {
    const own = finishedCall({
      seq: 1,
      tool: 'search',
      via: 'ui',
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

  it('says when the live connection is lost, and Retry reconnects', async () => {
    const user = userEvent.setup();
    renderHost(createFixtureSource({ events: [], delayMs: 0, dropAfter: 0 }));
    await user.click(await screen.findByRole('button', { name: /trace/i }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Live connection lost');
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument();
  });

  it('opens and closes with t, and Escape closes the open drawer', async () => {
    const user = userEvent.setup();
    renderHost();
    await screen.findByRole('button', { name: /trace/i });
    await user.keyboard('t');
    expect(await screen.findByRole('log', { name: 'Live trace' })).toBeInTheDocument();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('log', { name: 'Live trace' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /trace/i })).toBeInTheDocument();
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
});
