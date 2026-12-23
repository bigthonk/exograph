import { cleanup, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it } from 'vitest';

import { makeFixtureWorld } from '../atlas/fixture';
import { graphClient, quietCanvas, renderApp } from '../atlas/test-helpers';
import { LINES, NOTE_TEXT } from '../provenance/testing';
import { SESSION } from '../test/fixtures';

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
