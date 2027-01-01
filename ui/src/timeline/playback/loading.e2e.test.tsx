import '../../test/classic-atlas';
// The sheet while its code is on its way: apart, since the other tests have it loaded.

import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';

import { quietCanvas, renderApp } from '../../atlas/test-helpers';
import { SyntheticServer } from '../history/synthetic';
import { HARBOR, HARBOR_VAULTS } from '../history/testing';
import { clientOf } from './testing';

const code = vi.hoisted(() => {
  let arrive: () => void = () => undefined;
  const here = new Promise<void>((resolve) => {
    arrive = resolve;
  });
  return { here, arrive };
});
vi.mock('./Timelapse', async (original) => {
  await code.here;
  return original();
});

it('covers the map and can be left before its code is there', async () => {
  quietCanvas();
  const user = userEvent.setup();
  const client = clientOf(new SyntheticServer(HARBOR_VAULTS), HARBOR_VAULTS, [HARBOR]);
  renderApp(client, `/atlas?vault=${encodeURIComponent(HARBOR)}`);
  await user.click(await screen.findByRole('button', { name: 'Timelapse' }));
  expect(screen.getByText('Opening the timelapse')).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'Timelapse' })).toHaveFocus();
  const zoom = screen.getByRole('button', { name: 'Zoom in', hidden: true });
  expect(zoom.closest('[inert]')).not.toBeNull();

  await user.keyboard('{Escape}');
  await waitFor(() => {
    expect(screen.queryByRole('region', { name: 'Timelapse' })).toBeNull();
  });
  expect(zoom.closest('[inert]')).toBeNull();
  expect(screen.getByRole('button', { name: 'Timelapse' })).toHaveFocus();

  await user.click(screen.getByRole('button', { name: 'Timelapse' }));
  code.arrive();
  expect(await screen.findByTestId('timelapse-day')).toBeVisible();
});
