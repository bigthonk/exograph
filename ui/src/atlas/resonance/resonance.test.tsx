import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { MOTION_KEY } from '../../theme/initial';
import { ThemeProvider } from '../../theme/theme';
import { classify, type ResonanceInput } from './classify';
import { Example } from './example/Example';
import { answers, burst, CLAIM, COPIED, DISPUTED, REINFORCED, VISIT, type Memory } from './testing';
import { Resonance } from './Resonance';
import { ResonanceExplanation } from './ResonanceExplanation';
import { ResonanceMark } from './ResonanceMark';
import { INK_MS } from './useArrival';
import { NEWS } from './words';

const of = (memory: Memory, more: Partial<ResonanceInput> = {}, hidden: string[] = []) =>
  classify({ claim: CLAIM, ...answers(memory, hidden), ...more });

function Address() {
  const { pathname, search } = useLocation();
  return <output>{pathname + search}</output>;
}
const page = (ui: React.ReactNode) => (
  <ThemeProvider>
    <MemoryRouter>
      {ui}
      <Address />
    </MemoryRouter>
  </ThemeProvider>
);
const ink = () => document.querySelectorAll('.resonance-ink').length;
const rings = () => document.querySelector('svg[data-rings]')?.getAttribute('data-rings');
const said = () => screen.getAllByRole('status')[0]?.textContent;

