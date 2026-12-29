import { act, render, screen, waitFor, within } from '@testing-library/react';
import { StrictMode } from 'react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import type { AppendResult, NoteAppendArgs, ReadResult, Session } from '../api/generated';
import type { ComposeRequest } from '../provenance';
import { CHECKSUM, LINES, NOTE, NOTE_READ, NOTE_TEXT, VAULT } from '../provenance/testing';
import { Composer } from './Composer';
import {
  appendResult,
  fakeApi,
  fakeTransport,
  signedIn,
  WRITER,
  type FakeTransport,
} from './testing';
import { SESSION_REFRESH_MS } from './useComposer';
import { forgetVaultSources } from './useVaultSources';

const RAW = NOTE_TEXT.split('\n');
/** The first part of a long note: the usual note, and words up to line 400. */
const LONG_TEXT = `${[...RAW, ...Array.from({ length: 400 }, () => 'words')].slice(0, 400).join('\n')}\n`;
const NEW_CHECKSUM = `sha256:${'5'.repeat(64)}`;

afterEach(() => {
  forgetVaultSources();
  vi.useRealTimers();
});

function request(kind: ComposeRequest['kind'], index = 0, note = NOTE): ComposeRequest {
  const line = LINES[index];
  const number = line?.loc.lines?.[0] ?? 1;
  if (kind === 'new')
    return { kind, vault: VAULT, note, title: 'Refund window', checksum: CHECKSUM };
  return {
    kind,
    vault: VAULT,
    note,
    title: 'Refund window',
    checksum: CHECKSUM,
    ...(line ? { line } : {}),
    raw: RAW[number - 1] ?? '',
  };
}

function setup(
  req: ComposeRequest,
  {
    transport = fakeTransport({ read: () => NOTE_READ }),
    session = WRITER,
    api = fakeApi((route) =>
      route === 'graph'
        ? {
            vaults: [
              {
                id: VAULT,
                notes: 3,
                sources: [
                  { path: 'sources/pricing-review.md', title: 'Pricing review 2026-11-28' },
                ],
              },
            ],
            reefs: [],
            edges: [],
            ticks: [],
            more: false,
          }
        : new Error('unexpected'),
    ),
  }: { transport?: FakeTransport; session?: Session; api?: ReturnType<typeof fakeApi> } = {},
) {
  const onDone = vi.fn<(result: AppendResult) => void>();
  const onCancel = vi.fn<() => void>();
  const user = userEvent.setup();
  const view = render(
    signedIn(<Composer request={req} onDone={onDone} onCancel={onCancel} />, {
      transport,
      session,
      api,
    }),
  );
  return { user, onDone, onCancel, transport, api, view };
}

/** Waits until the write session is open and the note read. */
async function opened(transport: FakeTransport) {
  await waitFor(() => {
    expect(transport.calls.some((c) => c.op === 'read')).toBe(true);
  });
  await waitFor(() => {
    expect(screen.getByRole('button', { name: 'Append' })).not.toHaveAccessibleDescription(
      /Opening a write session…|Reading the whole note/,
    );
  });
}

