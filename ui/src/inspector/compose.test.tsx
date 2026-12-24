// What the inspector hands the composer (design spec 8.4): c and s replace the selected
// line, e endorses it, n starts a new observation on this note, each with the note's
// vault, path, title and checksum as last read. The composer is stood in for here, so
// only the ComposeRequest is checked; inspector.test.tsx mounts the real one.

import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ROUTES } from '../app/router';
import '../test/views';
import { SessionProvider } from '../app/session';
import type { ComposeRequest, ComposerProps } from '../provenance';
import { CHECKSUM, NOTE, NOTE_READ, NOTE_TEXT, VAULT, scriptedClient } from '../provenance/testing';
import { WRITER } from '../compose/testing';
import { ThemeProvider } from '../theme/theme';
import { setViewportWidth } from './viewport';

const asked = vi.hoisted(() => ({ requests: [] as ComposeRequest[] }));

vi.mock('./ComposerHost', () => ({
  ComposerHost: ({ request, onCancel }: ComposerProps) => {
    asked.requests.push(request);
    return (
      <div role="dialog" aria-label="Stand-in composer">
        <button type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
    );
  },
}));

const RAW = NOTE_TEXT.split('\n');

function renderAt(line: string) {
  const client = scriptedClient((tool) => {
    if (tool === 'read') return NOTE_READ;
    if (tool === 'links') return { more: false, edges: [] };
    throw new Error(`unexpected ${tool}`);
  });
  const router = createMemoryRouter(ROUTES, {
    initialEntries: [
      `/inspect?vault=${encodeURIComponent(VAULT)}&note=${encodeURIComponent(NOTE)}&line=${line}`,
    ],
  });
  render(
    <ThemeProvider>
      <SessionProvider client={Object.assign(client, { session: () => Promise.resolve(WRITER) })}>
        <RouterProvider router={router} />
      </SessionProvider>
    </ThemeProvider>,
  );
  return router;
}

/** Presses `key`, and gives back the request the composer got, then cancels it. */
async function compose(user: ReturnType<typeof userEvent.setup>, key: string) {
  const before = asked.requests.length;
  await user.keyboard(key);
  await screen.findByRole('dialog', { name: 'Stand-in composer' });
  const request = asked.requests[before];
  await user.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  return request;
}

const NOTE_FIELDS = { vault: VAULT, note: NOTE, title: 'Refund window', checksum: CHECKSUM };

describe('the compose request', () => {
  beforeEach(() => {
    setViewportWidth(1280);
    asked.requests = [];
  });

  it('replaces the selected line with c and with s', async () => {
    const user = userEvent.setup();
    const router = renderAt('7eb7bae91f7a');
    await screen.findByRole('listbox', { name: 'Lines of Refund window' });
    for (const key of ['c', 's']) {
      const request = await compose(user, key);
      expect(request).toMatchObject({ kind: 'replace', ...NOTE_FIELDS, raw: RAW[8] });
      expect(request?.line?.loc.line_id).toBe('7eb7bae91f7a');
      expect(new URLSearchParams(router.state.location.search).get('compose')).toBeNull();
    }
  });

  it('endorses the selected line with e', async () => {
    const user = userEvent.setup();
    renderAt('d7e2abc9b87a');
    await screen.findByRole('listbox', { name: 'Lines of Refund window' });
    const request = await compose(user, 'e');
    expect(request).toMatchObject({ kind: 'endorse', ...NOTE_FIELDS, raw: RAW[7] });
    expect(request?.line?.loc.line_id).toBe('d7e2abc9b87a');
  });

  it('starts a new observation on this note with n, with no line', async () => {
    const user = userEvent.setup();
    renderAt('d7e2abc9b87a');
    await screen.findByRole('listbox', { name: 'Lines of Refund window' });
    const request = await compose(user, 'n');
    expect(request).toEqual({ kind: 'new', ...NOTE_FIELDS });
  });
});
