// After a write (design spec 7, 8.4): the provisional row, focus and announcement, the
// re-reads once a second until the index lists the line, and Retry after 15 seconds.
// The composer is stood in for by one that appends at once.

import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AppendResult, ReadResult } from '../api/generated';
import { ROUTES } from '../app/router';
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
    obsLine({ loc: noteLoc(15, 'eeeeeeeeeeee'), category: 'supersedes', unsourced: 'standup' }),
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

function setup(indexAfter: number) {
  let reads = 0;
  const client = scriptedClient((tool) => {
    if (tool === 'links') return { more: false, edges: [] };
    reads += 1;
    // The first read, then `indexAfter` re-reads that do not have the line yet.
    return reads > 1 + indexAfter ? INDEXED : NOTE_READ;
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
  return { client, router, reads: () => reads };
}

describe('after an append', () => {
  beforeEach(() => {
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
    expect(screen.getByText('Superseded (indexing…)')).toBeInTheDocument();
    expect(screen.getByText('Appended 1 line to Refund window.')).toBeInTheDocument();
    expect(new URLSearchParams(router.state.location.search).get('compose')).toBeNull();

    // Re-read once a second until the line is listed and the original names it.
    const before = reads();
    await tick(3);
    expect(reads()).toBeGreaterThan(before);
    expect(screen.queryByText('Appended (indexing…)')).not.toBeInTheDocument();
    expect(screen.queryByText('Superseded (indexing…)')).not.toBeInTheDocument();
    expect(new URLSearchParams(router.state.location.search).get('line')).toBe('eeeeeeeeeeee');
    expect(within(list).getAllByRole('option')).toHaveLength(6);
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
  });
});
