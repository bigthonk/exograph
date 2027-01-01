import '../test/classic-atlas';
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import { answerFromWorld, makeFixtureWorld } from '../atlas/fixture';
import { graphClient, quietCanvas, renderApp } from '../atlas/test-helpers';
import { LINES, NOTE_TEXT, withSession } from '../provenance/testing';
import { SESSION } from '../test/fixtures';
import { bookmarks, save } from './bookmarks';
import { MAX_PINS, reference } from './reference';
import { SavedViews } from './SavedViews';
import { NO_FILTERS } from '../atlas/model';
import { readAtlasLocation } from '../atlas/url';

const world = makeFixtureWorld(SESSION.vaults.read, 30);
const first = world.vaults[0]?.notes[0];
const line = LINES[0]?.loc.line_id;
if (!first || !line) throw new Error('Missing note or decision');
const note = first;
const path = `/atlas?vault=eng&note=${note.path}&line=${line}&as_of=2026-11-20`;
const tools = {
  read: {
    loc: { vault: note.vault, note: note.path },
    text: NOTE_TEXT,
    lines: LINES.map((l) => ({ ...l, loc: { ...l.loc, vault: note.vault, note: note.path } })),
    truncated: false,
  },
  links: { edges: [], more: false },
};

beforeEach(() => {
  quietCanvas();
});

it('atlas-return-1 restores pins, filters, focus and time after restart', async () => {
  const user = userEvent.setup();
  renderApp(graphClient({ world, tools }), path);
  await screen.findByRole('heading', { name: note.title });
  await user.click(screen.getByText('Saved views'));
  await user.click(screen.getByRole('button', { name: 'Pin selected note' }));
  await user.click(screen.getByRole('checkbox', { name: 'human' }));
  await user.click(screen.getByRole('button', { name: "Focus the selected note's neighbourhood" }));
  await user.type(screen.getByLabelText('View name'), 'Launch plan');
  await user.click(screen.getByRole('button', { name: 'Save view' }));
  await screen.findByRole('link', { name: 'Launch plan' });
  cleanup();

  const router = renderApp(graphClient({ world, tools, pageSize: 3 }));
  await user.click(await screen.findByText('Saved views'));
  await user.click(await screen.findByRole('link', { name: 'Launch plan' }));
  await screen.findByRole('heading', { name: note.title });
  expect(router.state.location.search).toContain(`line=${line}`);
  expect(router.state.location.search).toContain('as_of=2026-11-20');
  expect(screen.getByRole('checkbox', { name: 'human' })).toBeChecked();
  expect(
    screen.getByRole('button', { name: "Focus the selected note's neighbourhood" }),
  ).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByRole('button', { name: 'Unpin selected note' })).toBeVisible();
});

