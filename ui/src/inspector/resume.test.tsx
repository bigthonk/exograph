import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { expect, it } from 'vitest';

import { ROUTES } from '../app/router';
import { SessionProvider } from '../app/session';
import { NOTE, NOTE_READ, VAULT, scriptedClient } from '../provenance/testing';
import { SESSION } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';

it('lets a read-only client edit and copy just the displayed handoff', async () => {
  const user = userEvent.setup();
  const client = scriptedClient(() => NOTE_READ);
  client.session = () => Promise.resolve({ ...SESSION, vaults: { read: [VAULT], write: [] } });
  const router = createMemoryRouter(ROUTES, {
    initialEntries: [`/inspect?vault=${VAULT}&note=${NOTE}&as_of=2026-12-10`],
  });
  render(
    <ThemeProvider>
      <SessionProvider client={client}>
        <RouterProvider router={router} />
      </SessionProvider>
    </ThemeProvider>,
  );
  await screen.findByRole('listbox');
  await user.click(screen.getByRole('button', { name: 'Resume' }));
  const editor = screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Handoff Markdown' });
  expect(editor.value).toContain('45 days');
  expect(editor.value).not.toContain('30 days');
  expect(editor.value).toContain('a1b2c3d4e5f6');
  const edited = editor.value + '✍️';
  fireEvent.change(editor, { target: { value: edited } });
  expect(screen.getByText(new RegExp(`${new TextEncoder().encode(edited).length} / 4096 bytes`))).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Copy Markdown' }));
  expect(await navigator.clipboard.readText()).toBe(edited);
  expect(client.calls).toEqual([{ tool: 'read', args: { vault: VAULT, note: NOTE, verbosity: 'detailed' } }]);
});
