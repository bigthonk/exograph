import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import type { Graph, LinksArgs, LinksResult, ReadResult } from '../api/generated';
import { answerFromWorld, makeFixtureWorld } from '../atlas/fixture';
import { graphClient, quietCanvas, renderApp } from '../atlas/test-helpers';
import { recentNotes, rememberNote, resetRecentNotes } from '../command/recent';
import { publishMemoryChange } from '../live/changes';
import { LINES, NOTE_TEXT } from '../provenance/testing';
import { STATUS } from '../test/fixtures';
import { SAMPLE_PROJECT } from './sample-data';
import { Sample } from './Sample';
import { exitWalkthroughSearch, isWalkthroughRequested, walkthroughHref } from './useFirstRun';

const fresh = {
  ...STATUS,
  vault: { ...STATUS.vault, notes: 0, lines: 0 },
  totals: { ...STATUS.totals, repos: 0 },
  repos: [],
};

const sampleRead = (vault: string, note: string): ReadResult => ({
  loc: {
    vault,
    note,
    lines: [1, 1],
    checksum: `sha256:${'a'.repeat(64)}`,
  },
  text: '# Existing note\n',
  lines: [],
  truncated: false,
});

/** `links` of a note with no relation and no evidence the viewer can see. */
const NO_LINKS: LinksResult = { edges: [], more: false };

