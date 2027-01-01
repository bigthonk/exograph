import '../../test/classic-atlas';
import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { beforeEach, expect, it, vi } from 'vitest';

import { CHECKSUM, LINES, NOTE_TEXT } from '../../provenance/testing';
import { AtlasStore } from '../data';
import { answerFromWorld, makeFixtureWorld } from '../fixture';
import { noteKey } from '../layout';
import { buildScene, buildWorld, NO_FILTERS } from '../model';
import { graphClient, quietCanvas, renderApp } from '../test-helpers';
import { PathFinder } from './PathFinder';

beforeEach(quietCanvas);

it('warns when a link names an observation the note read could not confirm', async () => {
  const user = userEvent.setup();
  renderApp(graphClient({ world: fair() }), '/atlas?vault=eng&note=tickets.md&line=012345abcdef');
  await user.click(await screen.findByRole('button', { name: 'Find a path' }));
  const target = screen.getByRole('combobox', { name: 'Destination' });
  await user.selectOptions(target, within(target).getByRole('option', { name: /Lunch/ }));
  expect(screen.getByText(/Cannot confirm the requested observation/)).toBeVisible();
  expect(screen.queryByText(/Select an observation to include/)).toBeNull();
  expect(screen.getByText(/A connection may be missing/)).toBeVisible();
  await user.keyboard('{Escape}');
  expect(await screen.findByText(/No path among visible/)).toBeVisible();
});

it.each(['failed', 'pending', 'cut'])(
  'reports a partial miss for a %s links answer',
  async (state) => {
    const user = userEvent.setup();
    const line = LINES[1];
    if (!line?.loc.line_id) throw new Error('Missing evidence fixture');
    const loc = { vault: 'eng', note: 'tickets.md', checksum: CHECKSUM };
    const read = {
      loc,
      text: NOTE_TEXT,
      lines: [{ ...line, loc: { ...line.loc, ...loc } }],
      truncated: false,
    };
    const links =
      state === 'pending' ? new Promise<never>(() => {}) : { edges: [], more: false, cut: true };
    const tools = state === 'failed' ? { read } : { read, links };
    renderApp(
      graphClient({ world: fair(), tools }),
      `/atlas?vault=eng&note=tickets.md&line=${line.loc.line_id}`,
    );
    await user.click(await screen.findByRole('button', { name: 'Find a path' }));
    const target = screen.getByRole('combobox', { name: 'Destination' });
    await user.selectOptions(target, within(target).getByRole('option', { name: /Lunch/ }));
    expect(screen.getByText(/served records may be incomplete/)).toBeVisible();
    expect(screen.getByText(/A connection may be missing/)).toBeVisible();
  },
);

it('includes the selected writer’s served record across vaults only at Now', async () => {
  const user = userEvent.setup();
  const world = fair();
  const shared = makeFixtureWorld(['shared'], 3).vaults[0];
  const plan = shared?.notes[0];
  const line = LINES[1];
  if (!shared || !plan || !line?.loc.line_id) throw new Error('Missing evidence fixture');
  plan.title = 'Venue plan';
  plan.path = 'venue.md';
  plan.born = 0;
  plan.lines = 2;
  world.vaults.push(shared);
  const loc = { vault: 'eng', note: 'tickets.md', checksum: CHECKSUM };
  const from = { ...line.loc, ...loc };
  const to = { vault: 'shared', note: plan.path, checksum: CHECKSUM };
  const client = graphClient({
    world,
    tools: {
      read: { loc, text: NOTE_TEXT, lines: [{ ...line, loc: from }], truncated: false },
      links: { more: true, edges: [{ kind: 'evidence', from, to, depth: 1 }] },
    },
  });
  const router = renderApp(client, '/atlas?vault=shared&note=venue.md');
  await screen.findByRole('heading', { name: 'Venue plan' });
  const path = `/atlas?vault=eng&note=tickets.md&line=${line.loc.line_id}`;
  await act(() => router.navigate(path));
  await user.click(await screen.findByRole('button', { name: 'Find a path' }));
  const target = screen.getByRole('combobox', { name: 'Destination' });
  await user.selectOptions(target, within(target).getByRole('option', { name: /Venue plan/ }));
  const route = await screen.findByRole('list', { name: 'Connection path' });
  const served = within(route).getAllByRole('listitem')[1];
  expect(served).toHaveTextContent('Served to writer');
  expect(served).toHaveTextContent('This record was returned to the previous record’s writer.');
  expect(served).not.toHaveTextContent(/From (this|the previous) record/);
  expect(route).not.toHaveTextContent('Citation');
  expect(route).not.toHaveTextContent('evidence');
  expect(within(route).getByRole('link', { name: /Venue plan/ })).toHaveAttribute(
    'href',
    '/inspect?vault=shared&note=venue.md',
  );
  expect(screen.getByText(/served records may be incomplete/)).toBeVisible();
  await act(() => router.navigate(path + '&as_of=2026-12-01'));
  await screen.findByText(/Only relations and citations/);
  await screen.findByRole('option', { name: /Venue plan/ });
  expect(screen.getByRole('combobox', { name: 'Destination' })).toBe(target);
  expect(target).toHaveDisplayValue(/Venue plan/);
  expect(screen.queryByRole('list', { name: 'Connection path' })).toBeNull();
});

