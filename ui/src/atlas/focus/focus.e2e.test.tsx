import '../../test/classic-atlas';
// The focused search as a person uses it, in the whole app: both ways in, the list that
// says what the map draws, what is said when there is nothing, too much or a failure,
// and the ways back (design spec 8.1, "Search notes on this map").

import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../../api/client';
import type { ReadResult, Session, SymbolInfo } from '../../api/generated';
import { publishMemoryChange } from '../../live/changes';
import { SESSION } from '../../test/fixtures';
import { answerFromWorld, makeFixtureWorld } from '../fixture';
import { graphClient, quietCanvas, renderApp } from '../test-helpers';
import { FakeMemory, threeHits, type FakeNote } from './testing';

const session: Session = { ...SESSION, vaults: { read: ['org', 'person/alice'], write: ['org'] } };
const world = makeFixtureWorld(['org'], 40);

function open(
  path: string,
  notes: FakeNote[] = threeHits(),
  vaults = ['org'],
  size = 40,
  /** Repositories that notes point at. */
  reefs: string[] = [],
) {
  const memory = new FakeMemory(notes);
  const held = vaults.length === 1 && size === 40 ? world : makeFixtureWorld(vaults, size);
  const graph = graphClient({
    session: { ...session, vaults: { read: [...vaults, 'person/alice'], write: ['org'] } },
    answer: (query) => {
      const answer = answerFromWorld(held, query);
      return query.vault === undefined
        ? {
            ...answer,
            vaults: [...answer.vaults, { id: 'person/alice', notes: 0 }],
            reefs: [...answer.reefs, ...reefs.map((repo) => ({ repo }))],
          }
        : answer;
    },
  });
  const router = renderApp({ ...graph, call: memory.call }, path);
  return { memory, router, user: userEvent.setup(), graphCalls: graph.graphCalls };
}

type Router = ReturnType<typeof open>['router'];
const address = (router: Router) => router.state.location.pathname + router.state.location.search;
// The first look at a view loads its code, which a busy machine takes its time over.
const PATIENT = { timeout: 4000 };
const field = () => screen.findByRole('textbox', { name: 'Search notes on this map' }, PATIENT);
const section = (name: RegExp) => screen.findByRole('region', { name }, PATIENT);
const cards = () =>
  [...screen.getByTestId('focus-map').querySelectorAll('[data-card]')].map((c) => [
    c.getAttribute('data-card'),
    c.getAttribute('title'),
  ]);
const row = (name: RegExp) =>
  within(screen.getByTestId('focus-list')).getByRole('button', { name, expanded: false });

const THREE = [
  ['match', 'Client retries'],
  ['match', 'Gateway limits'],
  ['match', 'Batch import rules'],
  ['source', 'Outage review'],
  ['code', 'spend_budget'],
];

async function expectThree() {
  await section(/^Matching notes \(3\)/);
  expect(cards().sort()).toEqual([...THREE].sort());
  expect(screen.getByTestId('focus-map').querySelectorAll('[data-edge="citation"]')).toHaveLength(
    2,
  );
  expect(screen.getByText(/^3 matching notes for “retry budget” in org$/)).toBeInTheDocument();
}

beforeEach(() => {
  quietCanvas();
});

describe('replaced lines on the map', () => {
  const orchid: FakeNote = {
    path: 'orchid.md',
    title: 'Orchid',
    lines: [
      {
        text: '@effective[2026-10-01,2026-12-31) Orchid opens on Monday.',
        from: '2026-10-01',
        to: '2026-12-31',
        replacedBy: [{ index: 1 }],
      },
      { text: 'Orchid opens on Tuesday.', from: '2026-10-20' },
    ],
  };

  it('marks a match on the old wording alone and links to the replacement', async () => {
    const { user } = open('/atlas', [orchid]);
    await user.type(await field(), 'Monday{Enter}');
    await section(/^Matching notes/);
    await user.click(row(/^Orchid/));
    const lines = screen.getByRole('list', { name: 'Matching lines' });
    expect(lines).toHaveTextContent('Monday');
    expect(lines).not.toHaveTextContent('Tuesday');
    expect(within(lines).getByText('superseded')).toBeVisible();
    const link = within(lines).getByRole('link', {
      name: 'Open replacement for “Orchid opens on Monday.”',
    });
    expect(link).toHaveAttribute('href', '/inspect?vault=org&note=orchid.md&line=orchid.md%3A1');
  });

  it('counts multiple replacements without choosing one or linking a cut location', async () => {
    const { user } = open('/atlas?q=Monday', [
      {
        ...orchid,
        lines: [
          { text: 'Monday morning', replacedBy: [{ index: 2 }, { index: 3 }] },
          { text: 'Monday evening', replacedBy: [{ index: 2, cut: true }] },
          { text: 'Tuesday' },
          { text: 'Wednesday' },
        ],
      },
    ]);
    await section(/^Matching notes/);
    await user.click(row(/^Orchid/));
    const lines = within(screen.getByRole('list', { name: 'Matching lines' }));
    expect(lines.getByText('superseded ×2')).toBeVisible();
    expect(lines.getByText('superseded')).toBeVisible();
    expect(lines.queryByRole('link')).toBeNull();
  });

  it('keeps the date on the link once the replacement starts', async () => {
    const { user } = open('/atlas?q=Monday&as_of=2026-10-20', [orchid]);
    await section(/^Matching notes/);
    await user.click(row(/^Orchid/));
    const lines = within(screen.getByRole('list', { name: 'Matching lines' }));
    expect(lines.getByText('superseded')).toBeVisible();
    expect(lines.getByRole('link')).toHaveAttribute(
      'href',
      '/inspect?vault=org&note=orchid.md&line=orchid.md%3A1&as_of=2026-10-20',
    );
  });

  it('marks shortened hits without assuming the replacement list is complete', async () => {
    const { user } = open('/atlas?q=Monday', [
      {
        ...orchid,
        lines: [
          { text: 'Monday morning', cut: true, replacedBy: [{ index: 2 }] },
          { text: 'Monday evening', cut: true, replacedBy: [{ index: 2 }, { index: 3 }] },
          { text: 'Tuesday' },
          { text: 'Wednesday' },
        ],
      },
    ]);
    await section(/^Matching notes/);
    await user.click(row(/^Orchid/));
    const lines = within(screen.getByRole('list', { name: 'Matching lines' }));
    expect(lines.getAllByText('superseded')).toHaveLength(2);
    expect(lines.queryByRole('link')).toBeNull();
  });

  it('drops an earlier answer when a linked replacement outside the map is gone', async () => {
    const { user, memory } = open('/atlas?q=Monday', [
      { ...orchid, lines: [{ text: 'Monday', replacedBy: [{ title: 'Dates', index: 0 }] }] },
      { title: 'Dates', path: 'dates.md', lines: [{ text: 'Tuesday' }] },
    ]);
    await section(/^Matching notes/);
    await user.click(row(/^Orchid/));
    expect(screen.getByRole('link', { name: /Open replacement/ })).toBeVisible();
    memory.remove('Dates');
    memory.before = (tool) => {
      if (tool === 'search') throw new ApiError(500, 'internal', 'broken');
    };
    act(() => {
      publishMemoryChange('look');
    });
    await screen.findByRole('alert', {}, PATIENT);
    expect(screen.queryByRole('link', { name: /Open replacement/ })).toBeNull();
  });

  it('leaves a match unmarked until its replacement starts, and gives the day', async () => {
    vi.useFakeTimers({
      toFake: ['Date', 'setTimeout', 'clearTimeout'],
      now: new Date(2027, 0, 13, 23, 58),
      shouldAdvanceTime: true,
    });
    try {
      const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
      const { memory } = open('/atlas?q=Monday', [
        {
          ...orchid,
          lines: [
            // Its own end is not the day it is replaced: the note, read whole, has that day.
            {
              text: '@effective[2026-10-01,2027-03-01) Orchid opens on Monday.',
              from: '2026-10-01',
              to: '2027-03-01',
              replacedBy: [{ index: 1 }],
            },
            { text: 'Orchid opens on Tuesday.', from: '2027-01-14' },
          ],
        },
      ]);
      await section(/^Matching notes/);
      await user.click(row(/^Orchid/));
      const lines = screen.getByRole('list', { name: 'Matching lines' });
      expect(lines).not.toHaveTextContent('superseded');
      expect(within(lines).getByText('Will be replaced from 2027-01-14')).toBeVisible();
      expect(within(lines).queryByRole('link')).toBeNull();
      const calls = memory.calls.length;
      act(() => {
        vi.advanceTimersByTime(3 * 60_000);
      });
      expect(within(lines).getByText('superseded')).toBeVisible();
      expect(within(lines).getByRole('link', { name: /^Open replacement/ })).toBeVisible();
      expect(lines).not.toHaveTextContent('Will be replaced');
      expect(memory.calls).toHaveLength(calls);
    } finally {
      vi.useRealTimers();
    }
  });

  it('gives the day also for a match the server sent no record of', async () => {
    const { memory, user } = open('/atlas', [
      { ...orchid, lines: [{ text: 'Monday' }, { text: 'Tuesday', from: '2999-01-14' }] },
    ]);
    const loc = (index: number) => ({
      vault: 'org',
      note: 'orchid.md',
      checksum: 'x',
      line_id: `orchid.md:${String(index)}`,
    });
    memory.extra = {
      hits: [{ loc: loc(0), scope: 'notes', score: 1, text: ['Monday'], superseded_by: [loc(1)] }],
    };
    await user.type(await field(), 'Monday{Enter}');
    await section(/^Matching notes/);
    await user.click(row(/^Orchid/));
    const lines = within(screen.getByRole('list', { name: 'Matching lines' }));
    expect(lines.getByText('Will be replaced from 2999-01-14')).toBeVisible();
    expect(lines.queryByText('superseded')).toBeNull();
  });

  it('takes the end of a line for no replacement when its text was not sent', async () => {
    const { memory, user } = open('/atlas', [{ ...orchid, lines: [{ text: 'Monday' }] }]);
    const loc = { vault: 'org', note: 'orchid.md', checksum: 'x', line_id: 'orchid.md:0' };
    const line = memory.answer('read', { vault: 'org', note: 'orchid.md' }) as ReadResult;
    memory.extra = {
      hits: [
        {
          loc,
          scope: 'notes',
          score: 1,
          line: { ...line.lines?.[0], valid: { from: '2026-10-01', to: '2999-03-01' } },
          superseded_by: [{ ...loc, note: 'dates.md', line_id: 'dates.md:0' }],
        },
      ],
    };
    await user.type(await field(), 'Monday{Enter}');
    await section(/^Matching notes/);
    await user.click(row(/^Orchid/));
    const lines = within(screen.getByRole('list', { name: 'Matching lines' }));
    expect(lines.getByText('superseded')).toBeVisible();
    expect(lines.queryByText(/Will be replaced/)).toBeNull();
  });

  it('counts and links the replacement that holds, and not one still to come', async () => {
    const { user } = open('/atlas?q=Monday', [
      {
        ...orchid,
        lines: [
          {
            text: 'Orchid opens on Monday.',
            from: '2026-10-01',
            to: '2026-10-20',
            replacedBy: [{ index: 2 }, { index: 1 }],
          },
          { text: 'Orchid opens on Tuesday.', from: '2026-10-20' },
          { text: 'Orchid opens on Sunday.', from: '2999-01-14' },
        ],
      },
    ]);
    await section(/^Matching notes/);
    await user.click(row(/^Orchid/));
    const lines = within(screen.getByRole('list', { name: 'Matching lines' }));
    expect(lines.getByText('superseded')).toBeVisible();
    expect(lines.getByRole('link', { name: /^Open replacement/ })).toHaveAttribute(
      'href',
      '/inspect?vault=org&note=orchid.md&line=orchid.md%3A1',
    );
    expect(lines.queryByText(/Will be replaced/)).toBeNull();
  });

  it('keeps the line current before its replacement starts', async () => {
    const { user } = open('/atlas?q=Monday&as_of=2026-10-19', [orchid]);
    await section(/^Matching notes/);
    await user.click(row(/^Orchid/));
    const lines = screen.getByRole('list', { name: 'Matching lines' });
    expect(lines).toHaveTextContent('Monday');
    expect(lines).not.toHaveTextContent('superseded');
    expect(within(lines).queryByRole('link')).toBeNull();
  });
});

