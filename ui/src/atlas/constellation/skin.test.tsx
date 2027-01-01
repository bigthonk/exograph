import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it } from 'vitest';
import { graphClient, quietCanvas, renderApp } from '../test-helpers';
import { makeFixtureWorld } from '../fixture';
import { SESSION } from '../../test/fixtures';
import './Constellation';

afterEach(() => localStorage.removeItem('exograph.atlas.skin'));

it('switches skins without leaving Atlas, finds a real loaded note and keeps its selection', async () => {
  quietCanvas();
  const user = userEvent.setup();
  const world = makeFixtureWorld(SESSION.vaults.read, 60);
  const router = renderApp(graphClient({ world }));
  const skin = await screen.findByRole('combobox', { name: 'Atlas skin' });
  expect(skin).toHaveValue('classic');
  await user.selectOptions(skin, 'constellation');
  const list = await screen.findByRole('complementary', { name: 'Explore memory' });
  expect(localStorage.getItem('exograph.atlas.skin')).toBe('constellation');
  const first = world.vaults.find((v) => v.id === 'eng')?.notes[0];
  if (!first) throw new Error('Missing fixture note');
  const input = within(list).getByRole('searchbox');
  await user.type(input, first.path);
  await user.keyboard('{Enter}');
  expect(await within(list).findByRole('heading', { name: first.title })).toBeVisible();
  expect(new URLSearchParams(router.state.location.search).get('note')).toBe(first.path);
  expect(screen.getByRole('button', { name: /Open in Inspector/ })).toBeEnabled();
  await user.selectOptions(screen.getByRole('combobox', { name: 'Atlas skin' }), 'classic');
  expect(await screen.findByRole('tree', { name: 'Vaults you can read' })).toBeVisible();
  expect(localStorage.getItem('exograph.atlas.skin')).toBeNull();
  expect(new URLSearchParams(router.state.location.search).get('note')).toBe(first.path);
});
