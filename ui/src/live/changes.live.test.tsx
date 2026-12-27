// What of the live stream tells the views to read again (changes.ts): a write that
// lands while the page is open, whatever the drawer lists, and a stream that may have
// missed one. Not the history but for its last seconds, a read, or a write that was
// refused.

import { act, render } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { SessionContext } from '../app/session-context';
import { KeyboardContext } from '../keyboard/context';
import { fakeClient, SESSION } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';
import {
  LOOK_READING_MS,
  WRITE_READINGS_MS,
  WRITE_SETTLE_MS,
  subscribeMemoryReadings,
} from './changes';
import { finishedCall } from './fixture';
import { LiveHost } from './LiveHost';
import type { LiveEvent, LiveSource, StreamHandlers } from './types';

const KEYBOARD = {
  characterKeys: true,
  setCharacterKeys: () => undefined,
  overlayOpen: false,
  openKeyboardMap: () => undefined,
  registerOverlay: () => () => undefined,
};

/** A stream the test drives by hand. */
function handSource() {
  let handlers: StreamHandlers | null = null;
  const source: LiveSource = {
    start(next) {
      handlers = next;
    },
  };
  const tell = (use: (handlers: StreamHandlers) => void) => {
    act(() => {
      if (!handlers) throw new Error('the stream was not started');
      use(handlers);
    });
  };
  return {
    source,
    open: () => {
      tell((h) => {
        h.onOpen();
      });
    },
    event: (event: LiveEvent) => {
      tell((h) => {
        h.onEvent(event);
      });
    },
    gap: () => {
      tell((h) => {
        h.onGap();
      });
    },
    reset: () => {
      tell((h) => {
        h.onReset();
      });
    },
    lost: () => {
      tell((h) => {
        h.onLost();
      });
    },
  };
}

let seq = 0;
function write(partial: Partial<LiveEvent> = {}): LiveEvent {
  seq += 1;
  return finishedCall({
    seq,
    tool: 'note_append',
    counts: { lines: 1 },
    write: { vault: 'person/alice', note: 'kestrel.md', line_ids: [`a1b2c3d4e5f${String(seq)}`] },
    ...partial,
  });
}

let readings = 0;
let stop: (() => void) | undefined;
let clock = Date.UTC(2027, 5, 3);

function renderHost(source: LiveSource) {
  render(
    <ThemeProvider>
      <SessionContext.Provider
        value={{
          api: fakeClient(),
          state: { status: 'ready', session: SESSION },
          signIn: vi.fn(),
          signOut: vi.fn(),
          retry: vi.fn(),
        }}
      >
        <MemoryRouter initialEntries={['/search']}>
          <KeyboardContext.Provider value={KEYBOARD}>
            <LiveHost source={source} />
          </KeyboardContext.Provider>
        </MemoryRouter>
      </SessionContext.Provider>
    </ThemeProvider>,
  );
}

/** Lets the readings of the next `ms` happen, and says how many there were. */
function readingsWithin(ms: number): number {
  const before = readings;
  act(() => {
    vi.advanceTimersByTime(ms);
  });
  return readings - before;
}

beforeEach(() => {
  vi.useFakeTimers();
  clock += 3_600_000;
  vi.setSystemTime(clock);
  readings = 0;
  stop = subscribeMemoryReadings(() => {
    readings += 1;
  });
});

afterEach(() => {
  stop?.();
  vi.useRealTimers();
});

describe('what of the live stream makes the views read again', () => {
  it('reads again after a write that lands while the page is open', () => {
    const stream = handSource();
    renderHost(stream.source);
    stream.open();
    expect(readingsWithin(60_000)).toBe(0);
    stream.event(write());
    expect(readingsWithin(60_000)).toBe(WRITE_READINGS_MS.length);
  });

  it('does not for the history loaded before the stream opened', () => {
    const stream = handSource();
    renderHost(stream.source);
    stream.event(write({ t: new Date(clock - WRITE_SETTLE_MS - 1).toISOString() }));
    stream.event(write({ t: 'no date' }));
    stream.open();
    expect(readingsWithin(60_000)).toBe(0);
  });

  it('does for a write in that history too recent for the index to have shown it', () => {
    const stream = handSource();
    renderHost(stream.source);
    // The page was opened five seconds after an assistant wrote.
    stream.event(write({ t: new Date(clock - 5000).toISOString() }));
    stream.open();
    expect(readingsWithin(60_000)).toBe(WRITE_READINGS_MS.length);
  });

  it('does not for a recent read or refused write in that history', () => {
    const stream = handSource();
    renderHost(stream.source);
    seq += 2;
    stream.event(finishedCall({ seq: seq - 1, tool: 'read', args_summary: 'kestrel.md' }));
    stream.event(write({ ok: false, error: { code: 'stale_checksum' } }));
    stream.open();
    expect(readingsWithin(60_000)).toBe(0);
  });

  it('does not for a read, a search, or a write that was refused', () => {
    const stream = handSource();
    renderHost(stream.source);
    stream.open();
    seq += 3;
    stream.event(finishedCall({ seq: seq - 2, tool: 'read', args_summary: 'kestrel.md' }));
    stream.event(finishedCall({ seq: seq - 1, tool: 'search', counts: { hits: 2 } }));
    stream.event(
      finishedCall({ seq, tool: 'note_append', ok: false, error: { code: 'stale_checksum' } }),
    );
    expect(readingsWithin(60_000)).toBe(0);
  });

  it('does for a write whose place the viewer is not shown', () => {
    const stream = handSource();
    renderHost(stream.source);
    stream.open();
    seq += 1;
    stream.event(finishedCall({ seq, tool: 'note_append', counts: { lines: 1 } }));
    expect(readingsWithin(60_000)).toBe(WRITE_READINGS_MS.length);
  });

  it('does for the viewer’s own write from another tab, when the stream carries it', () => {
    const stream = handSource();
    renderHost(stream.source);
    stream.open();
    stream.event(write({ via: 'ui', chain: ['person:alice'], transport: 'http' }));
    expect(readingsWithin(60_000)).toBe(WRITE_READINGS_MS.length);
  });

  it('reads the same write once, however often the stream sends it', () => {
    const stream = handSource();
    renderHost(stream.source);
    stream.open();
    const event = write();
    stream.event(event);
    expect(readingsWithin(60_000)).toBe(WRITE_READINGS_MS.length);
    stream.event(event);
    expect(readingsWithin(60_000)).toBe(0);
  });

  it('looks again when events were pruned unread, and when the file was made anew', () => {
    const stream = handSource();
    renderHost(stream.source);
    stream.open();
    stream.gap();
    expect(readingsWithin(LOOK_READING_MS)).toBe(1);
    expect(readingsWithin(60_000)).toBe(0);
    stream.reset();
    expect(readingsWithin(60_000)).toBe(1);
  });

  it('does not look again for a stream that opens twice at the start', () => {
    const stream = handSource();
    renderHost(stream.source);
    // The live source opens once after the history and once with the stream.
    stream.open();
    stream.open();
    expect(readingsWithin(60_000)).toBe(0);
  });

  it('looks again when a lost stream opens again', () => {
    const stream = handSource();
    renderHost(stream.source);
    stream.open();
    stream.lost();
    expect(readingsWithin(60_000)).toBe(0);
    stream.open();
    expect(readingsWithin(60_000)).toBe(1);
  });
});
