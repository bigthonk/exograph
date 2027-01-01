import '../test/classic-atlas';
// The briefing as the shell registers it (src/app/features.ts): a view beside the Atlas,
// which stays Home. It runs the whole app (router, frame, sidebar, chords), the real
// Inspector and the real Atlas over the Harbor answers, so the ways on from an item are
// followed to where they lead.

import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { quietCanvas, renderApp } from '../atlas/test-helpers';
import { TODAY, refused, ternClient, wholePage } from './discover/testing';
import { STORAGE_KEY, resetMemory } from './memory';
import { resetRediscovery } from './rediscovery/state';
import { scopeKey } from './scope';
import { LAST_VISIT, PROJECT, harborClient } from './testing';

const LATE = 'The Harbor refund limit is 80 euros; replaces [[Harbor refunds#^0ca6a6b41913]]';
/** As a control names it: the link by its title. */
const LATE_SAID = 'The Harbor refund limit is 80 euros; replaces Harbor refunds';

/** The Harbor server, with what the frame and the Inspector ask besides. */
function client() {
  return harborClient({
    override: ({ route, args }) =>
      route === 'review' && (args as { kind?: string }).kind === undefined
        ? { total: 3, items: [], more: false }
        : route === 'links'
          ? { more: false, edges: [] }
          : undefined,
  });
}

/** Alice was last here on 9 March, on the Harbor decisions. */
function returning() {
  window.localStorage.setItem(
    STORAGE_KEY,
    JSON.stringify({
      v: 1,
      callers: {
        'person:alice': {
          last: PROJECT,
          visits: { [scopeKey(PROJECT)]: { day: LAST_VISIT, previous: null, since: null } },
          vaults: {},
        },
      },
    }),
  );
  resetMemory();
}

beforeEach(() => {
  quietCanvas();
  vi.useFakeTimers({ toFake: ['Date'], now: new Date(2026, 2, 11, 9, 0) });
  resetMemory();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  resetMemory();
});

