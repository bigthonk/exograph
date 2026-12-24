// A note left open in the inspector while it is written to elsewhere (issue 550): an
// assistant in another window, say. The page reads the note again by itself, so a line
// just replaced is not called current, and it does so without disturbing the person:
// no loading state, the selection kept, a stopped note still stopped, a failure not
// shown, and nothing read under a composer or a Resume draft in use.

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it } from 'vitest';

import { ApiError } from '../api/client';
import type { ApiClient } from '../api/client';
import type { ReadResult, Session } from '../api/generated';
import { ROUTES } from '../app/router';
import '../test/views';
import { SessionProvider } from '../app/session';
import { WriteTransportContext, type WriteTransport } from '../compose';
import { fakeTransport } from '../compose/testing';
import { publishMemoryChange } from '../live/changes';
import {
  ADA,
  CHECKSUM,
  LINES,
  NOTE,
  NOTE_READ,
  NOTE_TEXT,
  VAULT,
  noteLoc,
  obsLine,
  scriptedClient,
} from '../provenance/testing';
import { SESSION } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';
import { setViewportWidth } from './viewport';

const ADA_SESSION: Session = {
  ...SESSION,
  caller: { actor: 'person:ada', chain: ['person:ada'], identity_trust: 'local' },
  vaults: { read: [VAULT, 'org'], write: [VAULT] },
};

const HREF = `/inspect?vault=${encodeURIComponent(VAULT)}&note=${encodeURIComponent(NOTE)}`;
/** The fixture's line an assistant inferred, current since 2026-11-20. */
const LINE = '7eb7bae91f7a';
/** A reading follows a change within a second and a quarter (live/changes.ts). */
const SOON = { timeout: 3000 };

const NEW_CHECKSUM = `sha256:ef56ab78${'0'.repeat(56)}`;
const REPLACEMENT =
  '- [supersedes] Refunds go through the ledger service, replacing [[Refund window#^7eb7bae91f7a]] #stated (by:ada@1a2b3c4d 2026-12-01) (2026-12-01)';

/** The note after a write made elsewhere: a new line replaces LINE from 2026-12-01. */
const REPLACED_READ: ReadResult = (() => {
  const text = NOTE_TEXT.split('\n');
  // After the last observation (line 11), before the blank line and the relations.
  text.splice(11, 0, REPLACEMENT);
  const at = (line: number, id: string) => ({ ...noteLoc(line, id), checksum: NEW_CHECKSUM });
  const lines = LINES.map((line) => ({
    ...line,
    loc: { ...line.loc, checksum: NEW_CHECKSUM },
    ...(line.loc.line_id === LINE
      ? { valid: { from: '2026-11-20', to: '2026-12-01' }, superseded_by: [at(12, 'c0ffee123456')] }
      : {}),
  }));
  return {
    loc: { vault: VAULT, note: NOTE, checksum: NEW_CHECKSUM },
    text: text.join('\n'),
    truncated: false,
    lines: [
      ...lines,
      obsLine({
        loc: at(12, 'c0ffee123456'),
        category: 'supersedes',
        provenance: 'stated',
        author: ADA,
        written: '2026-12-01',
        date: '2026-12-01',
        valid: { from: '2026-12-01' },
        pointers: [{ type: 'supersedes', target: 'Refund window', line_id: LINE, resolved: true }],
        write_id: 'w-0004',
      }),
    ],
  };
})();

function renderApp(client: ApiClient, path: string, transport?: WriteTransport) {
  const router = createMemoryRouter(ROUTES, { initialEntries: [path] });
  const routed = <RouterProvider router={router} />;
  render(
    <ThemeProvider>
      <SessionProvider client={client}>
        {transport ? (
          <WriteTransportContext.Provider value={transport}>
            {routed}
          </WriteTransportContext.Provider>
        ) : (
          routed
        )}
      </SessionProvider>
    </ThemeProvider>,
  );
  return router;
}

/** A server whose answer to `read` the test can change, as a write elsewhere would. */
function server(first: (args: Record<string, unknown>) => unknown = () => NOTE_READ) {
  const state = { read: first };
  const client = scriptedClient((tool, args) => {
    if (tool === 'read') return state.read(args);
    if (tool === 'links') return { more: false, edges: [] };
    throw new Error(`unexpected ${tool}`);
  });
  return Object.assign(client, {
    session: () => Promise.resolve(ADA_SESSION),
    /** What `read` answers from now on. */
    now(read: (args: Record<string, unknown>) => unknown) {
      state.read = read;
    },
    /** Each `read` of the note from its start (the lineage reads single lines of it too). */
    reads: () =>
      client.calls.filter(
        (c) => c.tool === 'read' && c.args['note'] === NOTE && c.args['lines'] === undefined,
      ),
  });
}

