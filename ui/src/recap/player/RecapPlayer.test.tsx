import { act, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { subscribeLiveEvents } from '../../live/bus';
import { MOTION_KEY } from '../../theme/initial';
import { ThemeProvider } from '../../theme/theme';
import { missingEnds, syntheticNight, type Night } from './fixture';
import { RecapPlayer } from './index';

let frames: Array<() => void> = [];
let now = 0;
let painted = vi.fn();

beforeEach(() => {
  frames = [];
  now = 0;
  painted = vi.fn(() => null);
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(painted);
  vi.spyOn(performance, 'now').mockImplementation(() => now);
  vi.stubGlobal('requestAnimationFrame', (tick: () => void) => frames.push(tick));
  vi.stubGlobal('cancelAnimationFrame', (id: number) => {
    frames[id - 1] = () => undefined;
  });
  return () => {
    vi.unstubAllGlobals();
  };
});

/** Lets the recap play for `ms`, a frame every 50. */
function pass(ms: number) {
  act(() => {
    for (let t = 0; t < ms; t += 50) {
      now += 50;
      frames.at(-1)?.();
    }
  });
}

const player = ({ changes, graph }: Night) => (
  <ThemeProvider>
    <RecapPlayer changes={changes} graph={graph} timeZone="UTC" />
  </ThemeProvider>
);
const button = (name: string) => screen.getByRole('button', { name });
const slider = () =>
  screen.getByRole<HTMLInputElement>('slider', { name: 'Position in the recap' });
const position = () => Number(slider().value);

describe('the recap player', () => {
  it('waits to be asked, plays to the end, and pauses', async () => {
    render(player(syntheticNight(300)));
    expect(position()).toBe(0);
    await userEvent.click(button('Play'));
    pass(1_000);
    expect(position()).toBe(1_000);
    expect(screen.getByText(/^Burst 1 of 6: Dec 24, 22:40 to 22:59, 10 notes/)).toBeVisible();
    await userEvent.click(button('Pause'));
    pass(1_000);
    expect(position()).toBe(1_000);
    await userEvent.click(button('Play'));
    pass(15_000);
    expect(position()).toBe(Number(slider().max));
    expect(Number(slider().max)).toBeLessThanOrEqual(15_000);
    expect(button('Play')).toHaveFocus();
    expect(screen.getByText('After the changes')).toBeVisible();
  });

  it('restarts, skips and changes speed', async () => {
    render(player(syntheticNight(300)));
    await userEvent.click(button('Next burst'));
    expect(slider()).toHaveAttribute('aria-valuetext', expect.stringContaining('Burst 1 of 6'));
    await userEvent.click(button('Next burst'));
    expect(slider()).toHaveAttribute('aria-valuetext', expect.stringContaining('Burst 2 of 6'));
    await userEvent.click(button('Skip to end'));
    expect(position()).toBe(Number(slider().max));
    expect(button('Skip to end')).toHaveFocus();
    await userEvent.click(button('Restart'));
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Speed' }), '2×');
    pass(500);
    expect(position()).toBe(1_000);
  });

  it('is scrubbed by pointer and by keyboard, which holds it there', async () => {
    render(player(syntheticNight(300)));
    await userEvent.click(button('Play'));
    pass(3_000);
    fireEvent.change(slider(), { target: { value: '6000' } });
    pass(1_000);
    expect(position()).toBe(6_000);
    slider().focus();
    await userEvent.keyboard('{ArrowLeft}');
    expect(position()).toBe(5_500);
    await userEvent.keyboard('{ArrowRight}{ArrowRight}');
    expect(position()).toBe(6_500);
    await userEvent.keyboard('{End}{PageDown}');
    expect(slider()).toHaveAttribute('aria-valuetext', expect.stringContaining('Burst 6 of 6'));
    await userEvent.keyboard('{Home}');
    expect(position()).toBe(0);
    expect(screen.getByText('Before the changes')).toBeVisible();
  });

  it('says it all in words, which stay as they are while it plays', async () => {
    render(player(syntheticNight(300)));
    const region = screen.getByRole('region', { name: 'What changed' });
    expect(region).toHaveTextContent(
      '60 notes, 120 observations and 120 links by 3 contributors, Dec 24, 22:40 to Dec 25, 05:14.',
    );
    const list = within(region).getByRole('list');
    const words = list.innerHTML;
    expect(within(list).getAllByRole('listitem')).toHaveLength(6);
    await userEvent.click(button('Play'));
    pass(4_000);
    expect(list.innerHTML).toBe(words);
  });

  it('counts what it cannot draw, and does not name it', () => {
    render(player(missingEnds()));
    const region = screen.getByRole('region', { name: 'What changed' });
    expect(region).toHaveTextContent(
      'Not drawn: 1 observation and 2 links, because a note has no place on this map.',
    );
    expect(region).toHaveTextContent('1 change without a named contributor.');
    expect(region).toHaveTextContent('Harbor plan → Tide table');
    expect(region).not.toHaveTextContent('Unplaced note');
  });

  it('reads the same on a computer set to another language', () => {
    const { DateTimeFormat } = Intl;
    vi.spyOn(Intl, 'DateTimeFormat').mockImplementation(function (locale, options) {
      return new DateTimeFormat(locale ?? 'de', options);
    });
    render(player(syntheticNight(300)));
    expect(screen.getByText(/ by 3 contributors, Dec 24, 22:40 to Dec 25, 05:14\.$/)).toBeVisible();
  });

  it('passes over a blank title', () => {
    const at = '2026-12-25T01:00:00Z';
    const changes = [' ', 'Harbor plan'].map((title, x) => ({
      kind: 'note' as const,
      id: title,
      at,
      place: { id: title, x, y: 0, title },
    }));
    render(player({ changes, graph: { notes: [], edges: [] } }));
    expect(screen.getByText('Harbor plan')).toBeVisible();
  });

  it('has nothing to play when nothing changed', () => {
    render(player(syntheticNight(0)));
    expect(screen.getByText('No changes to play.')).toBeVisible();
    expect(screen.getByRole('img')).toBeVisible();
    expect(screen.queryByRole('button')).toBeNull();
    expect(screen.queryByRole('slider')).toBeNull();
  });

  it('goes on when a parent renders the same changes again, and starts over on others', () => {
    const { rerender } = render(player(syntheticNight(300)));
    fireEvent.change(slider(), { target: { value: '6000' } });
    rerender(player(syntheticNight(300)));
    expect(position()).toBe(6_000);
    // The same changes at other times are other bursts.
    const { changes, graph } = syntheticNight(300);
    const at = new Date(Date.parse(changes[0]?.at ?? '') + 1).toISOString();
    rerender(player({ graph, changes: changes.map((c, i) => (i === 0 ? { ...c, at } : c)) }));
    expect(position()).toBe(0);
    fireEvent.change(slider(), { target: { value: '6000' } });
    rerender(player(syntheticNight(200)));
    expect(position()).toBe(0);
  });

  it('stops with the page it is on', async () => {
    const { unmount } = render(player(syntheticNight(300)));
    await userEvent.click(button('Play'));
    unmount();
    const asked = frames.length;
    pass(200);
    expect(frames).toHaveLength(asked);
  });
});

describe('with motion reduced', () => {
  beforeEach(() => {
    window.localStorage.setItem(MOTION_KEY, 'reduce');
  });

  it('opens on the outcome and steps from burst to burst', async () => {
    render(player(syntheticNight(300)));
    expect(position()).toBe(Number(slider().max));
    pass(1_000);
    expect(position()).toBe(Number(slider().max));
    slider().focus();
    await userEvent.keyboard('{ArrowLeft}');
    expect(slider()).toHaveAttribute('aria-valuetext', expect.stringContaining('Burst 6 of 6'));
    await userEvent.keyboard('{ArrowLeft}');
    expect(slider()).toHaveAttribute('aria-valuetext', expect.stringContaining('Burst 5 of 6'));
    await userEvent.keyboard('{Home}{ArrowRight}');
    expect(slider()).toHaveAttribute('aria-valuetext', expect.stringContaining('Burst 1 of 6'));
  });

  it('plays from what it shows, after a scrub and after the end', async () => {
    render(player(syntheticNight(1)));
    const end = Number(slider().max);
    // Past the only burst, where the outcome is shown: Play starts over.
    fireEvent.change(slider(), { target: { value: '3000' } });
    expect(position()).toBe(end);
    await userEvent.click(button('Play'));
    expect(position()).toBe(0);
    // Late in the burst, shown whole: Play gives it all of its time.
    fireEvent.change(slider(), { target: { value: '2600' } });
    const burst = position();
    await userEvent.click(button('Play'));
    pass(1_000);
    expect(position()).toBe(burst);
    // The outcome is up when the burst is over, and the playing with it.
    pass(1_000);
    expect(position()).toBe(end);
    expect(button('Play')).toBeVisible();
  });

  it('plays as a few stills, not as a moving slider', async () => {
    render(player(syntheticNight(300)));
    await userEvent.click(button('Play'));
    const seen = new Set<number>();
    for (let t = 0; t < 15_000; t += 100) {
      seen.add(position());
      pass(100);
    }
    expect(seen.size).toBe(8);
    // The map is painted when the still changes, not on every frame.
    expect(painted.mock.calls.length).toBeLessThan(20);
  });
});

describe('isolation', () => {
  it('calls nothing and publishes nothing from the first frame to the last', async () => {
    const used = vi.fn(() => {
      throw new Error('the recap reached out');
    });
    for (const name of ['fetch', 'XMLHttpRequest', 'EventSource', 'WebSocket']) {
      vi.stubGlobal(name, used);
    }
    const leave = subscribeLiveEvents(used);
    render(player(syntheticNight(300)));
    await userEvent.click(button('Play'));
    pass(16_000);
    await userEvent.click(button('Restart'));
    await userEvent.click(button('Skip to end'));
    leave();
    expect(used).not.toHaveBeenCalled();
  });

  it('imports neither the client nor the live events', () => {
    const files = import.meta.glob<string>(['./**/*.{ts,tsx}', '!./**/*.test.*'], {
      query: '?raw',
      import: 'default',
      eager: true,
    });
    expect(Object.keys(files).length).toBeGreaterThan(8);
    const outside = Object.values(files).flatMap((text) =>
      [...text.matchAll(/from '((?:\.\.\/)+[a-z][^']*)'/g)].map((m) =>
        (m[1] ?? '').replace(/^(\.\.\/)+/, ''),
      ),
    );
    expect([...new Set(outside)].sort()).toEqual([
      'atlas/camera',
      'atlas/layout',
      'components/Button',
      'fixture',
      'index',
      'theme/initial',
      'theme/theme',
      'theme/theme-context',
    ]);
  });
});