describe('the three notes of issue 564', () => {
  it('are the same from the field on the map and from Search', async () => {
    const first = open('/atlas');
    await first.user.type(await field(), 'retry budget{Enter}');
    await expectThree();
    const there = address(first.router);
    // The field that was typed in still has the focus.
    expect(await field()).toHaveFocus();
    await act(() => first.router.navigate('/search?q=retry+budget'));
    await first.user.click(await screen.findByRole('link', { name: 'Show on Atlas' }));
    await expectThree();
    expect(address(first.router)).toBe(there);
  });

  it('say in the list what the map draws: who shares the evidence, and which way', async () => {
    const { user } = open('/atlas?q=retry+budget');
    await expectThree();
    expect(screen.getByTestId('focus-map')).toHaveAttribute('aria-hidden', 'true');
    expect(row(/^Outage review/)).toHaveTextContent('Source of Client retries, Gateway limits');
    expect(row(/Batch import rules/)).toHaveTextContent('No connections');
    await user.click(row(/Client retries.*1 citation, 1 code link/));
    const links = screen.getByRole('list', { name: 'Connections of Client retries' });
    expect(within(links).getByRole('button', { name: /cites Outage review/ })).toBeVisible();
    expect(
      within(links).getByRole('button', { name: /points to code spend_budget/ }),
    ).toBeVisible();
    expect(screen.getByRole('list', { name: 'Matching lines' })).toHaveTextContent(
      'The client spends its retry budget first',
    );
    const lit = screen.getByTestId('focus-map').querySelectorAll('[data-lit]');
    expect(lit).toHaveLength(2);
    const words = () =>
      [...screen.getByTestId('focus-map').querySelectorAll('[data-card]')]
        .map((c) => c.textContent)
        .filter((text) => /(cites it|it cites this|it points here)$/.test(text));
    expect(words().sort()).toEqual(['Outage reviewit cites this', 'spend_budgetit points here']);
    // On to the source, and from it to the note that shares it: the focus goes along.
    within(links)
      .getByRole('button', { name: /Outage review/ })
      .focus();
    await user.keyboard('{Enter}');
    expect(screen.getByRole('button', { name: /^Outage review/, expanded: true })).toHaveFocus();
    const cited = screen.getByRole('list', { name: 'Connections of Outage review' });
    expect(within(cited).getAllByRole('button')).toHaveLength(2);
    expect(words().sort()).toEqual(['Client retriescites it', 'Gateway limitscites it']);
    expect(screen.getByRole('link', { name: 'Open this source' })).toHaveAttribute(
      'href',
      '/inspect?vault=org&note=sources%2Foutage-review.md',
    );
  });

  it('name the repository of the code by its folder, when it is on this disk', async () => {
    const { memory, user } = open('/atlas');
    memory.repo = 'localhost/home/ada/work/shop';
    await user.type(await field(), 'retry budget{Enter}');
    await expectThree();
    const code = row(/^spend_budget/);
    expect(code).toHaveTextContent('shop · src/spend_budget.rs');
    expect(within(code).getByTitle(memory.repo)).toBeVisible();
    expect(screen.queryByText(/home\/ada/)).toBeNull();
  });

  it('come back from the Inspector as they were, the row in focus', async () => {
    const { router, user } = open('/atlas?q=retry+budget');
    await expectThree();
    await user.click(row(/^Outage review/));
    const there = address(router);
    await user.click(screen.getByRole('link', { name: 'Open this source' }));
    await screen.findByRole('heading', { name: 'Inspector', level: 1 });
    await act(() => router.navigate(-1));
    expect(address(router)).toBe(there);
    await expectThree();
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Outage review/, expanded: true })).toHaveFocus();
    });
  });

  it('let go of what is chosen on Escape, and keep the results', async () => {
    const { router, user } = open('/atlas?q=retry+budget');
    await expectThree();
    await user.click(row(/^Gateway limits/));
    expect(address(router)).toContain('note=decisions%2Fgateway-limits.md');
    await user.keyboard('{Escape}');
    expect(address(router)).toBe('/atlas?q=retry+budget');
    await expectThree();
    // Escape from inside the row leaves the focus on it, and not nowhere.
    await user.click(row(/^Gateway limits/));
    screen.getByRole('link', { name: 'Open in Inspector' }).focus();
    await user.keyboard('{Escape}');
    expect(row(/^Gateway limits/)).toHaveFocus();
  });
});