/** The memory changed, or may have: what the live stream and the window's focus say. */
function changed() {
  act(() => {
    publishMemoryChange('look');
  });
}

async function listbox() {
  return screen.findByRole('listbox', { name: 'Lines of Refund window' });
}

function why() {
  return screen.getByRole('complementary', { name: 'Why this line' });
}

describe('a note left open while it is written to elsewhere', () => {
  beforeEach(() => {
    setViewportWidth(1280);
  });

  it('lists the new line and stops calling the replaced line current, with the selection kept', async () => {
    const client = server();
    const router = renderApp(client, `${HREF}&line=${LINE}`);
    const list = await listbox();
    expect(within(list).getAllByRole('option')).toHaveLength(5);
    expect(why()).toHaveTextContent('Current since 2026-11-20.');
    expect(client.reads()).toHaveLength(1);

    client.now(() => REPLACED_READ);
    changed();

    await waitFor(() => {
      expect(why()).toHaveTextContent('Replaced on 2026-12-01');
    }, SOON);
    expect(why()).not.toHaveTextContent('Current since');
    const options = within(await listbox()).getAllByRole('option');
    expect(options).toHaveLength(6);
    expect(options[4]).toHaveTextContent('Refunds go through the ledger service');
    // The line the person had selected is still the selected one, here and in the address.
    expect(options[1]).toHaveAttribute('aria-selected', 'true');
    expect(new URLSearchParams(router.state.location.search).get('line')).toBe(LINE);
    expect(client.reads()).toHaveLength(2);
  });

  it('keeps the note on screen while it reads again, with no loading state', async () => {
    let release: () => void = () => undefined;
    const client = server();
    renderApp(client, `${HREF}&line=${LINE}`);
    await listbox();
    client.now(() => new Promise((resolve) => (release = () => resolve(REPLACED_READ))));
    changed();
    await waitFor(() => {
      expect(client.reads()).toHaveLength(2);
    }, SOON);
    // The answer is still on its way: the note, its selection and Resume are as they were.
    expect(within(await listbox()).getAllByRole('option')).toHaveLength(5);
    expect(why()).toHaveTextContent('Current since 2026-11-20.');
    expect(screen.queryByText('Loading the note')).not.toBeInTheDocument();
    expect(screen.queryByText('Loading more of the note')).not.toBeInTheDocument();
    expect(screen.getByText('Create a handoff from this note')).toBeInTheDocument();
    act(() => {
      release();
    });
    await waitFor(() => {
      expect(why()).toHaveTextContent('Replaced on 2026-12-01');
    });
  });

  it('shows no error when that reading fails, and reads again at the next change', async () => {
    const client = server();
    renderApp(client, `${HREF}&line=${LINE}`);
    await listbox();
    client.now(() => {
      throw new ApiError(503, 'internal', 'The server is busy.');
    });
    changed();
    await waitFor(() => {
      expect(client.reads()).toHaveLength(2);
    }, SOON);
    // Let the failure land.
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.queryByText('The server is busy.')).not.toBeInTheDocument();
    expect(within(await listbox()).getAllByRole('option')).toHaveLength(5);
    expect(why()).toHaveTextContent('Current since 2026-11-20.');

    client.now(() => REPLACED_READ);
    changed();
    await waitFor(() => {
      expect(why()).toHaveTextContent('Replaced on 2026-12-01');
    }, SOON);
  });

  it('reads a note the person stopped only as far as it was read, and leaves it stopped', async () => {
    const user = userEvent.setup();
    let release: () => void = () => undefined;
    let held = false;
    const span = (from: number): ReadResult => ({
      loc: { vault: VAULT, note: NOTE, checksum: CHECKSUM, lines: [from, from] },
      text: from === 1 ? '# Refund window\n' : 'x\n',
      truncated: from < 3,
      ...(from < 3 ? { next: [from + 1, from + 1] as [number, number] } : {}),
      lines: [],
    });
    const client = server((args) => {
      const from = (args['lines'] as number[] | undefined)?.[0] ?? 1;
      // The second span, the first time it is asked for, waits until released.
      if (from !== 2 || held) return span(from);
      held = true;
      return new Promise((resolve) => (release = () => resolve(span(from))));
    });
    const asked = () => client.calls.filter((c) => c.tool === 'read').map((c) => c.args['lines']);
    renderApp(client, HREF);
    await user.click(await screen.findByRole('button', { name: 'Stop' }));
    act(() => {
      release();
    });
    expect(await screen.findByText('The note goes on from line 2.')).toBeInTheDocument();
    expect(asked()).toEqual([undefined, [2, 2]]);

    changed();
    await waitFor(() => {
      expect(asked()).toEqual([undefined, [2, 2], undefined]);
    }, SOON);
    // Once that span is back nothing more is asked for, and the note is still stopped.
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    expect(asked()).toEqual([undefined, [2, 2], undefined]);
    expect(screen.getByText('The note goes on from line 2.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Stop' })).not.toBeInTheDocument();

    // Load the rest still reads on to the end.
    await user.click(screen.getByRole('button', { name: 'Load the rest' }));
    await waitFor(() => {
      expect(asked()).toEqual([undefined, [2, 2], undefined, [2, 2], [3, 3]]);
    });
    expect(screen.queryByRole('button', { name: 'Load the rest' })).not.toBeInTheDocument();
  });

  it('reads the rest on from the note shown when the refresh behind it failed, with no error', async () => {
    const user = userEvent.setup();
    let release: () => void = () => undefined;
    let held = false;
    let fail = false;
    const span = (from: number): ReadResult => ({
      loc: { vault: VAULT, note: NOTE, checksum: CHECKSUM, lines: [from, from] },
      text: from === 1 ? '# Refund window\n' : 'x\n',
      truncated: from < 3,
      ...(from < 3 ? { next: [from + 1, from + 1] as [number, number] } : {}),
      lines: [],
    });
    const client = server((args) => {
      const from = (args['lines'] as number[] | undefined)?.[0] ?? 1;
      if (from === 1 && fail) throw new ApiError(503, 'internal', 'The server is busy.');
      if (from !== 2 || held) return span(from);
      held = true;
      return new Promise((resolve) => (release = () => resolve(span(from))));
    });
    const asked = () => client.calls.filter((c) => c.tool === 'read').map((c) => c.args['lines']);
    renderApp(client, HREF);
    await user.click(await screen.findByRole('button', { name: 'Stop' }));
    act(() => {
      release();
    });
    expect(await screen.findByText('The note goes on from line 2.')).toBeInTheDocument();

    fail = true;
    changed();
    await waitFor(() => {
      expect(asked()).toEqual([undefined, [2, 2], undefined]);
    }, SOON);
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByText('The note goes on from line 2.')).toBeInTheDocument();

    // The person asks for the rest: it is read on from what is shown, and the failure
    // of a reading they never asked for is not put in front of them.
    await user.click(screen.getByRole('button', { name: 'Load the rest' }));
    await waitFor(() => {
      expect(asked()).toEqual([undefined, [2, 2], undefined, [2, 2], [3, 3]]);
    });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.queryByText('The server is busy.')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Load the rest' })).not.toBeInTheDocument();
  });

  it('is not held by an address that asks for a composer the page does not show', async () => {
    const client = server();
    // Replace needs a line, and the address names none: no composer opens.
    renderApp(client, `${HREF}&compose=replace`, fakeTransport());
    await listbox();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    client.now(() => REPLACED_READ);
    changed();
    await waitFor(() => {
      expect(within(screen.getByRole('listbox')).getAllByRole('option')).toHaveLength(6);
    }, SOON);
  });

  it('reads nothing under an open composer, and once when it closes', async () => {
    const user = userEvent.setup();
    const client = server();
    renderApp(client, `${HREF}&line=${LINE}`, fakeTransport());
    (await listbox()).focus();
    await user.keyboard('c');
    const dialog = await screen.findByRole('dialog');
    const field = within(dialog).getAllByRole('textbox')[0];
    if (!field) throw new Error('the composer has no field');
    await user.clear(field);
    await user.type(field, 'Refunds go through the ledger');
    const reads = client.reads().length;

    client.now(() => REPLACED_READ);
    changed();
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 1300));
    });
    expect(client.reads()).toHaveLength(reads);
    // What the person typed is still in the field.
    expect(within(screen.getByRole('dialog')).getAllByRole('textbox')[0]).toHaveValue(
      'Refunds go through the ledger',
    );

    await user.keyboard('{Escape}');
    const discard = screen.queryByRole('button', { name: /discard/i });
    if (discard) await user.click(discard);
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    await waitFor(() => {
      expect(why()).toHaveTextContent('Replaced on 2026-12-01');
    }, SOON);
    expect(client.reads()).toHaveLength(reads + 1);
  });

  it('reads nothing under a Resume draft in use, and once when it is folded', async () => {
    const user = userEvent.setup();
    const client = server();
    renderApp(client, `${HREF}&line=${LINE}`);
    await listbox();
    await user.click(screen.getByRole('button', { name: 'Resume' }));
    const draft = await screen.findByLabelText('Handoff Markdown');
    expect(client.reads()).toHaveLength(1);

    client.now(() => REPLACED_READ);
    changed();
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 1300));
    });
    expect(client.reads()).toHaveLength(1);
    expect(draft).toBeVisible();
    expect(why()).toHaveTextContent('Current since 2026-11-20.');

    await user.click(screen.getByRole('button', { name: 'Resume' }));
    await waitFor(() => {
      expect(why()).toHaveTextContent('Replaced on 2026-12-01');
    }, SOON);
    expect(client.reads()).toHaveLength(2);
  });

  it('calls off a reading on its way when a Resume draft comes into use, and says the note may have changed', async () => {
    const user = userEvent.setup();
    const client = server();
    renderApp(client, `${HREF}&line=${LINE}`);
    await listbox();
    // The reading after the change is slow.
    let release: () => void = () => undefined;
    client.now(
      () =>
        new Promise((resolve) => {
          release = () => {
            resolve(REPLACED_READ);
          };
        }),
    );
    changed();
    await waitFor(() => {
      expect(client.reads()).toHaveLength(2);
    }, SOON);
    // Meanwhile the person opens the draft and types in it.
    await user.click(screen.getByRole('button', { name: 'Resume' }));
    const draft = await screen.findByLabelText<HTMLTextAreaElement>('Handoff Markdown');
    await user.type(draft, ' Ask Ada first.');
    await act(async () => {
      release();
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    // The answer is not put under the draft.
    expect(screen.getByLabelText<HTMLTextAreaElement>('Handoff Markdown').value).toContain(
      'Ask Ada first.',
    );
    expect(why()).toHaveTextContent('Current since 2026-11-20.');
    // The page says so, and reads when asked.
    const notice = screen.getByText(/This note may have changed since it was read/);
    expect(notice.closest('[role="status"]')).not.toBeNull();
    client.now(() => REPLACED_READ);
    await user.click(screen.getByRole('button', { name: 'Read again' }));
    await waitFor(() => {
      expect(why()).toHaveTextContent('Replaced on 2026-12-01');
    }, SOON);
    expect(screen.queryByText(/This note may have changed/)).not.toBeInTheDocument();
  });

  it('says the note may have changed when a reading was left out under a draft, and not before', async () => {
    const user = userEvent.setup();
    const client = server();
    renderApp(client, `${HREF}&line=${LINE}`);
    await listbox();
    await user.click(screen.getByRole('button', { name: 'Resume' }));
    await screen.findByLabelText('Handoff Markdown');
    expect(screen.queryByText(/This note may have changed/)).not.toBeInTheDocument();
    changed();
    expect(await screen.findByText(/This note may have changed/, undefined, SOON)).toBeVisible();
    expect(client.reads()).toHaveLength(1);
    // Folding the untouched draft ends the hold: the note is read, and nothing is said.
    client.now(() => REPLACED_READ);
    await user.click(screen.getByRole('button', { name: 'Resume' }));
    await waitFor(() => {
      expect(why()).toHaveTextContent('Replaced on 2026-12-01');
    }, SOON);
    expect(screen.queryByText(/This note may have changed/)).not.toBeInTheDocument();
  });

  it('says so when the reading the person asked for fails, and keeps to the wait the server asked for', async () => {
    const user = userEvent.setup();
    const client = server();
    renderApp(client, `${HREF}&line=${LINE}`);
    await listbox();
    await user.click(screen.getByRole('button', { name: 'Resume' }));
    await screen.findByLabelText('Handoff Markdown');
    changed();
    const notice = await screen.findByText(/This note may have changed/, undefined, SOON);
    const again = () => screen.getByRole('button', { name: 'Read again' });

    // The reading is slow: the button says it is busy, and a second press asks nothing.
    let fail: (error: unknown) => void = () => undefined;
    client.now(
      () =>
        new Promise((_resolve, reject) => {
          fail = reject;
        }),
    );
    await user.click(again());
    await waitFor(() => {
      expect(client.reads()).toHaveLength(2);
    });
    expect(again()).toHaveAttribute('aria-busy', 'true');
    expect(again()).toHaveAttribute('aria-disabled', 'true');
    await user.click(again());
    expect(client.reads()).toHaveLength(2);

    // It is refused for two seconds. The person asked for it, so the page says so.
    await act(async () => {
      fail(new ApiError(429, 'refused', 'Too many reads just now.', undefined, undefined, 2));
      await Promise.resolve();
    });
    await waitFor(() => {
      expect(notice).toHaveTextContent(
        'This note may have changed since it was read, and reading it again failed: Too many reads just now.',
      );
    });
    expect(again()).not.toHaveAttribute('aria-busy');
    expect(again()).toHaveAttribute('aria-disabled', 'true');
    expect(again()).toHaveAccessibleDescription(
      'The server asked for time before the next reading.',
    );
    expect(screen.getByText('You can read again in 2 seconds.')).toBeVisible();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    // Not before the wait is over.
    client.now(() => NOTE_READ);
    await user.click(again());
    expect(client.reads()).toHaveLength(2);
    await waitFor(
      () => {
        expect(again()).not.toHaveAttribute('aria-disabled');
      },
      { timeout: 4000 },
    );

    // Then it lands, and the note is as it was: the draft stays, nothing more is said,
    // and the focus is on Resume, not lost with the button.
    await user.click(again());
    await waitFor(() => {
      expect(screen.queryByText(/This note may have changed/)).not.toBeInTheDocument();
    }, SOON);
    expect(client.reads()).toHaveLength(3);
    expect(screen.queryByRole('button', { name: 'Read again' })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Handoff Markdown')).toBeVisible();
    expect(why()).toHaveTextContent('Current since 2026-11-20.');
    expect(screen.getByRole('button', { name: 'Resume' })).toHaveFocus();
  });

  it('says nothing of a failure when the reading that failed was not asked for', async () => {
    const user = userEvent.setup();
    const client = server();
    renderApp(client, `${HREF}&line=${LINE}`);
    await listbox();
    // The person asked for a reading once, under an earlier draft, and it landed.
    await user.click(screen.getByRole('button', { name: 'Resume' }));
    await screen.findByLabelText('Handoff Markdown');
    changed();
    await screen.findByText(/This note may have changed/, undefined, SOON);
    await user.click(screen.getByRole('button', { name: 'Read again' }));
    await waitFor(() => {
      expect(screen.queryByText(/This note may have changed/)).not.toBeInTheDocument();
    }, SOON);
    await user.click(screen.getByRole('button', { name: 'Resume' }));
    expect(client.reads()).toHaveLength(2);
    // Later a reading fails quietly; then the draft is in use again, and one is left out.
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 1100));
    });
    client.now(() => {
      throw new ApiError(503, 'internal', 'The server is busy.');
    });
    changed();
    await waitFor(() => {
      expect(client.reads()).toHaveLength(3);
    }, SOON);
    await user.click(screen.getByRole('button', { name: 'Resume' }));
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 1100));
    });
    changed();
    const notice = await screen.findByText(/This note may have changed/, undefined, SOON);
    expect(notice).toHaveTextContent(
      'This note may have changed since it was read. Reading it again clears the draft if it has.',
    );
    expect(screen.getByRole('button', { name: 'Read again' })).not.toHaveAttribute('aria-disabled');
  });

  it('still says that the reading asked for failed after a composer was opened over the notice', async () => {
    const user = userEvent.setup();
    const client = server();
    renderApp(client, `${HREF}&line=${LINE}`, fakeTransport());
    const lines = await listbox();
    await user.click(screen.getByRole('button', { name: 'Resume' }));
    await screen.findByLabelText('Handoff Markdown');
    changed();
    const notice = await screen.findByText(/This note may have changed/, undefined, SOON);
    client.now(() => {
      throw new ApiError(429, 'refused', 'Too many reads just now.', undefined, undefined, 30);
    });
    await user.click(screen.getByRole('button', { name: 'Read again' }));
    await waitFor(() => {
      expect(notice).toHaveTextContent(/reading it again failed: Too many reads just now\./);
    });
    client.now(() => NOTE_READ);
    // A composer is opened and closed again: the notice is not shown under it.
    lines.focus();
    await user.keyboard('c');
    await screen.findByRole('dialog');
    expect(screen.queryByRole('button', { name: 'Read again' })).not.toBeInTheDocument();
    await user.keyboard('{Escape}');
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    // The half minute the server asked for is not over.
    const again = await screen.findByRole('button', { name: 'Read again' });
    expect(screen.getByText(/This note may have changed/)).toHaveTextContent(
      /reading it again failed: Too many reads just now\./,
    );
    expect(again).toHaveAttribute('aria-disabled', 'true');
    const reads = client.reads().length;
    await user.click(again);
    expect(client.reads()).toHaveLength(reads);
  });

  it('leaves the focus alone when the notice goes without having been asked', async () => {
    const user = userEvent.setup();
    const client = server();
    renderApp(client, `${HREF}&line=${LINE}`);
    await listbox();
    await user.click(screen.getByRole('button', { name: 'Resume' }));
    await screen.findByLabelText('Handoff Markdown');
    changed();
    await screen.findByText(/This note may have changed/, undefined, SOON);
    // The draft is folded by a pointer that takes no focus: the hold ends.
    act(() => {
      if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
    });
    fireEvent.click(screen.getByRole('button', { name: 'Resume' }));
    await waitFor(() => {
      expect(screen.queryByText(/This note may have changed/)).not.toBeInTheDocument();
    });
    await waitFor(() => {
      expect(client.reads()).toHaveLength(2);
    }, SOON);
    expect(document.body).toHaveFocus();
  });

  it('puts the focus on Resume when the reading asked for clears the draft', async () => {
    const user = userEvent.setup();
    const client = server();
    renderApp(client, `${HREF}&line=${LINE}`);
    await listbox();
    await user.click(screen.getByRole('button', { name: 'Resume' }));
    await screen.findByLabelText('Handoff Markdown');
    changed();
    await screen.findByText(/This note may have changed/, undefined, SOON);
    client.now(() => REPLACED_READ);
    await user.click(screen.getByRole('button', { name: 'Read again' }));
    await waitFor(() => {
      expect(why()).toHaveTextContent('Replaced on 2026-12-01');
    }, SOON);
    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Resume' })).toHaveFocus();
    });
    expect(screen.getByRole('button', { name: 'Resume' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
  });

  it('has the place of the notice ready from the start, so that it is read out', async () => {
    const user = userEvent.setup();
    const client = server();
    renderApp(client, `${HREF}&line=${LINE}`);
    await listbox();
    await user.click(screen.getByRole('button', { name: 'Resume' }));
    await screen.findByLabelText('Handoff Markdown');
    // A live region added together with its words is not read out by many readers.
    const before = screen.getAllByRole('status');
    changed();
    const notice = await screen.findByText(/This note may have changed/, undefined, SOON);
    expect(notice).toHaveAttribute('role', 'status');
    expect(before).toContain(notice);
  });

  it('rests the readings for the time a refused reading asks for', async () => {
    const client = server();
    renderApp(client, `${HREF}&line=${LINE}`);
    await listbox();
    client.now(() => {
      throw new ApiError(429, 'refused', 'Later.', undefined, undefined, 2);
    });
    changed();
    await waitFor(() => {
      expect(client.reads()).toHaveLength(2);
    }, SOON);
    client.now(() => REPLACED_READ);
    changed();
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 1300));
    });
    expect(client.reads()).toHaveLength(2);
    await waitFor(() => {
      expect(why()).toHaveTextContent('Replaced on 2026-12-01');
    }, SOON);
  });

  it('keeps an edited Resume draft, folded or not, until the person resets it', async () => {
    const user = userEvent.setup();
    const client = server();
    renderApp(client, `${HREF}&line=${LINE}`);
    await listbox();
    await user.click(screen.getByRole('button', { name: 'Resume' }));
    const draft = await screen.findByLabelText('Handoff Markdown');
    await user.type(draft, ' Ask Ada first.');
    await user.click(screen.getByRole('button', { name: 'Resume' }));

    client.now(() => REPLACED_READ);
    changed();
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 1300));
    });
    // A new revision would clear the draft, so none is read while it holds edits.
    expect(client.reads()).toHaveLength(1);
    await user.click(screen.getByRole('button', { name: 'Resume' }));
    const kept = await screen.findByLabelText<HTMLTextAreaElement>('Handoff Markdown');
    expect(kept.value).toContain('Ask Ada first.');

    await user.click(screen.getByRole('button', { name: 'Reset draft' }));
    await user.click(screen.getByRole('button', { name: 'Resume' }));
    await waitFor(() => {
      expect(why()).toHaveTextContent('Replaced on 2026-12-01');
    }, SOON);
  });
});
