// The invented session through the live bus: what the steps are, what a replay adds and
// calls, what cancelling takes away, and the overlay and its text on top of them.

import { act, render, renderHook, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { flushSync } from 'react-dom';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ApiClient } from '../../api/client';
import type { LinksResult } from '../../api/generated';
import { storeToken } from '../../api/token';
import { publishLiveEvent } from '../../live/bus';
import { finishedCall } from '../../live/fixture';
import type { LiveEvent } from '../../live/types';
import { forgetEvidence } from '../live/evidence';
import {
  BEDS,
  EVIDENCE,
  FROST,
  LINKS,
  READ,
  SEARCH,
  SESSION,
  TEAM,
  TOOLS,
  WRITE,
  linkedOnMap,
  projectOnMap,
} from './example/session';
import { TrailOverlay } from './TrailOverlay';
import { TrailText } from './TrailText';
import { evidenceOf, handClock, stepOf } from './testing';
import type { Project, TrailStep } from './types';
import { MAX_STEPS, useTrails } from './useTrails';

beforeEach(() => {
  forgetEvidence();
});
afterEach(() => {
  vi.useRealTimers();
});

function answering(answer: () => Promise<LinksResult> = () => Promise.resolve(EVIDENCE)) {
  const call = vi.fn(answer);
  return { call, api: { call } as unknown as Pick<ApiClient, 'call'> };
}

async function publish(events: readonly LiveEvent[], replayed = false) {
  for (const event of events) {
    await act(async () => {
      publishLiveEvent(event, { replayed });
      await Promise.resolve();
    });
  }
  // A kept or an immediate answer is in after a task.
  await act(() => new Promise((resolve) => setTimeout(resolve, 0)));
}

const kinds = (steps: ReturnType<typeof useTrails>['steps']) =>
  steps.map((step) => `${step.source} ${step.pulse.kind}`);
const WHOLE = ['hit', 'read', 'traverse', 'read', 'write', 'evidence'];

describe('the steps of a session', () => {
  it('are its calls in order, then what the write recorded as evidence, looked up once', async () => {
    const { api, call } = answering();
    const { result } = renderHook(() => useTrails(true, api));
    await publish(SESSION);
    expect(kinds(result.current.steps)).toEqual(WHOLE.map((kind) => `live ${kind}`));
    expect(call).toHaveBeenCalledTimes(1);
    expect(call).toHaveBeenCalledWith(
      'links',
      expect.objectContaining({ kind: ['evidence'], line_id: 'a1b2c3d4e5f6' }),
      expect.anything(),
    );
    const evidence = result.current.steps.at(-1)?.pulse;
    expect(evidence?.places.map((place) => place.note)).toEqual([FROST.note, BEDS.note]);
  });

  it('say that the subject was read, not the places its answer links to', async () => {
    const { result } = renderHook(() => useTrails(true));
    await publish([READ]);
    expect(result.current.steps[0]?.pulse.places).toEqual([{ vault: TEAM, note: FROST.note }]);
    // The note read is out of the viewer's reach: what it links to was not read.
    await publish([finishedCall({ tool: 'read', touched: [TOOLS] })]);
    expect(result.current.steps).toHaveLength(1);
  });

  it('are none while off, and are gone once turned off', async () => {
    const { result, rerender } = renderHook(({ on }) => useTrails(on), {
      initialProps: { on: false },
    });
    await publish([SEARCH]);
    expect(result.current.steps).toEqual([]);
    rerender({ on: true });
    await publish([SEARCH]);
    expect(result.current.steps).toHaveLength(1);
    rerender({ on: false });
    expect(result.current.steps).toEqual([]);
  });

  it('are the newest only', async () => {
    const { result } = renderHook(() => useTrails(true));
    await publish(Array.from({ length: MAX_STEPS + 5 }, () => SEARCH));
    expect(result.current.steps).toHaveLength(MAX_STEPS);
    expect(result.current.steps.at(-1)?.id).toBe(String(MAX_STEPS + 5));
  });
});

describe('a replay', () => {
  it('shows the same steps with the evidence kept, and calls nothing', async () => {
    const { api, call } = answering();
    const { result } = renderHook(() => useTrails(true, api));
    await publish(SESSION);
    await publish(SESSION, true);
    expect(kinds(result.current.steps.slice(WHOLE.length))).toEqual(
      WHOLE.map((kind) => `replay ${kind}`),
    );
    expect(call).toHaveBeenCalledTimes(1);
  });

  it('of a write never seen live calls nothing and shows no evidence', async () => {
    const { api, call } = answering();
    const { result } = renderHook(() => useTrails(true, api));
    await publish(SESSION, true);
    expect(kinds(result.current.steps)).not.toContain('replay evidence');
    expect(call).not.toHaveBeenCalled();
  });

  it('is cleared without the live steps, and live steps without it', async () => {
    const { result } = renderHook(() => useTrails(true));
    await publish([SEARCH]);
    await publish([SEARCH, READ], true);
    act(() => result.current.clear('replay'));
    expect(kinds(result.current.steps)).toEqual(['live hit']);
    await publish([READ], true);
    act(() => result.current.clear('live'));
    expect(kinds(result.current.steps)).toEqual(['replay read']);
  });
});