describe('the overview behind the results', () => {
  it('comes back with its filters and its folder on Clear, and on Back', async () => {
    const folder = answerFromWorld(world, { vault: 'org' }).vaults[0]?.folders?.find(
      (f) => f.path !== '',
    )?.path;
    if (folder === undefined) throw new Error('no folder');
    const { router, user } = open(`/atlas?vault=org&folder=${folder}`);
    const stated = await screen.findByRole('checkbox', { name: /stated/i });
    await user.click(stated);
    // The search keeps to what the filters show, and says so.
    expect(await field()).toHaveValue('prov:stated');
    await user.type(await field(), ' retry budget{Enter}');
    await screen.findByText(/matching notes for/);
    expect(await field()).toHaveValue('retry budget prov:stated');
    const there = address(router);
    await user.click(screen.getByRole('button', { name: 'Clear search' }));
    expect(address(router)).toBe(`/atlas?vault=org&folder=${folder}`);
    expect(await screen.findByRole('checkbox', { name: /stated/i })).toBeChecked();
    expect(await field()).toHaveFocus();
    await act(() => router.navigate(-1));
    expect(address(router)).toBe(there);
    await act(() => router.navigate(-1));
    expect(address(router)).toBe(`/atlas?vault=org&folder=${folder}`);
    expect(await screen.findByRole('checkbox', { name: /stated/i })).toBeChecked();
  });

  it('is on the day the results were moved to', async () => {
    const { router, user } = open('/atlas?q=retry+budget&as_of=2026-10-20');
    await screen.findByText(/^1 matching note for/);
    await user.click(screen.getByRole('button', { name: 'Clear search' }));
    expect(address(router)).toBe('/atlas?as_of=2026-10-20');
  });
});

describe('gone back to, or asked anew', () => {
  const many = Array.from({ length: 20 }, (_, i): FakeNote => ({
    path: `m/${i}.md`,
    title: `M${i}`,
    lines: [{ text: 'retry budget' }],
  }));

  it('opens as a search does when it is asked again', async () => {
    const { user } = open('/atlas?q=retry+budget', many);
    await user.click(await screen.findByRole('button', { name: 'Show more results' }));
    await screen.findByText(/^20 matching notes/);
    await user.click(screen.getByRole('button', { name: 'Clear search' }));
    await user.type(await field(), 'retry budget{Enter}');
    expect(await screen.findByText(/^Showing 12 of 20/)).toBeVisible();
  });

  it('is as it was left after another search too, with what was shown further', async () => {
    const { router, user } = open('/atlas?q=retry+budget', [...many, ...threeHits().slice(-3)]);
    await user.click(await screen.findByRole('button', { name: 'Show more results' }));
    await screen.findByText(/^20 matching notes/);
    await user.click(row(/^M19 /));
    await user.clear(await field());
    await user.type(await field(), 'berth{Enter}');
    await screen.findByText(/matching notes for “berth”/);
    await act(() => router.navigate(-1));
    expect(await screen.findByText(/^20 matching notes/)).toBeVisible();
    expect(screen.getByRole('button', { name: /^M19 /, expanded: true })).toBeVisible();
  });
});

describe('a change that comes while the results are read', () => {
  it('is followed by another reading', async () => {
    const { memory, user } = open(
      '/atlas?q=retry+budget',
      Array.from({ length: 20 }, (_, i): FakeNote => ({
        path: `m/${i}.md`,
        title: `M${i}`,
        lines: [{ text: 'retry budget' }],
      })),
    );
    await section(/^Matching notes \(12\)/);
    let release: () => void = () => undefined;
    memory.before = (tool, args) =>
      tool === 'links' && args['note'] === 'm/19.md'
        ? new Promise<void>((resolve) => {
            release = resolve;
          })
        : undefined;
    const reads = memory.count('read');
    await user.click(screen.getByRole('button', { name: 'Show more results' }));
    await waitFor(() => {
      expect(memory.count('read')).toBe(reads + 20);
    });
    // M0 is read by now, and is deleted before the last answer comes.
    memory.remove('M0');
    act(() => {
      publishMemoryChange('look');
    });
    await act(() => new Promise((resolve) => setTimeout(resolve, 1100)));
    memory.before = () => undefined;
    release();
    await screen.findByText(/^19 matching notes/, {}, PATIENT);
  });
});

