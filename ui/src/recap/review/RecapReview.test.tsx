import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { expect, it } from 'vitest';

import { rulesOf } from '../../briefing/rediscovery/exclusions';
import { ThemeProvider } from '../../theme/theme';
import { boundsOf, endsOf, step } from './days';
import { historyWithout } from './exclusions';
import { RecapReview, shareReader, type RecapReviewProps } from './index';
import { RECAP, SCOPES, SESSION, SMALL, World } from './testing';

function view(world = new World(), props: Partial<RecapReviewProps> = {}) {
  return (
    <ThemeProvider>
      <MemoryRouter>
        <RecapReview
          {...RECAP}
          session={SESSION}
          readShare={shareReader(world.api, SCOPES)}
          {...props}
        />
      </MemoryRouter>
    </ThemeProvider>
  );
}
const year = () => userEvent.click(screen.getByRole('radio', { name: 'Year' }));

it.each([
  ['week', '2026-12-25', '2026-12-21', '2026-12-27'],
  ['week', '2026-12-27', '2026-12-21', '2026-12-27'],
  ['week', '2027-01-01', '2026-12-28', '2027-01-03'],
  ['year', '2028-02-29', '2028-01-01', '2028-12-31'],
] as const)('places a %s around %s', (kind, day, from, through) => {
  expect(boundsOf(kind, day)).toEqual({ from, through });
  expect(boundsOf(kind, step(kind, day, 'earlier')).through < from).toBe(true);
  expect(step(kind, step(kind, day, 'earlier'), 'later')).toBe(from);
});

it('compares the day before the period with its last day, or with today', () => {
  const week = boundsOf('week', '2026-12-25');
  expect(endsOf(week, '2026-12-25')).toEqual({ before: '2026-12-20', after: '2026-12-25' });
  expect(endsOf(week, '2027-02-01')).toEqual({ before: '2026-12-20', after: '2026-12-27' });
});

it('briefing-3: shows the private week and year, and says what was not covered', async () => {
  const world = new World();
  render(view(world));
  expect(screen.getByRole('heading', { name: 'Weekly recap' })).toBeVisible();
  expect(screen.getByText('Harbor kept Swift as its courier.')).toBeVisible();
  expect(screen.queryByText(/Refunds now follow/)).toBeNull();
  expect(screen.getByText('Partial coverage')).toBeVisible();
  await year();
  expect(screen.getByRole('heading', { name: 'Annual review · 2026' })).toBeVisible();
  expect(screen.getByText(/Refunds now follow/)).toBeVisible();
  // One of the year's milestones, on its own day and with its lines to open.
  const milestone = screen.getByRole('heading', { name: 'A personal milestone' }).closest('li');
  if (!milestone) throw new Error('no milestone');
  await userEvent.click(within(milestone).getByRole('button', { name: /Inspect sources/ }));
  expect(within(milestone).getAllByText(/team\/harbor\//)).not.toHaveLength(0);
  expect(world.calls).toEqual([]);
});

it('goes to earlier periods and back, and never past today', async () => {
  const user = userEvent.setup();
  render(view());
  const later = screen.getByRole('button', { name: 'Later week' });
  expect(later).toHaveAttribute('aria-disabled', 'true');
  await user.click(later);
  expect(screen.getByText(/^2026-12-21 – 2026-12-27/)).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Earlier week' }));
  expect(screen.getByText(/^2026-12-14 – 2026-12-20/)).toBeVisible();
  expect(later).toHaveAttribute('aria-disabled', 'false');
  await user.click(later);
  expect(later).toHaveFocus();
  expect(screen.getByText(/^2026-12-21 – 2026-12-27/)).toBeVisible();
});

it('hides sources, milestones and the export while it is shown to others', async () => {
  render(view());
  await userEvent.click(screen.getByRole('checkbox', { name: /Hide sources/ }));
  expect(screen.getByText(/Private presentation/)).toBeVisible();
  expect(screen.queryByRole('button', { name: /Inspect sources|public picture/ })).toBeNull();
  expect(screen.queryByRole('heading', { name: 'Milestones' })).toBeNull();
});

it('takes the recap off the page for the export, and gives focus and period back', async () => {
  const user = userEvent.setup();
  const world = new World();
  render(view(world));
  await user.click(screen.getByRole('button', { name: 'Earlier week' }));
  expect(world.calls).toEqual([]);
  await user.click(screen.getByRole('button', { name: /public picture/ }));
  expect(screen.getByRole('heading', { name: 'Make a public picture' })).toHaveFocus();
  expect(await screen.findByText(/2026-12-14 – 2026-12-20/)).toBeVisible();
  expect(world.calls).toContain('graph org 2026-12-13');
  expect(document.body).not.toHaveTextContent(/Swift|courier|handoff/i);
  await user.click(screen.getByRole('button', { name: 'Back to the recap' }));
  expect(screen.getByRole('button', { name: /public picture/ })).toHaveFocus();
  expect(screen.getByText(/^2026-12-14 – 2026-12-20/)).toBeVisible();
});

it('closes the export when the reach changes', async () => {
  const page = render(view());
  await userEvent.click(screen.getByRole('button', { name: /public picture/ }));
  const { read } = SESSION.vaults;
  const session = {
    ...SESSION,
    vaults: { ...SESSION.vaults, read: read.filter((vault) => vault !== SMALL) },
  };
  page.rerender(view(new World(), { session }));
  expect(screen.queryByRole('heading', { name: 'Make a public picture' })).toBeNull();
  expect(screen.getByRole('heading', { name: 'Weekly recap' })).toBeVisible();
});

it.each([
  ['word of the summary', { words: ['refunds NOW'] }],
  ['word of a line behind it', { words: ['winter trial'] }],
  ['note behind it', { notes: ['decisions/Courier.md'] }],
  ['folder behind it', { folders: ['decisions'] }],
  ['category behind it', { categories: ['decision'] }],
])('withholds a claim with an excluded %s', async (_name, exclusions) => {
  const readSource: RecapReviewProps['readSource'] = (loc) => {
    const line = RECAP.readSource(loc);
    return loc.line_id === 'c3'
      ? { excerpt: `- [decision] ${line.excerpt}`, provenance: 'stated' }
      : { ...line, provenance: 'stated' };
  };
  render(view(new World(), { exclusions, readSource }));
  await year();
  expect(screen.queryByText(/Refunds now follow/)).toBeNull();
});

it('claims no first over what the exclusions took out', async () => {
  const { history } = RECAP.milestones;
  expect(historyWithout(history, rulesOf({}))).toBe(history);
  expect(historyWithout(history, rulesOf({ words: ['zebra'] })).notes.complete).toBe(true);
  const less = historyWithout(history, rulesOf({ notes: ['research/Tides.md'] }));
  expect(less.notes.complete).toBe(false);
  expect(less.notes.records.map((note) => note.path)).not.toContain('research/Tides.md');

  render(view(new World(), { exclusions: { notes: ['research/Tides.md'] } }));
  await year();
  expect(screen.queryByRole('heading', { name: 'A personal milestone' })).toBeNull();
  expect(document.body).not.toHaveTextContent('Tides');
});

it('leaves milestones out of the highlights for whoever stopped them', async () => {
  render(view());
  await year();
  expect(screen.getByRole('heading', { name: 'A personal milestone' })).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: 'Stop showing milestones' }));
  expect(screen.queryByRole('heading', { name: 'A personal milestone' })).toBeNull();
});
