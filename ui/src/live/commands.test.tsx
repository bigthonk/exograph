import '../test/classic-atlas';
// The palette's live actions (design spec 5) in the whole app: "Toggle live firing"
// turns the atlas's Live firing over in its address, and "Open trace drawer" opens the
// drawer with focus in it, as `l` and `t` do on the atlas (spec 6, 8.6).

import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { SESSION } from '../test/fixtures';
import { makeFixtureWorld } from '../atlas/fixture';
import { graphClient, quietCanvas, renderApp } from '../atlas/test-helpers';
import { liveCommands, liveFiringToggled } from './commands';

const world = makeFixtureWorld(SESSION.vaults.read, 20);

beforeEach(() => {
  quietCanvas();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

async function runInPalette(user: ReturnType<typeof userEvent.setup>, title: string) {
  await user.keyboard('{Control>}k{/Control}');
  const dialog = screen.getByRole('dialog', { name: 'Command palette' });
  await user.keyboard(title);
  expect(within(dialog).getAllByRole('option')[0]).toHaveTextContent(title);
  await user.keyboard('{Enter}');
  await act(() => Promise.resolve());
}

// Without a server the stream is lost, so the drawer shows its Retry rather than the log.
const drawer = () => document.querySelector('[data-trace-drawer]');
const panel = () => document.querySelector('[data-trace-panel]');

const params = (router: ReturnType<typeof renderApp>) =>
  Object.fromEntries(new URLSearchParams(router.state.location.search));

describe('the palette’s live actions', () => {
  it('are offered only once the live routes are served', () => {
    expect(liveCommands(false)).toEqual([]);
    expect(liveCommands(true).map((c) => [c.title, c.group])).toEqual([
      ['Toggle live firing', 'Actions'],
      ['Open trace drawer', 'Actions'],
    ]);
  });

  it('turns live firing over in the atlas address, keeping the rest of it', () => {
    expect(liveFiringToggled({ pathname: '/atlas', search: '?vault=eng&note=a.md' })).toBe(
      '/atlas?vault=eng&note=a.md&live=1',
    );
    expect(liveFiringToggled({ pathname: '/atlas', search: '?vault=eng&live=1' })).toBe(
      '/atlas?vault=eng',
    );
    expect(liveFiringToggled({ pathname: '/search', search: '?q=refund' })).toBe('/atlas?live=1');
  });

  it('Toggle live firing presses the atlas toggle, and Back lets it go', async () => {
    const user = userEvent.setup();
    const router = renderApp(graphClient({ world }), '/atlas?vault=eng');
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    const toggle = await screen.findByRole('button', { name: 'Live firing' });
    expect(toggle).toHaveAttribute('aria-pressed', 'false');
    await runInPalette(user, 'Toggle live firing');
    await waitFor(() => {
      expect(toggle).toHaveAttribute('aria-pressed', 'true');
    });
    expect(params(router)).toEqual({ vault: 'eng', live: '1' });
    await runInPalette(user, 'Toggle live firing');
    await waitFor(() => {
      expect(toggle).toHaveAttribute('aria-pressed', 'false');
    });
    await act(async () => {
      await router.navigate(-1);
    });
    expect(params(router)).toEqual({ vault: 'eng', live: '1' });
    expect(toggle).toHaveAttribute('aria-pressed', 'true');
  });

  it('Toggle live firing from another view opens the atlas with it on', async () => {
    const user = userEvent.setup();
    const router = renderApp(graphClient({ world }), '/status');
    await screen.findByRole('heading', { name: 'Status', level: 1 });
    await runInPalette(user, 'Toggle live firing');
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    expect(router.state.location.pathname).toBe('/atlas');
    expect(params(router)).toEqual({ live: '1' });
    expect(await screen.findByRole('button', { name: 'Live firing' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
  });

  it('Open trace drawer opens it with focus inside, on any view, and Escape gives focus back', async () => {
    const user = userEvent.setup();
    renderApp(graphClient({ world }), '/status');
    await screen.findByRole('heading', { name: 'Status', level: 1 });
    const opener = screen.getByRole('button', { name: 'Keyboard map' });
    opener.focus();
    await runInPalette(user, 'Open trace drawer');
    expect(drawer()).toHaveAttribute('data-trace-drawer', 'open');
    expect(screen.getByRole('heading', { name: 'Trace', level: 2 })).toBeInTheDocument();
    expect(panel()).toContainElement(document.activeElement as HTMLElement);
    await user.keyboard('{Escape}');
    expect(drawer()).toHaveAttribute('data-trace-drawer', 'collapsed');
    expect(opener).toHaveFocus();
  });

  it('Open trace drawer on an open drawer brings focus back into it', async () => {
    const user = userEvent.setup();
    renderApp(graphClient({ world }), '/status');
    await screen.findByRole('heading', { name: 'Status', level: 1 });
    const first = screen.getByRole('button', { name: /Search or jump to/ });
    first.focus();
    expect(first).toHaveFocus();
    await runInPalette(user, 'Open trace drawer');
    expect(drawer()).toHaveAttribute('data-trace-drawer', 'open');
    const elsewhere = screen.getByRole('button', { name: 'Keyboard map' });
    elsewhere.focus();
    expect(elsewhere).toHaveFocus();
    await runInPalette(user, 'Open trace drawer');
    expect(drawer()).toHaveAttribute('data-trace-drawer', 'open');
    expect(panel()).toContainElement(document.activeElement as HTMLElement);
    // Escape returns to the control left to reopen it, not the first opener.
    await user.keyboard('{Escape}');
    expect(elsewhere).toHaveFocus();
  });

  it('Open trace drawer from inside the open drawer keeps focus where it was', async () => {
    const user = userEvent.setup();
    renderApp(graphClient({ world }), '/status');
    await screen.findByRole('heading', { name: 'Status', level: 1 });
    await runInPalette(user, 'Open trace drawer');
    const close = within(panel() as HTMLElement).getByRole('button', { name: 'Close' });
    close.focus();
    await runInPalette(user, 'Open trace drawer');
    expect(close).toHaveFocus();
  });
});