it('opens a local bookmark against fresh data even in the same tab', async () => {
  const user = userEvent.setup();
  const updated = structuredClone(world);
  const api = graphClient({ world: updated, tools });
  const router = renderApp(api, path);
  await screen.findByRole('heading', { name: note.title });
  await user.click(screen.getByText('Saved views'));
  expect(screen.queryByRole('button', { name: 'Share current view' })).toBeNull();
  await user.click(screen.getByRole('button', { name: 'Pin selected note' }));
  await user.type(screen.getByLabelText('View name'), 'Local plan');
  await user.click(screen.getByRole('button', { name: 'Save view' }));
  const bookmark = await screen.findByRole('link', { name: 'Local plan' });
  expect(bookmark.getAttribute('href')).toMatch(/^\/atlas#bookmark=[a-f0-9-]{36}$/);
  updated.vaults[0]?.notes.shift();
  api.calls.length = 0;
  await user.click(bookmark);
  await screen.findByText(/Some saved items/);
  expect(screen.queryByRole('heading', { name: note.title })).toBeNull();
  expect(screen.queryByRole('list', { name: 'Pinned notes' })).toBeNull();
  expect(router.state.location.search).not.toContain('note=');
  expect(api.calls.some((call) => call.tool === 'read')).toBe(false);
  await user.click(screen.getByRole('button', { name: 'Dismiss' }));
  expect(screen.queryByText(/Some saved items/)).toBeNull();
  await user.click(screen.getByRole('button', { name: 'Remove Local plan' }));
  expect(screen.queryByRole('link', { name: 'Local plan' })).toBeNull();
});

it('rejects shared links in a local session and handles missing bookmarks', async () => {
  for (const hash of ['#view=1', '#bookmark=absent']) {
    const api = graphClient({ world, tools });
    renderApp(api, '/atlas' + hash);
    await screen.findByText(/could not be opened/);
    expect(api.graphCalls).toEqual([]);
    cleanup();
  }
});

it('refreshes a changed session before reopening a bookmark in a long-lived tab', async () => {
  let session = SESSION;
  const api = graphClient({ world, tools });
  api.session = () => Promise.resolve(session);
  const user = userEvent.setup();
  renderApp(api, path);
  await screen.findByRole('heading', { name: note.title });
  await user.click(screen.getByText('Saved views'));
  await user.type(screen.getByLabelText('View name'), 'Plan');
  await user.click(screen.getByRole('button', { name: 'Save view' }));
  const bookmark = await screen.findByRole('link', { name: 'Plan' });
  session = { ...SESSION, vaults: { read: ['shared'], write: [] } };
  api.graphCalls.length = 0;
  await user.click(bookmark);
  await screen.findByText(/Some saved items/);
  expect(screen.queryByRole('heading', { name: note.title })).toBeNull();
  expect(api.graphCalls.some((q) => q.vault === note.vault)).toBe(false);
});

it('offers retry during index rebuild and reopens the local bookmark', async () => {
  const user = userEvent.setup();
  let rebuilding = false;
  const api = graphClient({
    tools,
    answer: (q) => {
      if (rebuilding) throw new ApiError(409, 'not_indexed', 'Index is rebuilding');
      return answerFromWorld(world, q);
    },
  });
  renderApp(api, path);
  await screen.findByRole('heading', { name: note.title });
  await user.click(screen.getByText('Saved views'));
  await user.type(screen.getByLabelText('View name'), 'Plan');
  await user.click(screen.getByRole('button', { name: 'Save view' }));
  const bookmark = await screen.findByRole('link', { name: 'Plan' });
  rebuilding = true;
  await user.click(bookmark);
  expect(await screen.findByRole('alert')).toHaveTextContent('not_indexed');
  rebuilding = false;
  await user.click(screen.getByRole('button', { name: 'Try again' }));
  await screen.findByRole('heading', { name: note.title });
});

it.each([
  new ApiError(400, 'invalid_argument', 'Invalid date'),
  new ApiError(403, 'refused', 'Request refused'),
])('does not suggest retrying a $status when opening a bookmark', async (error) => {
  const loc = readAtlasLocation(new URL(path, window.location.href).searchParams);
  const fragment = await reference(
    { loc, filters: NO_FILTERS, pins: [], centre: null },
    SESSION.mode,
    [],
  );
  save(SESSION, 'Plan', fragment);
  const item = bookmarks(SESSION)[0];
  if (!item) throw new Error('Missing bookmark');
  const api = graphClient({
    answer: () => {
      throw error;
    },
  });
  renderApp(api, '/atlas#bookmark=' + item.id);
  expect(await screen.findByRole('alert')).toHaveTextContent(error.code);
  expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull();
  expect(screen.getByRole('link', { name: 'Back to Atlas' })).toHaveAttribute('href', '/atlas');
});

it('leaves a duplicate name intact and invalidates a share field when filters change', async () => {
  const user = userEvent.setup();
  const session = { ...SESSION, mode: 'hosted' as const };
  save(session, 'Original', 'view=1');
  const broken = localStorage.key(0);
  if (!broken) throw new Error('Missing storage key');
  localStorage.setItem(broken.slice(0, -36) + crypto.randomUUID(), '{');
  renderApp(graphClient({ world, tools, session }), path);
  await screen.findByRole('heading', { name: note.title });
  await user.click(screen.getByText('Saved views'));
  await user.type(screen.getByLabelText('View name'), 'Original');
  await user.click(screen.getByRole('button', { name: 'Save view' }));
  await screen.findByText(/Choose another name/);
  expect(bookmarks(session).map((item) => item.fragment)).toEqual(['view=1']);
  await user.click(screen.getByRole('button', { name: 'Share current view' }));
  await screen.findByLabelText('View reference');
  await user.click(screen.getByRole('checkbox', { name: 'human' }));
  expect(screen.queryByLabelText('View reference')).toBeNull();
});

it('can browse the Atlas with unavailable bookmark storage', async () => {
  vi.spyOn(Storage.prototype, 'key').mockImplementation(() => {
    throw new Error('Denied');
  });
  localStorage.setItem('unrelated', 'ok');
  renderApp(graphClient({ world, tools }), path);
  await screen.findByRole('heading', { name: note.title });
  await userEvent.setup().click(screen.getByText('Saved views'));
  expect(screen.getByText('Browser storage is unavailable.')).toBeVisible();
});

it('limits pinning while keeping the existing pins usable', async () => {
  const user = userEvent.setup();
  const pins = Array.from({ length: MAX_PINS }, (_, i) => ({
    vault: note.vault,
    path: `note-${i}.md`,
  }));
  const view = {
    loc: readAtlasLocation(new URL(path, window.location.href).searchParams),
    filters: NO_FILTERS,
    pins,
    centre: null,
  };
  render(
    withSession(
      <SavedViews
        view={view}
        categoryVaults={() => []}
        onSelect={() => undefined}
        restored
        ready
      />,
      graphClient(),
    ),
  );
  const pin = screen.getByRole('button', { name: 'Pin selected note' });
  expect(pin).toBeDisabled();
  await user.click(screen.getByRole('button', { name: 'Unpin eng / note-0.md' }));
  expect(pin).toBeEnabled();
});

it('does not fetch the old neighbourhood again when a pin evicts its vault', async () => {
  const large = makeFixtureWorld(SESSION.vaults.read, 5000);
  for (const vault of large.vaults) vault.notes = vault.notes.slice(0, 1200);
  const x = large.vaults[0]?.notes[0];
  const y = large.vaults[1]?.notes[0];
  if (!x || !y) throw new Error('Missing vault');
  const loc = readAtlasLocation(new URLSearchParams({ vault: x.vault, note: x.path }));
  const fragment = await reference(
    { loc, filters: NO_FILTERS, pins: [y], centre: x },
    SESSION.mode,
    [],
  );
  save(SESSION, 'Neighbourhood', fragment);
  const api = graphClient({ world: large, tools });
  const user = userEvent.setup();
  const item = bookmarks(SESSION)[0];
  if (!item) throw new Error('Missing bookmark');
  renderApp(api, '/atlas#bookmark=' + item.id);
  await screen.findByRole('heading', { name: x.title }, { timeout: 5000 });
  api.graphCalls.length = 0;
  await user.click(screen.getByRole('button', { name: `${y.vault} / ${y.path}` }));
  await screen.findByRole('heading', { name: y.title }, { timeout: 5000 });
  expect(api.graphCalls.some((q) => q.vault === x.vault)).toBe(false);
}, 15000);

it.each(['unloaded', 'partially loaded'])(
  'loads the last folder for a pin beyond the memory cap when the destination vault is %s',
  async (listing) => {
    const large = makeFixtureWorld(SESSION.vaults.read, 12000);
    const small = large.vaults[0];
    const big = large.vaults[1];
    if (!small || !big) throw new Error('Missing vault');
    small.notes = small.notes.slice(0, 10);
    big.notes = big.notes.slice(0, 2600);
    const x = small.notes[0];
    const y = big.notes.at(-1);
    if (!x || !y || big.notes.length <= 2000) throw new Error('Missing notes');
    y.path = 'zzzz/last.md';
    y.title = 'Last folder decision';
    const loc = readAtlasLocation(new URLSearchParams({ vault: x.vault, note: x.path }));
    const fragment = await reference(
      { loc, filters: NO_FILTERS, pins: [y], centre: null },
      SESSION.mode,
      [],
    );
    save(SESSION, 'Last folder', fragment);
    const item = bookmarks(SESSION)[0];
    if (!item) throw new Error('Missing bookmark');
    const api = graphClient({ world: large, tools });
    const user = userEvent.setup();
    renderApp(api, '/atlas#bookmark=' + item.id);
    await screen.findByRole('heading', { name: x.title }, { timeout: 5000 });
    if (listing === 'partially loaded') {
      await user.click(screen.getByRole('treeitem', { name: /^shared, / }));
      await screen.findByText(/Pick a folder in Filters to draw the rest/, {}, { timeout: 5000 });
    }
    api.graphCalls.length = 0;
    await user.click(screen.getByRole('button', { name: `${y.vault} / ${y.path}` }));
    await screen.findByRole('heading', { name: y.title }, { timeout: 5000 });
    expect(api.graphCalls.filter((q) => q.vault === y.vault).map((q) => q.folder)).toEqual([
      'zzzz',
    ]);
  },
  15000,
);