/** An answer held back until the test lets it through or fails it. */
function deferred<T>() {
  let resolve: (value: T) => void = () => undefined;
  let reject: (error: Error) => void = () => undefined;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

/** Lets answers already given reach the page, so that "not shown" is said of a settled page. */
async function settled() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

const sampleHeading = () => screen.queryByRole('heading', { name: 'Sample memory' });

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

    // Reach Try the sample via Tab from the Welcome heading, then open with Enter.
    await user.tab();
    expect(trigger).toHaveFocus();
    await user.keyboard('{Enter}');
    const dialog = screen.getByRole('dialog', { name: 'Sample memory' });
    expect(within(dialog).getByText('Local sample project · Disposable')).toBeVisible();

    // First focusable control stays Use release notes, followed immediately by Reset sample.
    const change = within(dialog).getByRole('button', { name: 'Use release notes' });
    const reset = within(dialog).getByRole('button', { name: 'Reset sample' });
    expect(change).toHaveFocus();
    await user.tab();
    expect(reset).toHaveFocus();

    // Try the alternative action first via keyboard: keep the original guess.
    await user.tab();
    const keepGuess = within(dialog).getByRole('button', { name: 'Keep original guess' });
    expect(keepGuess).toHaveFocus();
    expect(keepGuess).not.toHaveAttribute('aria-pressed');
    await user.keyboard('{Enter}');
    expect(
      within(dialog).getByText(
        /You acted on an unverified AI inference without recording a correction/,
      ),
    ).toBeVisible();

    // Shift+Tab back to Use release notes and activate it (Step 1 -> Step 2).
    await user.tab({ shift: true });
    expect(reset).toHaveFocus();
    await user.tab({ shift: true });
    expect(change).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(within(dialog).getByText('Superseded')).toBeVisible();
    expect(
      within(dialog).getByText(/Exograph 0\.2\.0 shipped the portable Rust build/),
    ).toBeVisible();
    expect(within(dialog).getByText(/Maintainer · Stated · Release notes/)).toBeVisible();
    expect(within(dialog).getByText('The download uses the SQLite build.')).toBeVisible();

    // Verify visual relationships show the same subject -> edge -> object direction as text.
    const relationships = within(dialog).getByRole('region', { name: 'Sample relationships' });
    expect(relationships).toHaveTextContent(/@l2 cites Release notes/);
    expect(relationships).toHaveTextContent(
      /Release test plan \(checks\/release\.md\) depends_on builds\/package\.md/,
    );

    // Tab past Reset sample and Follow to verify Inspect cannot skip Follow.
    await user.tab();
    expect(reset).toHaveFocus();
    await user.tab();
    const follow = within(dialog).getByRole('button', { name: 'Follow the correction' });
    expect(follow).toHaveFocus();
    expect(follow).not.toHaveAttribute('aria-pressed');
    await user.tab();
    const inspect = within(dialog).getByRole('button', {
      name: 'Compare build evidence',
    });
    expect(inspect).toHaveFocus();
    expect(inspect).toHaveAttribute('aria-disabled', 'true');
    expect(inspect).not.toHaveAttribute('aria-pressed');
    await user.keyboard('{Enter}');
    expect(
      within(dialog).queryByRole('region', { name: 'Why the old answer no longer holds' }),
    ).toBeNull();

    // Shift+Tab back to Follow the correction and complete Step 2.
    await user.tab({ shift: true });
    expect(follow).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(
      within(dialog).getByText(/Test the portable binary from the release archive/),
    ).toBeVisible();

    // Tab to Compare build evidence and complete Step 3.
    await user.tab();
    expect(inspect).toHaveFocus();
    expect(inspect).toHaveAttribute('aria-disabled', 'false');
    await user.keyboard('{Enter}');
    const evidence = within(dialog).getByRole('region', {
      name: 'Why the old answer no longer holds',
    });
    expect(evidence).toBeVisible();
    expect(within(dialog).getByText('What remains unknown')).toBeVisible();
    expect(within(dialog).getByText(/The release notes give no speed comparison/)).toBeVisible();
    // Both source excerpts are rendered and genuinely omit any speed comparison.
    expect(SAMPLE_PROJECT.correctionLine.sourceExcerpt).not.toMatch(/speed/i);
    const comparison = evidence.querySelector('dl');
    expect(comparison).not.toBeNull();
    expect(comparison).toHaveTextContent(SAMPLE_PROJECT.correctionLine.sourceExcerpt);
    expect(comparison).toHaveTextContent(SAMPLE_PROJECT.oldLine.sourceExcerpt);
    expect(comparison?.textContent).not.toMatch(/speed/i);

    // Tab to Text alternative (stable accessible name with aria-pressed toggle).
    await user.tab();
    const textToggle = within(dialog).getByRole('button', { name: 'Text alternative' });
    expect(textToggle).toHaveFocus();
    expect(textToggle).toHaveAttribute('aria-pressed', 'false');
    await user.keyboard('{Enter}');
    expect(textToggle).toHaveAttribute('aria-pressed', 'true');
    const textRegion = within(dialog).getByRole('region', { name: 'Accessible text alternative' });
    expect(textRegion).toBeVisible();
    expect(textRegion).toHaveTextContent(/l2 supersedes l1/);
    expect(textRegion).toHaveTextContent(
      /Release test plan \(checks\/release\.md\) depends_on builds\/package\.md/,
    );
    expect(textRegion).toHaveTextContent(/What remains unknown/);

    // Shift+Tab back to Reset sample and reset via keyboard.
    await user.tab({ shift: true });
    expect(inspect).toHaveFocus();
    await user.tab({ shift: true });
    expect(follow).toHaveFocus();
    await user.tab({ shift: true });
    expect(reset).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(within(dialog).queryByText('Superseded')).toBeNull();
    expect(
      within(dialog).queryByText(/Exograph 0\.2\.0 shipped the portable Rust build/),
    ).toBeNull();
    expect(
      within(dialog).queryByRole('region', { name: 'Accessible text alternative' }),
    ).toBeNull();

    // Re-applying Use release notes confirms Follow and Inspect were reset too.
    await user.tab({ shift: true });
    expect(change).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(within(dialog).getByRole('button', { name: 'Follow the correction' })).toHaveAttribute(
      'aria-disabled',
      'false',
    );
    expect(within(dialog).getByRole('button', { name: 'Compare build evidence' })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    expect(
      within(dialog).queryByRole('region', { name: 'Why the old answer no longer holds' }),
    ).toBeNull();
    expect(within(dialog).queryByText(/Updated plan:/)).toBeNull();

    // Reset once more so the exit sequence starts from the clean initial state.
    await user.tab();
    expect(reset).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(within(dialog).queryByText('Superseded')).toBeNull();

    // No writes, no extra requests, no storage or recent-item leakage during the entire walkthrough.
    expect(client.calls).toEqual(callsBefore);
    expect(client.graphCalls).toEqual(graphsBefore);
    expect(client.sessions).toEqual(sessionsBefore);
    expect(recentNotes()).toEqual([]);
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);

    // Tab through Keep original guess, Text alternative and Close to Exit to current project.
    await user.tab();
    expect(within(dialog).getByRole('button', { name: 'Keep original guess' })).toHaveFocus();
    await user.tab();
    expect(within(dialog).getByRole('button', { name: 'Text alternative' })).toHaveFocus();
    await user.tab();
    expect(within(dialog).getByRole('button', { name: 'Close' })).toHaveFocus();
    await user.tab();
    const exit = within(dialog).getByRole('button', { name: 'Exit to current project' });
    expect(exit).toHaveFocus();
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
    const toggle = screen.getByRole('button', { name: 'Text alternative' });
    expect(toggle).toHaveAttribute('aria-pressed', 'false');
    await user.click(toggle);
    expect(toggle).toHaveAttribute('aria-pressed', 'true');
    const textRegion = screen.getByRole('region', { name: 'Accessible text alternative' });
    expect(textRegion).toHaveTextContent(/The download uses the SQLite build\./);
    expect(textRegion).not.toHaveTextContent(/Exograph 0\.2\.0 shipped the portable Rust build/);
    expect(textRegion).not.toHaveTextContent(/Superseded/i);

    await user.click(screen.getByRole('button', { name: 'Keep original guess' }));
    expect(textRegion).toHaveTextContent(/Release test plan \(checks\/release\.md\)/);

    await user.click(screen.getByRole('button', { name: 'Use release notes' }));
    expect(textRegion).toHaveTextContent(/Exograph 0\.2\.0 shipped the portable Rust build/);
    expect(textRegion).toHaveTextContent(/l2 supersedes l1/);

    await user.click(toggle);
    expect(toggle).toHaveAttribute('aria-pressed', 'false');
    expect(screen.queryByRole('region', { name: 'Accessible text alternative' })).toBeNull();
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
        screen.getByRole('heading', { level: 2, name: 'Which build shipped in Exograph 0.2.0?' }),
      ).toBeVisible();
      await user.click(screen.getByRole('button', { name: 'Use release notes' }));
      await user.click(screen.getByRole('button', { name: 'Follow the correction' }));
      await user.click(screen.getByRole('button', { name: 'Compare build evidence' }));
      expect(
        screen.getByRole('heading', { level: 3, name: 'Why the old answer no longer holds' }),
      ).toBeVisible();
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe('reopening the walkthrough in a populated root', () => {
  beforeEach(() => {
    localStorage.setItem('exograph.atlas.skin', 'classic');
  });
  it('reopens without touching real notes or recent items and preserves the project selection and hash', async () => {
    const user = userEvent.setup();
    const world = makeFixtureWorld(['eng'], 4);
    const firstNote = world.vaults[0]?.notes[0]?.path;
    if (!firstNote) throw new Error('fixture note required');
    rememberNote({ vault: 'eng', note: firstNote, title: 'Existing note' });

    const client = graphClient({
      answer: (query) => answerFromWorld(world, query),
      tools: { status: STATUS, read: sampleRead('eng', firstNote), links: NO_LINKS },
    });
    const router = renderApp(
      client,
      `/atlas?vault=eng&note=${encodeURIComponent(firstNote)}#evidence`,
    );
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await waitFor(() => expect(screen.getByRole('treeitem', { name: /^eng, / })).toBeVisible());

    const statusCallsBefore = client.calls.filter(
      (call) => call.tool === 'status' && JSON.stringify(call.args) === '{}',
    ).length;
    const writeCallsBefore = client.calls.filter((call) => call.tool === 'note_append').length;
    const sessionsBefore = structuredClone(client.sessions);

    await act(() =>
      router.navigate(
        `${walkthroughHref(router.state.location.search)}${router.state.location.hash}`,
      ),
    );
    expect(await screen.findByRole('heading', { level: 1, name: 'Sample memory' })).toBeVisible();
    // Never mislabels a populated root as empty or leaks real vault names into the sample.
    expect(screen.queryByText('No notes you can read yet.')).toBeNull();
    expect(screen.getByText('Local sample project · Disposable')).toBeVisible();

    await user.click(screen.getByRole('button', { name: 'Use release notes' }));
    await user.click(screen.getByRole('button', { name: 'Follow the correction' }));
    await user.click(screen.getByRole('button', { name: 'Compare build evidence' }));
    expect(screen.getByText('What remains unknown')).toBeVisible();

    // Pressing Escape while a sample button has focus must not trigger Atlas deselect().
    await user.keyboard('{Escape}');
    expect(screen.getByRole('heading', { level: 1, name: 'Sample memory' })).toBeVisible();
    expect(router.state.location.search).toBe(
      `?vault=eng&note=${encodeURIComponent(firstNote)}&walkthrough=1`,
    );
    expect(router.state.location.hash).toBe('#evidence');

    await user.click(screen.getByRole('button', { name: 'Return to current project' }));
    expect(await screen.findByRole('heading', { name: 'Atlas', level: 1 })).toBeVisible();
    expect(router.state.location.search).toBe(`?vault=eng&note=${encodeURIComponent(firstNote)}`);
    expect(router.state.location.hash).toBe('#evidence');
    expect(screen.queryByText(/The first note is on the map/)).toBeNull();

    // Reopening a second time starts fresh at Step 1.
    await act(() => router.navigate(walkthroughHref(router.state.location.search)));
    expect(await screen.findByRole('heading', { level: 1, name: 'Sample memory' })).toBeVisible();
    expect(screen.queryByText('Superseded')).toBeNull();
    expect(screen.getByRole('button', { name: 'Use release notes' })).toBeVisible();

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

  it('returns to the Atlas instead of reopening Welcome after opening /atlas?walkthrough=1 on an empty root', async () => {
    const user = userEvent.setup();
    const client = graphClient({ answer: () => empty, tools: { status: fresh } });
    const router = renderApp(client, '/atlas?walkthrough=1');
    expect(await screen.findByRole('heading', { level: 1, name: 'Sample memory' })).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Return to current project' }));
    expect(await screen.findByRole('heading', { name: 'Atlas', level: 1 })).toBeVisible();
    expect(router.state.location.search).toBe('');
    expect(screen.queryByRole('heading', { name: 'Welcome to Exograph' })).toBeNull();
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

  it('never masks a failed vault listing behind the reopened walkthrough when overview is ready', async () => {
    const client = graphClient({
      answer: (query) => {
        if (query.vault) throw new ApiError(503, 'internal', 'Listing failed');
        return empty;
      },
      tools: { status: fresh },
    });
    renderApp(client, '/atlas?vault=eng&walkthrough=1');
    expect(await screen.findByRole('alert')).toHaveTextContent('Listing failed');
    expect(screen.queryByRole('heading', { name: 'Sample memory' })).toBeNull();
  });

  it('keeps a retained status failure visible and waits for a deferred retry before reopening', async () => {
    const user = userEvent.setup();
    const client = graphClient({ answer: () => empty, tools: { status: fresh } });
    let finishRetry: (() => void) | undefined;
    let rejectRetry: ((error: Error) => void) | undefined;
    const call = vi
      .spyOn(client, 'call')
      .mockRejectedValueOnce(new ApiError(503, 'internal', 'Busy'))
      .mockImplementationOnce(
        () =>
          new Promise<typeof fresh>((_, reject) => {
            rejectRetry = reject;
          }),
      )
      .mockImplementationOnce(
        () =>
          new Promise<typeof fresh>((resolve) => {
            finishRetry = () => resolve(fresh);
          }),
      );
    const router = renderApp(client, '/');
    expect(await screen.findByRole('alert')).toHaveTextContent('Busy');
    await act(() => router.navigate('/atlas?walkthrough=1'));
    const alert = screen.getByRole('alert');
    expect(alert).toBeVisible();
    expect(alert).toHaveTextContent('Busy');
    expect(screen.queryByRole('heading', { name: 'Sample memory' })).toBeNull();

    // Start retry #1 and hold it pending: walkthrough must NOT open prematurely.
    await user.click(within(alert).getByRole('button', { name: 'Try again' }));
    expect(screen.queryByRole('heading', { name: 'Sample memory' })).toBeNull();
    await act(async () => {
      rejectRetry?.(new ApiError(503, 'internal', 'Still busy'));
      await Promise.resolve();
    });
    expect(await screen.findByRole('alert')).toHaveTextContent('Still busy');
    expect(screen.queryByRole('heading', { name: 'Sample memory' })).toBeNull();

    // Start retry #2, hold pending, then resolve: walkthrough opens only after success.
    await user.click(within(screen.getByRole('alert')).getByRole('button', { name: 'Try again' }));
    expect(screen.queryByRole('heading', { name: 'Sample memory' })).toBeNull();
    await act(async () => {
      finishRetry?.();
      await Promise.resolve();
    });
    expect(await screen.findByRole('heading', { level: 1, name: 'Sample memory' })).toBeVisible();
    call.mockRestore();
  });

  it('reopens at a historical date even if an earlier empty-root status check at Now failed', async () => {
    const client = graphClient({ answer: () => empty, tools: { status: fresh } });
    const call = vi
      .spyOn(client, 'call')
      .mockRejectedValueOnce(new ApiError(503, 'internal', 'Busy'));
    const router = renderApp(client, '/');
    expect(await screen.findByRole('alert')).toHaveTextContent('Busy');
    await act(() => router.navigate('/atlas?as_of=2026-01-01&walkthrough=1'));
    expect(await screen.findByRole('heading', { level: 1, name: 'Sample memory' })).toBeVisible();
    call.mockRestore();
  });

  it('waits for deferred vault listing and note read before opening so walkthrough progress is not reset', async () => {
    const user = userEvent.setup();
    const world = makeFixtureWorld(['eng'], 2);
    const firstNote = world.vaults[0]?.notes[0]?.path;
    if (!firstNote) throw new Error('fixture note required');

    let resolveListing: (() => void) | undefined;
    const listingPromise = new Promise<ReturnType<typeof answerFromWorld>>((resolve) => {
      resolveListing = () => resolve(answerFromWorld(world, { vault: 'eng' }));
    });
    let resolveRead: (() => void) | undefined;
    const readPromise = new Promise<ReturnType<typeof sampleRead>>((resolve) => {
      resolveRead = () => resolve(sampleRead('eng', firstNote));
    });

    const client = graphClient({
      answer: (query) => (query.vault ? listingPromise : answerFromWorld(world, query)),
      tools: { status: STATUS, links: NO_LINKS },
    });
    let readRequested = false;
    const original = client.call.bind(client);
    vi.spyOn(client, 'call').mockImplementation((tool, args, options) => {
      if (tool === 'read') {
        readRequested = true;
        return readPromise;
      }
      return original(tool, args, options);
    });

    renderApp(client, `/atlas?vault=eng&note=${encodeURIComponent(firstNote)}&walkthrough=1`);
    // Overview resolves first, but vault listing is still pending: walkthrough must wait.
    await waitFor(() => expect(client.graphCalls.some((q) => q.vault === 'eng')).toBe(true));
    expect(screen.queryByRole('heading', { name: 'Sample memory' })).toBeNull();

    // Resolve listing -> selected-note read starts, still pending: walkthrough still waits.
    await act(async () => {
      resolveListing?.();
      await listingPromise;
    });
    await waitFor(() => expect(readRequested).toBe(true));
    expect(screen.queryByRole('heading', { name: 'Sample memory' })).toBeNull();

    // Resolve read -> walkthrough opens once and retains progress.
    await act(async () => {
      resolveRead?.();
      await readPromise;
    });
    expect(await screen.findByRole('heading', { level: 1, name: 'Sample memory' })).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Use release notes' }));
    expect(screen.getByText('Superseded')).toBeVisible();
  });

  it('never masks a refused selected-note read behind the reopened walkthrough', async () => {
    const world = makeFixtureWorld(['eng'], 2);
    const firstNote = world.vaults[0]?.notes[0]?.path;
    if (!firstNote) throw new Error('fixture note required');
    const client = graphClient({
      answer: (query) => answerFromWorld(world, query),
      tools: { status: STATUS, read: sampleRead('eng', firstNote) },
    });
    const original = client.call.bind(client);
    vi.spyOn(client, 'call').mockImplementation((tool, args, options) => {
      if (tool === 'read')
        return Promise.reject(new ApiError(403, 'refused', 'Note access denied'));
      return original(tool, args, options);
    });
    renderApp(client, `/atlas?vault=eng&note=${encodeURIComponent(firstNote)}&walkthrough=1`);
    expect(await screen.findByText(/Note access denied/)).toBeVisible();
    expect(screen.queryByRole('heading', { name: 'Sample memory' })).toBeNull();
  });

  it.each([
    ['a vault named alone in the address', '/atlas?vault=eng&walkthrough=1'],
    ['the only vault that holds notes', '/atlas?walkthrough=1'],
  ])(
    'waits for the listing of %s, keeps its 503 retryable and first opens after the retry',
    async (_, address) => {
      const user = userEvent.setup();
      const world = makeFixtureWorld(['eng'], 2);
      let listing = deferred<Graph>();
      const client = graphClient({
        answer: (query) => (query.vault ? listing.promise : answerFromWorld(world, query)),
        tools: { status: STATUS },
      });
      const listings = () => client.graphCalls.filter((query) => query.vault === 'eng').length;
      renderApp(client, address);

      // The overview is in, the vault's listing is still on its way: nothing of the sample yet.
      await waitFor(() => expect(listings()).toBeGreaterThan(0));
      await settled();
      expect(sampleHeading()).toBeNull();

      const failed = listing;
      listing = deferred<Graph>();
      const asked = listings();
      await act(async () => {
        failed.reject(new ApiError(503, 'internal', 'Listing failed'));
        await failed.promise.catch(() => undefined);
      });
      const alert = await screen.findByRole('alert');
      expect(alert).toHaveTextContent('Listing failed');
      expect(sampleHeading()).toBeNull();

      // The retry is held back as well: the sample still waits for it.
      await user.click(screen.getByRole('button', { name: 'Try again' }));
      await waitFor(() => expect(listings()).toBeGreaterThan(asked));
      await settled();
      expect(sampleHeading()).toBeNull();

      await act(async () => {
        listing.resolve(answerFromWorld(world, { vault: 'eng' }));
        await listing.promise;
      });
      expect(await screen.findByRole('heading', { level: 1, name: 'Sample memory' })).toBeVisible();
      expect(screen.queryByText('Listing failed')).toBeNull();
      // It opened once, after the listing: a choice made in it stays.
      await user.click(screen.getByRole('button', { name: 'Use release notes' }));
      await settled();
      expect(screen.getByText('Superseded')).toBeVisible();
    },
  );

  it('waits for a date on its way and for the listings it asks for again', async () => {
    const user = userEvent.setup();
    const world = makeFixtureWorld(['eng'], 2);
    const overviewThen = deferred<Graph>();
    let listingThen = deferred<Graph>();
    const client = graphClient({
      answer: (query) =>
        !query.as_of
          ? answerFromWorld(world, query)
          : query.vault
            ? listingThen.promise
            : overviewThen.promise,
      tools: { status: STATUS },
    });
    const listings = () => client.graphCalls.filter((query) => query.as_of && query.vault).length;
    const router = renderApp(client, '/atlas');
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await waitFor(() => expect(screen.getByRole('treeitem', { name: /^eng, / })).toBeVisible());
    await waitFor(() => expect(client.graphCalls.some((query) => query.vault)).toBe(true));
    await settled();

    // The map of Now is whole and stays drawn; the date asked for has no answer yet.
    await act(() => router.navigate('/atlas?as_of=2026-01-01&walkthrough=1'));
    await waitFor(() => expect(client.graphCalls.some((query) => query.as_of)).toBe(true));
    await settled();
    expect(sampleHeading()).toBeNull();

    // The date is accepted, and the vault drawn is listed again for it.
    await act(async () => {
      overviewThen.resolve(answerFromWorld(world, {}));
      await overviewThen.promise;
    });
    await waitFor(() => expect(listings()).toBeGreaterThan(0));
    await settled();
    expect(sampleHeading()).toBeNull();

    const failed = listingThen;
    listingThen = deferred<Graph>();
    const asked = listings();
    await act(async () => {
      failed.reject(new ApiError(503, 'internal', 'Listing failed'));
      await failed.promise.catch(() => undefined);
    });
    expect(await screen.findByRole('alert')).toHaveTextContent('Listing failed');
    expect(sampleHeading()).toBeNull();

    await user.click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(listings()).toBeGreaterThan(asked));
    await settled();
    expect(sampleHeading()).toBeNull();

    await act(async () => {
      listingThen.resolve(answerFromWorld(world, { vault: 'eng' }));
      await listingThen.promise;
    });
    expect(await screen.findByRole('heading', { level: 1, name: 'Sample memory' })).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Use release notes' }));
    await settled();
    expect(screen.getByText('Superseded')).toBeVisible();
  });

  it('waits for the count of repositories that the listing gave the Atlas time to ask for', async () => {
    const user = userEvent.setup();
    const world = makeFixtureWorld(['eng'], 2);
    const client = graphClient({
      answer: (query) => answerFromWorld(world, query),
      tools: { status: STATUS },
    });
    let count = deferred<typeof STATUS>();
    let asked = 0;
    const original = client.call.bind(client);
    vi.spyOn(client, 'call').mockImplementation((tool, args, options) => {
      if (tool !== 'status') return original(tool, args, options);
      asked += 1;
      return count.promise;
    });
    renderApp(client, '/atlas?vault=eng&walkthrough=1');

    // The vault is listed, the count is still on its way.
    await waitFor(() => expect(asked).toBeGreaterThan(0));
    await waitFor(() => expect(screen.getByRole('treeitem', { name: /^eng, / })).toBeVisible());
    await settled();
    expect(sampleHeading()).toBeNull();

    const failed = count;
    count = deferred<typeof STATUS>();
    const before = asked;
    await act(async () => {
      failed.reject(new ApiError(503, 'internal', 'Count busy'));
      await failed.promise.catch(() => undefined);
    });
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Count busy');
    expect(sampleHeading()).toBeNull();

    await user.click(within(alert).getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(asked).toBeGreaterThan(before));
    await settled();
    expect(sampleHeading()).toBeNull();

    await act(async () => {
      count.resolve(STATUS);
      await count.promise;
    });
    expect(await screen.findByRole('heading', { level: 1, name: 'Sample memory' })).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Use release notes' }));
    await settled();
    expect(screen.getByText('Superseded')).toBeVisible();
  });

  it('keeps a choice made in the open walkthrough while a first note saved elsewhere is listed', async () => {
    const user = userEvent.setup();
    const world = makeFixtureWorld(['eng'], 1);
    let saved = false;
    const listing = deferred<Graph>();
    const client = graphClient({
      answer: (query) =>
        !saved ? empty : query.vault ? listing.promise : answerFromWorld(world, query),
      tools: { status: fresh },
    });
    renderApp(client, '/atlas?walkthrough=1');
    expect(await screen.findByRole('heading', { level: 1, name: 'Sample memory' })).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Use release notes' }));
    expect(screen.getByText('Superseded')).toBeVisible();

    // The write gives the root its only vault with notes, which the Atlas underneath lists.
    saved = true;
    act(() => {
      publishMemoryChange('write');
    });
    await waitFor(() =>
      expect(client.graphCalls.some((query) => query.vault === 'eng')).toBe(true),
    );
    await settled();
    expect(screen.getByText('Superseded')).toBeVisible();

    await act(async () => {
      listing.resolve(answerFromWorld(world, { vault: 'eng' }));
      await listing.promise;
    });
    await settled();
    expect(screen.getByRole('heading', { level: 1, name: 'Sample memory' })).toBeVisible();
    expect(screen.getByText('Superseded')).toBeVisible();
  });

  it('gives way to a listing that fails under the open walkthrough, and waits for its retry', async () => {
    const user = userEvent.setup();
    const world = makeFixtureWorld(['eng'], 1);
    let saved = false;
    let listing = deferred<Graph>();
    const client = graphClient({
      answer: (query) =>
        !saved ? empty : query.vault ? listing.promise : answerFromWorld(world, query),
      tools: { status: fresh },
    });
    const listings = () => client.graphCalls.filter((query) => query.vault === 'eng').length;
    renderApp(client, '/atlas?walkthrough=1');
    expect(await screen.findByRole('heading', { level: 1, name: 'Sample memory' })).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Use release notes' }));

    saved = true;
    act(() => {
      publishMemoryChange('write');
    });
    await waitFor(() => expect(listings()).toBeGreaterThan(0));
    await settled();
    expect(screen.getByText('Superseded')).toBeVisible();

    // The failure is the Atlas's to tell: the sample is not kept in front of it.
    const failed = listing;
    listing = deferred<Graph>();
    const asked = listings();
    await act(async () => {
      failed.reject(new ApiError(503, 'internal', 'Listing failed'));
      await failed.promise.catch(() => undefined);
    });
    expect(await screen.findByRole('alert')).toHaveTextContent('Listing failed');
    expect(sampleHeading()).toBeNull();

    // Having been open does not let it back in while the retry is on its way.
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(listings()).toBeGreaterThan(asked));
    await settled();
    expect(sampleHeading()).toBeNull();

    await act(async () => {
      listing.resolve(answerFromWorld(world, { vault: 'eng' }));
      await listing.promise;
    });
    expect(await screen.findByRole('heading', { level: 1, name: 'Sample memory' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Use release notes' })).toBeVisible();
  });

  describe.each([
    {
      kind: 'relation' as const,
      what: 'the relations of the selected note',
      line: '',
      words: /The note's replacements could not be loaded: Links access denied/,
    },
    {
      kind: 'evidence' as const,
      what: 'the evidence of the selected line',
      line: `&line=${LINES[0]?.loc.line_id ?? ''}`,
      words: /What the line's author had read could not be loaded: Links access denied/,
    },
  ])('with a read that succeeds and $what refused', ({ kind, line, words }) => {
    it('keeps the delayed 403 and its retry in front, and opens after the retry succeeds', async () => {
      const user = userEvent.setup();
      const world = makeFixtureWorld(['eng'], 2);
      const firstNote = world.vaults[0]?.notes[0]?.path;
      if (!firstNote) throw new Error('fixture note required');
      // The shared four-line note, moved to the fixture's note, so the address can name a line.
      const read: ReadResult = {
        loc: { vault: 'eng', note: firstNote, checksum: `sha256:${'a'.repeat(64)}` },
        text: NOTE_TEXT,
        truncated: false,
        lines: LINES.map((l) => ({ ...l, loc: { ...l.loc, vault: 'eng', note: firstNote } })),
      };
      const client = graphClient({
        answer: (query) => answerFromWorld(world, query),
        tools: { status: STATUS, read },
      });
      let answer = deferred<LinksResult>();
      let asked = 0;
      const original = client.call.bind(client);
      vi.spyOn(client, 'call').mockImplementation((tool, args, options) => {
        if (tool !== 'links') return original(tool, args, options);
        if (!(args as LinksArgs).kind?.includes(kind)) return Promise.resolve(NO_LINKS as never);
        asked += 1;
        return answer.promise;
      });

      renderApp(
        client,
        `/atlas?vault=eng&note=${encodeURIComponent(firstNote)}${line}&walkthrough=1`,
      );
      // The note is read and its lines are there to check, the links are still on their way.
      await waitFor(() => expect(asked).toBeGreaterThan(0));
      await waitFor(() => expect(client.calls.some((call) => call.tool === 'read')).toBe(true));
      await settled();
      expect(sampleHeading()).toBeNull();

      const refused = answer;
      answer = deferred<LinksResult>();
      const before = asked;
      await act(async () => {
        refused.reject(new ApiError(403, 'refused', 'Links access denied'));
        await refused.promise.catch(() => undefined);
      });
      const alert = await screen.findByText(words);
      expect(alert).toBeVisible();
      expect(sampleHeading()).toBeNull();

      // Try again asks once more; the sample waits for that answer too.
      await user.click(within(alert).getByRole('button', { name: 'Try again' }));
      await waitFor(() => expect(asked).toBeGreaterThan(before));
      await settled();
      expect(sampleHeading()).toBeNull();

      await act(async () => {
        answer.resolve(NO_LINKS);
        await answer.promise;
      });
      expect(await screen.findByRole('heading', { level: 1, name: 'Sample memory' })).toBeVisible();
      expect(screen.queryByText(/Links access denied/)).toBeNull();
      await user.click(screen.getByRole('button', { name: 'Use release notes' }));
      await settled();
      expect(screen.getByText('Superseded')).toBeVisible();
    });
  });

  it('does not permanently disable automatic first-run checks after visiting walkthrough on a source-only root', async () => {
    const user = userEvent.setup();
    let statusResult = { ...fresh, vault: { ...fresh.vault, notes: 1 } };
    const client = graphClient({ answer: () => empty, tools: { status: statusResult } });
    const original = client.call.bind(client);
    vi.spyOn(client, 'call').mockImplementation((tool, args, options) => {
      if (tool === 'status') return Promise.resolve(statusResult);
      return original(tool, args, options);
    });
    const router = renderApp(client, '/atlas?walkthrough=1');
    expect(await screen.findByRole('heading', { level: 1, name: 'Sample memory' })).toBeVisible();
    await user.click(screen.getByRole('button', { name: 'Return to current project' }));
    expect(
      await screen.findByRole('heading', { name: '1 note in sources/ is ready to search.' }),
    ).toBeVisible();

    // Source is later removed externally; navigating back to unfiltered /atlas restores Welcome.
    statusResult = fresh;
    await act(() => router.navigate('/atlas?vault=eng'));
    await act(() => router.navigate('/atlas'));
    expect(await screen.findByRole('heading', { name: 'Welcome to Exograph' })).toBeVisible();
  });

  it('does not trigger first-memory arrival on a source-only root if another client writes while walkthrough is open', async () => {
    const user = userEvent.setup();
    const oneSource = { ...fresh, vault: { ...fresh.vault, notes: 1 } };
    const world = makeFixtureWorld(['eng'], 1);
    let saved = false;
    const client = graphClient({
      answer: (query) => (saved ? answerFromWorld(world, query) : empty),
      tools: { status: oneSource },
    });
    renderApp(client, '/atlas?walkthrough=1');
    expect(await screen.findByRole('heading', { level: 1, name: 'Sample memory' })).toBeVisible();

    // Another client saves a derived note while the standalone walkthrough stays open.
    saved = true;
    act(() => {
      publishMemoryChange('write');
    });
    await waitFor(() => expect(client.graphCalls.length).toBeGreaterThan(1));

    await user.click(screen.getByRole('button', { name: 'Return to current project' }));
    expect(await screen.findByRole('heading', { name: 'Atlas', level: 1 })).toBeVisible();
    expect(screen.queryByText(/The first note is on the map/)).toBeNull();
    expect(client.calls.filter((call) => call.tool === 'note_append')).toEqual([]);
    expect(recentNotes()).toEqual([]);
  });
});
