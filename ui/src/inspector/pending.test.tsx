// After a write (design spec 7, 8.4): the provisional row, focus and announcement, the
// re-reads once a second until the index lists the line, and Retry after 15 seconds.
// The composer is stood in for by one that appends at once.

import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import type { AppendResult, ReadResult } from '../api/generated';
import { ROUTES } from '../app/router';
import '../test/views';
import { SessionProvider } from '../app/session';
import type { ComposerProps } from '../provenance';
import {
  ADA,
  CHECKSUM,
  LINES,
  NOTE,
  NOTE_READ,
  VAULT,
  noteLoc,
  obsLine,
  scriptedClient,
} from '../provenance/testing';
import { SESSION } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';
import { setViewportWidth } from './viewport';
import { REASON_AS_OF } from './gate';
import { INDEX_POLL_MS, INDEX_WAIT_MS } from './NoteInspector';

const written = vi.hoisted(() => ({ request: undefined as ComposerProps['request'] | undefined }));

vi.mock('./ComposerHost', () => ({
  ComposerHost: ({ request, onDone }: ComposerProps) => {
    written.request = request;
    const result: AppendResult = {
      vault: request.vault,
      note: request.note,
      checksum: `sha256:${'1'.repeat(64)}`,
      write_id: 'w-0009',
      author: ADA,
      written: [{ line: 12, line_id: 'eeeeeeeeeeee' }],
      text: [
        '- [supersedes] Refunds go through the new path, replacing [[Refund window#^7eb7bae91f7a]] #stated (by:ada@1a2b3c4d 2026-12-21) (unsourced - owner fiat, standup) (2026-12-21)',
      ],
    };
    return (
      <div role="dialog" aria-label="Stand-in composer">
        <button
          type="button"
          onClick={() => {
            onDone(result);
          }}
        >
          Append
        </button>
      </div>
    );
  },
}));

const SESSION_ADA = {
  ...SESSION,
  caller: { actor: 'person:ada', chain: ['person:ada'], identity_trust: 'local' as const },
  vaults: { read: [VAULT], write: [VAULT] },
};

/** The note once the index has the new line, superseding line 9. */
const INDEXED: ReadResult = {
  ...NOTE_READ,
  text: `${NOTE_READ.text}- [supersedes] Refunds go through the new path, replacing [[Refund window#^7eb7bae91f7a]] #stated (by:ada@1a2b3c4d 2026-12-21) (unsourced - owner fiat, standup) (2026-12-21)\n`,
  lines: [
    ...LINES.map((l) =>
      l.loc.line_id === '7eb7bae91f7a' ? { ...l, superseded_by: [noteLoc(15, 'eeeeeeeeeeee')] } : l,
    ),
    obsLine({
      loc: noteLoc(15, 'eeeeeeeeeeee'),
      category: 'supersedes',
      unsourced: 'standup',
      date: '2026-12-21',
      valid: { from: '2026-12-21' },
    }),
  ],
};

/** Lets `seconds` poll intervals pass, one at a time, so each re-read renders. */
async function tick(seconds: number) {
  for (let i = 0; i < seconds; i += 1) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(INDEX_POLL_MS);
    });
  }
}

function setup(indexAfter: number, readMs = 0, limitedAt?: number, waitSeconds = 5) {
  let reads = 0;
  const at: number[] = [];
  const client = scriptedClient((tool, args) => {
    if (tool === 'links') return { more: false, edges: [] };
    // The replacement chain of the selected line reads on its own; only note reads count.
    if (args['lines']) return NOTE_READ;
    reads += 1;
    at.push(Date.now());
    if (reads === limitedAt) {
      return new ApiError(429, 'refused', 'Slow down.', undefined, undefined, waitSeconds);
    }
    // The first read, then `indexAfter` re-reads that do not have the line yet.
    const answer = reads > 1 + indexAfter ? INDEXED : NOTE_READ;
    if (readMs === 0 || reads === 1) return answer;
    return new Promise((resolve) => setTimeout(() => resolve(answer), readMs));
  });
  const withSession = Object.assign(client, { session: () => Promise.resolve(SESSION_ADA) });
  const router = createMemoryRouter(ROUTES, {
    initialEntries: [
      `/inspect?vault=${encodeURIComponent(VAULT)}&note=${encodeURIComponent(NOTE)}&line=7eb7bae91f7a`,
    ],
  });
  render(
    <ThemeProvider>
      <SessionProvider client={withSession}>
        <RouterProvider router={router} />
      </SessionProvider>
    </ThemeProvider>,
  );
  return { client, router, reads: () => reads, at };
}