describe('an incomplete reading', () => {
  const closing = () =>
    threeHits().map((note) =>
      note.path.startsWith('sources/') ? { ...note, vault: 'team/pay' } : note,
    );
  const refresh = () => {
    act(() => {
      publishMemoryChange('look');
    });
  };

  it('does not keep what the person may no longer read', async () => {
    const { memory } = open('/atlas?q=retry+budget', closing(), ['org', 'team/pay']);
    await screen.findByRole('button', { name: /^Outage review/ }, PATIENT);
    memory.closed.add('team/pay');
    memory.before = (tool) => {
      if (tool === 'links') throw new ApiError(500, 'internal', 'broken');
    };
    refresh();
    await screen.findByText(/^Some connections of/, {}, PATIENT);
    expect(document.body.textContent).not.toContain('Outage review');
  });

  it('does not keep it either when the search itself fails, nor for Back', async () => {
    const { memory, router } = open('/atlas?q=retry+budget', closing(), ['org', 'team/pay']);
    await screen.findByRole('button', { name: /^Outage review/ }, PATIENT);
    memory.closed.add('team/pay');
    memory.before = (tool) => {
      if (tool === 'search') throw new ApiError(500, 'internal', 'broken');
    };
    refresh();
    await screen.findByRole('alert', {}, PATIENT);
    expect(document.body.textContent).not.toContain('Outage review');
    await act(() => router.navigate('/status'));
    await screen.findByRole('heading', { level: 1, name: 'Status' }, PATIENT);
    // Not for a moment either, before it is read again.
    let flashed = false;
    const watch = new MutationObserver(() => {
      flashed ||= document.body.textContent.includes('Outage review');
    });
    watch.observe(document.body, { subtree: true, childList: true, characterData: true });
    await act(() => router.navigate(-1));
    await screen.findByRole('alert', {}, PATIENT);
    watch.disconnect();
    expect(flashed).toBe(false);
    expect(document.body.textContent).not.toContain('Outage review');
  });

  it('does not keep a match found closed by a try that was given up', async () => {
    const { memory } = open(
      '/atlas?q=retry+budget',
      threeHits().map((n) => (n.title === 'Gateway limits' ? { ...n, vault: 'team/pay' } : n)),
      ['org', 'team/pay'],
    );
    await section(/^Matching notes \(3\)/);
    let found = false;
    memory.before = (tool, args) => {
      if (tool === 'read' && args['vault'] === 'team/pay') {
        found = true;
        throw new ApiError(404, 'not_found', 'no such note');
      }
      if (tool === 'search' && found)
        throw new ApiError(503, 'refused', 'busy', undefined, undefined, 30);
    };
    refresh();
    await screen.findByRole('alert', {}, PATIENT);
    expect(screen.queryByTestId('focus-map')).toBeNull();
    expect(document.body.textContent).not.toContain('Gateway limits');
    expect(document.body.textContent).not.toMatch(/\d matching notes/);
  });

  it.each([
    ['failed', 500, undefined],
    ['asked for time', 503, 30],
  ])('asks for no other repository of the disk while the server %s', async (_, status, wait) => {
    const { memory, user } = open('/atlas?q=retry+budget');
    memory.repo = 'localhost/home/ada/work/shop';
    memory.before = (tool, args) => {
      if (tool === 'links' && args['note'] === 'decisions/gateway-limits.md')
        throw new ApiError(status, 'internal', 'broken', undefined, undefined, wait);
    };
    await screen.findByText(/^Some connections of/, {}, PATIENT);
    expect(row(/^spend_budget/)).toHaveTextContent('shop · src/spend_budget.rs');
    expect(memory.count('status')).toBe(0);
    if (wait !== undefined) return;
    memory.before = () => undefined;
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => {
      expect(memory.count('status')).toBe(1);
    }, PATIENT);
  });

  it('names the match and never the neighbour that could not be read', async () => {
    const { memory } = open('/atlas?q=retry+budget', closing(), ['org', 'team/pay']);
    const named = () => /outage|payroll|\+ \d|\d more/i.test(document.body.textContent);
    memory.before = (tool, args) => {
      if (tool === 'read' && args['vault'] === 'team/pay')
        throw new ApiError(500, 'internal', `cannot read ${String(args['note'])}`);
    };
    await screen.findByText(
      'Some connections of Client retries, Gateway limits could not be read.',
      {},
      PATIENT,
    );
    expect(named()).toBe(false);
    // Its vault closes, and the next search fails: the matches stay, and name it no more.
    memory.closed.add('team/pay');
    const searches = memory.count('search');
    memory.before = (tool) => {
      if (tool === 'search') throw new ApiError(500, 'internal', 'broken');
    };
    refresh();
    await waitFor(() => {
      expect(memory.count('search')).toBe(searches + 1);
    }, PATIENT);
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    await section(/^Matching notes \(3\)/);
    expect(named()).toBe(false);
  });

  it('does not keep it when more is asked for and the search fails', async () => {
    const { memory, user } = open(
      '/atlas?q=retry+budget',
      [
        ...closing(),
        ...Array.from({ length: 20 }, (_, i): FakeNote => ({
          path: `m/${i}.md`,
          title: `M${i}`,
          lines: [{ text: 'retry budget' }],
        })),
      ],
      ['org', 'team/pay'],
    );
    await screen.findByRole('button', { name: /^Outage review/ }, PATIENT);
    memory.closed.add('team/pay');
    memory.before = (tool) => {
      if (tool === 'search') throw new ApiError(500, 'internal', 'broken');
    };
    await user.click(screen.getByRole('button', { name: 'Show more results' }));
    await screen.findByRole('alert', {}, PATIENT);
    expect(document.body.textContent).not.toContain('Outage review');
  });

  it('no longer says how many more there were, where it leaves the one before', async () => {
    const { memory } = open('/atlas?q=retry+budget', [
      { path: 'hub.md', title: 'Hub', lines: [{ text: 'retry budget' }] },
      ...Array.from({ length: 4 }, (_, i): FakeNote => ({
        vault: i === 3 ? 'team/pay' : 'org',
        path: `n/${i}.md`,
        title: `N${i}`,
        lines: [{ text: 'x' }],
        relations: [['uses', 'Hub']],
      })),
    ]);
    const hub = await screen.findByRole('button', { name: /^Hub / }, PATIENT);
    expect(screen.getByTestId('focus-map')).toHaveTextContent('+ 1 more connection');
    memory.closed.add('team/pay');
    memory.extra = { partial: [{ vault: 'org' }] };
    refresh();
    await waitFor(() => {
      expect(screen.getByTestId('focus-map')).not.toHaveTextContent('+ 1 more');
    }, PATIENT);
    expect(hub).toBeVisible();
    expect(cards()).toHaveLength(4);
  });

  it('leaves a whole answer up when the server gives only a part of the next', async () => {
    const { memory } = open('/atlas?q=retry+budget');
    await expectThree();
    memory.unindexed.add('Batch import rules');
    memory.extra = { partial: [{ vault: 'org' }] };
    const searches = memory.count('search');
    refresh();
    await waitFor(() => {
      expect(memory.count('search')).toBe(searches + 1);
    }, PATIENT);
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    await expectThree();
    expect(screen.queryByText(/Only part of/)).toBeNull();
  });
});

describe('the same search made again', () => {
  const many = Array.from({ length: 20 }, (_, i): FakeNote => ({
    path: `m/${i}.md`,
    title: `M${i}`,
    lines: [{ text: 'retry budget' }],
  }));
  const all = [...many, { path: 'z.md', title: 'Z', lines: [{ text: 'berth' }] }];
  const further = async (user: ReturnType<typeof open>['user']) => {
    await user.click(await screen.findByRole('button', { name: 'Show more results' }, PATIENT));
    await screen.findByText(/^20 matching notes/);
  };
  const submit = async (user: ReturnType<typeof open>['user'], text: string) => {
    await user.clear(await field());
    await user.type(await field(), `${text}{Enter}`);
  };

  it('opens anew over itself, with no entry more', async () => {
    const { memory, router, user } = open('/search?q=retry+budget', all);
    await user.click(await screen.findByRole('link', { name: 'Show on Atlas' }, PATIENT));
    await further(user);
    const searches = memory.count('search');
    await user.click(await field());
    await user.keyboard('{Enter}');
    expect(await screen.findByText(/^Showing 12 of 20/)).toBeVisible();
    expect(memory.count('search')).toBeGreaterThan(searches);
    await act(() => router.navigate(-1));
    expect(router.state.location.pathname).toBe('/search');
  });

  it('is another search than the first, which Back shows as it was left', async () => {
    const { router, user } = open('/atlas?q=retry+budget', all);
    await further(user);
    await submit(user, 'berth');
    await screen.findByText(/^1 matching note for “berth”/);
    await submit(user, 'retry budget');
    await screen.findByText(/^Showing 12 of 20/);
    await act(() => router.navigate(-1));
    await screen.findByText(/for “berth”/);
    await act(() => router.navigate(-1));
    expect(await screen.findByText(/^20 matching notes/)).toBeVisible();
  });

  it('goes back on Clear to the overview it began from, not to a later one', async () => {
    const { router, user } = open('/atlas', all);
    const stated = () => screen.findByRole('checkbox', { name: /stated/i }, PATIENT);
    await user.click(await stated());
    await user.type(await field(), '{End} berth{Enter}');
    await screen.findByRole('button', { name: 'Clear search' }, PATIENT);
    await user.click(screen.getByRole('button', { name: 'Clear search' }));
    expect(await stated()).toBeChecked();
    await user.click(await stated());
    await act(() => router.navigate(-1));
    await user.click(await screen.findByRole('button', { name: 'Clear search' }, PATIENT));
    expect(await stated()).toBeChecked();
  });
});

