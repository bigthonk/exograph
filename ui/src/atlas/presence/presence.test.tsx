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
      <PresenceList rows={rows} onFollow={follow} />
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

it.each(['lost', 'denied', 'connecting', 'idle'] as const)(
  'clears on %s and waits for fresh activity',
  (status) => {
    const view = render(<MapView />);
    send(write(1));
    view.rerender(<MapView status={status} />);
    send(write(2));
    expect(markers()).toHaveLength(0);
    view.rerender(<MapView />);
    expect(screen.queryByRole('listitem')).toBeNull();
    send(write(3));
    expect(screen.getByRole('listitem')).toHaveTextContent('1 call');
    view.unmount();
    expect(vi.getTimerCount()).toBe(0);
  },
);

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