/** Every write a composer made: one #stated observation, in a write session, no model. */
function expectHumanWrites(transport: FakeTransport) {
  const appends = transport.appends();
  expect(appends.length).toBeGreaterThan(0);
  for (const { session, args } of appends) {
    expect(session).toMatch(/^s\d+$/);
    expect(args).not.toHaveProperty('model');
    expect(args.observations).toHaveLength(1);
    for (const o of args.observations ?? []) {
      expect(o.provenance).toBe('stated');
      expect(o.text).not.toMatch(/#(stated|inferred|hunch)|\(by:|src:\[\[/);
    }
  }
}

describe('Correct and Supersede', () => {
  it('drafts a [supersedes] line from a #stated line and appends it with the checksum, in its write session', async () => {
    const { user, onDone, transport } = setup(request('replace', 0));
    const dialog = await screen.findByRole('dialog', { name: 'Correct line d7e2abc9b87a' });
    await opened(transport);

    // Opening the composer opened a write session and read the note in it.
    expect(transport.calls.slice(0, 2)).toEqual([
      { op: 'open', session: 's1' },
      { op: 'read', session: 's1', args: { vault: VAULT, note: NOTE, verbosity: 'detailed' } },
    ]);
    expect(within(dialog).getByText('person:ada')).toBeInTheDocument();
    expect(within(dialog).getByText('trust local')).toBeInTheDocument();
    expect(within(dialog).getByText(/does not prove it/)).toBeInTheDocument();
    expect(within(dialog).getByText('[supersedes]')).toBeInTheDocument();
    expect(within(dialog).getByText(/the original line is \[decision\]/)).toBeInTheDocument();
    const text = within(dialog).getByLabelText('Text');
    expect(text).toHaveValue(
      'The refund window is 30 days, replacing [[Refund window#^d7e2abc9b87a]]',
    );
    expect(text).toHaveFocus();

    // The original line's source is offered unchecked: Append waits, and says why.
    const append = within(dialog).getByRole('button', { name: 'Append' });
    expect(append).toHaveAttribute('aria-disabled', 'true');
    expect(append).toHaveAccessibleDescription(
      'Confirm a source of the original line, add one, or mark the line unsourced.',
    );
    const source = within(dialog).getByRole('checkbox', { name: /Pricing review 2026-11-28/ });
    expect(source).not.toBeChecked();
    await user.click(source);
    expect(append).not.toHaveAttribute('aria-disabled');
    expect(within(dialog).getByText(/^- \[supersedes\] The refund window/)).toHaveTextContent(
      '#stated (by:you today) src:[[Pricing review 2026-11-28]] @m4 (today)',
    );

    await user.click(text);
    await user.keyboard('{Control>}{Enter}{/Control}');
    await waitFor(() => {
      expect(onDone).toHaveBeenCalledTimes(1);
    });
    expect(transport.appends()).toEqual([
      {
        session: 's1',
        args: {
          vault: VAULT,
          note: NOTE,
          expected_checksum: CHECKSUM,
          verbosity: 'detailed',
          observations: [
            {
              category: 'supersedes',
              text: 'The refund window is 30 days, replacing [[Refund window#^d7e2abc9b87a]]',
              provenance: 'stated',
              sources: [{ title: 'Pricing review 2026-11-28', at: 'm4' }],
            },
          ],
        },
      },
    ]);
    // The server ends the session after note_append; the page does not delete it.
    expect(transport.calls.filter((c) => c.op === 'close')).toEqual([]);
    expect(onDone.mock.calls[0]?.[0].written[0]?.line_id).toBe('feedfacecafe');
    expectHumanWrites(transport);
  });

  it('is labelled Supersede on an #inferred line and keeps its code:// anchor as evidence', async () => {
    const { user, onDone, transport } = setup(request('replace', 1));
    const dialog = await screen.findByRole('dialog', { name: 'Supersede line 7eb7bae91f7a' });
    await opened(transport);
    expect(within(dialog).getByRole('radio', { name: 'Code anchors in the text' })).toBeChecked();
    expect(within(dialog).getByText('1 code:// anchor in the text.')).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Append' }));
    await waitFor(() => {
      expect(onDone).toHaveBeenCalled();
    });
    const sent = transport.appends()[0]?.args.observations?.[0];
    expect(sent?.text).toContain('code://example.test/acme/payments/src/refund.rs');
    expect(sent?.text).toContain('[[Refund window#^7eb7bae91f7a]]');
    expect(sent).not.toHaveProperty('sources');
    expectHumanWrites(transport);
  });

  it('refuses to send a draft that dropped the pointer, and links the error to the field', async () => {
    const { user, transport } = setup(request('replace', 1));
    const dialog = await screen.findByRole('dialog');
    await opened(transport);
    const text = within(dialog).getByLabelText('Text');
    await user.clear(text);
    await user.type(text, 'Refunds go through the gateway #inferred');
    await user.click(within(dialog).getByRole('button', { name: 'Append' }));

    const summary = within(dialog).getByRole('alert');
    expect(summary).toHaveFocus();
    expect(summary).toHaveTextContent('Fix 2 things before appending:');
    expect(text).toHaveAttribute('aria-invalid', 'true');
    expect(text).toHaveAccessibleDescription(/Leave out a provenance tag/);
    await user.click(within(summary).getByRole('link', { name: /Leave out a provenance tag/ }));
    expect(text).toHaveFocus();
    expect(transport.appends()).toEqual([]);
  });
});

describe('Endorse', () => {
  it('appends an [endorsed] line with an unsourced marker', async () => {
    const { user, onDone, transport } = setup(request('endorse', 1));
    const dialog = await screen.findByRole('dialog', { name: 'Endorse line 7eb7bae91f7a' });
    await opened(transport);
    expect(within(dialog).getByText('[endorsed]')).toBeInTheDocument();
    const text = within(dialog).getByLabelText('Text');
    expect(text).toHaveValue('[[Refund window#^7eb7bae91f7a]]');
    await user.click(text);
    await user.keyboard('{Home}Checked against the handler ');

    const append = within(dialog).getByRole('button', { name: 'Append' });
    expect(append).toHaveAttribute('aria-disabled', 'true');
    await user.click(within(dialog).getByRole('radio', { name: 'Unsourced' }));
    await user.type(
      within(dialog).getByLabelText('Where the owner stated it'),
      'review 2026-12-02',
    );
    expect(append).not.toHaveAttribute('aria-disabled');
    expect(within(dialog).getByText(/^- \[endorsed\]/)).toHaveTextContent(
      '- [endorsed] Checked against the handler [[Refund window#^7eb7bae91f7a]] #stated (by:you today) (unsourced - owner fiat, review 2026-12-02) (today)',
    );
    await user.click(append);
    await waitFor(() => {
      expect(onDone).toHaveBeenCalled();
    });
    expect(transport.appends()[0]?.args.observations).toEqual([
      {
        category: 'endorsed',
        text: 'Checked against the handler [[Refund window#^7eb7bae91f7a]]',
        provenance: 'stated',
        unsourced: 'review 2026-12-02',
      },
    ]);
    expectHumanWrites(transport);
  });
});

describe('An endorsement the note holds already', () => {
  it('is shown before the same words are written again', async () => {
    const pointer = '[[Refund window#^d7e2abc9b87a]]';
    const held = `- [endorsed] ${pointer} #stated (by:ada@1a2b3c4d 2026-12-18) (2026-12-18)\n`;
    const transport = fakeTransport({
      read: () => ({ ...NOTE_READ, text: `${NOTE_READ.text}${held}` }),
    });
    const { user, onDone } = setup(request('endorse', 0), { transport });
    await opened(transport);
    expect(screen.getByLabelText('Text')).toHaveValue(pointer);
    await user.click(screen.getByRole('radio', { name: 'Unsourced' }));
    await user.type(screen.getByLabelText('Where the owner stated it'), 'standup');
    const append = screen.getByRole('button', { name: 'Append' });
    await user.click(append);
    expect(await screen.findByRole('region', { name: 'What changed' })).toHaveTextContent(
      'holds a line with these words already',
    );
    expect(transport.appends()).toEqual([]);
    await user.click(append);
    await waitFor(() => {
      expect(onDone).toHaveBeenCalled();
    });
  });
});

describe('New observation', () => {
  it('appends to an existing note with its checksum, title and type disabled, a source from the vault list', async () => {
    const { user, onDone, transport, api } = setup(request('new'));
    const dialog = await screen.findByRole('dialog', { name: 'New observation' });
    await opened(transport);
    expect(within(dialog).getByLabelText('Vault')).toHaveValue(VAULT);
    expect(within(dialog).getByLabelText('Note')).toHaveValue(NOTE);
    expect(within(dialog).getByText('Refund window', { selector: 'span' })).toBeInTheDocument();
    expect(within(dialog).getByLabelText('Title')).toBeDisabled();
    expect(within(dialog).getByLabelText('Type')).toBeDisabled();
    // The source picker lists that vault's sources, from a browse call.
    expect(api.calls).toContainEqual({ tool: 'graph', args: { vault: VAULT } });
    await waitFor(() => {
      expect(
        dialog.querySelector('datalist option[value="Pricing review 2026-11-28"]'),
      ).not.toBeNull();
    });

    await user.type(within(dialog).getByLabelText('Category'), 'decision');
    await user.type(
      within(dialog).getByLabelText('Text'),
      'Refunds over 500 need a second approver',
    );
    await user.type(within(dialog).getByLabelText('Source 1 title'), 'Pricing review 2026-11-28');
    await user.type(within(dialog).getByLabelText('Source 1 place'), 'm9');
    await user.click(within(dialog).getByRole('button', { name: 'Append' }));
    await waitFor(() => {
      expect(onDone).toHaveBeenCalled();
    });
    expect(transport.appends()[0]?.args).toEqual({
      vault: VAULT,
      note: NOTE,
      expected_checksum: CHECKSUM,
      verbosity: 'detailed',
      observations: [
        {
          category: 'decision',
          text: 'Refunds over 500 need a second approver',
          provenance: 'stated',
          sources: [{ title: 'Pricing review 2026-11-28', at: 'm9' }],
        },
      ],
    });
    expectHumanWrites(transport);
  });

  it('switches to create mode when the note is not found, and asks for a title', async () => {
    const transport = fakeTransport({
      read: (args) =>
        args.note === NOTE ? NOTE_READ : new ApiError(404, 'not_found', 'no note notes/refunds.md'),
    });
    const { user, onDone } = setup(request('new'), { transport });
    const dialog = await screen.findByRole('dialog', { name: 'New observation' });
    await opened(transport);
    const note = within(dialog).getByLabelText('Note');
    await user.clear(note);
    await user.type(note, 'notes/refunds.md');
    expect(
      await within(dialog).findByText(/No note at this path yet: appending creates it/),
    ).toBeInTheDocument();
    // The lookup ran in the same write session.
    expect(transport.calls.filter((c) => c.op === 'read').at(-1)).toEqual({
      op: 'read',
      session: 's1',
      args: { vault: VAULT, note: 'notes/refunds.md', verbosity: 'detailed' },
    });
    const title = within(dialog).getByLabelText('Title');
    expect(title).toBeEnabled();

    await user.type(within(dialog).getByLabelText('Category'), 'rule');
    await user.type(
      within(dialog).getByLabelText('Text'),
      'Refunds are paid in the original currency',
    );
    await user.click(within(dialog).getByRole('radio', { name: 'Unsourced' }));
    await user.type(within(dialog).getByLabelText('Where the owner stated it'), 'finance sync');
    await user.click(within(dialog).getByRole('button', { name: 'Append' }));
    expect(within(dialog).getByRole('alert')).toHaveTextContent('A new note needs a title.');
    expect(title).toHaveAttribute('aria-invalid', 'true');

    await user.type(title, 'Refunds');
    await user.type(within(dialog).getByLabelText('Type'), 'policy');
    await user.click(within(dialog).getByRole('button', { name: 'Append' }));
    await waitFor(() => {
      expect(onDone).toHaveBeenCalled();
    });
    const args = transport.appends()[0]?.args;
    expect(args).toMatchObject({ note: 'notes/refunds.md', title: 'Refunds', type: 'policy' });
    expect(args).not.toHaveProperty('expected_checksum');
    expectHumanWrites(transport);
  });
});

describe('New observation, as the path changes', () => {
  it('sends nothing with the old note’s checksum while the new path is being looked up', async () => {
    const transport = fakeTransport({
      read: (args) => (args.note === NOTE ? NOTE_READ : new ApiError(404, 'not_found', 'no note')),
    });
    const { user, onDone } = setup(request('new'), { transport });
    const dialog = await screen.findByRole('dialog', { name: 'New observation' });
    await opened(transport);
    await user.type(within(dialog).getByLabelText('Category'), 'rule');
    await user.type(
      within(dialog).getByLabelText('Text'),
      'Refunds are paid in the original currency',
    );
    await user.click(within(dialog).getByRole('radio', { name: 'Unsourced' }));
    await user.type(within(dialog).getByLabelText('Where the owner stated it'), 'finance sync');

    // Typed and appended at once, before the lookup could answer.
    const note = within(dialog).getByLabelText('Note');
    await user.type(note, 'x');
    await user.clear(note);
    await user.type(note, 'notes/elsewhere.md{Control>}{Enter}{/Control}');
    expect(transport.appends()).toEqual([]);
    expect(note).toHaveAccessibleDescription(/Checking whether this note exists…/);
    expect(within(dialog).getByLabelText('Title')).toBeDisabled();

    expect(
      await within(dialog).findByText(/No note at this path yet: appending creates it/),
    ).toBeInTheDocument();
    await user.type(within(dialog).getByLabelText('Title'), 'Elsewhere');
    await user.click(within(dialog).getByRole('button', { name: 'Append' }));
    await waitFor(() => {
      expect(onDone).toHaveBeenCalled();
    });
    const args = transport.appends()[0]?.args;
    expect(args).toMatchObject({ note: 'notes/elsewhere.md', title: 'Elsewhere' });
    expect(args).not.toHaveProperty('expected_checksum');
  });

  it('says when the lookup failed, holds Append back, and checks again on request', async () => {
    let down = false;
    const transport = fakeTransport({
      read: () =>
        down ? new ApiError(409, 'not_indexed', 'The index is not ready yet.') : NOTE_READ,
    });
    const { user } = setup(request('new'), { transport });
    const dialog = await screen.findByRole('dialog', { name: 'New observation' });
    await opened(transport);
    down = true;
    const note = within(dialog).getByLabelText('Note');
    await user.type(note, ' ');
    await user.type(note, '{Backspace}');
    await user.clear(note);
    await user.type(note, 'notes/other.md');
    const again = await within(dialog).findByRole('button', { name: 'Check again' });
    await user.click(within(dialog).getByRole('button', { name: 'Append' }));
    expect(within(dialog).getByRole('alert')).toHaveTextContent(
      'Whether this note exists could not be checked: try again.',
    );
    expect(transport.appends()).toEqual([]);

    // The button is not part of the field's description, nor of its live status.
    expect(note).not.toHaveAccessibleDescription(/Check again/);
    down = false;
    await user.click(again);
    expect(note).toHaveFocus();
    expect(await within(dialog).findByText(/Appends to/)).toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: 'Check again' })).not.toBeInTheDocument();
  });
});