describe('the ink', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });
  const pass = (ms: number) => {
    act(() => {
      vi.advanceTimersByTime(ms);
    });
  };

  it('spreads once when a separate origin comes, and leaves its rings', () => {
    const { rerender } = render(page(<Resonance resonance={of(COPIED)} />));
    expect([ink(), rings(), said()]).toEqual([0, '0', '']);
    rerender(page(<Resonance resonance={of(REINFORCED)} />));
    expect([ink(), rings()]).toEqual([3, '2']);
    expect(said()).toBe(NEWS);
    pass(INK_MS);
    expect([ink(), rings()]).toEqual([0, '2']);
    // The same answer again, as a new object, is no news.
    rerender(page(<Resonance resonance={of(REINFORCED)} />));
    expect(ink()).toBe(0);
  });

  it('is still when a view opens on a reinforced claim, unless it opens for the news', () => {
    const { unmount } = render(page(<Resonance resonance={of(REINFORCED)} />));
    expect([ink(), rings(), said()]).toEqual([0, '2', '']);
    unmount();
    render(page(<Resonance resonance={of(REINFORCED)} before={of(COPIED)} />));
    expect(ink()).toBe(3);
  });

  it('is still for a burst of duplicates, a contradiction and an endorsement', () => {
    const { rerender } = render(page(<Resonance resonance={of(REINFORCED)} />));
    for (const memory of [burst(REINFORCED, 'sources/pump-log.md', 200), DISPUTED]) {
      rerender(page(<Resonance resonance={of(memory)} />));
      expect([ink(), rings(), said()]).toEqual([0, '2', '']);
    }
  });

  it('is still while answers load, and compares the loaded ones across the gap', () => {
    const { rerender } = render(page(<Resonance resonance={of(COPIED, { partial: true })} />));
    rerender(page(<Resonance resonance={of(REINFORCED)} />));
    expect(ink()).toBe(0);
    const third = burst({ ...REINFORCED, 'sources/new.md': 'new' }, 'sources/new.md', 3);
    rerender(page(<Resonance resonance={of(COPIED, { partial: true })} />));
    rerender(page(<Resonance resonance={of(REINFORCED, { asOf: '2026-11-03' })} />));
    rerender(page(<Resonance resonance={of(third)} />));
    expect(said()).toBe(NEWS);
    expect([ink(), rings()]).toEqual([3, '3']);
  });

  it('does not start over for an origin that comes while it moves', () => {
    const { rerender } = render(page(<Resonance resonance={of(COPIED)} />));
    rerender(page(<Resonance resonance={of(REINFORCED)} />));
    const first = document.querySelector('.resonance-ink');
    pass(INK_MS / 2);
    const third = burst({ ...REINFORCED, 'sources/new.md': 'new' }, 'sources/new.md', 3);
    rerender(page(<Resonance resonance={of(third)} />));
    expect(document.querySelector('.resonance-ink')).toBe(first);
    expect(document.querySelectorAll('[data-fresh]')).toHaveLength(2);
    pass(INK_MS / 2);
    expect([ink(), rings()]).toEqual([0, '3']);
  });

  it('stops on a past day, and when what came is taken back', () => {
    const { rerender } = render(page(<Resonance resonance={of(COPIED)} />));
    rerender(page(<Resonance resonance={of(REINFORCED)} />));
    rerender(page(<Resonance resonance={of(REINFORCED, { asOf: '2026-11-06' })} />));
    expect([ink(), rings()]).toEqual([0, '2']);
    rerender(page(<Resonance resonance={of(COPIED)} />));
    rerender(page(<Resonance resonance={of(REINFORCED)} />));
    pass(INK_MS / 2);
    rerender(page(<Resonance resonance={of(COPIED)} />));
    expect(ink()).toBe(0);
    rerender(page(<Resonance resonance={of(REINFORCED)} />));
    expect(ink()).toBe(3);
    expect(document.querySelectorAll('[data-fresh]')).toHaveLength(1);
    expect(said()).toBe(NEWS);
    // It plays to its own end, not to that of the one before.
    pass(INK_MS - 1);
    expect(ink()).toBe(3);
    pass(1);
    expect(ink()).toBe(0);
  });

  it('forgets what came once it is not shared, not true or not of the day shown', () => {
    const { rerender } = render(page(<Resonance resonance={of(COPIED)} />));
    const came = NEWS;
    for (const after of [
      of(REINFORCED, {}, ['sources/night-visit.md']),
      of(COPIED),
      of(COPIED, { asOf: '2026-11-06' }),
    ]) {
      rerender(page(<Resonance resonance={of(REINFORCED)} />));
      expect(said()).toBe(came);
      pass(INK_MS);
      expect(said()).toBe(came);
      rerender(page(<Resonance resonance={after} />));
      expect(said()).toBe('');
      expect(document.body.innerHTML).not.toContain('night-visit');
      rerender(page(<Resonance resonance={of(COPIED)} />));
    }
    // Back from a past day, the old news is not told again.
    rerender(page(<Resonance resonance={of(REINFORCED)} />));
    rerender(page(<Resonance resonance={of(REINFORCED, { asOf: '2026-11-20' })} />));
    rerender(page(<Resonance resonance={of(REINFORCED)} />));
    expect([ink(), said()]).toEqual([0, '']);
  });

  it('says each arrival anew, and plays on when a copy of what came joins it', () => {
    const { rerender } = render(page(<Resonance resonance={of(COPIED)} />));
    rerender(page(<Resonance resonance={of(REINFORCED)} />));
    const first = screen.getByText(NEWS);
    // The same text under an earlier name: the origin gets another key.
    const joined = {
      ...REINFORCED,
      'sources/a-copy.md': 'Priya stood by the pump at 4 °C',
      'copy.md': [{ ...VISIT, id: 'c0b100000001', src: ['sources/a-copy.md'] }],
    };
    rerender(page(<Resonance resonance={of(joined)} />));
    expect([ink(), rings()]).toEqual([3, '2']);
    expect(document.querySelectorAll('[data-fresh]')).toHaveLength(1);
    expect(screen.getByText(NEWS)).toBe(first);
    pass(INK_MS);
    const third = burst({ ...joined, 'sources/new.md': 'new' }, 'sources/new.md', 1);
    rerender(page(<Resonance resonance={of(third)} />));
    expect(screen.getByText(NEWS)).not.toBe(first);
  });

  it('is told once when an origin goes and comes while the ink moves', () => {
    const third = burst({ ...REINFORCED, 'sources/new.md': 'new' }, 'sources/new.md', 1);
    const { rerender } = render(page(<Resonance resonance={of(REINFORCED)} />));
    for (const memory of [third, REINFORCED, third]) {
      rerender(page(<Resonance resonance={of(memory)} />));
    }
    expect(said()).toBe(NEWS);
    expect(document.querySelectorAll('[data-fresh]')).toHaveLength(1);
  });

  it('starts afresh for another claim', () => {
    const other = { ...of(REINFORCED), claim: { ...CLAIM, line_id: 'c1a100000002' } };
    const { rerender } = render(page(<Resonance resonance={of(COPIED)} />));
    rerender(page(<Resonance resonance={other} />));
    expect([ink(), said()]).toEqual([0, '']);
  });

  it('does not move under reduced motion: the new ring is only drawn heavier', () => {
    window.localStorage.setItem(MOTION_KEY, 'reduce');
    const { rerender } = render(page(<Resonance resonance={of(COPIED)} />));
    rerender(page(<Resonance resonance={of(REINFORCED)} />));
    expect([ink(), rings()]).toEqual([0, '2']);
    expect(document.querySelectorAll('[data-fresh]')).toHaveLength(1);
    expect(said()).not.toBe('');
    pass(INK_MS);
    expect(document.querySelectorAll('[data-fresh]')).toHaveLength(0);
  });

  it('is over when its last ring has faded', () => {
    render(page(<Resonance resonance={of(REINFORCED)} before={of(COPIED)} />));
    const ends = [...document.querySelectorAll<SVGElement>('.resonance-ink')].map(
      ({ style }) => parseInt(style.animationDuration) + parseInt(style.animationDelay),
    );
    expect(Math.max(...ends)).toBe(INK_MS);
  });
});

