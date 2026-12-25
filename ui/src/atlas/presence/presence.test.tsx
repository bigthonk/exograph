import { act, render, renderHook, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { publishLiveEvent } from '../../live/bus';
import { createFixtureSource, finishedCall } from '../../live/fixture';
import type { LiveEvent, StreamStatus } from '../../live/types';
import { useLiveTrace } from '../../live/useLiveTrace';
import type { FiringPlace } from '../firing';
import {
  PresenceList,
  PresenceOverlay,
  useAgentPresence,
  PRESENCE_MS,
  type PresenceScope,
  type FollowAgent,
} from './index';

// e13 of eval/compare/facts.py. Alice delegated the work. The team owns review-bot.
const note = { vault: 'org', note: 'projects/pflag-normalisation.md' };
const other = { vault: 'org', note: 'manual.md' };
const chain = ['person:alice', 'agent:alice-assistant', 'agent:review-bot'];
const scope: PresenceScope = {
  allows: (caller) => caller[0] === 'person:alice',
  visible: (place) => place.vault === 'org' || place.repo === 'demo',
  ownerOf: (event) =>
    event.write && event.chain?.at(-1) === 'agent:review-bot' ? 'team:platform' : undefined,
};

function write(seq: number, overrides: Partial<LiveEvent> = {}) {
  return finishedCall({
    seq,
    session: 'one',
    chain,
    tool: 'note_append',
    write: { ...note, line_ids: ['123456abcdef'] },
    ...overrides,
  });
}

function project(place: FiringPlace) {
  return { x: place.note === note.note ? 100 : 240, y: 80 };
}

const follow = vi.fn<FollowAgent>();
function MapView({
  access = scope,
  status = 'live',
}: {
  access?: PresenceScope;
  status?: StreamStatus;
}) {
  const rows = useAgentPresence(status, access);
  return (
    <>
      <PresenceOverlay rows={rows} project={project} />
      <PresenceList status={status} rows={rows} onFollow={follow} />
    </>
  );
}

function send(...events: LiveEvent[]) {
  act(() => {
    for (const event of events) publishLiveEvent(event);
  });
}

function markers() {
  return [...document.querySelectorAll('[data-presence-marker]')];
}

beforeEach(() => {
  vi.useFakeTimers();
  follow.mockClear();
});
afterEach(() => {
  vi.useRealTimers();
});

it('captures the first call delivered in the same turn as the trace opens', () => {
  const source = createFixtureSource({ events: [write(1)], delayMs: 10 });
  const { result } = renderHook(() => {
    const trace = useLiveTrace(source);
    return useAgentPresence(trace.status, scope);
  });
  act(() => {
    vi.advanceTimersByTime(10);
  });
  expect(result.current).toHaveLength(1);
});

it('answers a5 and a6 on the map and follows only on keyboard request', async () => {
  vi.useRealTimers();
  const user = userEvent.setup();
  render(<MapView />);
  send(write(1));
  const list = screen.getByRole('list', { name: 'Recent agent activity' });
  expect(list).toHaveTextContent('agent:review-bot');
  expect(list).toHaveTextContent('For person:alice via agent:alice-assistant');
  expect(list).toHaveTextContent('Owned by team:platform');
  expect(list).toHaveTextContent('org / projects/pflag-normalisation.md');
  expect(markers()).toHaveLength(1);
  expect(markers()[0]).toHaveTextContent('1');
  expect(follow).not.toHaveBeenCalled();
  await user.tab();
  expect(
    within(list).getByRole('button', { name: 'Follow agent:review-bot, session 1' }),
  ).toHaveFocus();
  await user.keyboard('{Enter}');
  expect(follow).toHaveBeenCalledExactlyOnceWith({
    actor: 'agent:review-bot',
    session: 'one',
    target: note,
  });
});

it('keeps concurrent sessions and co-located agents distinct through a burst', () => {
  render(<MapView />);
  send(
    write(1),
    write(2, { session: 'two' }),
    write(3, { chain: ['person:alice', 'agent:reader'] }),
  );
  expect(markers().map((m) => m.textContent)).toEqual(['1', '2', '3']);
  expect(new Set(markers().map((m) => m.parentElement)).size).toBe(1);
  const burst = Array.from({ length: 50 }, (_, i) =>
    write(i + 4, { write: { ...other, line_ids: [] } }),
  );
  send(...burst, write(53), write(1));
  const rows = screen.getAllByRole('listitem');
  expect(rows).toHaveLength(3);
  expect(rows[0]).toHaveTextContent('51 calls');
  expect(rows[0]).toHaveTextContent('manual.md');
  expect(rows[1]).toHaveTextContent(note.note);
  expect(rows[2]).toHaveTextContent('agent:reader');
  expect(rows[2]).not.toHaveTextContent('Owned by');
  expect(markers()[0]?.parentElement).toHaveStyle({ left: '240px', top: '80px' });
  expect(markers()[1]?.parentElement).toHaveStyle({ left: '100px' });
});

it('expires from call time even on a live stream and ignores stale catch-up and replay', () => {
  render(<MapView />);
  const old = write(1);
  send(old);
  act(() => {
    vi.advanceTimersByTime(PRESENCE_MS - 1);
  });
  act(() => {
    publishLiveEvent(write(2), { replayed: true });
  });
  send(write(3, { session: 'two' }));
  act(() => {
    vi.advanceTimersByTime(1);
  });
  expect(markers()).toHaveLength(1);
  expect(screen.getByRole('button')).toHaveAccessibleName(/session 2/);
  act(() => {
    vi.advanceTimersByTime(PRESENCE_MS);
  });
  send(old);
  expect(markers()).toHaveLength(0);
  expect(screen.queryByRole('listitem')).toBeNull();
});

it('drops the previous viewer immediately and never resurrects a revoked session or place', () => {
  const view = render(<MapView />);
  send(write(1));
  expect(markers()).toHaveLength(1);
  view.rerender(<MapView access={{ ...scope, allows: () => false }} />);
  send(write(2));
  expect(document.body).not.toHaveTextContent('alice');
  view.rerender(<MapView access={{ ...scope, visible: () => false }} />);
  send(write(3));
  expect(document.body).not.toHaveTextContent(note.note);
  expect(markers()).toHaveLength(0);
  view.rerender(<MapView />);
  expect(screen.queryByRole('button')).toBeNull();
});

it.each([
  ['lost', 'Live connection lost.'],
  ['denied', 'Live activity unavailable.'],
  ['connecting', 'Connecting to live activity…'],
  ['idle', 'Live activity is off.'],
] as const)('clears on %s and waits for fresh activity', (status, message) => {
  const view = render(<MapView />);
  send(write(1));
  screen.getByRole('button').focus();
  view.rerender(<MapView status={status} />);
  send(write(2));
  expect(screen.getByText(message)).toBeVisible();
  expect(screen.getByRole('region')).toHaveFocus();
  expect(markers()).toHaveLength(0);
  view.rerender(<MapView />);
  expect(screen.getByText('No recent agent activity.')).toBeVisible();
  expect(screen.queryByRole('listitem')).toBeNull();
  send(write(3));
  expect(screen.getByRole('listitem')).toHaveTextContent('1 call');
  act(() => {
    vi.advanceTimersByTime(0);
  });
  view.unmount();
  expect(vi.getTimerCount()).toBe(0);
});

it.each([false, true])('keeps focus in the region on expiry (second session: %s)', (second) => {
  render(<MapView />);
  send(write(1));
  screen.getByRole('button').focus();
  act(() => {
    vi.advanceTimersByTime(1000);
  });
  if (second) send(write(2, { session: 'two' }));
  act(() => {
    vi.advanceTimersByTime(PRESENCE_MS - 1000);
  });
  expect(screen.getByRole('region')).toHaveFocus();
  expect(screen.queryAllByRole('button')).toHaveLength(second ? 1 : 0);
  expect(follow).not.toHaveBeenCalled();
});

it('bounds clock skew and rejects invalid times', () => {
  render(<MapView />);
  send(
    write(1, { t: 'invalid' }),
    write(2, { t: new Date(Date.now() + PRESENCE_MS + 1).toISOString() }),
  );
  expect(markers()).toHaveLength(0);
  send(write(3, { t: new Date(Date.now() + 5000).toISOString() }));
  expect(markers()).toHaveLength(1);
  act(() => {
    vi.advanceTimersByTime(PRESENCE_MS);
  });
  expect(markers()).toHaveLength(0);
});

it('keeps empty rows stable and does not extend activity when the clock moves back', () => {
  const { result, rerender } = renderHook(() => useAgentPresence('live', scope));
  const empty = result.current;
  rerender();
  expect(result.current).toBe(empty);
  send(write(1));
  expect(result.current).toHaveLength(1);
  vi.setSystemTime(Date.now() - 3600_000);
  act(() => {
    vi.advanceTimersByTime(PRESENCE_MS);
  });
  expect(result.current).toBe(empty);
});

it('expires a delayed call from completion, keeping the list available off screen', () => {
  function OffScreen() {
    const rows = useAgentPresence('live', scope);
    return (
      <>
        <PresenceOverlay rows={rows} project={() => null} />
        <PresenceOverlay rows={rows} project={() => ({ x: NaN, y: 0 })} />
        <PresenceList status="live" rows={rows} />
      </>
    );
  }
  render(<OffScreen />);
  send(write(1, { t: new Date(Date.now() - 5000).toISOString() }));
  act(() => {
    vi.advanceTimersByTime(2999);
  });
  expect(screen.getByRole('listitem')).toHaveTextContent(note.note);
  expect(screen.queryByRole('button')).toBeNull();
  expect(markers()).toHaveLength(0);
  act(() => {
    vi.advanceTimersByTime(1);
  });
  expect(screen.queryByRole('listitem')).toBeNull();
});

it('keeps the full lifetime of a second skewed call without moving to an earlier target', () => {
  render(<MapView />);
  const now = Date.now();
  send(write(1, { t: new Date(now + 5000).toISOString() }));
  act(() => {
    vi.advanceTimersByTime(3000);
  });
  send(write(2, { t: new Date(now + 4000).toISOString(), write: { ...other, line_ids: [] } }));
  act(() => {
    vi.advanceTimersByTime(PRESENCE_MS - 1);
  });
  expect(screen.getByRole('listitem')).toHaveTextContent(note.note);
  act(() => {
    vi.advanceTimersByTime(1);
  });
  expect(markers()).toHaveLength(0);
});

it('counts calls arriving out of time order without moving back, then accepts a new epoch', () => {
  render(<MapView />);
  const late = write(12, {
    cursor: 'aaa-12',
    t: new Date(Date.now() - 1).toISOString(),
    write: { ...other, line_ids: [] },
  });
  send(write(11, { cursor: 'aaa-11' }), late, late);
  expect(screen.getByRole('listitem')).toHaveTextContent('2 calls');
  expect(screen.getByRole('listitem')).toHaveTextContent(note.note);
  send(write(1, { cursor: 'bbb-1', write: { ...other, line_ids: [] } }));
  expect(screen.getByRole('listitem')).toHaveTextContent('1 call');
  expect(screen.getByRole('listitem')).toHaveTextContent(other.note);
});

it('never infers an agent or location from an idle connection, client name, refusal or hidden place', () => {
  render(<MapView />);
  expect(markers()).toHaveLength(0);
  send(
    write(1, { chain: [] }),
    write(2, { chain: ['person:alice'] }),
    write(3, { chain: ['person:bob', 'agent:private'] }),
    write(4, { ok: false }),
    write(5, { chain: ['person:alice', 'unknown'] }),
    write(6, { session: '' }),
  );
  expect(screen.queryByRole('listitem')).toBeNull();
  send(
    finishedCall({
      seq: 7,
      chain,
      tool: 'search',
      client: 'private',
      args_summary: 'private',
      touched: [
        { kind: 'note', vault: 'private', note: 'hidden.md' },
        { kind: 'repo', repo: 'demo' },
      ],
    }),
  );
  expect(screen.getByRole('listitem')).toHaveTextContent('demo');
  expect(document.body).not.toHaveTextContent(/private|hidden|Owned by/);
});