// Atlas only passes records served to the starting note's own line, so a route never
// walks one backwards. The finder itself must still name the right writer if it does.
it('names this record’s writer when a served step is walked from the served record', async () => {
  const user = userEvent.setup();
  const world = fair();
  const store = new AtlasStore(
    { graph: (query) => Promise.resolve(answerFromWorld(world, query)) },
    ['eng'],
  );
  await store.load();
  store.ensureVault('eng');
  await vi.waitFor(() => expect(store.getSnapshot().drawn).toHaveLength(1), { interval: 1 });
  const snapshot = store.getSnapshot();
  const scene = buildScene(buildWorld(snapshot.overview?.vaults ?? [], []), snapshot.drawn);
  const tickets = scene.notes.get(noteKey('eng', 'tickets.md'));
  const lunch = scene.notes.get(noteKey('eng', 'lunch.md'));
  if (!tickets || !lunch) throw new Error('Missing fair fixture');
  render(
    <MemoryRouter>
      <PathFinder
        start={lunch}
        scene={scene}
        snapshot={snapshot}
        filters={NO_FILTERS}
        evidence={[{ kind: 'evidence', from: tickets, toNote: lunch }]}
        evidencePartial={false}
        checkingLine={false}
        line={null}
      />
    </MemoryRouter>,
  );
  await user.click(screen.getByRole('button', { name: 'Find a path' }));
  const target = screen.getByRole('combobox', { name: 'Destination' });
  await user.selectOptions(target, within(target).getByRole('option', { name: /Tickets/ }));
  const steps = within(screen.getByRole('list', { name: 'Connection path' })).getAllByRole(
    'listitem',
  );
  expect(steps).toHaveLength(2);
  expect(steps[1]).toHaveTextContent('Served to writer');
  expect(steps[1]).toHaveTextContent('The previous record was returned to this record’s writer.');
  expect(steps[1]).not.toHaveTextContent('This record was returned');
  expect(steps[1]).not.toHaveTextContent(/From (this|the previous) record/);
});

// The two explicit steps from Tickets to Capacity in eval/impact.
function fair() {
  const world = makeFixtureWorld(['eng'], 3);
  const vault = world.vaults[0];
  const sample = vault?.notes[0];
  if (!vault || !sample) throw new Error('Missing fair fixture');
  vault.notes = ['Tickets', 'Seating', 'Lunch'].map((title, i) => ({
    ...sample,
    title,
    path: title.toLowerCase() + '.md',
    born: 0,
    lines: 2,
    valid_lines: 2,
    prov: { stated: i === 1 ? 0 : 2, inferred: i === 1 ? 2 : 0, hunch: 0, none: 0 },
  }));
  vault.sources = [{ title: 'Capacity', path: 'sources/capacity.md', born: 0 }];
  const at = (note: string) => ({ vault: 'eng', note });
  world.edges = [
    { kind: 'relation', name: 'mentions', from: at('tickets.md'), to: at('seating.md') },
    { kind: 'citation', from: at('seating.md'), to: at('sources/capacity.md') },
  ];
  return world;
}

