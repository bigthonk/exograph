import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import { answerFromWorld, makeFixtureWorld } from '../atlas/fixture';
import { graphClient, quietCanvas, renderApp } from '../atlas/test-helpers';
import { recentNotes, rememberNote, resetRecentNotes } from '../command/recent';
import { STATUS } from '../test/fixtures';
import { Sample } from './Sample';
import { exitWalkthroughSearch, isWalkthroughRequested, walkthroughHref } from './useFirstRun';

const fresh = {
  ...STATUS,
  vault: { ...STATUS.vault, notes: 0, lines: 0 },
  totals: { ...STATUS.totals, repos: 0 },
  repos: [],
};

const empty = {
  vaults: [{ id: 'eng', notes: 0 }],
  reefs: [],
  edges: [],
  ticks: [],
  more: false,
};

beforeEach(() => {
  quietCanvas();
  resetRecentNotes();
  localStorage.clear();
  sessionStorage.clear();
  delete document.documentElement.dataset['motion'];
});

describe('walkthrough URL helpers', () => {
  it('adds and strips only the walkthrough flag while keeping the project selection', () => {
    const href = walkthroughHref('?vault=eng&note=decisions.md&as_of=2026-12-10');
    expect(href).toBe('/atlas?vault=eng&note=decisions.md&as_of=2026-12-10&walkthrough=1');
    expect(isWalkthroughRequested(href.slice('/atlas'.length))).toBe(true);
    expect(isWalkthroughRequested('?walkthrough=0')).toBe(false);
    expect(exitWalkthroughSearch('?vault=eng&note=decisions.md&walkthrough=1')).toBe(
      '?vault=eng&note=decisions.md',
    );
    expect(exitWalkthroughSearch('?walkthrough=1')).toBe('');
  });
});

