// The focused search as a person uses it, in the whole app: both ways in, the list that
// says what the map draws, what is said when there is nothing, too much or a failure,
// and the ways back (design spec 8.1, "Search this map").

import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';

import { ApiError } from '../../api/client';
import type { Session } from '../../api/generated';
import { publishMemoryChange } from '../../live/changes';
import { SESSION } from '../../test/fixtures';
import { answerFromWorld, makeFixtureWorld } from '../fixture';
import { graphClient, quietCanvas, renderApp } from '../test-helpers';
import { FakeMemory, threeHits, type FakeNote } from './testing';

const session: Session = { ...SESSION, vaults: { read: ['org', 'person/alice'], write: ['org'] } };
const world = makeFixtureWorld(['org'], 40);

function open(path: string, notes: FakeNote[] = threeHits()) {
  const memory = new FakeMemory(notes);
  const client = {
    ...graphClient({
      session,
      answer: (query) => {
        const graph = answerFromWorld(world, query);
        return query.vault === undefined
          ? { ...graph, vaults: [...graph.vaults, { id: 'person/alice', notes: 0 }] }
          : graph;
      },
    }),
    call: memory.call as never,
  };
  const router = renderApp(client, path);
  return { memory, router, user: userEvent.setup() };
}

type Router = ReturnType<typeof open>['router'];
const address = (router: Router) => router.state.location.pathname + router.state.location.search;
const field = () => screen.findByRole('textbox', { name: 'Search this map' });
const section = (name: RegExp) => screen.findByRole('region', { name });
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
    // On to the source, and from it to the note that shares it.
    await user.click(within(links).getByRole('button', { name: /Outage review/ }));
    const cited = screen.getByRole('list', { name: 'Connections of Outage review' });
    expect(within(cited).getAllByRole('button')).toHaveLength(2);
    expect(words().sort()).toEqual(['Client retriescites it', 'Gateway limitscites it']);
    expect(screen.getByRole('link', { name: 'Open this source' })).toHaveAttribute(
      'href',
      '/inspect?vault=org&note=sources%2Foutage-review.md',
    );
  });

  it('come back from the Inspector as they were, the row in focus, with nothing read first', async () => {
    const { memory, router, user } = open('/atlas?q=retry+budget');
    await expectThree();
    await user.click(row(/^Outage review/));
    const there = address(router);
    await user.click(screen.getByRole('link', { name: 'Open this source' }));
    await screen.findByRole('heading', { name: 'Inspector', level: 1 });
    // The next answers never come: what is shown is what was kept.
    memory.before = () => new Promise(() => undefined);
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

describe('what is said', () => {
  it('when nothing matches: the words, and where they were looked for', async () => {
    open('/atlas?q=zebra');
    expect(await screen.findByText('No notes match “zebra”.')).toBeVisible();
    expect(screen.getByText(/^Searched org\./)).toBeVisible();
    expect(screen.queryByTestId('focus-map')).toBeNull();
    expect(screen.queryByRole('alert')).toBeNull();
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
    expect(await screen.findByText(/Some connections are missing: gateway-limits/)).toBeVisible();
    await section(/^Matching notes \(3\)/);
    memory.before = () => undefined;
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => {
      expect(screen.queryByText(/Some connections are missing/)).toBeNull();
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
    await user.click(screen.getByRole('button', { name: 'Show more results' }));
    expect(await screen.findByText(/^20 matching notes/)).toBeVisible();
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
});

describe('two searches at once', () => {
  it('show the later one, however late the earlier one answers', async () => {
    const { memory, user } = open('/atlas');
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
    memory.notes.push({ path: 'new.md', title: 'New rule', lines: [{ text: 'a retry budget' }] });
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
  });
});