describe('cancelling', () => {
  function held() {
    let answer: () => void = () => undefined;
    const client = answering(
      () =>
        new Promise((resolve) => {
          answer = () => {
            resolve(EVIDENCE);
          };
        }),
    );
    return {
      ...client,
      /** The signal of the lookup, which does not stop on it here. */
      signal: () =>
        (client.call.mock.calls[0] as unknown as [string, unknown, { signal: AbortSignal }])[2]
          .signal,
      answer: () =>
        act(async () => {
          answer();
          await new Promise((resolve) => setTimeout(resolve, 0));
        }),
    };
  }

  it('drops the evidence still being looked up', async () => {
    const { api, answer, signal } = held();
    const { result } = renderHook(() => useTrails(true, api));
    await publish([WRITE]);
    expect(signal().aborted).toBe(false);
    act(() => result.current.clear());
    expect(signal().aborted).toBe(true);
    await answer();
    expect(result.current.steps).toEqual([]);
  });

  it('of a replay leaves a live write’s evidence to come', async () => {
    const { api, answer, signal } = held();
    const { result } = renderHook(() => useTrails(true, api));
    await publish([WRITE]);
    act(() => result.current.clear('replay'));
    expect(signal().aborted).toBe(false);
    await answer();
    expect(kinds(result.current.steps)).toEqual(['live write', 'live evidence']);
  });

  it('happens by itself when another viewer signs in', async () => {
    storeToken('one');
    const { api, answer } = held();
    const { result } = renderHook(() => useTrails(true, api));
    await publish([WRITE]);
    storeToken('two');
    await answer();
    expect(result.current.steps).toEqual([]);
  });
});

describe('the overlay', () => {
  const drawn = () =>
    [...screen.getByTestId('trail-overlay').children].map(
      (g) => `${g.getAttribute('data-kind') ?? ''} ${g.getAttribute('data-shape') ?? ''}`,
    );
  function overlay(steps = [stepOf(LINKS, 1000)], still = false) {
    const hand = handClock();
    const view = (now = steps, project: Project = projectOnMap()) => (
      <TrailOverlay
        steps={now}
        project={project}
        linked={linkedOnMap}
        still={still}
        clock={hand.clock}
      />
    );
    const { rerender, unmount } = render(view());
    const pass = (ms: number) => {
      act(() => {
        hand.pass(ms);
      });
    };
    return {
      hand,
      pass,
      unmount,
      show: (...args: Parameters<typeof view>) => rerender(view(...args)),
    };
  }

  it('draws on the clock it is given, and rests once nothing is left', () => {
    const { hand, pass } = overlay();
    expect(drawn()).toEqual([]);
    pass(100);
    expect(drawn()).toEqual(['traverse stroke']);
    pass(700);
    expect(drawn()).toEqual(['traverse stroke', 'traverse ring']);
    pass(6000);
    expect(drawn()).toEqual([]);
    expect(hand.waiting()).toBe(0);
  });

  it('asks where the places are for every frame, so a flight needs no new props', () => {
    const camera = { x: 0, y: 0, zoom: 1 };
    const { pass, show } = overlay();
    show(undefined, (place) => projectOnMap(camera)(place));
    pass(800);
    const path = () => screen.getByTestId('trail-overlay').querySelector('path')?.getAttribute('d');
    const before = path();
    camera.x = 60;
    pass(16);
    expect(path()).not.toBe(before);
  });

  it('is empty on the frame after its steps are cleared, and stops when it goes', () => {
    const { hand, pass, show, unmount } = overlay();
    pass(100);
    show([]);
    pass(16);
    expect(drawn()).toEqual([]);
    expect(hand.waiting()).toBe(0);
    show([stepOf(LINKS, hand.clock.now(), 'b')]);
    expect(hand.waiting()).toBe(1);
    unmount();
    expect(hand.waiting()).toBe(0);
  });

  it('draws a ring that is all but whole, and the bar of a refused end solid', () => {
    const refused: Project = (place) =>
      place.note === FROST.note ? { state: 'refused' } : projectOnMap()(place);
    const { pass, show } = overlay([stepOf(READ, 1000)]);
    pass(494);
    // Two halves: one arc would end on the point it starts from.
    const path = (at: string) => screen.getByTestId('trail-overlay').querySelector(at);
    expect(path('path')?.getAttribute('d')?.match(/A/g)).toHaveLength(2);
    show([evidenceOf([{ vault: TEAM, note: FROST.note }], 1494)], refused);
    pass(100);
    expect(path('[data-why="refused"] path:last-of-type')).not.toHaveAttribute('stroke-dasharray');
  });

  it('tells the kinds apart without colour, and stays out of the way', () => {
    const { pass } = overlay([
      stepOf(SEARCH, 1000, 'a'),
      stepOf(LINKS, 1000, 'b'),
      evidenceOf([{ vault: TEAM, note: FROST.note }], 1000),
    ]);
    pass(300);
    const svg = screen.getByTestId('trail-overlay');
    const dash = (kind: string) =>
      svg
        .querySelector(`[data-kind="${kind}"] path:last-of-type`)
        ?.getAttribute('stroke-dasharray');
    expect(new Set([dash('hit'), dash('traverse'), dash('evidence')]).size).toBe(3);
    expect(svg).toHaveAttribute('aria-hidden', 'true');
    expect(svg).toHaveClass('pointer-events-none');
  });
});