describe('after an append', () => {
  beforeEach(() => {
    setViewportWidth(1280);
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('shows the provisional row, focuses it, announces it, and waits for the index', async () => {
    const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
    const { router, reads } = setup(2);
    const list = await screen.findByRole('listbox', { name: 'Lines of Refund window' });
    await user.click(screen.getByRole('button', { name: /^Supersede/ }));
    expect(written.request).toMatchObject({
      kind: 'replace',
      vault: VAULT,
      note: NOTE,
      title: 'Refund window',
      checksum: CHECKSUM,
    });
    expect(written.request?.line?.loc.line_id).toBe('7eb7bae91f7a');
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Append' }));

    // The provisional row, focused through the listbox, and the original marked.
    const row = await screen.findByText('Appended (indexing…)');
    const option = row.closest('[role="option"]');
    expect(list).toHaveFocus();
    expect(list).toHaveAttribute('aria-activedescendant', option?.id);
    expect(option).toHaveTextContent('Refunds go through the new path');
    // One selected option: the provisional row, not the line it replaces (spec 11).
    expect(within(list).getAllByRole('option', { selected: true })).toEqual([option]);
    expect(screen.getByText('Superseded (indexing…)')).toBeInTheDocument();
    expect(screen.getByText('Appended 1 line to Refund window.')).toBeInTheDocument();
    // The lineage and the actions follow the focused row: the new line, not yet listed.
    const lineage = screen.getByRole('complementary', { name: 'Why this line' });
    expect(
      within(lineage).getByText(
        'This line is written and waits for the index. Its lineage appears once it is listed.',
      ),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^(Supersede|Correct|Endorse)/ })).toBeNull();
    await user.keyboard('c');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(new URLSearchParams(router.state.location.search).get('compose')).toBeNull();

    // Re-read once a second until the line is listed and the original names it.
    const before = reads();
    await tick(3);
    expect(reads()).toBeGreaterThan(before);
    expect(screen.queryByText('Appended (indexing…)')).not.toBeInTheDocument();
    expect(screen.queryByText('Superseded (indexing…)')).not.toBeInTheDocument();
    expect(new URLSearchParams(router.state.location.search).get('line')).toBe('eeeeeeeeeeee');
    expect(within(list).getAllByRole('option')).toHaveLength(6);
    expect(within(list).getAllByRole('option', { selected: true })).toHaveLength(1);
  });

  it('opens no drawer for a line still to be indexed, then or once it is listed', async () => {
    setViewportWidth(900);
    const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
    const { router } = setup(1);
    const list = await screen.findByRole('listbox', { name: 'Lines of Refund window' });
    await user.click(list.querySelector('[data-line-id="7eb7bae91f7a"]') as HTMLElement);
    await user.click(await screen.findByRole('button', { name: /^Supersede/ }));
    await user.click(await screen.findByRole('button', { name: 'Append' }));
    await screen.findByText('Appended (indexing…)');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    list.focus();
    await user.keyboard('{Enter}');
    await tick(3);
    expect(new URLSearchParams(router.state.location.search).get('line')).toBe('eeeeeeeeeeee');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('below 1100px, puts no status above the note for the line written here once it is listed', async () => {
    setViewportWidth(900);
    const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
    const { router } = setup(1);
    const list = await screen.findByRole('listbox', { name: 'Lines of Refund window' });
    // The line the address opened has its status above the note.
    const bookmarked = await screen.findByRole('region', { name: 'Line status' });
    expect(
      bookmarked.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    await user.keyboard('c');
    await user.click(await screen.findByRole('button', { name: 'Append' }));
    await screen.findByText('Appended (indexing…)');
    await tick(3);
    expect(new URLSearchParams(router.state.location.search).get('line')).toBe('eeeeeeeeeeee');
    expect(within(list).getAllByRole('option', { selected: true })).toHaveLength(1);
    // The new line was named by this page (issue 1518): its status is in its drawer.
    await tick(1);
    expect(screen.queryByRole('region', { name: 'Line status' })).toBeNull();
    list.focus();
    await user.keyboard('{Enter}');
    const drawer = await screen.findByRole('dialog', { name: 'Why this line' });
    expect(within(drawer).getByRole('region', { name: 'Line status' })).toBeInTheDocument();
  });

  it('follows the selected line at a past day, not the provisional row it hides', async () => {
    const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
    const { router } = setup(100);
    const list = await screen.findByRole('listbox', { name: 'Lines of Refund window' });
    await user.click(screen.getByRole('button', { name: /^Supersede/ }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Append' }));
    const pendingRow = (await screen.findByText('Appended (indexing…)')).closest('[role="option"]');
    expect(list).toHaveAttribute('aria-activedescendant', pendingRow?.id);
    // The scrubber keeps the line in the address: a day that shows the replaced line.
    const here = `/inspect?vault=${encodeURIComponent(VAULT)}&note=${encodeURIComponent(NOTE)}&line=7eb7bae91f7a`;
    await act(async () => {
      await router.navigate(`${here}&as_of=2026-11-25`);
    });
    const option = list.querySelector('[data-line-id="7eb7bae91f7a"]');
    expect(option).not.toBeNull();
    expect(within(list).getAllByRole('option', { selected: true })).toEqual([option]);
    expect(list).toHaveAttribute('aria-activedescendant', option?.id);
    const lineage = screen.getByRole('complementary', { name: 'Why this line' });
    expect(
      await within(lineage).findByRole('heading', {
        name: 'cursor-ada, an AI assistant, inferred this',
      }),
    ).toBeInTheDocument();
    expect(within(lineage).queryByText(/waits for the index/)).toBeNull();
    // The actions describe that line, off for the day.
    const supersede = screen.getByRole('button', { name: /^Supersede/ });
    expect(supersede).toHaveAttribute('aria-disabled', 'true');
    expect(supersede).toHaveAccessibleDescription(REASON_AS_OF);
    expect(screen.getByRole('button', { name: /^Endorse/ })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    // Back at Now, the provisional row has the focus again.
    await act(async () => {
      await router.navigate(here);
    });
    const again = screen.getByText('Appended (indexing…)').closest('[role="option"]');
    expect(list).toHaveAttribute('aria-activedescendant', again?.id);
    expect(within(list).getAllByRole('option', { selected: true })).toEqual([again]);
  });

  it('catches up at a past day too, and shows no pending rows there', async () => {
    const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
    const { router, reads } = setup(2);
    const list = await screen.findByRole('listbox', { name: 'Lines of Refund window' });
    await user.click(screen.getByRole('button', { name: /^Supersede/ }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Append' }));
    await screen.findByText('Appended (indexing…)');
    // Move to a past day: the line written now, and the indexing marks, are not shown.
    await act(async () => {
      await router.navigate(
        `/inspect?vault=${encodeURIComponent(VAULT)}&note=${encodeURIComponent(NOTE)}&as_of=2026-11-25`,
      );
    });
    expect(screen.queryByText('Appended (indexing…)')).not.toBeInTheDocument();
    expect(screen.queryByText('Superseded (indexing…)')).not.toBeInTheDocument();
    // The index lists the line on the third re-read, in the whole note, though the new
    // line is valid only from today and so is not shown on that day: the wait ends there.
    await tick(4);
    expect(new URLSearchParams(router.state.location.search).get('as_of')).toBe('2026-11-25');
    expect(within(list).queryByText(/Refunds go through the new path/)).toBeNull();
    expect(new URLSearchParams(router.state.location.search).get('line')).toBe('eeeeeeeeeeee');
    const settled = reads();
    await tick(3);
    expect(reads()).toBe(settled);
    await tick(16);
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
    expect(screen.queryByText(/indexing…/)).not.toBeInTheDocument();
  });

  it('re-reads a second after each read settles, and lets a slow read finish', async () => {
    const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
    // Each re-read takes 2.5 seconds; the index lists the line on the second one.
    const { reads, at } = setup(1, 2500);
    await screen.findByRole('listbox', { name: 'Lines of Refund window' });
    await user.click(screen.getByRole('button', { name: /^Supersede/ }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Append' }));
    await screen.findByText('Appended (indexing…)');
    await tick(8);
    // Never a read over one in flight: each starts at least 2.5 s + 1 s after the last.
    expect(reads()).toBe(3);
    const gaps = at.slice(2).map((t, i) => t - (at[i + 1] ?? 0));
    for (const gap of gaps) expect(gap).toBeGreaterThanOrEqual(3500);
    expect(screen.queryByText('Appended (indexing…)')).not.toBeInTheDocument();
  });

  it('waits out a 429’s Retry-After before the next re-read', async () => {
    const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
    // The re-read the append starts (the second read) is refused with Retry-After: 5.
    const { reads, at } = setup(100, 0, 2);
    await screen.findByRole('listbox', { name: 'Lines of Refund window' });
    await user.click(screen.getByRole('button', { name: /^Supersede/ }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Append' }));
    await screen.findByText('Appended (indexing…)');
    expect(await screen.findByText('The server asked to slow down')).toBeInTheDocument();
    expect(reads()).toBe(2);
    // Not once a second now: nothing for the five seconds asked, then the next re-read.
    await tick(4);
    expect(reads()).toBe(2);
    await tick(1);
    expect(reads()).toBe(3);
    expect((at[2] ?? 0) - (at[1] ?? 0)).toBeGreaterThanOrEqual(5000);
  });

  it('keeps Retry after 15 seconds waiting out a longer Retry-After', async () => {
    const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
    const { reads } = setup(100, 0, 2, 60);
    await screen.findByRole('listbox', { name: 'Lines of Refund window' });
    await user.click(screen.getByRole('button', { name: /^Supersede/ }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Append' }));
    await screen.findByText('The server asked to slow down');
    expect(reads()).toBe(2);
    await tick(16);
    const retry = await screen.findByRole('button', { name: 'Retry' });
    expect(retry).toHaveAttribute('aria-disabled', 'true');
    expect(retry).toHaveAccessibleDescription('The server asked to wait before trying again.');
    await user.click(retry);
    expect(reads()).toBe(2);
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    // 60 seconds after the refusal, Retry reads again.
    await tick(44);
    expect(reads()).toBe(2);
    expect(retry).not.toHaveAttribute('aria-disabled');
    await user.click(retry);
    await tick(1);
    expect(reads()).toBeGreaterThan(2);
  });

  it('keeps the pending mark after 15 seconds and offers Retry', async () => {
    const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
    const { reads } = setup(1000);
    await screen.findByRole('listbox', { name: 'Lines of Refund window' });
    await user.click(screen.getByRole('button', { name: /^Supersede/ }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Append' }));
    await screen.findByText('Appended (indexing…)');
    await tick(INDEX_WAIT_MS / INDEX_POLL_MS + 1);
    expect(screen.getByText('Appended (indexing…)')).toBeInTheDocument();
    const retry = screen.getByRole('button', { name: 'Retry' });
    // No more re-reads once it has given up.
    const settled = reads();
    await tick(3);
    expect(reads()).toBe(settled);
    await user.click(retry);
    expect(reads()).toBeGreaterThan(settled);
    // And it waits again, re-reading each second.
    const retried = reads();
    await tick(3);
    expect(reads()).toBeGreaterThanOrEqual(retried + 2);
  });

  it('does not scroll back to the previously selected line when an appended line finishes indexing', async () => {
    const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
    const scrolls: Array<{ lineId: string | null; arg: unknown }> = [];
    vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(function (
      this: Element,
      arg?: boolean | ScrollIntoViewOptions,
    ) {
      if (this.getAttribute('role') === 'option') {
        scrolls.push({ lineId: this.getAttribute('data-line-id'), arg });
      }
    });
    try {
      const { router } = setup(2);
      await screen.findByRole('listbox', { name: 'Lines of Refund window' });
      scrolls.length = 0;

      await user.click(screen.getByRole('button', { name: /^Supersede/ }));
      await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Append' }));
      await screen.findByText('Appended (indexing…)');
      // Provisional row scrolled with nearest (no data-line-id on provisional option).
      scrolls.length = 0;

      await tick(2);
      expect(new URLSearchParams(router.state.location.search).get('line')).toBe('eeeeeeeeeeee');
      expect(scrolls).toEqual([{ lineId: 'eeeeeeeeeeee', arg: { block: 'center' } }]);
    } finally {
      vi.restoreAllMocks();
    }
  });

  it('selecting another row while a provisional row is active does not center the old line', async () => {
    const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
    const scrolls: Array<{ lineId: string | null; arg: unknown }> = [];
    vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(function (
      this: Element,
      arg?: boolean | ScrollIntoViewOptions,
    ) {
      if (this.getAttribute('role') === 'option') {
        scrolls.push({ lineId: this.getAttribute('data-line-id'), arg });
      }
    });
    try {
      const { router } = setup(100);
      await screen.findByRole('listbox', { name: 'Lines of Refund window' });
      scrolls.length = 0;

      await user.click(screen.getByRole('button', { name: /^Supersede/ }));
      await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Append' }));
      await screen.findByText('Appended (indexing…)');
      scrolls.length = 0;

      // Click an existing row (line 8, d7e2abc9b87a) while the provisional row holds focus.
      // Only nearest-scroll for the clicked row may run (never center-scroll back to 7eb7bae91f7a).
      await user.click(screen.getByRole('option', { name: /30 days/ }));
      expect(new URLSearchParams(router.state.location.search).get('line')).toBe('d7e2abc9b87a');
      expect(scrolls).toEqual([{ lineId: 'd7e2abc9b87a', arg: { block: 'nearest' } }]);
    } finally {
      vi.restoreAllMocks();
    }
  });

  it('staged indexing where the appended line is selected before superseded_by lands does not block Back scrolling', async () => {
    const user = userEvent.setup({ advanceTimers: (ms) => vi.advanceTimersByTime(ms) });
    const scrolls: Array<{ lineId: string | null; arg: unknown }> = [];
    vi.spyOn(Element.prototype, 'scrollIntoView').mockImplementation(function (
      this: Element,
      arg?: boolean | ScrollIntoViewOptions,
    ) {
      if (this.getAttribute('role') === 'option') {
        scrolls.push({ lineId: this.getAttribute('data-line-id'), arg });
      }
    });
    const PARTIAL: ReadResult = {
      ...INDEXED,
      // Appended line is listed, but superseded_by on the replaced line has not landed yet.
      lines: [
        ...LINES,
        obsLine({
          loc: noteLoc(15, 'eeeeeeeeeeee'),
          category: 'supersedes',
          unsourced: 'standup',
          date: '2026-12-21',
          valid: { from: '2026-12-21' },
        }),
      ],
    };
    let stage: 'initial' | 'partial' | 'full' = 'initial';
    const client = scriptedClient((tool, args) => {
      if (tool === 'links') return { more: false, edges: [] };
      if (args['lines']) return NOTE_READ;
      if (stage === 'partial') return PARTIAL;
      if (stage === 'full') return INDEXED;
      return NOTE_READ;
    });
    const withSession = Object.assign(client, { session: () => Promise.resolve(SESSION_ADA) });
    const router = createMemoryRouter(ROUTES, {
      initialEntries: [
        `/inspect?vault=${encodeURIComponent(VAULT)}&note=${encodeURIComponent(NOTE)}&line=7eb7bae91f7a`,
      ],
    });
    try {
      render(
        <ThemeProvider>
          <SessionProvider client={withSession}>
            <RouterProvider router={router} />
          </SessionProvider>
        </ThemeProvider>,
      );
      await screen.findByRole('listbox', { name: 'Lines of Refund window' });
      scrolls.length = 0;

      // Append a replacement; first reload sees PARTIAL (appended row listed, superseded_by missing).
      stage = 'partial';
      await user.click(screen.getByRole('button', { name: /^Supersede/ }));
      await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Append' }));
      const appendedRow = await screen.findByRole('option', {
        name: /Refunds go through the new path/,
      });
      // Manually select the appended row so the URL already names `eeeeeeeeeeee`.
      await user.click(appendedRow);
      expect(new URLSearchParams(router.state.location.search).get('line')).toBe('eeeeeeeeeeee');
      scrolls.length = 0;

      // Deliver full snapshot with superseded_by; naming completes without latching the guard.
      stage = 'full';
      await tick(1);
      expect(scrolls).toEqual([]);

      // Browser Back returns to the replaced line and scrolls it into view.
      await act(async () => {
        await router.navigate(-1);
      });
      expect(new URLSearchParams(router.state.location.search).get('line')).toBe('7eb7bae91f7a');
      expect(scrolls).toEqual([{ lineId: '7eb7bae91f7a', arg: { block: 'center' } }]);
    } finally {
      vi.restoreAllMocks();
    }
  });
});