describe('what is said', () => {
  it('when nothing matches: the words, and where they were looked for', async () => {
    open('/atlas?q=zebra');
    expect(await screen.findByText('No notes match “zebra”.')).toBeVisible();
    expect(screen.getByText(/^Searched org\./)).toBeVisible();
    expect(screen.queryByTestId('focus-map')).toBeNull();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  // `person/alice` holds nothing but sources, which the overview does not count.
  describe('of the vaults, when one holds only sources', () => {
    const raise: FakeNote = {
      vault: 'person/alice',
      path: 'sources/notes/salary.md',
      title: 'Salary notes',
      lines: [{ text: 'The osprey review decides my raise' }],
    };
    const written = (i: number): FakeNote => ({
      path: `m/${i}.md`,
      title: `M${i}`,
      lines: [{ text: 'The osprey review' }],
    });
    const search = async (notes: FakeNote[], q = 'osprey+review') => {
      const opened = open('/atlas', notes);
      opened.memory.extra = { vaults: ['org', 'person/alice'] };
      // The counts are known: before that, no vault is left out.
      await screen.findByRole('treeitem', { name: /^org, / }, PATIENT);
      await act(() => opened.router.navigate(`/atlas?q=${q}`));
      return opened;
    };

    it('names it when the match is in it', async () => {
      await search([raise]);
      expect(
        await screen.findByText('1 matching note for “osprey review” in org, person/alice'),
      ).toBeVisible();
      expect(row(/^Salary notes/)).toHaveTextContent('person/alice · sources/notes');
    });

    it('leaves it out when every match is in another', async () => {
      await search([raise, { ...written(0), lines: [{ text: 'The heron release' }] }], 'heron');
      expect(await screen.findByText('1 matching note for “heron” in org')).toBeVisible();
    });

    it('names it when its match is found but not shown yet', async () => {
      await search([...Array.from({ length: 12 }, (_, i) => written(i)), raise]);
      expect(
        await screen.findByText(
          'Showing 12 of 13 matching notes for “osprey review” in org, person/alice',
        ),
      ).toBeVisible();
    });

    it('names it while there are matches still to find', async () => {
      await search([...Array.from({ length: 50 }, (_, i) => written(i)), raise]);
      expect(
        await screen.findByText(
          'Showing 12 of 50 or more matching notes for “osprey review” in org, person/alice',
        ),
      ).toBeVisible();
    });

    it('names it when nothing matches, as it was searched too', async () => {
      await search([raise], 'zebra');
      expect(await screen.findByText(/^Searched org, person\/alice\./)).toBeVisible();
    });
  });

  it('while the search is on its way, and when it fails, with a way to ask again', async () => {
    const { memory, user } = open('/atlas');
    let fail: (e: Error) => void = () => undefined;
    memory.before = () =>
      new Promise((_, reject) => {
        fail = reject;
      });
    await user.type(await field(), 'retry budget{Enter}');
    expect(await screen.findByText('Searching the memory…')).toBeVisible();
    expect(screen.queryByText(/No notes match/)).toBeNull();
    await act(async () => {
      fail(new ApiError(500, 'internal', 'The index is broken.'));
      await Promise.resolve();
    });
    expect(await screen.findByRole('alert')).toHaveTextContent('The index is broken.');
    expect(screen.queryByText(/No notes match/)).toBeNull();
    memory.before = () => undefined;
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    await expectThree();
  });

  it('when part of it could not be read: which notes, beside the matches', async () => {
    const { memory, user } = open('/atlas');
    memory.before = (tool, args) => {
      if (tool === 'links' && String(args['note']).startsWith('decisions'))
        throw new ApiError(500, 'internal', 'broken');
    };
    await user.type(await field(), 'retry budget{Enter}');
    expect(await screen.findByText(/Some connections of Gateway limits could not/)).toBeVisible();
    await section(/^Matching notes \(3\)/);
    memory.before = () => undefined;
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => {
      expect(screen.queryByText(/^Some connections of/)).toBeNull();
    });
    await expectThree();
  });

  it('when there are more results than shown, with a way to them', async () => {
    const many = Array.from({ length: 20 }, (_, i): FakeNote => ({
      path: `m/${i}.md`,
      title: `M${i}`,
      lines: [{ text: 'retry budget' }],
    }));
    const { user } = open('/atlas?q=retry+budget', many);
    expect(await screen.findByText(/^Showing 12 of 20 matching notes/)).toBeVisible();
    screen.getByRole('button', { name: 'Show more results' }).focus();
    await user.keyboard('{Enter}');
    expect(await screen.findByText(/^20 matching notes/)).toBeVisible();
    // The button is gone with the last of them: the first one it added has the focus.
    expect(row(/^M12 /)).toHaveFocus();
    expect(cards()).toHaveLength(20);
  });

  it('when the date is none, or the field cannot be searched', async () => {
    const { memory, router, user } = open('/atlas');
    await user.type(await field(), 'budget as_of:main{Enter}');
    expect(screen.getByRole('alert')).toHaveTextContent('not to a commit or a branch');
    expect(address(router)).toBe('/atlas');
    await act(() => router.navigate('/atlas?q=budget&as_of=main'));
    expect(await screen.findByRole('alert')).toHaveTextContent('“main” is not a date');
    expect(memory.count('search')).toBe(0);
  });

  it('when a filter left out all that was read, though there is more to read', async () => {
    const notes = Array.from({ length: 251 }, (_, i): FakeNote => ({
      path: `m/${String(i).padStart(3, '0')}.md`,
      title: `M${i}`,
      lines: [{ text: 'retry budget', provenance: i === 250 ? 'stated' : 'hunch' }],
    }));
    const { user } = open('/atlas?q=retry+budget&facets=prov%3Dstated', notes);
    expect(await screen.findByText('No matches for “retry budget” so far.')).toBeVisible();
    expect(screen.queryByText(/No notes match/)).toBeNull();
    expect(screen.queryByRole('search', { name: 'Find code' })).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Look further' }));
    expect(await screen.findByText(/^1 matching note for/)).toBeVisible();
  });

  it('when the filters hide every vault: a search must name one', async () => {
    const { memory, router, user } = open('/atlas', threeHits(), ['org', 'team/pay']);
    for (const name of ['org', 'team/pay', 'person/alice'])
      await user.click(await screen.findByRole('checkbox', { name }));
    await user.type(await field(), 'retry budget{Enter}');
    expect(screen.getByRole('alert')).toHaveTextContent('Your filters hide every vault');
    expect(memory.count('search')).toBe(0);
    await user.type(await field(), ' vault:org{Enter}');
    await expectThree();
    expect(address(router)).toContain('vault%3Dorg');
  });

  it('nothing of a date that is none, on an address opened afresh', async () => {
    const { graphCalls, router, user } = open('/atlas?q=budget&as_of=main');
    expect(await screen.findByRole('alert')).toHaveTextContent('“main” is not a date');
    await user.click(screen.getByRole('button', { name: 'Clear search' }));
    await screen.findByRole('treeitem', { name: /^org, / });
    expect(address(router)).toBe('/atlas');
    expect(JSON.stringify(graphCalls)).not.toContain('main');
  });
});

describe('words that no note holds', () => {
  const BUDGET: SymbolInfo = {
    name: 'retry_budget',
    kind: 'function',
    loc: {
      repo: 'example.test/shop',
      path: 'src/net/retry.py',
      commit: 'ab12'.repeat(10),
      symbol: 'retry_budget',
      lines: [4, 9],
    },
  };
  const said = async () => (await screen.findByText(/^Searched org\./)).textContent;
  const form = () => screen.findByRole('search', { name: 'Find code' });

  it('are looked for in the code, which is listed, opened by choice, and gone back from', async () => {
    const { memory, router, user } = open('/atlas');
    memory.code.push(BUDGET);
    // The overview the search began from, with a filter of its own.
    await user.click(await screen.findByRole('checkbox', { name: /drifted/i }));
    await user.clear(await field());
    await user.type(await field(), 'retry_budget{Enter}');
    expect(await screen.findByText('No notes match “retry_budget”.')).toBeVisible();
    expect(await said()).toBe(
      'Searched org. This field searches notes only; code is looked for below.',
    );
    const there = address(router);
    const code = await form();
    expect(within(code).getByRole('searchbox')).toHaveValue('retry_budget');
    const found = await within(code).findByRole('button', { name: /^retry_budget/ });
    expect(found).toHaveTextContent('function in src/net/retry.py, line 4');
    expect(found).toHaveTextContent('example.test/shop');
    // One definition, and still the person's choice: nobody asked for code yet.
    expect(address(router)).toBe(there);
    expect(await field()).toHaveFocus();

    found.focus();
    await user.keyboard('{Enter}');
    expect(await screen.findByRole('heading', { level: 2, name: 'retry_budget' })).toHaveFocus();
    expect(Object.fromEntries(new URLSearchParams(router.state.location.search))).toEqual({
      repo: 'example.test/shop',
      path: 'src/net/retry.py',
      symbol: 'retry_budget',
      at: '4',
    });
    await act(() => router.navigate(-1));
    expect(address(router)).toBe(there);
    await user.click(await within(await form()).findByRole('button', { name: /^retry_budget/ }));
    await user.click(await screen.findByRole('button', { name: 'Atlas map' }));
    expect(address(router)).toBe('/atlas');
    expect(await screen.findByRole('checkbox', { name: /drifted/i })).toBeChecked();
  });

  it.each([
    ['the index lists', true],
    ['only a note points at, as the index cut its list', false],
  ])('name a repository as the overview does, apart from one that %s', async (_, listed) => {
    const [mine, old] = ['localhost/projects/work/shop', 'localhost/projects/archive/shop'];
    const reefs = listed ? [] : [old];
    const { memory } = open('/atlas?q=retry_budget', threeHits(), ['org'], 40, reefs);
    memory.code.push({ ...BUDGET, loc: { ...BUDGET.loc, repo: mine } });
    const [repo] = memory.status.repos;
    if (!repo) throw new Error('no repository');
    const repos = (listed ? [mine, old] : [mine]).map((id) => ({ ...repo, repo: id }));
    memory.status = { ...memory.status, repos };
    const found = await within(await form()).findByRole('button', { name: /^retry_budget/ });
    await waitFor(() => {
      expect(within(found).getByTitle(mine).textContent).toBe('work/shop');
    });
  });

  it('open the one definition when they are asked for in Find code itself', async () => {
    const { memory, router, user } = open('/atlas?q=zebra&as_of=2026-10-20');
    memory.code.push(BUDGET);
    const code = await form();
    expect(await within(code).findByText('No code found for “zebra”.')).toBeVisible();
    expect(screen.getByText(/^Code is found as it is now\./)).toBeVisible();
    await user.clear(within(code).getByRole('searchbox'));
    await user.type(within(code).getByRole('searchbox'), 'retry_budget{Enter}');
    expect(await screen.findByRole('heading', { level: 2, name: 'retry_budget' })).toHaveFocus();
    expect(address(router)).toContain('as_of=2026-10-20&repo=');
    // Back shows what was found last, and does not open it again.
    const there = address(router);
    await act(() => router.navigate(-1));
    expect(await screen.findByText('No notes match “zebra”.')).toBeVisible();
    const again = await form();
    expect(within(again).getByRole('searchbox')).toHaveValue('retry_budget');
    expect(await within(again).findByRole('button', { name: /^retry_budget/ })).toBeVisible();
    expect(address(router)).not.toBe(there);
  });

  it('leave what was last looked for in place when a note comes and goes', async () => {
    const { memory, user } = open('/atlas?q=retry_budget');
    memory.code.push(BUDGET);
    const field = async () => within(await form()).findByRole('searchbox');
    await user.clear(await field());
    await user.type(await field(), 'zebra{Enter}');
    await screen.findByText('No code found for “zebra”.');
    memory.add({ path: 'new.md', title: 'New', lines: [{ text: 'retry_budget' }] });
    act(() => {
      publishMemoryChange('look');
    });
    await section(/^Matching notes \(1\)/);
    expect(screen.queryByRole('search', { name: 'Find code' })).toBeNull();
    memory.remove('New');
    await act(() => new Promise((resolve) => setTimeout(resolve, 1100)));
    act(() => {
      publishMemoryChange('look');
    });
    await screen.findByText('No notes match “retry_budget”.', {}, PATIENT);
    expect(await field()).toHaveValue('zebra');
    expect(await screen.findByText('No code found for “zebra”.')).toBeVisible();
  });

  it.each([
    ['z'.repeat(300), 'z'.repeat(200)],
    // The last character takes two units, of which only one has room.
    [`${'z'.repeat(199)}😀`, 'z'.repeat(199)],
  ])('are looked for as far as the field of Find code holds them', async (words, held) => {
    const { memory } = open(`/atlas?q=${encodeURIComponent(words)}`);
    const code = await form();
    expect(await within(code).findByText(`No code found for “${held}”.`)).toBeVisible();
    expect(within(code).getByRole('searchbox')).toHaveValue(held);
    const asked = memory.calls.find((c) => c.tool === 'symbol');
    expect(asked?.args['name']).toBe(held);
  });

  it('are said to be nowhere only once the code has answered, and a failure is said', async () => {
    const { memory, user } = open('/atlas?q=zebra');
    let fail: (e: Error) => void = () => undefined;
    memory.before = (tool) =>
      tool === 'symbol'
        ? new Promise((_, reject) => {
            fail = reject;
          })
        : undefined;
    const code = await form();
    expect(await within(code).findByText('Finding code')).toBeInTheDocument();
    expect(within(code).queryByText(/No code found/)).toBeNull();
    await act(async () => {
      fail(new ApiError(500, 'internal', 'The index is damaged.'));
      await Promise.resolve();
    });
    expect(await within(code).findByRole('alert')).toHaveTextContent('The index is damaged.');
    expect(within(code).queryByText(/No code found/)).toBeNull();
    expect(screen.getByText('No notes match “zebra”.')).toBeVisible();
    memory.before = () => undefined;
    memory.code.push({ ...BUDGET, name: 'zebra' });
    await user.click(within(code).getByRole('button', { name: 'Try again' }));
    expect(await within(code).findByRole('button', { name: /^retry_budget/ })).toBeVisible();
    // Asked again, it is still an offer.
    expect(await field()).toBeVisible();
  });

  it.each([
    ['q=zebra', ''],
    ['q=zebra+crossing', ' Try fewer words.'],
    ['q=zebra&facets=prov%3Dstated', ' Try removing a filter from the field.'],
    [
      'q=zebra+crossing&facets=prov%3Dstated',
      ' Try fewer words, or remove a filter from the field.',
    ],
  ])('come with advice that fits them: %s', async (query, advice) => {
    open(`/atlas?${query}`);
    expect(await said()).toBe(
      `Searched org. This field searches notes only; code is looked for below.${advice}`,
    );
  });

  it('are not looked for in the code while notes match', async () => {
    const some = open('/atlas?q=retry+budget');
    await expectThree();
    expect(screen.queryByRole('search', { name: 'Find code' })).toBeNull();
    expect(some.memory.count('symbol')).toBe(0);
  });
});

describe('choosing while more is on its way', () => {
  it('reads nothing again, and loses nothing asked for', async () => {
    const many = Array.from({ length: 20 }, (_, i): FakeNote => ({
      path: `m/${i}.md`,
      title: `M${i}`,
      lines: [{ text: 'retry budget' }],
    }));
    const { memory, user } = open('/atlas?q=retry+budget', many);
    await screen.findByText(/^Showing 12 of 20/);
    const release: Array<() => void> = [];
    memory.before = () =>
      new Promise<void>((resolve) => {
        release.push(resolve);
      });
    const asked = memory.calls.length;
    const searches = memory.count('search');
    await user.click(screen.getByRole('button', { name: 'Show more results' }));
    await user.click(row(/^M3 /));
    memory.before = () => undefined;
    act(() => {
      for (const go of release) go();
    });
    expect(await screen.findByText(/^20 matching notes/)).toBeVisible();
    // One reading: the search, and each of the twenty notes once with its links.
    expect(memory.calls.length - asked).toBe(41);
    expect(memory.count('search')).toBe(searches + 1);
  });
});

describe('showing more, of one match and then of all', () => {
  it('leaves what is on the map where it was', async () => {
    const { user } = open('/atlas?q=retry+budget', [
      { path: 'a.md', title: 'Hub', lines: [{ text: 'retry budget' }] },
      ...Array.from({ length: 20 }, (_, i): FakeNote => ({
        path: `m/${String(i).padStart(2, '0')}.md`,
        title: `M${i}`,
        lines: [{ text: 'retry budget' }],
      })),
      // Two later matches share more notes than there is room for.
      ...Array.from({ length: 50 }, (_, i) => i).map((i): FakeNote => ({
        path: `n/${String(i).padStart(2, '0')}.md`,
        title: `N${i}`,
        lines: [{ text: 'x' }],
        relations: (i < 20 ? ['Hub'] : ['M15', 'M16']).map((to) => ['uses', to]),
      })),
    ]);
    const beside = () => cards().filter(([kind]) => kind === 'context');
    await section(/^Matching notes \(12\)/);
    await user.click(row(/^Hub /));
    await user.click(screen.getByRole('button', { name: /^Show \d+ more connections$/ }));
    await waitFor(() => {
      expect(beside()).toHaveLength(9);
    });
    const before = beside();
    await user.click(screen.getByRole('button', { name: 'Show more results' }));
    await section(/^Matching notes \(21\)/);
    expect(beside().slice(0, before.length)).toEqual(before);
  });
});

describe('the card that is chosen', () => {
  it('stays where it was on the screen when more is shown beside it', async () => {
    const { user } = open('/atlas?q=retry+budget', [
      { path: 'a.md', title: 'Hub', lines: [{ text: 'retry budget' }] },
      ...Array.from({ length: 30 }, (_, i): FakeNote => ({
        path: `n/${i}.md`,
        title: `N${i}`,
        lines: [{ text: 'x' }],
        relations: [['uses', 'Hub']],
      })),
    ]);
    await section(/^Matching notes \(1\)/);
    await user.click(row(/^Hub /));
    const map = screen.getByTestId('focus-map');
    // jsdom lays nothing out, so the place is worked out from what the page sets.
    const onScreen = () => {
      const card = map.querySelector<HTMLElement>('[data-selected]');
      const scale = Number(/scale\((.+?)\)/.exec(map.innerHTML)?.[1]);
      return parseFloat(card?.style.top ?? '') * scale - map.scrollTop;
    };
    const top = map.querySelector<HTMLElement>('[data-selected]')?.style.top;
    const before = onScreen();
    await user.click(screen.getByRole('button', { name: /^Show .*more connections$/ }));
    await waitFor(() => {
      expect(cards()).toHaveLength(10);
    });
    expect(map.querySelector<HTMLElement>('[data-selected]')?.style.top).not.toBe(top);
    expect(onScreen()).toBeCloseTo(before);
  });
});

describe('with nothing chosen', () => {
  it('the first card in view stays in place, not one out of sight', async () => {
    const { memory, user } = open('/atlas?q=retry+budget', [
      { path: 'a.md', title: 'Hub', lines: [{ text: 'retry budget' }] },
      ...Array.from({ length: 9 }, (_, i): FakeNote => ({
        path: `n/${i}.md`,
        title: `N${i}`,
        lines: [{ text: 'x' }],
        relations: [['uses', 'Hub']],
      })),
    ]);
    await section(/^Matching notes \(1\)/);
    await user.click(row(/^Hub /));
    await user.click(screen.getByRole('button', { name: /^Show .*more connections$/ }));
    await waitFor(() => {
      expect(cards()).toHaveLength(10);
    });
    await user.click(screen.getByRole('button', { name: /^Hub /, expanded: true }));
    const map = screen.getByTestId('focus-map');
    const top = (title: string) =>
      parseFloat(map.querySelector<HTMLElement>(`[title="${title}"]`)?.style.top ?? '');
    const scale = () => Number(/scale\((.+?)\)/.exec(map.innerHTML)?.[1]);
    // The hub, in the middle of its column, is above what is in view.
    map.scrollTop = (top('Hub') + 100) * scale();
    fireEvent.scroll(map);
    const hub = top('Hub');
    const seen = ['N5', 'N6', 'N7', 'N8'].find((t) => (top(t) + 68) * scale() > map.scrollTop);
    if (!seen) throw new Error('nothing in view');
    const before = top(seen) * scale() - map.scrollTop;
    memory.add({
      path: 'b.md',
      title: 'Other',
      lines: [{ text: 'retry budget' }],
      relations: [['uses', 'N8']],
    });
    act(() => {
      publishMemoryChange('look');
    });
    await section(/^Matching notes \(2\)/);
    expect(top('Hub')).not.toBe(hub);
    expect(top(seen) * scale() - map.scrollTop).toBeCloseTo(before);
  });

  it('nor one further down, which only the scroll would reach', async () => {
    const { memory, user } = open('/atlas?q=retry+budget', [
      { path: 'a.md', title: 'Hub', lines: [{ text: 'retry budget' }] },
      ...Array.from({ length: 15 }, (_, i): FakeNote => ({
        path: `n/${String(i).padStart(2, '0')}.md`,
        title: `N${i}`,
        lines: [{ text: 'x' }],
        relations: [['uses', 'Hub']],
      })),
    ]);
    await section(/^Matching notes \(1\)/);
    await user.click(row(/^Hub /));
    for (const shown of [10, 16]) {
      await user.click(screen.getByRole('button', { name: /^Show .*more connections$/ }));
      await waitFor(() => {
        expect(cards()).toHaveLength(shown);
      });
    }
    await user.click(screen.getByRole('button', { name: /^Hub /, expanded: true }));
    const map = screen.getByTestId('focus-map');
    map.scrollTop = 0;
    fireEvent.scroll(map);
    memory.add({
      path: 'b.md',
      title: 'Other',
      lines: [{ text: 'retry budget' }],
      relations: [['uses', 'N14']],
    });
    act(() => {
      publishMemoryChange('look');
    });
    await section(/^Matching notes \(2\)/);
    // N0, at the top, did not move, so neither does the map.
    expect(map.scrollTop).toBe(0);
  });
});

describe('the day', () => {
  it('typed in the field goes to its own control, which Now then clears', async () => {
    const { router, user } = open('/atlas?q=retry+budget');
    await expectThree();
    await user.type(await field(), ' as_of:2026-10-20{Enter}');
    await screen.findByText(/^1 matching note for/);
    expect(await field()).toHaveValue('retry budget');
    await user.click(screen.getByRole('button', { name: 'Now' }));
    await user.type(await field(), '{Enter}');
    await expectThree();
    expect(address(router)).toBe('/atlas?q=retry+budget');
  });
});

describe('two searches at once', () => {
  it('show the later one, however late the earlier one answers', async () => {
    const { memory, user } = open('/atlas');
    // The older answer comes, though its call was called off.
    memory.deaf = true;
    let release: () => void = () => undefined;
    memory.before = (tool, args) =>
      tool === 'search' && args['query'] === 'berth'
        ? new Promise<void>((resolve) => {
            release = resolve;
          })
        : undefined;
    await user.type(await field(), 'berth{Enter}');
    await screen.findByText('Searching the memory…');
    const again = await field();
    await user.clear(again);
    await user.type(again, 'retry budget{Enter}');
    await expectThree();
    await act(async () => {
      release();
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    await expectThree();
  });
});

describe('a memory that changes', () => {
  it('is read again behind the results, which stay when that fails', async () => {
    const { memory } = open('/atlas?q=retry+budget');
    await expectThree();
    memory.add({ path: 'new.md', title: 'New rule', lines: [{ text: 'a retry budget' }] });
    act(() => {
      publishMemoryChange('look');
    });
    await section(/^Matching notes \(4\)/);
    memory.before = () => {
      throw new ApiError(500, 'internal', 'broken');
    };
    const asked = memory.calls.length;
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(
      () => {
        expect(memory.calls.length).toBeGreaterThan(asked);
      },
      { timeout: 4000 },
    );
    await section(/^Matching notes \(4\)/);
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('keeps a whole answer when the next one is missing a part', async () => {
    const { memory } = open('/atlas?q=retry+budget');
    await expectThree();
    memory.before = (tool, args) => {
      if (tool === 'read' && String(args['note']).startsWith('sources'))
        throw new ApiError(500, 'internal', 'broken');
    };
    const reads = memory.count('read');
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(
      () => {
        // The three matches and their source, whose note is then looked for once more.
        expect(memory.count('read')).toBe(reads + 5);
      },
      { timeout: 4000 },
    );
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    await expectThree();
    expect(screen.queryByText(/^Some connections of/)).toBeNull();
  });
});

describe('Show on Atlas', () => {
  it('leads to what is typed, before the address has it', async () => {
    const { router, user } = open('/search?q=retry+budget');
    const box = await screen.findByRole('textbox', { name: /search/i });
    await screen.findByRole('link', { name: 'Show on Atlas' });
    await user.clear(box);
    await user.type(box, 'zebra');
    await user.click(screen.getByRole('link', { name: 'Show on Atlas' }));
    expect(address(router)).toBe('/atlas?q=zebra');
  });
});

describe('a search with the filter on a folder of one vault', () => {
  async function inFolder(vaults: string[]) {
    const opened = open('/atlas?vault=org', threeHits(), vaults);
    const choice = await screen.findByRole('combobox', { name: 'Folder in org' }, PATIENT);
    const path = await waitFor(() => {
      const values = [...choice.querySelectorAll('option')].map((option) => option.value);
      const found = values.find((value) => /^[a-z]/.test(value) && value !== 'sources');
      if (found === undefined) throw new Error('no folder yet');
      return found;
    });
    await opened.user.selectOptions(choice, path);
    return { ...opened, path };
  }

  it('says which other vaults it leaves out', async () => {
    const { router, user, path } = await inFolder(['org', 'team/pay']);
    await user.type(await field(), ' retry budget{Enter}');
    // The empty vault of the person is not among them.
    expect(await screen.findByText(/so team\/pay was not searched/)).toBeVisible();
    expect(decodeURIComponent(address(router))).toContain(`path=${path}`);
  });

  it('no longer says so of a search without the folder, made from the results', async () => {
    const { user } = await inFolder(['org', 'team/pay']);
    await user.type(await field(), ' retry budget{Enter}');
    await screen.findByText(/so team\/pay was not searched/);
    await user.clear(await field());
    await user.type(await field(), 'retry budget{Enter}');
    await expectThree();
    expect(screen.queryByText(/not searched/)).toBeNull();
  });

  it('says nothing where there is no other', async () => {
    const { router, user, path } = await inFolder(['org']);
    await user.type(await field(), ' retry budget{Enter}');
    await waitFor(() => {
      expect(decodeURIComponent(address(router))).toContain(`path=${path}`);
    });
    await screen.findByText(/matching notes? for/);
    expect(screen.queryByText(/not searched/)).toBeNull();
  });

  it('says nothing once the folder is taken out of the field', async () => {
    const { user } = await inFolder(['org', 'team/pay']);
    await user.clear(await field());
    await user.type(await field(), 'retry budget{Enter}');
    await expectThree();
    expect(screen.queryByText(/not searched/)).toBeNull();
  });
});

describe('the sources on another day', () => {
  it('wait for the listing of that day, and are not those of the day before', async () => {
    const graph = graphClient({
      session: { ...session, vaults: { read: ['org'], write: ['org'] } },
      answer: (query) => {
        // The day's overview comes; its vault is never listed.
        if (query.as_of !== undefined && query.vault !== undefined)
          throw new ApiError(500, 'internal', 'broken');
        return answerFromWorld(world, query);
      },
    });
    const router = renderApp({ ...graph, call: new FakeMemory([]).call }, '/atlas');
    await screen.findByRole('button', { name: /^Sources \([1-9]\d*\)$/ }, PATIENT);
    await act(() => router.navigate('/atlas?as_of=2026-10-20'));
    await screen.findByRole('button', { name: 'Sources (0)' }, PATIENT);
    await userEvent.setup().click(screen.getByRole('button', { name: 'Sources (0)' }));
    expect(
      screen.getByText('The sources of the day chosen, and what cites them, are not all loaded.'),
    ).toBeVisible();
  });
});

describe('a citation of the day before, from another vault', () => {
  it('is not counted for a source of a vault listed already', async () => {
    const vaults = ['org', 'team/pay'];
    const held = makeFixtureWorld(vaults, 40);
    const source = answerFromWorld(held, { vault: 'org' }).vaults[0]?.sources?.[0];
    const citing = answerFromWorld(held, { vault: 'team/pay' }).vaults[0]?.folders?.find(
      (f) => f.path !== 'sources' && f.notes.length > 0,
    )?.notes[0];
    if (!source || !citing) throw new Error('no source or note');
    const graph = graphClient({
      session: { ...session, vaults: { read: vaults, write: ['org'] } },
      answer: (query) => {
        if (query.as_of !== undefined && query.vault === 'team/pay')
          throw new ApiError(500, 'internal', 'broken');
        const answer = answerFromWorld(held, query);
        if (query.vault === undefined) return answer;
        const across = {
          from: { vault: 'team/pay', note: citing.path },
          to: { vault: 'org', note: source.path },
          kind: 'citation' as const,
        };
        return { ...answer, edges: query.vault === 'team/pay' ? [across] : [] };
      },
    });
    const router = renderApp({ ...graph, call: new FakeMemory([]).call }, '/atlas');
    const user = userEvent.setup();
    // The vault that cites is loaded, and then the one with the source is looked at.
    for (const vault of ['team/pay', 'org'])
      await user.click(
        await screen.findByRole('treeitem', { name: new RegExp(`^${vault}, `) }, PATIENT),
      );
    await user.click(await screen.findByRole('button', { name: /^Sources \(/ }));
    const panel = screen.getByRole('region', { name: 'Sources' });
    await waitFor(() => {
      expect(panel.textContent).toContain('cited by 1 note');
    }, PATIENT);
    await act(() => router.navigate('/atlas?as_of=2026-10-20'));
    await waitFor(() => {
      expect(screen.getByRole('region', { name: 'Sources' }).textContent).toContain('what cites');
    }, PATIENT);
    expect(screen.getByRole('region', { name: 'Sources' }).textContent).not.toContain('cited by 1');
  });
});

describe('the sources of many vaults', () => {
  it('leave out those of a vault the filters hide', async () => {
    const { user } = open('/atlas', [], ['org', 'team/pay']);
    // Both are listed once they are in view or open.
    for (const vault of ['org', 'team/pay'])
      await user.click(await screen.findByRole('treeitem', { name: new RegExp(`^${vault}, `) }));
    const count = async () => {
      const button = await screen.findByRole('button', { name: /^Sources \(\d+\)$/ });
      return Number(/\d+/.exec(button.textContent)?.[0]);
    };
    expect(await count()).toBeGreaterThan(0);
    await user.click(screen.getByRole('checkbox', { name: 'team/pay' }));
    await waitFor(async () => {
      expect(await count()).toBe(0);
    });
  });
});

describe('one vault that holds notes', () => {
  it('opens on its folders, names the place, and offers no choice of vault', async () => {
    const { router, user } = open('/atlas');
    expect(await screen.findByTestId('atlas-place')).toHaveTextContent(/^org · \d+ notes$/);
    expect(await screen.findByRole('treeitem', { name: /^org, / })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(screen.queryByRole('group', { name: 'Vault' })).toBeNull();
    const folder = (await screen.findAllByRole('treeitem')).find(
      (item) => item.getAttribute('aria-level') === '2',
    );
    if (!folder) throw new Error('no folder');
    await user.click(folder);
    expect(address(router)).toMatch(/^\/atlas\?vault=org&folder=/);
    await user.click(await screen.findByRole('button', { name: /All groups/ }));
    expect(address(router)).toBe('/atlas?vault=org');
  });

  it('lists its sources and their notes behind one button, and Back returns to one', async () => {
    const { router, user } = open('/atlas');
    const button = await screen.findByRole('button', { name: /^Sources \(\d+\)$/ });
    expect(button).toHaveAttribute('aria-expanded', 'false');
    await user.click(button);
    const panel = screen.getByRole('region', { name: 'Sources' });
    const cited = within(panel).getAllByRole('button', { name: /cited by/ })[0];
    if (!cited) throw new Error('no cited source');
    await user.click(cited);
    expect(address(router)).toContain('source=');
    const notes = within(panel).getByRole('list', { name: /^Notes that cite/ });
    expect(within(notes).getAllByRole('button').length).toBeGreaterThan(0);
    await user.click(within(panel).getByRole('link', { name: 'Open this source' }));
    await screen.findByRole('heading', { name: 'Inspector', level: 1 });
    await act(() => router.navigate(-1));
    const back = await screen.findByRole('region', { name: 'Sources' });
    expect(await within(back).findByRole('list', { name: /^Notes that cite/ })).toBeVisible();
    // Closed and gone back to on the same page, it opens again.
    await user.click(await screen.findByRole('button', { name: /^Sources \(\d+\)$/ }));
    expect(screen.queryByRole('region', { name: 'Sources' })).toBeNull();
    await act(() => router.navigate(-1));
    expect(await screen.findByRole('region', { name: 'Sources' })).toBeVisible();
  });

  it('too big to hold whole, is listed for the group in the address, Back included', async () => {
    const { router, user, graphCalls } = open('/atlas', [], ['org'], 2600);
    const listed = () => graphCalls.filter((q) => q.folder !== undefined).at(-1)?.folder;
    const row = (name: string) =>
      screen.findByRole('treeitem', { name: new RegExp(`^${name},`) }, { timeout: 4000 });
    const [a = '', b = ''] = [
      ...new Set(
        makeFixtureWorld(['org'], 2600)
          .vaults[0]?.notes.filter((n) => n.path.includes('/'))
          .map((n) => n.path.split('/')[0] ?? ''),
      ),
    ];
    await row(a);
    await act(() => router.navigate(`/atlas?vault=org&folder=${a}`));
    await waitFor(() => {
      expect(listed()).toBe(a);
    });
    await user.click(await row(b));
    await waitFor(() => {
      expect(listed()).toBe(b);
    });
    await act(() => router.navigate(-1));
    expect(address(router)).toBe(`/atlas?vault=org&folder=${a}`);
    await waitFor(() => {
      expect(listed()).toBe(a);
    });
  });
});
