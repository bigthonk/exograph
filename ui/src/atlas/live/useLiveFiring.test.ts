// Live firing paints the frame's live calls only while it is on (design spec 8.6).

import { renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { publishLiveEvent } from '../../live/bus';
import { finishedCall } from '../../live/fixture';
import { subscribeAtlas, type AtlasSignal } from '../firing';
import { useLiveFiring } from './useLiveFiring';

let unsubscribe: (() => void) | undefined;
afterEach(() => {
  unsubscribe?.();
  unsubscribe = undefined;
});

function listen(): AtlasSignal[] {
  const heard: AtlasSignal[] = [];
  unsubscribe = subscribeAtlas((signal) => {
    heard.push(signal);
  });
  return heard;
}

const SEARCH = finishedCall({
  seq: 1,
  tool: 'search',
  touched: [{ kind: 'note', vault: 'org', note: 'handbook.md' }],
});

describe('live firing', () => {
  it('paints nothing while off, the default', () => {
    const heard = listen();
    renderHook(() => useLiveFiring(false));
    publishLiveEvent(SEARCH);
    expect(heard).toEqual([]);
  });

  it('paints each live call while on, and stops when turned off', () => {
    const heard = listen();
    const { rerender, unmount } = renderHook(({ on }) => useLiveFiring(on), {
      initialProps: { on: true },
    });
    publishLiveEvent(SEARCH);
    // A call that names no place paints nothing.
    publishLiveEvent(finishedCall({ seq: 2, tool: 'status' }));
    expect(heard).toEqual([
      { type: 'pulse', pulse: { kind: 'hit', places: [{ vault: 'org', note: 'handbook.md' }] } },
    ]);
    rerender({ on: false });
    publishLiveEvent(SEARCH);
    expect(heard).toHaveLength(1);
    rerender({ on: true });
    unmount();
    publishLiveEvent(SEARCH);
    expect(heard).toHaveLength(1);
  });
});
