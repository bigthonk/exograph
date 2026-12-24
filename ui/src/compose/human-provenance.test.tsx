// Issue 34's write invariant, end to end through the app: every write the UI makes is
// one `note_append` with `provenance: "stated"` and no `model`. The composer sends that
// call itself. The Review Inbox posts accept, correct or dismiss, and the server appends
// through `note_append`. Both run in a write session of their own (`Exograph-Session`)
// when the client can open one, while browse calls carry none
// (design spec 1, 8.4, 8.5, 15, 17).

import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { describe, expect, it } from 'vitest';

import type { NoteAppendArgs, ReviewItem } from '../api/generated';
import { ROUTES } from '../app/router';
import '../test/views';
import { SessionProvider } from '../app/session';
import { ANCHOR, CHECKSUM, NOTE, NOTE_READ, NOTE_TEXT, VAULT } from '../provenance/testing';
import { ThemeProvider } from '../theme/theme';
import { appendResult, fakeApi } from './testing';

const ITEM: ReviewItem = {
  kind: 'drift',
  vault: VAULT,
  note: NOTE,
  line_id: '7eb7bae91f7a',
  reason: 'changed',
  text: NOTE_TEXT.split('\n')[8] ?? '',
  provenance: 'inferred',
};

function app() {
  const api = fakeApi(
    (route, args) => {
      switch (route) {
        case 'review':
          return { total: 1, items: [ITEM], more: false };
        case 'review_draft':
          return {
            vault: VAULT,
            note: NOTE,
            line_id: ITEM.line_id,
            title: 'Refund window',
            expected_checksum: CHECKSUM,
            original_category: 'fact',
            original_text: ITEM.text,
            provenance: 'inferred',
            label: 'supersede',
            category: 'supersedes',
            text: `Customers asked about it ${ANCHOR}, replaces [[Refund window#^${ITEM.line_id}]]`,
            offered_sources: [],
            offered_unsourced: null,
            anchors: [ANCHOR],
          };
        case 'review_accept':
        case 'review_correct':
        case 'review_dismiss': {
          const body = args as { vault?: string; note?: string; text?: string };
          return appendResult({
            vault: body.vault ?? VAULT,
            note: body.note ?? NOTE,
            observations: [
              {
                category: route === 'review_correct' ? 'supersedes' : 'endorsed',
                text: body.text ?? '',
                provenance: 'stated',
              },
            ],
          });
        }
        case 'read':
          return NOTE_READ;
        case 'graph':
          return { vaults: [], reefs: [], edges: [], ticks: [], more: false };
        case 'note_append':
          return appendResult(args as NoteAppendArgs);
        default:
          return new Error(`unexpected ${route}`);
      }
    },
    { sessions: true },
  );
  const router = createMemoryRouter(ROUTES, { initialEntries: ['/atlas'] });
  render(
    <ThemeProvider>
      <SessionProvider client={api}>
        <RouterProvider router={router} />
      </SessionProvider>
    </ThemeProvider>,
  );
  return { api, router, user: userEvent.setup() };
}

