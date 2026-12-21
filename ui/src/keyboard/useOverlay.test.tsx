import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { describe, expect, it } from 'vitest';

import { Root } from '../app/Root';
import { SessionProvider } from '../app/session';
import { fakeClient } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';
import { useCharacterKeys } from './useCharacterKeys';
import { useOverlay } from './useOverlay';

/** A view with a dialog of its own, and a key of its own. */
function Probe() {
  const [open, setOpen] = useState(false);
  const [pressed, setPressed] = useState(0);
  useOverlay(open);
  useCharacterKeys({
    j: () => {
      setPressed((n) => n + 1);
    },
  });
  return (
    <>
      <h1>Probe</h1>
      <p>j pressed {pressed}</p>
      <button
        type="button"
        onClick={() => {
          setOpen(true);
        }}
      >
        Open dialog
      </button>
      {open ? (
        <div role="dialog" aria-modal="true" aria-label="Probe dialog">
          <button
            type="button"
            onClick={() => {
              setOpen(false);
            }}
          >
            Close dialog
          </button>
        </div>
      ) : null}
    </>
  );
}

function renderProbe() {
  const router = createMemoryRouter(
    [
      {
        path: '/',
        element: <Root />,
        children: [
          { path: 'probe', element: <Probe /> },
          { path: 'review/*', element: <h1>Review</h1> },
        ],
      },
    ],
    { initialEntries: ['/probe'] },
  );
  render(
    <ThemeProvider>
      <SessionProvider client={fakeClient()}>
        <RouterProvider router={router} />
      </SessionProvider>
    </ThemeProvider>,
  );
  return { router, user: userEvent.setup() };
}

describe('useOverlay', () => {
  it('quiets g chords, ? and view keys while a view dialog is open; Cmd+K still works', async () => {
    const { router, user } = renderProbe();
    await screen.findByRole('heading', { name: 'Probe' });
    await user.click(screen.getByRole('button', { name: 'Open dialog' }));
    const close = screen.getByRole('button', { name: 'Close dialog' });
    close.focus();

    await user.keyboard('gr');
    expect(router.state.location.pathname).toBe('/probe');
    await user.keyboard('?');
    expect(screen.queryByRole('dialog', { name: /keyboard/i })).not.toBeInTheDocument();
    await user.keyboard('j');
    expect(screen.getByText('j pressed 0')).toBeInTheDocument();
    // The view's dialog stays live: the frame is not inert behind it.
    expect(close.closest('[inert]')).toBeNull();

    await user.keyboard('{Control>}k{/Control}');
    expect(await screen.findByRole('combobox')).toBeInTheDocument();
    await user.keyboard('{Escape}');
    await waitFor(() => {
      expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: 'Close dialog' }));
    await user.keyboard('j');
    expect(screen.getByText('j pressed 1')).toBeInTheDocument();
    await user.keyboard('gr');
    expect(router.state.location.pathname).toBe('/review');
  });
});