describe('Sample correction walkthrough', () => {
  it('completes all three steps via keyboard only and keeps state disposable', async () => {
    const user = userEvent.setup();
    const client = graphClient({ answer: () => empty, tools: { status: fresh } });
    const router = renderApp(client, '/');

    const trigger = await screen.findByRole('button', { name: 'Try the sample' });
    const callsBefore = client.calls.slice();
    const graphsBefore = client.graphCalls.slice();
    const sessionsBefore = structuredClone(client.sessions);

    trigger.focus();
    await user.keyboard('{Enter}');
    const dialog = screen.getByRole('dialog', { name: 'Sample memory' });
    expect(within(dialog).getByText('Local sample project · Disposable')).toBeVisible();

    // First focusable control stays Change to Wednesday, followed immediately by Reset sample.
    const change = within(dialog).getByRole('button', { name: 'Change to Wednesday' });
    expect(change).toHaveFocus();
    await user.tab();
    expect(within(dialog).getByRole('button', { name: 'Reset sample' })).toHaveFocus();

    // Try the alternative action first by keyboard: keep the Thursday guess.
    await user.tab();
    const keepThursday = within(dialog).getByRole('button', { name: 'Keep Thursday guess' });
    expect(keepThursday).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(
      within(dialog).getByText(
        /You acted on an unverified AI inference without recording a correction/,
      ),
    ).toBeVisible();

    // Now choose the correction (Step 1 -> Step 2).
    change.focus();
    await user.keyboard('{Enter}');
    expect(within(dialog).getByText('Superseded')).toBeVisible();
    expect(within(dialog).getByText(/We ship on Wednesdays/)).toBeVisible();
    expect(within(dialog).getByText(/Mira · Stated · Release meeting/)).toBeVisible();
    expect(within(dialog).getByText('We ship on Thursdays.')).toBeVisible();

    // Tab past Reset sample to Follow the correction (Step 2 -> Step 3).
    await user.tab();
    expect(within(dialog).getByRole('button', { name: 'Reset sample' })).toHaveFocus();
    await user.tab();
    const follow = within(dialog).getByRole('button', { name: 'Follow the correction' });
    expect(follow).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(
      within(dialog).getByText(/Staff two support engineers on Wednesday and follow up Thursday/),
    ).toBeVisible();

    // Tab to Inspect why Thursday no longer holds (Step 3).
    await user.tab();
    const inspect = within(dialog).getByRole('button', {
      name: 'Inspect why Thursday no longer holds',
    });
    expect(inspect).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(
      within(dialog).getByRole('region', { name: 'Why the old answer no longer holds' }),
    ).toBeVisible();
    expect(within(dialog).getByText('Missing record is not a negative result')).toBeVisible();
    expect(
      within(dialog).getByText(/Holiday weeks were not recorded in the Release meeting source/),
    ).toBeVisible();

    // Tab to Text alternative and verify accessible linear summary.
    await user.tab();
    const textToggle = within(dialog).getByRole('button', { name: 'Text alternative' });
    expect(textToggle).toHaveFocus();
    await user.keyboard('{Enter}');
    const textRegion = within(dialog).getByRole('region', { name: 'Accessible text alternative' });
    expect(textRegion).toBeVisible();
    expect(textRegion).toHaveTextContent(/l2 supersedes l1/);
    expect(textRegion).toHaveTextContent(/Support handoff/);
    expect(textRegion).toHaveTextContent(/Missing record is not a negative result/);

    // Reset clears all revealed state, including the text alternative.
    within(dialog).getByRole('button', { name: 'Reset sample' }).focus();
    await user.keyboard('{Enter}');
    expect(within(dialog).queryByText('Superseded')).toBeNull();
    expect(within(dialog).queryByText(/We ship on Wednesdays/)).toBeNull();
    expect(
      within(dialog).queryByRole('region', { name: 'Accessible text alternative' }),
    ).toBeNull();

    // No writes, no extra requests, no storage or recent-item leakage during the entire walkthrough.
    expect(client.calls).toEqual(callsBefore);
    expect(client.graphCalls).toEqual(graphsBefore);
    expect(client.sessions).toEqual(sessionsBefore);
    expect(recentNotes()).toEqual([]);
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);

    // Exit straight to the current project from the dialog footer.
    const exit = within(dialog).getByRole('button', { name: 'Exit to current project' });
    exit.focus();
    await user.keyboard('{Enter}');
    expect(await screen.findByRole('heading', { name: 'Atlas', level: 1 })).toBeVisible();
    expect(router.state.location.pathname).toBe('/atlas');
    expect(client.calls.filter((call) => call.tool === 'note_append')).toEqual([]);
    expect(client.sessions).toEqual(sessionsBefore);
    expect(recentNotes()).toEqual([]);
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
  });

  it('keeps the text alternative synchronized with the current step before correction', async () => {
    const user = userEvent.setup();
    render(<Sample />);
    await user.click(screen.getByRole('button', { name: 'Text alternative' }));
    const textRegion = screen.getByRole('region', { name: 'Accessible text alternative' });
    expect(textRegion).toHaveTextContent(/We ship on Thursdays\./);
    expect(textRegion).not.toHaveTextContent(/We ship on Wednesdays/);
    expect(textRegion).not.toHaveTextContent(/Superseded/i);

    await user.click(screen.getByRole('button', { name: 'Change to Wednesday' }));
    expect(textRegion).toHaveTextContent(/We ship on Wednesdays/);
    expect(textRegion).toHaveTextContent(/l2 supersedes l1/);
  });

  it('works cleanly with reduced motion and on a narrow mobile viewport', async () => {
    const user = userEvent.setup();
    document.documentElement.dataset['motion'] = 'reduce';
    vi.stubGlobal('innerWidth', 360);
    try {
      const { container } = render(<Sample headingLevel={2} />);
      // No inline transition or animation styles that could override reduced motion.
      for (const el of container.querySelectorAll('*')) {
        expect((el as HTMLElement).style.animation).toBe('');
        expect((el as HTMLElement).style.transition).toBe('');
      }
      // Headings start at h2 with h3 subsections when mounted in page mode.
      expect(
        screen.getByRole('heading', { level: 2, name: 'When does Larkspur ship?' }),
      ).toBeVisible();
      await user.click(screen.getByRole('button', { name: 'Change to Wednesday' }));
      await user.click(screen.getByRole('button', { name: 'Follow the correction' }));
      await user.click(
        screen.getByRole('button', { name: 'Inspect why Thursday no longer holds' }),
      );
      expect(
        screen.getByRole('heading', { level: 3, name: 'Why the old answer no longer holds' }),
      ).toBeVisible();
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe('reopening the walkthrough in a populated root', () => {
  it('reopens without touching real notes or recent items and preserves the project selection', async () => {
    const user = userEvent.setup();
    const world = makeFixtureWorld(['eng'], 4);
    const firstNote = world.vaults[0]?.notes[0]?.path;
    if (!firstNote) throw new Error('fixture note required');
    rememberNote({ vault: 'eng', note: firstNote, title: 'Existing note' });

    const client = graphClient({
      answer: (query) => answerFromWorld(world, query),
      tools: { status: STATUS },
    });
    const router = renderApp(client, `/atlas?vault=eng&note=${encodeURIComponent(firstNote)}`);
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await waitFor(() => expect(screen.getByRole('treeitem', { name: /^eng, / })).toBeVisible());

    const statusCallsBefore = client.calls.filter(
      (call) => call.tool === 'status' && JSON.stringify(call.args) === '{}',
    ).length;
    const writeCallsBefore = client.calls.filter((call) => call.tool === 'note_append').length;
    const sessionsBefore = structuredClone(client.sessions);

    await act(() => router.navigate(walkthroughHref(router.state.location.search)));
    expect(await screen.findByRole('heading', { level: 1, name: 'Sample memory' })).toBeVisible();
    // Never mislabels a populated root as empty or leaks real vault names into the sample.
    expect(screen.queryByText('No notes you can read yet.')).toBeNull();
    expect(screen.getByText('Local sample project · Disposable')).toBeVisible();

    await user.click(screen.getByRole('button', { name: 'Change to Wednesday' }));
    await user.click(screen.getByRole('button', { name: 'Follow the correction' }));
    await user.click(screen.getByRole('button', { name: 'Inspect why Thursday no longer holds' }));
    expect(screen.getByText('Missing record is not a negative result')).toBeVisible();

    await user.click(screen.getByRole('button', { name: 'Return to current project' }));
    expect(await screen.findByRole('heading', { name: 'Atlas', level: 1 })).toBeVisible();
    expect(router.state.location.search).toBe(`?vault=eng&note=${encodeURIComponent(firstNote)}`);
    expect(screen.queryByText(/The first note is on the map/)).toBeNull();

    // Reopening a second time starts fresh at Step 1.
    await act(() => router.navigate(walkthroughHref(router.state.location.search)));
    expect(await screen.findByRole('heading', { level: 1, name: 'Sample memory' })).toBeVisible();
    expect(screen.queryByText('Superseded')).toBeNull();
    expect(screen.getByRole('button', { name: 'Change to Wednesday' })).toBeVisible();

    // Recent items, sessions, writes and empty-root status calls stayed untouched.
    expect(recentNotes()).toEqual([{ vault: 'eng', note: firstNote, title: 'Existing note' }]);
    expect(client.sessions).toEqual(sessionsBefore);
    expect(client.calls.filter((call) => call.tool === 'note_append')).toHaveLength(
      writeCallsBefore,
    );
    expect(
      client.calls.filter((call) => call.tool === 'status' && JSON.stringify(call.args) === '{}'),
    ).toHaveLength(statusCallsBefore);
  });

  it('can open directly at /atlas?walkthrough=1 on a populated root without triggering first-memory announcements', async () => {
    const user = userEvent.setup();
    const world = makeFixtureWorld(['eng'], 2);
    const client = graphClient({
      answer: (query) => answerFromWorld(world, query),
      tools: { status: STATUS },
    });
    const router = renderApp(client, '/atlas?walkthrough=1');
    expect(await screen.findByRole('heading', { level: 1, name: 'Sample memory' })).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Return to current project' }));
    expect(await screen.findByRole('heading', { name: 'Atlas', level: 1 })).toBeVisible();
    expect(router.state.location.search).toBe('');
    expect(screen.queryByText(/The first note is on the map/)).toBeNull();
  });

  it('returns to the source-only Atlas without enabling empty-root onboarding steps', async () => {
    const user = userEvent.setup();
    const oneSource = { ...fresh, vault: { ...fresh.vault, notes: 1 } };
    const client = graphClient({ answer: () => empty, tools: { status: oneSource } });
    renderApp(client, '/atlas?walkthrough=1');
    expect(await screen.findByRole('heading', { level: 1, name: 'Sample memory' })).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Return to current project' }));
    expect(
      await screen.findByRole('heading', { name: '1 note in sources/ is ready to search.' }),
    ).toBeVisible();
    expect(screen.queryByText('Ask your assistant to save one')).toBeNull();
  });

  it('never masks a refused or unreachable root behind the reopened walkthrough', async () => {
    const client = graphClient({
      answer: () => {
        throw new ApiError(403, 'refused', 'Access denied');
      },
      tools: { status: STATUS },
    });
    renderApp(client, '/atlas?walkthrough=1');
    expect(await screen.findByText('Access denied')).toBeVisible();
    expect(screen.queryByRole('heading', { name: 'Sample memory' })).toBeNull();
  });
});