it('follows Tickets to Capacity by keyboard, preserving the date and filters', async () => {
  const user = userEvent.setup();
  const client = graphClient({ world: fair() });
  const router = renderApp(client, '/atlas?vault=eng&note=tickets.md&as_of=2026-12-01');
  const button = await screen.findByRole('button', { name: 'Find a path' });
  for (const name of ['stated', 'inferred']) {
    await user.click(screen.getByRole('checkbox', { name }));
  }
  button.focus();
  await user.keyboard('{Enter}');
  await user.tab();
  const target = screen.getByRole('combobox', { name: 'Destination' });
  expect(target).toHaveFocus();
  await user.selectOptions(target, within(target).getByRole('option', { name: /Capacity/ }));
  const list = screen.getByRole('list', { name: 'Connection path' });
  const steps = within(list).getAllByRole('listitem');
  expect(steps).toHaveLength(3);
  expect(steps[1]).toHaveTextContent(/Reference.*mentions/);
  expect(steps[2]).toHaveTextContent(/Citation.*src/);
  const links = within(list).getAllByRole('link');
  for (const link of links) {
    await user.tab();
    expect(link).toHaveFocus();
    expect(link).toHaveAttribute('href', expect.stringContaining('as_of=2026-12-01'));
  }
  await user.keyboard('{Enter}');
  expect(router.state.location.pathname).toBe('/inspect');
  expect(new URLSearchParams(router.state.location.search).get('note')).toBe('sources/capacity.md');
  await act(() => router.navigate(-1));
  await screen.findByRole('button', { name: 'Find a path' });
  expect(screen.getByRole('checkbox', { name: 'stated' })).toBeChecked();
  expect(screen.getByRole('checkbox', { name: 'inferred' })).toBeChecked();
});

it('restores the entry’s filters on Forward from another view', async () => {
  const user = userEvent.setup();
  const router = renderApp(graphClient({ world: fair() }), '/search');
  await act(() => router.navigate('/atlas?vault=eng&note=tickets.md'));
  await screen.findByRole('button', { name: 'Find a path' });
  await user.click(screen.getByRole('checkbox', { name: 'stated' }));
  await act(() => router.navigate(-1));
  expect(router.state.location.pathname).toBe('/search');
  await act(() => router.navigate(1));
  await screen.findByRole('button', { name: 'Find a path' });
  expect(screen.getByRole('checkbox', { name: 'stated' })).toBeChecked();
});

it('recomputes the route as a filter hides a bridge, without changing the selection', async () => {
  const user = userEvent.setup();
  const client = graphClient({ world: fair() });
  const router = renderApp(client, '/atlas?vault=eng&note=tickets.md');
  await user.click(await screen.findByRole('button', { name: 'Find a path' }));
  const target = screen.getByRole('combobox', { name: 'Destination' });
  await user.selectOptions(target, within(target).getByRole('option', { name: /Capacity/ }));
  const list = () => screen.queryByRole('list', { name: 'Connection path' });
  expect(list()).toHaveTextContent('Seating');
  const stated = screen.getByRole('checkbox', { name: 'stated' });
  await user.click(stated);
  expect(list()).toBeNull();
  expect(stated).toBeChecked();
  expect(within(target).queryByRole('option', { name: /Seating/ })).toBeNull();
  expect(screen.getByText(/No path among visible/)).toBeVisible();
  expect(screen.getByText(/Excludes replacements, endorsements and code links/)).toBeVisible();
  expect(router.state.location.search).toBe('?vault=eng&note=tickets.md');
  await user.click(stated);
  expect(list()).toHaveTextContent('Seating');
  await user.selectOptions(target, within(target).getByRole('option', { name: /Seating/ }));
  await user.click(stated);
  expect(screen.getByText(/Destination is no longer visible/)).toBeVisible();
  expect(list()).toBeNull();
  await user.click(stated);
  expect(target).toHaveDisplayValue(/Seating/);
});

it('shows reverse direction and warns of missing coverage on both hits and misses', async () => {
  const user = userEvent.setup();
  const world = fair();
  const client = graphClient({ answer: (q) => ({ ...answerFromWorld(world, q), cut: true }) });
  renderApp(client, '/atlas?vault=eng&note=seating.md');
  await user.click(await screen.findByRole('button', { name: 'Find a path' }));
  const calls = client.graphCalls.length;
  const target = screen.getByRole('combobox', { name: 'Destination' });
  await user.selectOptions(target, within(target).getByRole('option', { name: /Tickets/ }));
  expect(screen.getByRole('list', { name: 'Connection path' })).toHaveTextContent(
    'From this record to the previous one',
  );
  expect(screen.getByText(/Coverage is incomplete/)).toBeVisible();
  await user.selectOptions(target, within(target).getByRole('option', { name: /Lunch/ }));
  expect(screen.getByText(/A connection may be missing/)).toBeVisible();
  expect(client.graphCalls).toHaveLength(calls);
});