describe('the briefing in the app', () => {
  it('is a view beside the Atlas, where the app still opens', async () => {
    returning();
    const user = userEvent.setup();
    const router = renderApp(client(), '/');
    expect(await screen.findByRole('heading', { name: 'Atlas', level: 1 })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/atlas');
    const [nav] = screen.getAllByRole('navigation', { name: 'Views' });
    if (!nav) throw new Error('no navigation');
    expect(
      within(nav)
        .getAllByRole('link')
        .map((a) => a.querySelector('span')?.textContent),
    ).toEqual([
      'Atlas',
      'Briefing',
      'Search',
      'Inspector',
      'Activity',
      'Review',
      'Status',
      'Setup',
    ]);
    await user.click(within(nav).getByRole('link', { name: 'Briefing' }));
    expect(await screen.findByRole('heading', { name: 'Briefing', level: 1 })).toHaveFocus();
    expect(router.state.location.pathname).toBe('/briefing');
    // The whole memory first, then the project shown last.
    const headings = (await screen.findAllByRole('heading', { level: 2 })).map(
      (h) => h.textContent,
    );
    expect(headings[0]).toBe('While you were away');
    expect(await screen.findByRole('list', { name: 'Changes' })).toBeInTheDocument();
  });

  it('opens an item’s evidence in the Inspector, and Back returns to the briefing', async () => {
    returning();
    const user = userEvent.setup();
    const router = renderApp(client(), '/briefing');
    const changes = await screen.findByRole('list', { name: 'Changes' });
    await user.click(within(changes).getByRole('link', { name: `Open evidence: ${LATE_SAID}` }));
    // The Inspector, on the note and the line: the line is the one selected.
    expect(await screen.findByRole('heading', { name: 'Inspector', level: 1 })).toBeInTheDocument();
    expect(router.state.location.search).toBe(
      '?vault=team%2Fharbor&note=decisions%2Fharbor-refunds.md&line=c850201323f6',
    );
    const selected = await screen.findByRole('option', { selected: true });
    expect(selected).toHaveTextContent('The Harbor refund limit is 80 euros');
    // Its evidence is on the line: both of its times, its source and what it replaces.
    expect(selected).toHaveTextContent('written 2026-03-10');
    expect(selected).toHaveTextContent('observed 2026-02-13');
    expect(selected).toHaveTextContent('1 source');
    expect(selected).toHaveTextContent('replaces #0ca6a6b41913');
    await router.navigate(-1);
    const left = await screen.findByRole('region', { name: 'Where you left off' });
    expect(within(left).getByRole('paragraph')).toHaveTextContent(LATE);
    expect(router.state.location.pathname).toBe('/briefing');
  });

  it('leads to the Atlas on the project, and the b chord leads back', async () => {
    returning();
    const user = userEvent.setup();
    const router = renderApp(client(), '/briefing');
    await screen.findByRole('list', { name: 'Changes' });
    await user.click(screen.getByRole('link', { name: 'Open this project on the Atlas' }));
    expect(await screen.findByRole('heading', { name: 'Atlas', level: 1 })).toBeInTheDocument();
    expect(router.state.location.search).toBe('?vault=team%2Fharbor&folder=decisions');
    const tree = await screen.findByRole('tree', { name: 'Vaults you can read' });
    expect(await within(tree).findByRole('treeitem', { name: /^decisions, / })).toBeInTheDocument();
    await user.keyboard('gb');
    await waitFor(() => {
      expect(router.state.location.pathname).toBe('/briefing');
    });
    expect(await screen.findByRole('list', { name: 'Changes' })).toBeInTheDocument();
  });

  it('briefing-6: goes from the sidebar to an older line, to the Atlas, and back to the line', async () => {
    vi.setSystemTime(new Date(`${TODAY}T08:00:00Z`));
    resetRediscovery();
    window.localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        v: 1,
        callers: {
          'person:alice': { last: { vault: 'team/tern', folder: null }, visits: {}, vaults: {} },
        },
      }),
    );
    resetMemory();
    const user = userEvent.setup();
    // No earlier day to compare with: the day has a memory instead of a connection.
    const api = ternClient(
      wholePage(({ route, args }) =>
        route === 'graph' && args['as_of'] !== undefined
          ? refused()
          : route === 'review' && args['kind'] === undefined
            ? { total: 0, items: [], more: false }
            : undefined,
      ),
    );
    const router = renderApp(api, '/');
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    const [nav] = screen.getAllByRole('navigation', { name: 'Views' });
    if (!nav) throw new Error('no navigation');
    await user.click(within(nav).getByRole('link', { name: 'Briefing' }));
    await user.click(await screen.findByRole('button', { name: 'Rediscover something older' }));
    const memory = await screen.findByRole('region', { name: 'A memory for today' });
    const { textContent: older } = within(memory).getByRole('heading', { level: 3 });
    expect(older).not.toBe('');
    await user.click(within(memory).getByRole('button', { name: 'Show on map' }));
    await user.click(within(memory).getByRole('link', { name: 'Open on the Atlas' }));
    expect(await screen.findByRole('heading', { name: 'Atlas', level: 1 })).toBeInTheDocument();
    expect(router.state.location.search).toMatch(/^\?vault=team%2Ftern&.*note=.+&line=/);
    await router.navigate(-1);
    const again = await screen.findByRole('region', { name: 'A memory for today' });
    expect(within(again).getByRole('heading', { level: 3 })).toHaveTextContent(older);
    // The sidebar opens the briefing as the day starts: with both parts closed.
    await user.click(
      within(screen.getAllByRole('navigation', { name: 'Views' })[0] ?? nav).getByRole('link', {
        name: 'Briefing',
      }),
    );
    await waitFor(() => {
      expect(screen.queryByRole('region', { name: 'A memory for today' })).toBeNull();
    });
    expect(screen.getByRole('button', { name: 'Rediscover something older' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
  });
});