describe('the mark', () => {
  it('is named by its words, and has no rings when the claim is not reinforced', () => {
    render(page(<ResonanceMark resonance={of(COPIED)} />));
    expect(screen.getByRole('img', { name: 'One recorded origin' })).toBeInTheDocument();
    expect(rings()).toBe('0');
  });
});

describe('the explanation', () => {
  it('names no writer for a line that has none', () => {
    const memory = { ...REINFORCED, 'visit.md': [{ ...VISIT, by: 'agent:unknown' }] };
    render(page(<ResonanceExplanation resonance={of(memory)} />));
    expect(document.body).not.toHaveTextContent('by unknown');
  });

  it('opens and closes from the keyboard, and its links open the lines', async () => {
    const user = userEvent.setup();
    render(page(<Resonance resonance={of(REINFORCED)} />));
    const button = screen.getByRole('button', { name: 'Reinforced by 2 separate origins' });
    await user.tab();
    expect(button).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(button).toHaveAttribute('aria-expanded', 'true');
    await user.tab();
    expect(document.activeElement?.tagName).toBe('A');
    const line = screen.getByRole('link', { name: 'Priya watched the pump stop at 4 °C.' });
    line.focus();
    await user.keyboard('{Enter}');
    expect(screen.getAllByRole('status').at(-1)).toHaveTextContent(
      '/inspect?vault=team%2Fgarden&note=visit.md&line=715170000001',
    );
    button.focus();
    await user.keyboard(' ');
    expect(screen.queryByRole('region')).toBeNull();
  });

  it('says why, origin by origin, and that the claim keeps its mark', () => {
    render(page(<ResonanceExplanation resonance={of(REINFORCED)} />));
    const region = screen.getByRole('region', { name: 'Reinforced by 2 separate origins' });
    expect(region).toHaveTextContent('still reads: inferred.');
    const origins = within(screen.getByRole('list', { name: 'Origins' }));
    expect(origins.getByRole('link', { name: 'pump-log' })).toHaveAttribute(
      'href',
      '/inspect?vault=team%2Fgarden&note=sources%2Fpump-log.md',
    );
    expect(region).toHaveTextContent(
      'Confirmed by the digest. by scout, which cites The pump stopped in the cold. by digest',
    );
    expect(region).toHaveTextContent('The claim cites it.');
    expect(region).toHaveTextContent('does not show that the claim is true');
  });

  it('groups each other line under what it does', () => {
    render(page(<ResonanceExplanation resonance={of(DISPUTED)} />));
    const group = (name: string) => screen.getByRole('group', { name });
    expect(group('Contradict the claim')).toHaveTextContent('It ran at 3 °C on the bench.');
    expect(group('Repeat a counted origin')).toHaveTextContent('Confirmed by the digest.');
    expect(group('Agree without a source')).toHaveTextContent('I agree with this. by ben');
    expect(group('Origin uncertain')).toHaveTextContent('lead back round in a circle');
    expect(group('No longer count')).toHaveTextContent('Replaced on 2026-11-08');
  });

  it('shows a burst in short, and all of it when asked', async () => {
    const user = userEvent.setup();
    const memory = burst(REINFORCED, 'sources/pump-log.md', 30);
    render(page(<ResonanceExplanation resonance={of(memory)} />));
    const group = screen.getByRole('group', { name: 'Repeat a counted origin' });
    expect(within(group).getAllByRole('listitem')).toHaveLength(5);
    const more = within(group).getByRole('button', { name: /^Show all 32/ });
    await user.click(more);
    expect(within(group).getAllByRole('listitem')).toHaveLength(32);
    expect(more).toHaveFocus();
    expect(more).toHaveAttribute('aria-expanded', 'true');
  });

  it('tells a reader without the source neither its name nor how many there are', () => {
    const memory = {
      ...REINFORCED,
      'sources/second.md': 'x',
      'visit.md': [{ ...VISIT, src: ['sources/night-visit.md', 'sources/second.md'] }],
    };
    render(
      page(
        <Resonance
          defaultOpen
          resonance={of(memory, {}, ['sources/night-visit.md', 'sources/second.md'])}
        />,
      ),
    );
    expect(screen.getByRole('button', { name: 'One recorded origin' })).toBeInTheDocument();
    expect(document.body.innerHTML).not.toMatch(/night-visit|second/);
    expect(screen.getByRole('group', { name: 'Origin uncertain' })).toHaveTextContent(
      'it is missing, or not shared with you',
    );
  });

  it('keeps the day of the view on every link', () => {
    render(page(<ResonanceExplanation resonance={of(DISPUTED, { asOf: '2026-11-20' })} />));
    for (const link of screen.getAllByRole('link')) {
      expect(link.getAttribute('href')).toContain('as_of=2026-11-20');
    }
  });

  it('says that a source was edited, that code drifted, and why a claim no longer holds', () => {
    const memory = {
      ...REINFORCED,
      'visit.md': [
        {
          ...VISIT,
          served: { 'sources/night-visit.md': 'draft' },
          code: [`pump.rs@${'ab'.repeat(20)}`],
        },
      ],
    };
    const { rerender } = render(page(<ResonanceExplanation resonance={of(memory)} />));
    expect(screen.getByRole('region')).toHaveTextContent('This source was edited');
    expect(screen.getByRole('region')).toHaveTextContent('This code has changed');
    expect(screen.getByRole('link', { name: 'pump.rs' }).getAttribute('href')).toMatch(
      /^\/inspect\?anchor=code/,
    );
    rerender(page(<ResonanceExplanation resonance={of(REINFORCED, { asOf: '2026-11-01' })} />));
    expect(screen.getByRole('region', { name: 'Not current' })).toHaveTextContent(
      'Not current yet. It starts on 2026-11-02.',
    );
  });
});

it('runs the example', async () => {
  const user = userEvent.setup();
  render(page(<Example />));
  await user.click(screen.getByRole('button', { name: 'A visit adds a separate origin' }));
  expect(ink()).toBe(3);
  await user.click(screen.getByRole('button', { name: 'Reduced motion' }));
  expect(ink()).toBe(0);
});
