import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';

import { NO_FILTERS } from '../atlas/model';
import { HOME } from '../atlas/url';
import { withSession } from '../provenance/testing';
import { SavedViews } from './SavedViews';
import { Memory, saveView } from './testing';

// The server went away after the map was loaded and before the panel was asked for.
vi.mock('./ChangesPanel', () => {
  throw new TypeError('Failed to fetch dynamically imported module');
});

it('keeps the page when the panel cannot be loaded, and still removes a checkpoint', async () => {
  const user = userEvent.setup();
  const memory = new Memory();
  const { id } = await saveView(memory.session, 'Launch', {});
  localStorage.setItem('exograph.checkpoints.1.' + id, '{}');
  const view = { loc: HOME, filters: NO_FILTERS, pins: [], centre: null };
  render(
    withSession(
      <SavedViews view={view} categoryVaults={() => []} onSelect={vi.fn()} restored ready />,
      memory.client,
      { session: memory.session },
    ),
  );
  await user.click(screen.getByRole('button', { name: 'Changes in Launch' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('could not be loaded');
  expect(screen.getByRole('button', { name: 'Reload the page' })).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Remove Launch' }));
  expect(localStorage).toHaveLength(0);
});
