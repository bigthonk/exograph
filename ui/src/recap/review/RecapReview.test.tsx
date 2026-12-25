import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { expect, it } from 'vitest';

import type { NoteLoc } from '../../api/generated';
import { rulesOf, type Exclusions } from '../../briefing/rediscovery/exclusions';
import { ThemeProvider } from '../../theme/theme';
import { boundsOf, endsOf, step } from './days';
import { historyWithout, withoutExcluded, type SourceLine } from './exclusions';
import { RecapReview, shareReader, type RecapReviewProps } from './index';
import { RECAP, SCOPES, SESSION, SMALL, VAULT, World } from './testing';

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

it('keeps sources hidden over a new session, until the viewer shows them', async () => {
  const world = new World();
  const page = render(view(world));
  await userEvent.click(screen.getByRole('checkbox', { name: /Hide sources/ }));
  world.revoke(SMALL);
  page.rerender(view(world, { session: world.session }));
  expect(screen.getByRole('checkbox', { name: /Hide sources/ })).toBeChecked();
  expect(screen.queryByRole('button', { name: /Inspect sources|public picture/ })).toBeNull();
  await userEvent.click(screen.getByRole('checkbox', { name: /Hide sources/ }));
  expect(screen.getByRole('button', { name: /public picture/ })).toBeVisible();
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

it.each<[string, Exclusions, Partial<SourceLine>?]>([
  ['word of the summary', { words: ['refunds NOW'] }],
  ['word of a line behind it', { words: ['winter trial'] }],
  ['note behind it', { notes: ['decisions/Courier.md'] }],
  ['folder behind it', { folders: ['decisions'] }],
  ['category behind it', { categories: ['Salary'] }, { category: 'salary' }],
  ['category in its brackets', { categories: ['salary'] }, { excerpt: '- [salary] Up again' }],
  ['word in the title behind it', { words: ['salary'] }, { title: 'Salary talks' }],
  ['source behind it', { folders: ['people'] }, { cites: [{ note: 'people/bob', title: 'Bob' }] }],
  ['title of a source', { words: ['salary'] }, { cites: [{ note: 'x.md', title: 'My salary' }] }],
  ['title nobody told', { words: ['zebra'] }, { cites: [{ note: 'x.md', title: undefined }] }],
  [
    'word in a path nobody told',
    { words: ['zebra'] },
    { cites: [{ note: undefined, title: 'X' }] },
  ],
  ['path nobody told', { folders: ['zebra'] }, { cites: [{ note: undefined, title: 'X' }] }],
])('withholds a claim with an excluded %s', async (_name, exclusions, change = {}) => {
  // Only the exclusion takes it away: the same line shows without one.
  const readSource: RecapReviewProps['readSource'] = (loc) => {
    const line = RECAP.readSource(loc);
    return loc.line_id === 'c3' ? { ...line, ...change } : line;
  };
  const page = render(view(new World(), { readSource }));
  await year();
  expect(screen.getByText(/Refunds now follow/)).toBeVisible();
  page.unmount();
  render(view(new World(), { exclusions, readSource }));
  await year();
  expect(screen.queryByText(/Refunds now follow/)).toBeNull();
});

it('claims no first over what the exclusions took out', async () => {
  const { history } = RECAP.milestones;
  expect(historyWithout(history, rulesOf({}), [VAULT])).toBe(history);
  expect(historyWithout(history, rulesOf({ categories: ['zebra'] }), [VAULT]).notes.complete).toBe(
    true,
  );
  const less = historyWithout(history, rulesOf({ notes: ['research/Tides.md'] }), [VAULT]);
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

it('shows nothing that rests on a vault out of reach, whatever the host can still read', async () => {
  const world = new World();
  const page = render(view(world));
  expect(screen.getByText('Harbor kept Swift as its courier.')).toBeVisible();
  world.revoke(VAULT);
  page.rerender(view(world, { session: world.session }));
  expect(screen.getByRole('heading', { name: 'Weekly recap' })).toBeVisible();
  expect(document.body).not.toHaveTextContent(/swift|courier|refund|harbor/i);
  await year();
  expect(document.body).not.toHaveTextContent(/swift|courier|refund|harbor/i);
});

it('drops a claim for one line out of reach, also one against it', () => {
  const loc = (vault: string): NoteLoc => ({ vault, note: 'x.md', line_id: vault, checksum: 'x' });
  const base = { theme: 'decision', origin: 'new', at: '2026-12-23' } as const;
  const claim = (summary: string, sources: NoteLoc[], conflicts: NoteLoc[] = []) => ({
    ...{ ...base, summary, sources, conflicts },
  });
  const { readSource } = withoutExcluded(
    { evidence: [], readSource: RECAP.readSource },
    rulesOf({}),
    ['org'],
  );
  expect([readSource(loc('org'))?.excerpt, readSource(loc(VAULT))]).toEqual([
    'line org',
    undefined,
  ]);
  const session = { ...SESSION, vaults: { read: ['org'], write: [] } };
  for (const evidence of [
    [claim('Mixed.', [loc('org'), loc(VAULT)])],
    [claim('Mixed.', [loc('org')], [loc(VAULT)])],
  ]) {
    const page = render(view(new World(), { session, evidence }));
    expect(screen.queryByText('Mixed.')).toBeNull();
    page.unmount();
  }
  render(view(new World(), { session, evidence: [claim('Mixed.', [loc('org')])] }));
  expect(screen.getByText('Mixed.')).toBeVisible();
});

it('drops a number, or the one it is compared with, when a line behind it is out of reach', () => {
  const world = new World();
  world.revoke(VAULT);
  const number = (at: string, from: string, through: string, value: number, vault: string) => ({
    ...({ theme: 'decision', origin: 'new', at, summary: 'Counted.' } as const),
    ...{ measure: 'Decisions, in all', scope: 'all', timeZone: RECAP.timeZone, value },
    coverage: { from, through, complete: true },
    sources: [{ vault, note: 'x.md', line_id: 'x', checksum: 'x' }],
  });
  const shown = (now: string, prior: string) => {
    const metrics = [
      number('2026-12-13', '2026-12-07', '2026-12-13', 71, prior),
      number('2026-12-20', '2026-12-14', '2026-12-20', 83, now),
    ];
    const coverage = { from: '2026-01-01', through: '2026-12-31', complete: true };
    const props = { session: world.session, evidence: [], metrics, coverage, today: '2026-12-20' };
    const page = render(view(world, props));
    const text = document.body.textContent;
    page.unmount();
    return [text.includes('83'), text.includes('71')];
  };
  expect(shown('org', 'org')).toEqual([true, true]);
  expect(shown('org', VAULT)).toEqual([true, false]);
  expect(shown(VAULT, 'org')).toEqual([false, false]);
});

it.each([false, true])(
  'does not go back to a recap whose access the export saw end (%s)',
  async (down) => {
    const user = userEvent.setup();
    const world = new World();
    const page = render(view(world));
    await user.click(screen.getByRole('button', { name: /public picture/ }));
    await screen.findByRole('checkbox', { name: /team\/harbor/ });
    world.revoke(VAULT);
    // The session may be all that the server still answers.
    if (down)
      world.change = () => {
        throw new Error('gone');
      };
    await user.click(screen.getByRole('checkbox', { name: /team\/harbor/ }));
    await user.click(screen.getByRole('button', { name: /^Approve/ }));
    await screen.findAllByText(down ? /could not be checked/ : /nothing was kept/);
    // The page still holds the old session.
    await user.click(screen.getByRole('button', { name: 'Back to the recap' }));
    expect(screen.getByRole('heading', { name: 'Weekly recap' })).toBeVisible();
    expect(screen.getByText(/Your access changed after this recap was read/)).toBeVisible();
    expect(document.body).not.toHaveTextContent(/swift|courier|refund|harbor/i);
    await year();
    expect(document.body).not.toHaveTextContent(/swift|courier|refund|harbor/i);
    page.rerender(view(world, { session: world.session }));
    expect(screen.queryByText(/Your access changed/)).toBeNull();
  },
);

it('shows nothing once the server answers the export for somebody else', async () => {
  const user = userEvent.setup();
  const world = new World();
  render(view(world));
  world.session = { ...SESSION, caller: { ...SESSION.caller, actor: 'person:bob' } };
  await user.click(screen.getByRole('button', { name: /public picture/ }));
  await screen.findByText(/could not be checked/);
  await user.click(screen.getByRole('button', { name: 'Back to the recap' }));
  expect(document.body).not.toHaveTextContent(/swift|courier|refund|harbor|bob/i);
});

it('keeps no line of the history that could hold what is excluded', () => {
  const { history } = RECAP.milestones;
  const told = (
    change: (id: string) => string | undefined,
    titles: Record<string, string> = {},
  ) => {
    const records = history.notes.records.map((note) => {
      const lines = note.lines.map((line, i) => ({
        ...line,
        loc: { ...line.loc, lines: [i + 1, i + 1] as [number, number] },
      }));
      const text = lines.flatMap(({ loc }) => {
        const words = change(loc.line_id ?? '');
        return words === undefined ? [] : [[loc.lines[0], words] as const];
      });
      return { ...note, title: titles[note.path] ?? note.title, lines, text: new Map(text) };
    });
    const source = { vault: VAULT, path: 'sources/swift.md', title: 'Call with Swift', lines: [] };
    const sources = { ...source, title: titles[source.path] ?? source.title };
    return { ...history, notes: { ...history.notes, records: [...records, sources] } };
  };
  const left = (given: typeof history, exclusions: Exclusions) =>
    historyWithout(given, rulesOf(exclusions), [VAULT]).notes.records.flatMap((note) =>
      note.lines.map(({ loc }) => loc.line_id),
    );
  const all = ['c1', 'c2', 'c3', 'r1', 'r2', 't1'];
  const words = { words: ['zebra'] };
  expect(
    left(
      told(() => 'a line'),
      words,
    ),
  ).toEqual(all);
  // A line without its text, or with the word in it.
  expect(
    left(
      told((id) => (id === 'r1' ? undefined : 'a line')),
      words,
    ),
  ).not.toContain('r1');
  expect(
    left(
      told((id) => (id === 'r1' ? 'a zebra' : 'a line')),
      words,
    ),
  ).not.toContain('r1');
  // The word is in the title of the source that c1 cites by title and c3 by path.
  const swift = { 'sources/swift.md': 'Zebra call' };
  expect(
    left(
      told(() => 'a line', swift),
      words,
    ),
  ).toEqual(['c2', 'r1', 'r2', 't1']);
  // The folder of a source that is cited by its title.
  expect(
    left(
      told(() => 'a line'),
      { folders: ['sources'] },
    ),
  ).toEqual(['c2', 'r1', 'r2', 't1']);
  // A line that only links to a note of an excluded folder, by its title.
  const links = told((id) => (id === 't1' ? 'See [[Refunds]]' : 'a line'));
  expect(
    left(
      told(() => 'a line'),
      { folders: ['decisions'] },
    ),
  ).toEqual(['t1']);
  expect(left(links, { folders: ['decisions'] })).toEqual([]);
  // A source that was not given has no title or folder that is known.
  expect(left(history, { folders: ['zebra'] })).toEqual(['c2', 'r1', 'r2', 't1']);
});

it('lets nothing out of reach decide what is shown, not even by an exclusion it matches', async () => {
  const { milestones } = RECAP;
  const { notes } = milestones.history;
  const [like] = notes.records;
  if (!like) throw new Error('no note');
  const secret = {
    ...like,
    vault: 'team/leviathan',
    lines: like.lines.map((line) => ({ ...line, category: 'secret' })),
  };
  const history = {
    ...milestones.history,
    notes: { ...notes, records: [...notes.records, secret] },
  };
  const props = { milestones: { ...milestones, history } };
  render(view(new World(), { ...props, exclusions: { categories: ['secret'] } }));
  await year();
  expect(screen.getByRole('heading', { name: 'A personal milestone' })).toBeVisible();
});