describe('every write from the UI', () => {
  it('is one #stated note_append, in its own write session, from the Review Inbox', async () => {
    const { api, router, user } = app();
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('gr');
    expect(await screen.findByRole('heading', { name: 'Review', level: 1 })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/review');

    await user.click(await screen.findByRole('button', { name: 'Supersede' }));
    const dialog = await screen.findByRole('dialog', { name: 'Supersede line 7eb7bae91f7a' });
    expect(within(dialog).getByText('Writing as', { exact: false })).toHaveTextContent(
      'Writing as person:ada',
    );
    await waitFor(() => {
      expect(within(dialog).getByRole('button', { name: 'Append' })).not.toHaveAttribute(
        'aria-disabled',
      );
    });
    await user.click(within(dialog).getByRole('button', { name: 'Append' }));
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });

    // One write session, opened for this review and left for the server to end.
    expect(api.opened).toEqual(['w1']);
    expect(api.closed).toEqual([]);
    const writes = api.calls.filter((c) => c.tool === 'review_correct');
    expect(writes).toHaveLength(1);
    const write = writes[0];
    expect(write?.session).toBe('w1');
    const args = write?.args as { expected_checksum?: string; text?: string };
    expect(args).not.toHaveProperty('model');
    expect(args.expected_checksum).toBe(CHECKSUM);
    expect(args.text).toContain(`[[Refund window#^${ITEM.line_id}]]`);
    expect(api.calls.filter((c) => c.tool === 'note_append')).toEqual([]);
    // The draft read the note in the write session; browsing never carried one.
    expect(api.calls).toContainEqual({
      tool: 'review_draft',
      args: { vault: VAULT, note: NOTE, line_id: ITEM.line_id },
      session: 'w1',
    });
    for (const call of api.calls) {
      if (call.tool !== 'review_draft' && call.tool !== 'review_correct') {
        expect(call.session).toBeUndefined();
      }
    }
  });

  it('ends the write session when the person cancels, and no frame key drops the draft', async () => {
    const { api, router, user } = app();
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('gr');
    await user.click(await screen.findByRole('button', { name: 'Endorse' }));
    const dialog = await screen.findByRole('dialog', { name: 'Endorse line 7eb7bae91f7a' });
    await waitFor(() => {
      expect(api.opened).toEqual(['w1']);
    });
    within(dialog).getByRole('button', { name: 'Cancel' }).focus();
    await user.keyboard('ga');
    expect(router.state.location.pathname).toBe('/review');
    expect(dialog).toBeInTheDocument();
    expect(api.closed).toEqual([]);
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(api.closed).toEqual(['w1']);
    expect(api.calls.filter((c) => c.tool === 'review_accept' || c.tool === 'note_append')).toEqual(
      [],
    );
    // Focus goes back to the control that opened the review.
    expect(screen.getByRole('button', { name: 'Endorse' })).toHaveFocus();
  });

  it('lists the Review and Activity keys in the keyboard map', async () => {
    const { user } = app();
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    await user.keyboard('?');
    const map = await screen.findByRole('dialog', { name: 'Keyboard map' });
    expect(within(map).getByText('Next item')).toBeInTheDocument();
    expect(within(map).getByText('Next write')).toBeInTheDocument();
  });
});

/** A quoted `model:` literal. A UI write must never send one. */
function writesModel(text: string): boolean {
  return /\bmodel:\s*['"`]/.test(text);
}

/**
 * The one `model:` literal that is not a write: the search grammar's read-only
 * `model:` facet. Only that literal is exempt; the rest of the file is still scanned.
 */
const SEARCH_FACET = { file: '../search/grammar.ts', literal: "startsWith('model:')" };

/** Files whose source could put a model on a write. */
function writePathsWithModel(files: Record<string, string>): string[] {
  return Object.entries(files)
    .filter(([file, text]) => {
      if (file.startsWith('../api/')) return false;
      const scanned = file === SEARCH_FACET.file ? text.replaceAll(SEARCH_FACET.literal, '') : text;
      return writesModel(scanned);
    })
    .map(([file]) => file);
}

describe('the code that writes', () => {
  const sources = import.meta.glob<string>(
    ['../**/*.ts', '../**/*.tsx', '!../**/*.test.*', '!../**/testing.ts'],
    {
      query: '?raw',
      import: 'default',
      eager: true,
    },
  );

  it('calls note_append from one place, the composer’s write transport', () => {
    const callers = Object.entries(sources)
      .filter(([, text]) => /call\(\s*'note_append'/.test(text))
      .map(([file]) => file);
    expect(callers).toEqual(['./transport.ts']);
  });

  it('never sends a provenance other than stated, nor a model', () => {
    for (const [file, text] of Object.entries(sources)) {
      if (file.startsWith('../api/')) continue;
      expect([file, /provenance:\s*'(inferred|hunch)'/.test(text)]).toEqual([file, false]);
    }
    expect(writePathsWithModel(sources)).toEqual([]);
  });

  it('still fails when a write path plants a model', () => {
    const transport = sources['./transport.ts'];
    if (transport === undefined) throw new Error('missing write transport');
    const planted = {
      ...sources,
      './transport.ts': `${transport}\nconst leak = { model: 'example/model' };\n`,
    };
    expect(writePathsWithModel(planted)).toEqual(['./transport.ts']);
  });

  it('exempts only the search facet literal, not the rest of the grammar file', () => {
    const grammar = sources[SEARCH_FACET.file];
    if (grammar === undefined) throw new Error('missing search grammar');
    expect(grammar).toContain(SEARCH_FACET.literal);
    const planted = {
      ...sources,
      [SEARCH_FACET.file]: `${grammar}\nconst leak = { model: 'example/model' };\n`,
    };
    expect(writePathsWithModel(planted)).toEqual([SEARCH_FACET.file]);
  });
});