describe('the write session', () => {
  it('ends the session on Cancel and on Escape', async () => {
    const first = setup(request('endorse', 0));
    await opened(first.transport);
    await first.user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(first.onCancel).toHaveBeenCalledTimes(1);
    expect(first.transport.calls.at(-1)).toEqual({ op: 'close', session: 's1' });
    first.view.unmount();

    const second = setup(request('endorse', 0));
    await opened(second.transport);
    await second.user.keyboard('{Escape}');
    expect(second.onCancel).toHaveBeenCalledTimes(1);
    expect(second.transport.calls.filter((c) => c.op === 'close')).toEqual([
      { op: 'close', session: 's1' },
    ]);
    second.view.unmount();
    expect(second.transport.calls.filter((c) => c.op === 'close')).toHaveLength(1);
  });

  it('ends the session when the composer goes away unwritten', async () => {
    const { transport, view } = setup(request('endorse', 0));
    await opened(transport);
    view.unmount();
    expect(transport.calls.at(-1)).toEqual({ op: 'close', session: 's1' });
  });

  it('offers one way back when the opening read of a new observation fails', async () => {
    let fail = true;
    const transport = fakeTransport({
      read: () =>
        fail ? new ApiError(409, 'not_indexed', 'The index is not ready yet.') : NOTE_READ,
    });
    const { user } = setup(request('new'), { transport });
    const alert = await screen.findByRole('alert');
    expect(screen.queryByRole('button', { name: 'Check again' })).not.toBeInTheDocument();
    fail = false;
    await user.click(within(alert).getByRole('button', { name: 'Try again' }));
    // While the session opens again, the Note field offers no second way to read.
    expect(screen.queryByRole('button', { name: 'Check again' })).not.toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });
    expect(await screen.findByText(/Appends to/)).toBeInTheDocument();
  });

  it('says that the server cannot read its config, not that it is busy', async () => {
    const why =
      "internal: the server's config cannot be read: exograph.toml: TOML parse error at line 30, column 1: missing field `url`";
    const transport = fakeTransport({
      read: () => NOTE_READ,
      open: () => new ApiError(503, 'internal', why),
    });
    setup(request('replace', 1), { transport });
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('The server cannot read its exograph.toml.');
    expect(alert).toHaveTextContent('Your draft is kept');
    expect(alert).toHaveTextContent('line 30');
    expect(alert).not.toHaveTextContent(/busy|log/);
  });

  it.each(['open', 'read', 'append'] as const)(
    'points to the server’s log when its config cannot be read and it does not say why: %s',
    async (step) => {
      const refusal = new ApiError(503, 'internal', "internal: the server's config cannot be read");
      const { user } = setup(request('replace', 1), {
        transport: fakeTransport({
          read: () => (step === 'read' ? refusal : NOTE_READ),
          open: (n) => (step === 'open' ? refusal : `s${String(n)}`),
          append: () => refusal,
        }),
      });
      if (step === 'append') {
        const append = await screen.findByRole('button', { name: 'Append' });
        await waitFor(() => {
          expect(append).not.toHaveAttribute('aria-disabled');
        });
        await user.click(append);
      }
      const alert = await screen.findByRole('alert');
      expect(alert).toHaveTextContent(
        'The server cannot read its exograph.toml, and the reason is in the server’s log.',
      );
      expect(alert).toHaveTextContent('Your draft is kept');
    },
  );

  it('says when a session cannot open, and tries again', async () => {
    let fail = true;
    const transport = fakeTransport({
      read: () => NOTE_READ,
      open: (n) => (fail ? new ApiError(503, 'internal', 'busy') : `s${String(n)}`),
    });
    const { user } = setup(request('replace', 1), { transport });
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('The server is busy');
    const append = screen.getByRole('button', { name: 'Append' });
    expect(append).toHaveAttribute('aria-disabled', 'true');
    fail = false;
    await user.click(within(alert).getByRole('button', { name: 'Try again' }));
    await waitFor(() => {
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });
    expect(append).not.toHaveAttribute('aria-disabled');
  });

  it('opens a fresh session and re-reads the note before a write after a long pause', async () => {
    const now = vi.spyOn(Date, 'now');
    now.mockReturnValue(1_000_000);
    const { user, onDone, transport } = setup(request('replace', 1));
    await opened(transport);
    now.mockReturnValue(1_000_000 + SESSION_REFRESH_MS + 1);
    await user.click(screen.getByRole('button', { name: 'Append' }));
    await waitFor(() => {
      expect(onDone).toHaveBeenCalled();
    });
    expect(transport.calls.map((c) => `${c.op}:${c.session}`)).toEqual([
      'open:s1',
      'read:s1',
      'close:s1',
      'open:s2',
      'read:s2',
      'append:s2',
    ]);
    now.mockRestore();
  });
});

