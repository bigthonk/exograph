// What the inspector hands the composer (design spec 8.4): c and s replace the selected
// line, e endorses it, n starts a new observation on this note, each with the note's
// vault, path, title and checksum as last read. The composer is stood in for here, so
// only the ComposeRequest is checked; inspector.test.tsx mounts the real one.

import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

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

// The panel of the line before stays drawn until the next one's is (AtRest). Nothing in it
// may act: whatever a quick person does edits the line that is marked.
describe('an edit before the panel shows the marked line', () => {
  const LINES = ['d7e2abc9b87a', '7eb7bae91f7a', 'a1b2c3d4e5f6'] as const;

  beforeEach(() => {
    setViewportWidth(1280);
    asked.requests = [];
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  /** Row one selected and explained, then `keys`. A held panel stays so until something is done. */
  async function moved(user: ReturnType<typeof userEvent.setup>, keys?: string) {
    const router = renderAt(LINES[0]);
    const list = await screen.findByRole('listbox', { name: 'Lines of Refund window' });
    const panel = screen.getByRole('complementary', { name: 'Why this line' });
    await within(panel).findByRole('button', { name: /^Correct/ });
    list.focus();
    // No frame is painted, so no wait ends by itself.
    vi.spyOn(window, 'requestAnimationFrame').mockReturnValue(1);
    if (keys) await user.keyboard(keys);
    return { router, list, panel };
  }

  /** The panel's button, `replace` being Correct or Supersede, by the line's provenance. */
  const button = (panel: HTMLElement, kind: 'replace' | 'endorse') =>
    within(panel).getByRole('button', {
      name: kind === 'replace' ? /^(Correct|Supersede)/ : /^Endorse/,
    });

  async function tabTo(
    user: ReturnType<typeof userEvent.setup>,
    panel: HTMLElement,
    kind: 'replace' | 'endorse',
  ) {
    for (let i = 0; i < 20 && document.activeElement !== button(panel, kind); i++) await user.tab();
    expect(button(panel, kind)).toHaveFocus();
  }

  const WAYS = [
    [
      'Tab and Enter',
      async (user, panel, kind) => {
        await tabTo(user, panel, kind);
        await user.keyboard('{Enter}');
      },
    ],
    ['a click', (user, panel, kind) => user.click(button(panel, kind))],
    ['the shortcut', (user, _, kind) => user.keyboard(kind === 'replace' ? 'c' : 'e')],
  ] as const satisfies ReadonlyArray<
    readonly [
      string,
      (
        user: ReturnType<typeof userEvent.setup>,
        panel: HTMLElement,
        kind: 'replace' | 'endorse',
      ) => Promise<void>,
    ]
  >;

  for (const kind of ['replace', 'endorse'] as const)
    for (const [keys, line] of [
      ['j', LINES[1]],
      ['jj', LINES[2]],
    ] as const)
      it.each(WAYS)(`${kind}s the line ${keys} marked, with %s`, async (_, act) => {
        const user = userEvent.setup();
        const { router, list, panel } = await moved(user, keys);
        await act(user, panel, kind);
        await screen.findByRole('dialog', { name: 'Stand-in composer' });
        expect(asked.requests.at(-1)).toMatchObject({ kind, line: { loc: { line_id: line } } });
        expect(new URLSearchParams(router.state.location.search).get('line')).toBe(line);
        expect(list.querySelector('[aria-selected="true"]')).toBe(
          list.querySelectorAll('[role="option"]')[LINES.indexOf(line)],
        );
      });

  it('makes the panel of the line before inert, until it shows the marked one', async () => {
    const user = userEvent.setup();
    const { panel } = await moved(user);
    const usable = () =>
      [...panel.querySelectorAll('a, button, summary, h2, h3, blockquote')].filter(
        (e) => !e.closest('[inert]'),
      ).length;
    expect(usable()).toBeGreaterThan(0);
    await user.keyboard('j');
    expect(panel).toHaveTextContent('The refund window is 30 days');
    expect(usable()).toBe(0);
    // A key that does not move the mark draws the marked line's panel before it acts.
    await user.keyboard('{Shift}');
    expect(panel).toHaveTextContent('Refunds go through');
    expect(usable()).toBeGreaterThan(0);
  });

  it('does not hold the panel back while the pointer or the focus is in it', async () => {
    const user = userEvent.setup();
    const { list, panel } = await moved(user);
    const usable = () => button(panel, 'replace').closest('[inert]') === null;
    await user.hover(button(panel, 'replace'));
    await user.keyboard('j');
    expect(panel).toHaveTextContent('Refunds go through');
    expect(usable()).toBe(true);
    await user.unhover(button(panel, 'replace'));
    await user.keyboard('j');
    expect(usable()).toBe(false);
    // The way to the replacing line, followed by keyboard inside the panel.
    await user.keyboard('kk');
    await user.tab({ shift: true });
    within(panel).getByRole('link', { name: 'Open the line that replaced it' }).focus();
    await user.keyboard('{Enter}');
    expect(list.querySelectorAll('[role="option"]')[2]).toHaveAttribute('aria-selected', 'true');
    expect(usable()).toBe(true);
    expect(panel).toContainElement(document.activeElement as HTMLElement);
  });
});