describe('the text', () => {
  function text(steps: Parameters<typeof TrailText>[0]['steps'], project = projectOnMap()) {
    const onClear = vi.fn();
    render(
      <MemoryRouter>
        <TrailText steps={steps} project={project} linked={linkedOnMap} onClear={onClear} />
      </MemoryRouter>,
    );
    return { onClear, items: screen.queryAllByRole('listitem') };
  }

  it('says each step, and links to each note', () => {
    const { items } = text([
      stepOf(SEARCH, 0, 'a'),
      stepOf(READ, 0, 'b', 'replay'),
      stepOf(WRITE, 0, 'c'),
      evidenceOf([{ vault: TEAM, note: FROST.note }, { repo: 'greenhouse' }]),
    ]);
    expect(items[0]).toHaveTextContent(
      'Search found: frost-dates.md in team/garden, seed-order.md in team/garden',
    );
    expect(items[1]).toHaveTextContent('cursor-ada (replay)Read: frost-dates.md in team/garden');
    expect(items[2]).toHaveTextContent('Wrote 1 line in: spring-plan.md in team/garden');
    const evidence = within(items[3] as HTMLElement).getAllByRole('link');
    expect(evidence.map((link) => link.getAttribute('href'))).toEqual([
      '/inspect?vault=team%2Fgarden&note=spring-plan.md',
      '/inspect?vault=team%2Fgarden&note=frost-dates.md',
      '/atlas?repo=greenhouse',
    ]);
  });

  it('keeps apart the places linked on the map and those only reached', () => {
    const deep = finishedCall({ tool: 'links', subject: FROST, touched: [FROST, BEDS, TOOLS] });
    const { items } = text([stepOf(deep)]);
    expect(items[0]).toHaveTextContent('Followed links from: frost-dates.md in team/garden');
    expect(items[0]).toHaveTextContent('Linked on this map: raised-beds.md in team/garden');
    expect(items[0]).toHaveTextContent(
      'Also reached, with no direct link on this map: tool-shed.md in team/garden',
    );
  });

  it('names a place the map lacks, and only counts one the viewer may not read', () => {
    const { items } = text([stepOf(SEARCH)], (place) =>
      place.note === FROST.note ? { state: 'missing' } : { state: 'refused' },
    );
    expect(items[0]).toHaveTextContent(
      'Search found: frost-dates.md in team/garden (not on this map), and 1 place you may not read',
    );
    expect(document.body).not.toHaveTextContent('seed-order');
  });

  it('says a refusal without what was asked for', () => {
    const refused = finishedCall({
      tool: 'read',
      ok: false,
      subject: TOOLS,
      error: { code: 'refused' },
    });
    // Without a chain the atlas's own pulse falls back to the subject.
    delete refused.chain;
    const { items } = text([stepOf(refused)]);
    expect(items[0]).toHaveTextContent('The server refused read');
    expect(items[0]).not.toHaveTextContent('tool-shed');
  });

  it('is cleared from the keyboard', async () => {
    const { onClear } = text([]);
    expect(screen.getByText('No calls to show yet.')).toBeVisible();
    await userEvent.tab();
    await userEvent.keyboard('{Enter}');
    expect(onClear).toHaveBeenCalledTimes(1);
  });
});

it('goes on as one drawing when new steps arrive within a frame', () => {
  const { clock, pass, waiting } = handClock();
  let arrive: (() => void) | undefined;
  // The steps change after the frame has begun, before what it drew is shown.
  const midway = {
    ...clock,
    now: () => {
      const run = arrive;
      arrive = undefined;
      run?.();
      return clock.now();
    },
  };
  const overlay = (steps: TrailStep[]) => (
    <TrailOverlay
      steps={steps}
      project={projectOnMap()}
      linked={linkedOnMap}
      still={false}
      clock={midway}
    />
  );
  const view = render(overlay([stepOf(READ, 1000, 'a')]));
  arrive = () => {
    flushSync(() => {
      view.rerender(overlay([stepOf(READ, 1000, 'a'), stepOf(WRITE, 1000, 'b')]));
    });
  };
  act(() => {
    pass(16);
  });
  expect(waiting()).toBe(1);
  view.unmount();
  expect(waiting()).toBe(0);
});