/** A transport whose opens wait until `release(n)`; reads and appends answer at once. */
function slowOpens(
  read: (args: { note?: string }) => ReadResult | Promise<ReadResult> = () => NOTE_READ,
) {
  const transport = fakeTransport({ read: () => NOTE_READ });
  const waiting: Array<() => void> = [];
  let n = 0;
  transport.open = () => {
    n += 1;
    const id = `s${String(n)}`;
    return new Promise<string>((resolve) => {
      waiting.push(() => {
        transport.calls.push({ op: 'open', session: id });
        resolve(id);
      });
    });
  };
  transport.read = (args, session) => {
    transport.calls.push({ op: 'read', session, args });
    return Promise.resolve(read(args));
  };
  return {
    transport,
    release: async () => {
      const all = waiting.splice(0);
      await act(async () => {
        for (const go of all) go();
        await Promise.resolve();
      });
      return all.length;
    },
  };
}

/** Sessions opened and not ended. */
function leaked(transport: FakeTransport): string[] {
  const opened = transport.calls.flatMap((c) => (c.op === 'open' ? [c.session] : []));
  const closed = new Set(transport.calls.flatMap((c) => (c.op === 'close' ? [c.session] : [])));
  return opened.filter((id) => !closed.has(id));
}

describe('write sessions are never leaked', () => {
  it('under StrictMode, an open that lands after the remount is ended', async () => {
    const { transport, release } = slowOpens();
    const view = render(
      <StrictMode>
        {signedIn(
          <Composer request={request('replace', 1)} onDone={vi.fn()} onCancel={vi.fn()} />,
          { transport },
        )}
      </StrictMode>,
    );
    expect(await release()).toBe(2);
    await waitFor(() => {
      expect(leaked(transport)).toHaveLength(1);
    });
    view.unmount();
    expect(leaked(transport)).toEqual([]);
  });

  it('a lookup while the session opens waits for it instead of opening another', async () => {
    const { transport, release } = slowOpens((args) =>
      args.note === NOTE ? NOTE_READ : Promise.reject(new ApiError(404, 'not_found', 'none')),
    );
    const user = userEvent.setup();
    render(
      signedIn(<Composer request={request('new')} onDone={vi.fn()} onCancel={vi.fn()} />, {
        transport,
      }),
    );
    const note = await screen.findByLabelText('Note');
    await user.clear(note);
    await user.type(note, 'notes/other.md');
    await new Promise((r) => setTimeout(r, 450));
    await release();
    await waitFor(() => {
      expect(screen.getByText(/No note at this path yet/)).toBeInTheDocument();
    });
    expect(transport.calls.filter((c) => c.op === 'open')).toEqual([{ op: 'open', session: 's1' }]);
  });

  it('ends the session when the re-read before a late write fails', async () => {
    const now = vi.spyOn(Date, 'now');
    now.mockReturnValue(1_000_000);
    let reads = 0;
    const transport = fakeTransport({
      read: () => {
        reads += 1;
        return reads === 1 ? NOTE_READ : new ApiError(0, 'network', 'unreachable');
      },
    });
    const { user } = setup(request('replace', 1), { transport });
    await opened(transport);
    now.mockReturnValue(1_000_000 + SESSION_REFRESH_MS + 1);
    await user.click(screen.getByRole('button', { name: 'Append' }));
    await screen.findByRole('alert');
    expect(transport.appends()).toEqual([]);
    expect(leaked(transport)).toEqual([]);
    now.mockRestore();
  });

  it('ends the session when note_append never reached the server', async () => {
    const transport = fakeTransport({
      read: () => NOTE_READ,
      append: () => new ApiError(0, 'network', 'The Exograph server could not be reached.'),
    });
    const { user, view } = setup(request('replace', 1), { transport });
    await opened(transport);
    await user.click(screen.getByRole('button', { name: 'Append' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('could not be reached');
    // The note is read again in a session of its own, and that one ends with the composer.
    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('as it was before it');
    });
    expect(leaked(transport)).toEqual(['s2']);
    view.unmount();
    expect(leaked(transport)).toEqual([]);
  });

  it('sends one note_append for a double click', async () => {
    const { user, onDone, transport } = setup(request('replace', 1));
    await opened(transport);
    const append = screen.getByRole('button', { name: 'Append' });
    await user.dblClick(append);
    await user.keyboard('{Control>}{Enter}{/Control}');
    await waitFor(() => {
      expect(onDone).toHaveBeenCalledTimes(1);
    });
    expect(transport.appends()).toHaveLength(1);
  });

  it('keeps the checksum of the path shown, not of a lookup that answered late', async () => {
    let answerA: (r: ReadResult) => void = () => undefined;
    const A = `sha256:${'a'.repeat(64)}`;
    const B = `sha256:${'b'.repeat(64)}`;
    const read = (note: string): ReadResult => ({
      ...NOTE_READ,
      loc: { vault: VAULT, note, checksum: note.endsWith('a.md') ? A : B },
    });
    const transport = fakeTransport();
    transport.read = (args, session) => {
      transport.calls.push({ op: 'read', session, args });
      if (args.note === 'notes/a.md') {
        return new Promise((resolve) => {
          answerA = resolve;
        });
      }
      return Promise.resolve(read(args.note ?? NOTE));
    };
    const { user, onDone } = setup(request('new'), { transport });
    await opened(transport);
    const note = screen.getByLabelText('Note');
    await user.clear(note);
    await user.type(note, 'notes/a.md');
    await waitFor(() => {
      expect(transport.calls.some((c) => c.op === 'read' && c.args.note === 'notes/a.md')).toBe(
        true,
      );
    });
    await user.clear(note);
    await user.type(note, 'notes/b.md');
    await screen.findByText('Refund window', { selector: 'span' });
    await act(async () => {
      answerA(read('notes/a.md'));
      await Promise.resolve();
    });
    await user.type(screen.getByLabelText('Category'), 'fact');
    await user.type(screen.getByLabelText('Text'), 'Refunds are logged');
    await user.click(screen.getByRole('radio', { name: 'Unsourced' }));
    await user.type(screen.getByLabelText('Where the owner stated it'), 'standup');
    await user.click(screen.getByRole('button', { name: 'Append' }));
    await waitFor(() => {
      expect(onDone).toHaveBeenCalled();
    });
    expect(transport.appends()[0]?.args).toMatchObject({
      note: 'notes/b.md',
      expected_checksum: B,
    });
  });
});

describe('write errors', () => {
  it('on stale_checksum reloads the note, keeps the draft, and asks to submit again', async () => {
    let checksum = CHECKSUM;
    const appended: NoteAppendArgs[] = [];
    const transport = fakeTransport({
      read: () => ({ ...NOTE_READ, loc: { vault: VAULT, note: NOTE, checksum } }),
      append: (args) => {
        appended.push(args);
        if (appended.length === 1) {
          checksum = NEW_CHECKSUM;
          return new ApiError(409, 'stale_checksum', 'the note changed', {
            error: { code: 'stale_checksum', message: 'the note changed', checksum: NEW_CHECKSUM },
          });
        }
        return {
          vault: VAULT,
          note: NOTE,
          checksum: `sha256:${'7'.repeat(64)}`,
          write_id: 'w2',
          author: LINES[0]?.author ?? ({} as never),
          written: [{ line: 13, line_id: 'abcabcabcabc' }],
        };
      },
    });
    const { user, onDone } = setup(request('replace', 1), { transport });
    const dialog = await screen.findByRole('dialog');
    await opened(transport);
    const text = within(dialog).getByLabelText('Text');
    await user.type(text, ' and the ledger');
    const draft = (text as HTMLTextAreaElement).value;
    await user.click(within(dialog).getByRole('button', { name: 'Append' }));

    const alert = await within(dialog).findByRole('alert');
    expect(alert).toHaveTextContent('The note changed since it was read');
    await waitFor(() => {
      expect(alert).toHaveFocus();
    });
    expect(text).toHaveValue(draft);
    expect(onDone).not.toHaveBeenCalled();
    // A new write session read the note again; the refused write had left the first open.
    await waitFor(() => {
      expect(transport.calls.map((c) => `${c.op}:${c.session}`)).toEqual([
        'open:s1',
        'read:s1',
        'append:s1',
        'close:s1',
        'open:s2',
        'read:s2',
      ]);
    });

    await user.click(within(dialog).getByRole('button', { name: 'Append' }));
    await waitFor(() => {
      expect(onDone).toHaveBeenCalled();
    });
    expect(appended[1]?.expected_checksum).toBe(NEW_CHECKSUM);
    expect(transport.appends()[1]?.session).toBe('s2');
    expectHumanWrites(transport);
  });

  it('on stale_checksum shows what changed in the note beside the draft, over every page of it', async () => {
    let raced = false;
    const line = '- [fact] Refunds are logged #stated (by:bob@5e6f7a8b 2026-12-18) (2026-12-18)';
    const transport = fakeTransport({
      read: (args) => {
        const checksum = raced ? NEW_CHECKSUM : CHECKSUM;
        const end = raced ? 402 : 401;
        const loc = { vault: VAULT, note: NOTE, checksum };
        return args.lines
          ? {
              loc: { ...loc, lines: [401, end] },
              text: raced ? `- [note] Tail\n${line}\n` : '- [note] Tail\n',
              truncated: false,
            }
          : {
              loc: { ...loc, lines: [1, 400] },
              text: LONG_TEXT,
              truncated: true,
              next: [401, end],
            };
      },
      append: () => {
        raced = true;
        return new ApiError(409, 'stale_checksum', 'the note changed');
      },
    });
    const { user } = setup(request('replace', 1), { transport });
    await opened(transport);
    await user.click(screen.getByRole('button', { name: 'Append' }));
    const comparison = await screen.findByRole('region', { name: 'What changed' });
    const added = within(comparison).getByRole('list', { name: 'Added to the note' });
    expect(within(added).getAllByRole('listitem')).toHaveLength(1);
    expect(added).toHaveTextContent('Refunds are logged');
    expect(added).toHaveTextContent('bob');
  });

  it('sends nothing for a line that is gone', async () => {
    const req = request('replace', 1);
    const without = NOTE_READ.text.replace(req.raw ?? '', '- [note] Another line');
    let edited = false;
    const transport = fakeTransport({
      read: () =>
        edited
          ? {
              loc: { vault: VAULT, note: NOTE, checksum: NEW_CHECKSUM },
              text: without,
              truncated: false,
            }
          : NOTE_READ,
      append: () => {
        edited = true;
        return new ApiError(409, 'stale_checksum', 'the note changed');
      },
    });
    const { user, onDone } = setup(req, { transport });
    await opened(transport);
    const append = screen.getByRole('button', { name: 'Append' });
    await user.click(append);
    await screen.findByRole('region', { name: 'What changed' });
    expect(screen.getByRole('alert')).toHaveTextContent('not in its note any more');
    expect(append).toHaveAccessibleDescription(/not in its note any more/);
    await user.click(append);
    await user.keyboard('{Control>}{Enter}{/Control}');
    expect(transport.appends()).toHaveLength(1);
    expect(onDone).not.toHaveBeenCalled();
  });

  it.each(['replace', 'endorse'] as const)(
    'sends nothing to %s a line nobody can find again, as its words are not known',
    async (kind) => {
      const req = { ...request(kind, 1), raw: undefined };
      const loc = { vault: VAULT, note: NOTE, checksum: NEW_CHECKSUM };
      const transport = fakeTransport({ read: () => ({ ...NOTE_READ, loc }) });
      const { user } = setup(req, { transport });
      await opened(transport);
      const append = screen.getByRole('button', { name: 'Append' });
      expect(append).toHaveAccessibleDescription(/not in its note any more/);
      await user.click(append);
      expect(transport.appends()).toEqual([]);
    },
  );

  it.each(['replace', 'endorse'] as const)(
    'points at the line to %s by the title the note has now',
    async (kind) => {
      const renamed = NOTE_READ.text.replaceAll('Refund window', 'Refunds');
      const req = { ...request(kind, 1) };
      const line = req.raw ?? '';
      const loc = { vault: VAULT, note: NOTE, checksum: NEW_CHECKSUM };
      const text = renamed.includes(line) ? renamed : `${renamed}${line}\n`;
      const transport = fakeTransport({ read: () => ({ loc, text, truncated: false }) });
      const { user, onDone } = setup(req, { transport });
      await opened(transport);
      const field = screen.getByLabelText('Text');
      await waitFor(() => {
        expect((field as HTMLTextAreaElement).value).toContain('[[Refunds#^');
      });
      if (kind === 'endorse') {
        await user.click(screen.getByRole('radio', { name: 'Unsourced' }));
        await user.type(screen.getByLabelText('Where the owner stated it'), 'standup');
      }
      await user.click(screen.getByRole('button', { name: 'Append' }));
      await waitFor(() => {
        expect(onDone).toHaveBeenCalled();
      });
      const sent = transport.appends()[0]?.args.observations?.[0]?.text;
      expect(sent).toContain('[[Refunds#^');
      expect(sent).not.toContain('[[Refund window#^');
    },
  );

  it('holds Append back while a long note is read, and when it cannot be read whole', async () => {
    let parts: Array<(part: ReadResult | Error) => void> = [];
    const transport = fakeTransport();
    const read = transport.read.bind(transport);
    const loc = { vault: VAULT, note: NOTE, checksum: CHECKSUM };
    transport.read = async (args, session) => {
      await read(args, session);
      if (!args.lines) {
        return {
          loc: { ...loc, lines: [1, 400] },
          text: LONG_TEXT,
          truncated: true,
          next: [401, 450],
        };
      }
      return new Promise((resolve, reject) => {
        parts.push((part) => {
          if (part instanceof Error) reject(part);
          else resolve(part);
        });
      });
    };
    const { user, onDone } = setup(request('replace', 1), { transport });
    const append = await screen.findByRole('button', { name: 'Append' });
    await waitFor(() => {
      expect(append).toHaveAccessibleDescription('Reading the whole note first: 400 of 450 lines…');
    });
    const text = screen.getByLabelText('Text');
    await user.type(text, ' and the ledger');
    const draft = (text as HTMLTextAreaElement).value;
    await user.keyboard('{Control>}{Enter}{/Control}');
    await user.click(append);
    act(() => {
      for (const answer of parts) answer(new ApiError(503, 'refused', 'busy'));
      parts = [];
    });
    const again = await screen.findByRole('button', { name: 'Try again' });
    expect(append).toHaveAccessibleDescription(/until the whole note was read/);
    await user.click(append);
    expect(transport.appends()).toEqual([]);
    await user.click(again);
    expect(text).toHaveFocus();
    await waitFor(() => {
      expect(parts).toHaveLength(1);
    });
    act(() => {
      for (const answer of parts) {
        answer({
          loc: { ...loc, lines: [401, 450] },
          text: 'words\n'.repeat(50),
          truncated: false,
        });
      }
    });
    await waitFor(() => {
      expect(append).not.toHaveAttribute('aria-disabled');
    });
    expect(text).toHaveValue(draft);
    await user.click(append);
    await waitFor(() => {
      expect(onDone).toHaveBeenCalled();
    });
  });

  it('does not close on Cancel or Escape once the line was sent', async () => {
    let finish: (value: AppendResult) => void = () => undefined;
    const transport = fakeTransport({ read: () => NOTE_READ });
    transport.append = () =>
      new Promise<AppendResult>((resolve) => {
        finish = resolve;
      });
    const { user, onDone, onCancel } = setup(request('replace', 1), { transport });
    await opened(transport);
    await user.click(screen.getByRole('button', { name: 'Append' }));
    await screen.findByRole('button', { name: 'Appending' });
    await user.keyboard('{Escape}');
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled();
    expect(onCancel).not.toHaveBeenCalled();
    finish(appendResult({ note: NOTE }));
    await waitFor(() => {
      expect(onDone).toHaveBeenCalled();
    });
  });

  it('sends nothing when cancelled while the note is read again before a late write', async () => {
    const now = vi.spyOn(Date, 'now');
    now.mockReturnValue(1_000_000);
    let answer: (read: ReadResult) => void = () => undefined;
    const transport = fakeTransport({ read: () => NOTE_READ });
    const { user, onCancel } = setup(request('replace', 1), { transport });
    await opened(transport);
    transport.read = () =>
      new Promise((resolve) => {
        answer = resolve;
      });
    now.mockReturnValue(1_000_000 + SESSION_REFRESH_MS + 1);
    await user.click(screen.getByRole('button', { name: 'Append' }));
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(onCancel).toHaveBeenCalledTimes(1);
    await act(async () => {
      answer(NOTE_READ);
      await Promise.resolve();
    });
    expect(transport.appends()).toEqual([]);
    now.mockRestore();
  });

  it('shows an invalid_line reason next to the field it names', async () => {
    const transport = fakeTransport({
      read: () => NOTE_READ,
      append: () =>
        new ApiError(422, 'invalid_line', 'A line failed validation', {
          error: {
            code: 'invalid_line',
            message: 'A line failed validation',
            index: 0,
            reason: 'source "Pricing review 2026-11-28" does not name a note under sources/',
          },
        }),
    });
    const { user } = setup(request('replace', 0), { transport });
    const dialog = await screen.findByRole('dialog');
    await opened(transport);
    await user.click(within(dialog).getByRole('checkbox', { name: /Pricing review/ }));
    await user.click(within(dialog).getByRole('button', { name: 'Append' }));
    const alert = await within(dialog).findByRole('alert');
    expect(alert).toHaveTextContent('The server refused the line.');
    expect(
      within(alert).getByRole('link', { name: /does not name a note under sources/ }),
    ).toHaveAttribute('href', expect.stringMatching(/-sources$/));
    expect(within(dialog).getAllByText(/does not name a note under sources/)).toHaveLength(2);
  });

  it('says the vault cannot be written on refused, and keeps the draft', async () => {
    const transport = fakeTransport({
      read: () => NOTE_READ,
      append: () => new ApiError(403, 'refused', 'person:ada may not write team/platform'),
    });
    const { user, onDone } = setup(request('replace', 1), { transport });
    await opened(transport);
    await user.click(screen.getByRole('button', { name: 'Append' }));
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(`You cannot write to ${VAULT}.`);
    expect(alert).toHaveTextContent('person:ada may not write team/platform');
    expect(alert).toHaveTextContent('refused');
    expect(onDone).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Append' })).toBeEnabled();
  });

  it('shows Appending while the write is on its way', async () => {
    let finish: (value: AppendResult) => void = () => undefined;
    const transport = fakeTransport({ read: () => NOTE_READ });
    transport.append = (args, session) => {
      transport.calls.push({ op: 'append', session, args });
      return new Promise<AppendResult>((resolve) => {
        finish = resolve;
      });
    };
    const { user, onDone } = setup(request('replace', 1), { transport });
    await opened(transport);
    await user.click(screen.getByRole('button', { name: 'Append' }));
    const busy = await screen.findByRole('button', { name: 'Appending' });
    expect(busy).toBeDisabled();
    finish({
      vault: VAULT,
      note: NOTE,
      checksum: NEW_CHECKSUM,
      write_id: 'w',
      author: LINES[0]?.author ?? ({} as never),
      written: [{ line: 13, line_id: 'abcabcabcabc' }],
    });
    await waitFor(() => {
      expect(onDone).toHaveBeenCalled();
    });
  });

  it('says so when the note cannot be read again after stale_checksum', async () => {
    let reads = 0;
    const transport = fakeTransport({
      read: () => {
        reads += 1;
        return reads === 1
          ? NOTE_READ
          : new ApiError(404, 'not_found', 'no note decisions/refund-window.md');
      },
      append: () => new ApiError(409, 'stale_checksum', 'the note changed'),
    });
    const { user } = setup(request('replace', 1), { transport });
    await opened(transport);
    await user.click(screen.getByRole('button', { name: 'Append' }));
    await screen.findByRole('button', { name: 'Try again' });
    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent('so nothing was written');
    expect(alert).toHaveTextContent('is gone, or was never readable');
    expect(alert).not.toHaveTextContent('It has been read again');
    const append = screen.getByRole('button', { name: 'Append' });
    expect(append).toHaveAttribute('aria-disabled', 'true');
    await user.click(append);
    expect(transport.appends()).toHaveLength(1);
    // The server ends a session with a write, not with a refusal: both are ended here.
    expect(leaked(transport)).toEqual([]);
  });
});
