import type { ReactNode } from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';

import { useTheme } from '../../theme/theme-context';
import { ThemeProvider } from '../../theme/theme';
import { MOTION_KEY } from '../../theme/initial';
import { citationExample as citation, readExample } from './examples';
import { Handoff, type HandoffProps } from './index';

const camera = { x: 12, y: 32, zoom: 2 };
const { source, destination } = citation;

function show(patch: Partial<HandoffProps> = {}, controls?: ReactNode) {
  const map = document.createElement('div');
  const props: HandoffProps = {
    map,
    camera,
    viewport: { width: 320, height: 160 },
    transfer: citation,
    isReadable: () => true,
    onOpen: vi.fn(),
    onReturn: vi.fn(),
    ...patch,
  };
  const content = (next: Partial<HandoffProps> = {}) => (
    <>
      <Handoff {...props} {...next} />
      {controls}
    </>
  );
  const view = render(content(), { wrapper: ThemeProvider });
  return {
    map,
    onOpen: props.onOpen,
    onReturn: props.onReturn,
    update: (next: Partial<HandoffProps>) => {
      view.rerender(content(next));
    },
  };
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it('holds the source, traces the existing Atlas arc in reverse, then settles', async () => {
  vi.useFakeTimers();
  const { map, update } = show();
  const dot = () => map.querySelector('[data-traveller]');
  expect(dot()).toHaveAttribute('cx', '60');
  await act(() => vi.advanceTimersByTime(160));
  expect(dot()).toHaveAttribute('cx', '60');
  update({ transfer: { ...citation } });
  await act(() => vi.advanceTimersByTime(640));
  expect(dot()).toHaveAttribute('cx', '160');
  expect(dot()).toHaveAttribute('cy', '68');
  await act(() => vi.advanceTimersByTime(640));
  expect(dot()).toHaveAttribute('cx', '260');
  expect(map.querySelector('path')).toHaveAttribute('d', 'M60 80 Q160 56 260 80');
  expect(vi.getTimerCount()).toBe(0);
});

it('shows only a read, with no path, receiving record, or tool call', () => {
  const request = vi.spyOn(globalThis, 'fetch');
  const { map } = show({ transfer: readExample });
  expect(screen.getByText('Recorded read')).toBeVisible();
  expect(screen.getByText(/Finch read/)).toHaveTextContent(/Scout/);
  expect(screen.queryByRole('button', { name: /destination/i })).toBeNull();
  expect(map.querySelector('circle')).toBeTruthy();
  expect(map.querySelector('path')).toBeNull();
  expect(request).not.toHaveBeenCalled();
});

it('lets a reader inspect both exact records and explicitly restore the initial view', async () => {
  const user = userEvent.setup();
  const { map, update, onOpen, onReturn } = show();
  expect(screen.getByText('Cited use')).toBeVisible();
  expect(screen.getByText('Written at')).toBeVisible();
  expect(screen.getByText('Used at')).toBeVisible();
  for (const stamp of [citation.writtenAt, citation.readAt, citation.usedAt]) {
    expect(screen.getByText(stamp)).toBeVisible();
  }
  await user.tab();
  await user.keyboard('{Enter}');
  expect(onOpen).toHaveBeenCalledWith(source.loc);
  expect(map.childElementCount).toBe(0);
  update({ camera: { ...camera, zoom: 4 } });
  await user.tab();
  await user.keyboard(' ');
  expect(onOpen).toHaveBeenLastCalledWith(destination.loc);
  expect(onReturn).not.toHaveBeenCalled();
  await user.tab();
  await user.keyboard('{Enter}');
  expect(onReturn).toHaveBeenCalledWith(camera);
});

it('withdraws the entire presentation when evidence or either permission disappears', () => {
  vi.useFakeTimers();
  const { map, update } = show();
  for (const change of [
    { transfer: null },
    { transfer: { ...citation, edge: null } },
    {
      transfer: {
        ...citation,
        edge: { ...citation.edge, to: { ...source.loc, lines: [10, 12] as [number, number] } },
      },
    },
    {
      transfer: {
        ...citation,
        edge: { ...citation.edge, from: { ...destination.loc, checksum: source.loc.checksum } },
      },
    },
    { transfer: { ...citation, edge: { ...citation.edge, to: { ...source.loc, vault: 'org' } } } },
    {
      transfer: {
        ...citation,
        edge: { ...citation.edge, from: { ...destination.loc, line_id: 'other' } },
      },
    },
    {
      isReadable: (loc: { note: string }) => loc.note !== destination.loc.note,
    },
    { isReadable: (loc: { note: string }) => loc.note !== source.loc.note },
  ]) {
    update({});
    expect(map.querySelector('svg')).toBeTruthy();
    update(change);
    expect(map.childElementCount).toBe(0);
    expect(document.body).toHaveTextContent('');
    expect(vi.getTimerCount()).toBe(0);
  }
});

it('keeps collocated records separate in text and avoids motion across a crowd', () => {
  const frame = vi.spyOn(window, 'requestAnimationFrame');
  const { map } = show({
    transfer: { ...citation, destination: { ...destination, point: source.point } },
  });
  expect(screen.getByRole('button', { name: /Source.*Juniper launch/ })).toBeVisible();
  expect(screen.getByRole('button', { name: /Destination.*Rollback rehearsal/ })).toBeVisible();
  expect(map.querySelector('path, text')).toBeNull();
  expect(frame).not.toHaveBeenCalled();
});

it('labels offscreen endpoints without relocating them or moving the camera', () => {
  const { map, onReturn, update } = show({ viewport: { width: 180, height: 160 } });
  expect(screen.getAllByText('Off map')).toHaveLength(1);
  expect(map.querySelector('[data-destination]')).toBeNull();
  update({ viewport: { width: 40, height: 40 } });
  expect(screen.getAllByText('Off map')).toHaveLength(2);
  expect(map.childElementCount).toBe(0);
  expect(onReturn).not.toHaveBeenCalled();
});

it('shows linked action even without a recorded read and honors reduced motion', () => {
  window.localStorage.setItem(MOTION_KEY, 'reduce');
  const frame = vi.spyOn(window, 'requestAnimationFrame');
  const { map } = show({ transfer: { ...citation, strength: 'action', readAt: undefined } });
  expect(screen.getByText('Linked action')).toBeVisible();
  expect(screen.queryByText(citation.readAt)).toBeNull();
  expect(map.querySelector('[data-traveller]')).toHaveAttribute('cx', '260');
  expect(frame).not.toHaveBeenCalled();
});

it.each(['pointerdown', 'wheel', 'keydown'])(
  'yields to %s without taking the camera back',
  (type) => {
    vi.useFakeTimers();
    const { map, update, onReturn } = show();
    if (type === 'keydown') fireEvent.keyDown(map, { key: 'ArrowRight', shiftKey: true });
    else fireEvent(map, new Event(type));
    expect(map.childElementCount).toBe(0);
    update({});
    expect(map.childElementCount).toBe(0);
    expect(vi.getTimerCount()).toBe(0);
    expect(onReturn).not.toHaveBeenCalled();
    expect(screen.getByText('Cited use')).toBeVisible();
  },
);

it('also stops on camera movement outside the map until the next selection', () => {
  const { map, update } = show();
  update({ camera: { ...camera, x: 400 } });
  update({});
  expect(map.childElementCount).toBe(0);
  update({ transfer: readExample });
  expect(map.querySelector('circle')).toBeTruthy();
});

it('accepts a citation edge from the graph, but no unrelated or truncated path', () => {
  const edge = {
    kind: 'citation' as const,
    from: { vault: destination.loc.vault, note: destination.loc.note },
    to: { vault: source.loc.vault, note: source.loc.note },
  };
  const { map, update } = show({ transfer: { ...citation, edge } });
  expect(map.querySelector('path')).toBeTruthy();
  update({ transfer: { ...citation, edge: { ...edge, kind: 'relation' } } });
  expect(map.childElementCount).toBe(0);
  update({ transfer: { ...citation, edge: { ...edge, cut: true } } });
  expect(map.childElementCount).toBe(0);
});

it('keeps the marks while tabbing from the map to the explanation', () => {
  const { map } = show();
  for (const key of ['Tab', 'Shift', 'Alt', 'Control', 'Meta']) fireEvent.keyDown(map, { key });
  expect(map.querySelector('[data-traveller]')).toBeTruthy();
});

it('finishes an active flight immediately when motion is reduced', async () => {
  vi.useFakeTimers();
  function MotionSwitch() {
    const { setMotion, reducedMotion } = useTheme();
    return (
      <button onClick={() => setMotion(reducedMotion ? 'full' : 'reduce')}>Toggle motion</button>
    );
  }
  const cancel = vi.spyOn(window, 'cancelAnimationFrame');
  const frame = vi.spyOn(window, 'requestAnimationFrame');
  const { map } = show({}, <MotionSwitch />);
  await act(() => vi.advanceTimersByTime(800));
  const dot = map.querySelector('[data-traveller]');
  expect(dot).toHaveAttribute('cx', '160');
  const pending: unknown = frame.mock.results.at(-1)?.value;
  frame.mockClear();
  for (const toggle of ['reduce', 'full']) {
    fireEvent.click(screen.getByRole('button', { name: 'Toggle motion' }));
    expect(document.documentElement.dataset['motion']).toBe(toggle);
    expect(dot).toHaveAttribute('cx', '260');
    expect(cancel).toHaveBeenCalledWith(pending);
    expect(frame).not.toHaveBeenCalled();
  }
});
