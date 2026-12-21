// A fixture stream of live calls, used until GET /api/events is on main. The events
// match the trace drawer wireframe (design spec 13.8): an agent searches, reads, walks
// links and writes, over stdio and HTTP.

import type { LiveEvent, LiveSource, StreamHandlers } from './types';

export const FIXTURE_SESSION = 'sess-cursor-ada';

const T0 = '2026-12-21T14:02:11.000Z';

function at(seconds: number, ms = 0): string {
  const base = Date.parse(T0) + seconds * 1000 + ms;
  return new Date(base).toISOString();
}

/** The wireframe session, plus one HTTP call so both transports appear. */
export const FIXTURE_EVENTS: readonly LiveEvent[] = [
  {
    seq: 1,
    t: at(0),
    session: FIXTURE_SESSION,
    tool: 'search',
    ok: true,
    ms: 18,
    transport: 'stdio',
    chain: ['person:ada', 'agent:cursor-ada'],
    client: 'cursor-ada',
    args_summary: 'refund',
    counts: { hits: 4 },
    touched: [
      { kind: 'note', vault: 'team/platform', note: 'notes/refund-window.md', rank: 1 },
      { kind: 'note', vault: 'team/platform', note: 'notes/payments-platform.md', rank: 2 },
    ],
  },
  {
    seq: 2,
    t: at(1),
    session: FIXTURE_SESSION,
    tool: 'read',
    ok: true,
    ms: 9,
    transport: 'stdio',
    chain: ['person:ada', 'agent:cursor-ada'],
    client: 'cursor-ada',
    args_summary: 'Refund window',
    counts: { lines: 7 },
    subject: { kind: 'note', vault: 'team/platform', note: 'notes/refund-window.md' },
    touched: [{ kind: 'note', vault: 'team/platform', note: 'notes/refund-window.md' }],
  },
  {
    seq: 3,
    t: at(1, 400),
    session: FIXTURE_SESSION,
    tool: 'links',
    ok: true,
    ms: 11,
    transport: 'stdio',
    chain: ['person:ada', 'agent:cursor-ada'],
    client: 'cursor-ada',
    args_summary: 'line 7eb7c0a1b2c3',
    counts: { edges: 2 },
    subject: {
      kind: 'note',
      vault: 'team/platform',
      note: 'notes/refund-window.md',
      line_id: '7eb7c0a1b2c3',
    },
    touched: [
      { kind: 'note', vault: 'team/platform', note: 'notes/refund-window.md' },
      { kind: 'note', vault: 'team/platform', note: 'notes/payments-platform.md' },
    ],
  },
  {
    seq: 4,
    t: at(3),
    session: FIXTURE_SESSION,
    tool: 'note_append',
    ok: true,
    ms: 22,
    transport: 'http',
    chain: ['person:ada', 'agent:cursor-ada'],
    client: 'cursor-ada',
    counts: { lines: 1 },
    write: {
      vault: 'team/platform',
      note: 'notes/refund-window.md',
      line_ids: ['a1b2c3d4e5f6'],
    },
    subject: { kind: 'note', vault: 'team/platform', note: 'notes/refund-window.md' },
  },
];

export interface FixtureOptions {
  events?: readonly LiveEvent[];
  /** Delay before the first event, in milliseconds. */
  delayMs?: number;
  /** Gap between events, in milliseconds. */
  gapMs?: number;
  /** When set, the stream drops after this many events. */
  dropAfter?: number;
}

/**
 * A source that plays `events` in order. Tests inject a later event through `emit`.
 * `dropAfter` simulates a lost connection so the drawer can show Retry.
 */
export function createFixtureSource(options: FixtureOptions = {}): LiveSource & {
  emit: (event: LiveEvent) => void;
} {
  const events = options.events ?? FIXTURE_EVENTS;
  const delayMs = options.delayMs ?? 40;
  const gapMs = options.gapMs ?? 30;
  let handlers: StreamHandlers | null = null;
  let extraSeq = events.reduce((max, event) => Math.max(max, event.seq), 0);

  const source: LiveSource & { emit: (event: LiveEvent) => void } = {
    start(next, signal) {
      handlers = next;
      let i = 0;
      const play = () => {
        if (signal.aborted || handlers !== next) return;
        if (options.dropAfter !== undefined && i >= options.dropAfter) {
          next.onLost();
          return;
        }
        const event = events[i];
        if (!event) return;
        next.onEvent(event);
        i += 1;
        if (i < events.length) {
          window.setTimeout(play, gapMs);
        }
      };
      window.setTimeout(() => {
        if (signal.aborted || handlers !== next) return;
        next.onOpen();
        play();
      }, delayMs);
      signal.addEventListener('abort', () => {
        if (handlers === next) handlers = null;
      });
    },
    emit(event) {
      extraSeq += 1;
      const withSeq = event.seq > 0 ? event : { ...event, seq: extraSeq };
      handlers?.onEvent(withSeq);
    },
  };
  return source;
}

/** An event a test can inject, stamped with the time it finished. */
export function finishedCall(partial: Partial<LiveEvent> & Pick<LiveEvent, 'tool'>): LiveEvent {
  return {
    seq: 0,
    t: new Date().toISOString(),
    session: FIXTURE_SESSION,
    ok: true,
    ms: 4,
    transport: 'stdio',
    chain: ['person:ada', 'agent:cursor-ada'],
    client: 'cursor-ada',
    ...partial,
  };
}
