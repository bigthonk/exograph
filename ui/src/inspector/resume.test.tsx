import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { expect, it, vi } from 'vitest';

import { ROUTES } from '../app/router';
import '../test/views';
import type { Link, NoteLoc, ReadResult, Validity } from '../api/generated';
import { SessionProvider } from '../app/session';
import { buildNote } from '../provenance';
import {
  ADA,
  CURSOR,
  NOTE,
  NOTE_READ,
  VAULT,
  noteLoc,
  obsLine,
  scriptedClient,
  withSession,
} from '../provenance/testing';
import { SESSION } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';
import { bytes, complete, handoff } from './resume-draft';
import { Resume } from './Resume';

function inspect(
  read: ReadResult,
  recheck: () => unknown = () => read,
  related: Parameters<typeof scriptedClient>[0] = () => ({ more: false, edges: [] }),
) {
  let first = true;
  const client = scriptedClient((tool, args) => {
    if (tool === 'links' || args.note !== NOTE) return related(tool, args);
    if (!first) return recheck();
    first = false;
    return read;
  });
  client.session = () => Promise.resolve({ ...SESSION, vaults: { read: [VAULT], write: [] } });
  const router = createMemoryRouter(ROUTES, {
    initialEntries: [`/inspect?vault=${VAULT}&note=${NOTE}&as_of=2026-12-10`],
  });
  render(
    <ThemeProvider>
      <SessionProvider client={client}>
        <RouterProvider router={router} />
      </SessionProvider>
    </ThemeProvider>,
  );
  return client;
}

it('lets a read-only client edit and copy just the displayed handoff', async () => {
  const user = userEvent.setup();
  const client = inspect(NOTE_READ);
  await screen.findByRole('listbox');
  await user.click(screen.getByRole('button', { name: 'Resume' }));
  const editor = screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Handoff Markdown' });
  expect(editor.value).toContain('45 days');
  expect(editor.value).not.toContain('30 days');
  expect(editor.value).toContain('a1b2c3d4e5f6');
  const edited = editor.value + '✍️';
  fireEvent.change(editor, { target: { value: edited } });
  const toggle = screen.getByRole('button', { name: 'Resume' });
  await user.click(toggle);
  await user.click(toggle);
  expect(
    screen.getByText(new RegExp(`${new TextEncoder().encode(edited).length} / 4096 bytes`)),
  ).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Copy Markdown' }));
  expect(await navigator.clipboard.readText()).toBe(edited);
  expect(document.querySelector('[aria-keyshortcuts="Shift+?"]')).toBeVisible();
  await user.type(editor, 'jkcsen');
  expect(editor.value).toContain('jkcsen');
  const limit = screen.getByLabelText('Budget in bytes');
  fireEvent.change(limit, { target: { value: '-1' } });
  expect(screen.getByRole('button', { name: 'Copy Markdown' })).toBeDisabled();
  fireEvent.change(limit, { target: { value: '4096' } });
  vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValueOnce(new Error('Denied'));
  await user.click(screen.getByRole('button', { name: 'Copy Markdown' }));
  expect(await screen.findByText(/Clipboard unavailable/)).toBeVisible();
  const request = { tool: 'read', args: { vault: VAULT, note: NOTE, verbosity: 'detailed' } };
  expect(client.calls.filter(({ tool }) => tool === 'read')).toEqual([request, request, request]);
  const ids = ['a1b2c3d4e5f6', '7eb7bae91f7a', '0f1e2d3c4b5a'];
  expect(
    client.calls
      .filter(({ tool }) => tool === 'links')
      .map(({ args }) => args.line_id)
      .sort(),
  ).toEqual([...ids, ...ids].sort());
  fireEvent.change(screen.getByLabelText('As of date'), { target: { value: '2026-11-10' } });
  await user.click(await screen.findByRole('button', { name: 'Resume' }));
  const past = screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Handoff Markdown' });
  expect(past.value).toContain('30 days');
  expect(past.value).not.toMatch(/45 days|✍/);
});

const note = buildNote([NOTE_READ]);
if (!note) throw new Error('Missing fixture note');

const copy = () => screen.getByRole('button', { name: 'Copy Markdown' });
const confirm = () => screen.getByRole('button', { name: 'Confirm copy' });

function repeated(writes = ['first', 'second'], checksum = 'original'): ReadResult {
  return {
    loc: { vault: VAULT, note: NOTE, checksum },
    text: writes.map(() => '- [decision] Friday #stated').join('\n'),
    truncated: false,
    lines: writes.map((write_id, index) =>
      obsLine({
        loc: { ...noteLoc(index + 1, 'a'), checksum },
        category: 'decision',
        valid: { from: '2026-01-01' },
        author: write_id === 'first' ? ADA : CURSOR,
        write_id,
      }),
    ),
  };
}

it('keeps the second identical observation through preview, shared correction and copy', async () => {
  const user = userEvent.setup();
  await navigator.clipboard.writeText('untouched');
  let corrected = false;
  const read = repeated();
  inspect(
    read,
    () => read,
    (tool, args) => {
      if (tool === 'read') return correction(change, 'a', 'Saturday', { from: '2026-12-09' });
      return {
        more: false,
        edges: corrected && args.line_id === 'a' ? [incoming(change, original)] : [],
      };
    },
  );
  await user.click(await screen.findByRole('button', { name: 'Resume' }));
  const picker = screen.getByRole('combobox', { name: 'Repeated observation' });
  await user.selectOptions(picker, screen.getByRole('option', { name: /L2.*cursor-ada.*Friday/ }));
  const editor = screen.getByLabelText<HTMLTextAreaElement>('Handoff Markdown');
  const preview = editor.value;
  expect(preview).toMatch(/Friday.*\n.*L2 #\^a.*cursor-ada/);
  expect(preview).not.toContain('L1 #^a');
  expect(preview).toContain('1 not selected');
  const budget = screen.getByLabelText('Budget in bytes');
  fireEvent.change(budget, { target: { value: String(bytes(preview) - 1) } });
  expect(copy()).toBeDisabled();
  expect(screen.getByText(/1 over budget/)).toBeVisible();
  fireEvent.change(budget, { target: { value: String(bytes(preview)) } });
  await user.click(copy());
  expect(await navigator.clipboard.readText()).toBe(preview);

  await navigator.clipboard.writeText('untouched');
  corrected = true;
  await user.click(copy());
  expect(screen.getByRole('alert')).toHaveTextContent(/L2 #\^a.*Saturday/);
  expect(await navigator.clipboard.readText()).toBe('untouched');
  await user.click(confirm());
  expect(await navigator.clipboard.readText()).toBe(preview);
});

it.each([
  { writes: ['first'] },
  { writes: ['first', 'new'] },
  { writes: ['second', 'first'] },
  { writes: ['second', 'second'] },
])(
  'requires reselection if the selected second write disappears or changes ($writes)',
  async ({ writes }) => {
    const user = userEvent.setup();
    await navigator.clipboard.writeText('untouched');
    let current = repeated();
    inspect(current, () => current);
    await user.click(await screen.findByRole('button', { name: 'Resume' }));
    await user.selectOptions(screen.getByLabelText('Repeated observation'), '2');
    const editor = screen.getByLabelText('Handoff Markdown');
    fireEvent.change(editor, { target: { value: 'Keep my edit' } });
    current = repeated(['first', 'second'], 'footer');
    await user.click(copy());
    await screen.findByRole('button', { name: 'Confirm copy' });
    current = repeated(writes, 'changed');
    await user.click(confirm());
    expect(screen.getByText(/select again/i)).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Confirm copy' })).toBeNull();
    expect(editor).toHaveValue('Keep my edit');
    expect(await navigator.clipboard.readText()).toBe('untouched');
  },
);

it('never confirms the surviving twin when both copies were in the original draft', async () => {
  const user = userEvent.setup();
  await navigator.clipboard.writeText('untouched');
  inspect(repeated(), () => repeated(['first'], 'changed'));
  await user.click(await screen.findByRole('button', { name: 'Resume' }));
  await user.click(copy());
  expect(screen.queryByRole('button', { name: 'Confirm copy' })).toBeNull();
  expect(screen.getByText(/select again/i)).toBeVisible();
  expect(await navigator.clipboard.readText()).toBe('untouched');
});

it('requires a fresh selection when the inferred twin is deleted before copy', async () => {
  const user = userEvent.setup();
  await navigator.clipboard.writeText('untouched');
  const read = repeated();
  const first = read.lines?.[0];
  if (!first) throw new Error('Missing decision');
  const second = obsLine({
    ...first,
    loc: { ...noteLoc(2, 'b'), checksum: 'original' },
    provenance: 'inferred',
    write_id: 'second',
  });
  let current: ReadResult = {
    ...read,
    text: '- [decision] Friday #stated\n- [decision] Friday #inferred',
    lines: [first, second],
  };
  inspect(current, () => current);
  await user.click(await screen.findByRole('button', { name: 'Resume' }));
  await user.selectOptions(screen.getByLabelText('Repeated observation'), '2');
  const preview = screen.getByLabelText<HTMLTextAreaElement>('Handoff Markdown').value;
  expect(preview).toMatch(/Unconfirmed.*inferred.*Friday.*\n.*L2 #\^b/);
  expect(preview).not.toContain('L1 #^a');
  await user.click(copy());
  expect(await navigator.clipboard.readText()).toBe(preview);

  current = repeated(['first'], 'changed');
  await navigator.clipboard.writeText('untouched');
  await user.click(copy());
  expect(screen.getByText(/select again/i)).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Confirm copy' })).toBeNull();
  expect(await navigator.clipboard.readText()).toBe('untouched');
});

it('filters the choices without substituting another line or promoting a disputed decision', async () => {
  const user = userEvent.setup();
  const project = repeated();
  const objection = obsLine({
    loc: { ...noteLoc(3, 'c'), checksum: 'original' },
    category: 'contradiction',
    valid: { from: '2026-01-01' },
    pointers: [{ type: 'contradicts', target: NOTE, line_id: 'a', resolved: true }],
  });
  inspect({
    ...project,
    text: project.text + '\n- [contradiction] Venue closed #stated',
    lines: [...(project.lines ?? []), objection],
  });
  await user.click(await screen.findByRole('button', { name: 'Resume' }));
  const filter = screen.getByLabelText('Limit to text (optional)');
  fireEvent.change(filter, { target: { value: 'closed' } });
  expect(screen.queryByLabelText('Repeated observation')).toBeNull();
  fireEvent.change(filter, { target: { value: 'Friday' } });
  await user.selectOptions(screen.getByLabelText('Repeated observation'), '2');
  fireEvent.change(filter, { target: { value: 'closed' } });
  expect(screen.getByLabelText('Repeated observation')).toHaveDisplayValue(/L2.*outside/i);
  expect(copy()).toBeDisabled();
  fireEvent.change(filter, { target: { value: '' } });
  await user.click(copy());
  const text = await navigator.clipboard.readText();
  expect(text).toMatch(/Disputed.*Friday.*\n.*L2 #\^a/);
  expect(text).not.toMatch(/Venue closed|L1 #\^a/);
});

it('keeps the explicit end of an objection when narrowing to one occurrence', async () => {
  const user = userEvent.setup();
  const project = repeated();
  const loc = (n: number, id: string) => ({ ...noteLoc(n, id), checksum: 'original' });
  const read = {
    ...project,
    text: [
      project.text,
      '- [contradiction] @effective[2026-01-01,2026-02-01) Closed #stated',
      '- [supersedes] Maybe open #hunch',
    ].join('\n'),
    lines: [
      ...(project.lines ?? []),
      obsLine({
        loc: loc(3, 'c'),
        category: 'contradiction',
        valid: { from: '2026-01-01', to: '2026-02-01' },
        superseded_by: [loc(4, 'd')],
        pointers: [{ type: 'contradicts', target: NOTE, line_id: 'a', resolved: true }],
      }),
      obsLine({
        loc: loc(4, 'd'),
        category: 'supersedes',
        valid: { from: '2026-02-01' },
        provenance: 'hunch',
        pointers: [{ type: 'supersedes', target: NOTE, line_id: 'c', resolved: true }],
      }),
    ],
  };
  inspect(read);
  await user.click(await screen.findByRole('button', { name: 'Resume' }));
  await user.selectOptions(screen.getByLabelText('Repeated observation'), '2');
  await user.click(copy());
  const text = await navigator.clipboard.readText();
  expect(text).toMatch(/Decision.*Friday.*\n.*L2 #\^a/);
  expect(text).not.toMatch(/Disputed|Closed|Maybe open/);
});

it('keeps decision links when choosing between repeated questions with distinct ids', async () => {
  const user = userEvent.setup();
  const valid = { from: '2026-01-01' };
  const project: ReadResult = {
    ...NOTE_READ,
    text: [
      '- [question] Which day? #stated',
      '- [question] Which day? #inferred',
      '- [decision] Friday [[refund-window#^a]] #stated',
    ].join('\n'),
    lines: [
      obsLine({ loc: noteLoc(1, 'a'), category: 'question', valid }),
      obsLine({ loc: noteLoc(2, 'b'), category: 'question', provenance: 'inferred', valid }),
      obsLine({ loc: noteLoc(3, 'c'), category: 'decision', valid }),
    ],
  };
  const client = inspect(project);
  await user.click(await screen.findByRole('button', { name: 'Resume' }));
  await user.selectOptions(screen.getByLabelText('Repeated observation'), '1');
  await user.click(copy());
  const text = await navigator.clipboard.readText();
  expect(text).toMatch(/Question cited by a decision.*Which day.*\n.*L1 #\^a/);
  expect(text).not.toMatch(/Friday|L2 #\^b/);
  expect(
    client.calls.filter(({ tool }) => tool === 'links').map(({ args }) => args.line_id),
  ).toEqual(['a']);
});

function decision(replacement?: string): ReadResult {
  const checksum = replacement ?? 'original';
  const loc = (n: number, id: string) => ({ ...noteLoc(n, id), checksum });
  const valid = { from: '2026-01-01' };
  return {
    loc: { vault: VAULT, note: NOTE, checksum },
    text: [
      '- [decision] Friday #stated',
      '- [next] Call Ada #stated',
      ...(replacement ? [`- [supersedes] ${replacement} [[Launch#^a]] #stated`] : []),
    ].join('\n'),
    truncated: false,
    lines: [
      obsLine({
        loc: loc(1, 'a'),
        category: 'decision',
        valid,
        ...(replacement && { superseded_by: [loc(3, 'c')] }),
      }),
      obsLine({ loc: loc(2, 'b'), category: 'next', valid }),
      ...(replacement
        ? [
            obsLine({
              loc: loc(3, 'c'),
              category: 'supersedes',
              valid,
              pointers: [
                { type: 'supersedes' as const, target: 'Launch', line_id: 'a', resolved: true },
              ],
            }),
          ]
        : []),
    ],
  };
}

it('rechecks a correction from another session on every confirmation and keeps the exact edit', async () => {
  const user = userEvent.setup();
  await navigator.clipboard.writeText('untouched');
  let current = decision();
  inspect(
    current,
    () => current,
    (_, args) => {
      const line = current.lines?.find(({ loc }) => loc.line_id === args.line_id);
      return { more: false, edges: line?.superseded_by?.map((by) => incoming(by, line.loc)) ?? [] };
    },
  );
  await user.click(await screen.findByRole('button', { name: 'Resume' }));
  const editor = screen.getByLabelText<HTMLTextAreaElement>('Handoff Markdown');
  const edited = editor.value + '🌳';
  fireEvent.change(editor, { target: { value: edited } });
  const budget = screen.getByLabelText('Budget in bytes');
  fireEvent.change(budget, { target: { value: String(bytes(edited)) } });
  current = decision('Saturday');
  await user.click(copy());
  expect(await navigator.clipboard.readText()).toBe('untouched');
  const warning = await screen.findByRole('alert');
  expect(warning).toHaveTextContent(/L1 #\^a.*Friday.*L3 #\^c.*Saturday/);
  expect(warning).not.toHaveTextContent(/Call Ada|#\^b/);
  expect(editor).toHaveValue(edited);
  current = decision('Sunday');
  await user.click(confirm());
  expect(warning).toHaveTextContent('Sunday');
  expect(await navigator.clipboard.readText()).toBe('untouched');
  fireEvent.change(budget, { target: { value: String(bytes(edited) - 1) } });
  expect(copy()).toBeDisabled();
  fireEvent.change(budget, { target: { value: String(bytes(edited)) } });
  await user.click(copy());
  expect(await navigator.clipboard.readText()).toBe('untouched');
  await user.click(confirm());
  expect(await navigator.clipboard.readText()).toBe(edited);
});

it('requires confirmation for a new note revision even when no cited statement changed', async () => {
  const user = userEvent.setup();
  await navigator.clipboard.writeText('untouched');
  const original = decision();
  const checksum = 'new-footer';
  inspect(original, () => ({
    ...original,
    loc: { vault: VAULT, note: NOTE, checksum },
    text: original.text + '\nFooter',
    lines: original.lines?.map((line) => ({ ...line, loc: { ...line.loc, checksum } })),
  }));
  await user.click(await screen.findByRole('button', { name: 'Resume' }));
  const text = screen.getByLabelText<HTMLTextAreaElement>('Handoff Markdown').value;
  await user.click(copy());
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'No changes found in the cited statements.',
  );
  expect(await navigator.clipboard.readText()).toBe('untouched');
  await user.click(confirm());
  expect(await navigator.clipboard.readText()).toBe(text);
});

it('keeps the clipboard and draft intact offline or on a partial or foreign read, then retries', async () => {
  const user = userEvent.setup();
  await navigator.clipboard.writeText('untouched');
  let answer: unknown;
  inspect(NOTE_READ, () => answer);
  await user.click(await screen.findByRole('button', { name: 'Resume' }));
  const editor = screen.getByLabelText<HTMLTextAreaElement>('Handoff Markdown');
  const text = editor.value;
  for (answer of [
    new Error('offline'),
    { ...NOTE_READ, truncated: true },
    { ...NOTE_READ, cut: true },
    { loc: { vault: VAULT, note: NOTE, checksum: 'new' }, text: NOTE_READ.text, truncated: false },
    { ...NOTE_READ, loc: noteLoc(1, 'a', 'other') },
    { ...NOTE_READ, lines: [] },
  ]) {
    await user.click(copy());
    expect(await screen.findByText(/Could not verify/)).toBeVisible();
    expect(editor).toHaveValue(text);
    expect(await navigator.clipboard.readText()).toBe('untouched');
  }
  answer = NOTE_READ;
  await user.click(copy());
  expect(await navigator.clipboard.readText()).toBe(text);
});

it('checks every span and never follows an outside location missing from links', async () => {
  const user = userEvent.setup();
  await navigator.clipboard.writeText('untouched');
  const original = decision();
  const start = { vault: VAULT, note: NOTE, checksum: 'original' };
  const pages: ReadResult[] = [
    {
      loc: { ...start, lines: [1, 1] },
      text: '- [decision] Friday #stated',
      lines: [
        obsLine({
          loc: { ...start, lines: [1, 1], line_id: 'a' },
          category: 'decision',
          valid: { from: '2026-01-01' },
          superseded_by: [noteLoc(8, 'x', VAULT, 'outside.md')],
        }),
      ],
      truncated: true,
      next: [2, 2],
    },
    {
      loc: { ...start, lines: [2, 2] },
      text: '- [next] Call Ada #stated',
      lines: original.lines?.slice(1) ?? [],
      truncated: false,
    },
  ];
  const answers = [
    ...pages,
    { ...pages[0], lines: original.lines?.slice(0, 1) },
    pages[1],
    pages[0],
    { ...pages[1], loc: { ...start, checksum: 'mixed', lines: [2, 2] } },
  ];
  const client = inspect(original, () => answers.shift());
  await user.click(await screen.findByRole('button', { name: 'Resume' }));
  await user.click(copy());
  expect(await screen.findByText(/Could not verify/)).toBeVisible();
  expect(screen.queryByText(/outside.md/)).toBeNull();
  expect(await navigator.clipboard.readText()).toBe('untouched');
  expect(client.calls.every(({ args }) => args.note === NOTE)).toBe(true);
  expect(client.calls[2]).toEqual({
    tool: 'read',
    args: { vault: VAULT, note: NOTE, lines: [2, 2], verbosity: 'detailed' },
  });
  await user.click(copy());
  expect(await navigator.clipboard.readText()).toContain('Friday');
  await navigator.clipboard.writeText('untouched');
  await user.click(copy());
  expect(await screen.findByText(/Could not verify/)).toBeVisible();
  expect(await navigator.clipboard.readText()).toBe('untouched');
});

it('flags changed anchor evidence separately from an existing outside replacement', async () => {
  const user = userEvent.setup();
  await navigator.clipboard.writeText('untouched');
  const reading = (drift: 'none' | 'changed'): ReadResult => ({
    ...NOTE_READ,
    lines: (NOTE_READ.lines ?? []).map((line) =>
      line.anchors.length
        ? {
            ...line,
            anchors: line.anchors.map((pin) => ({ ...pin, drift })),
            superseded_by: [noteLoc(1, 'x', VAULT, 'outside.md')],
          }
        : line,
    ),
  });
  const anchor = noteLoc(9, '7eb7bae91f7a');
  const outside = noteLoc(1, 'x', VAULT, 'outside.md');
  inspect(
    reading('none'),
    () => reading('changed'),
    (tool, args) =>
      tool === 'links'
        ? { more: false, edges: args.line_id === anchor.line_id ? [incoming(outside, anchor)] : [] }
        : correction(outside, '7eb7bae91f7a', 'Check policy', { from: '2026-12-11' }),
  );
  await user.click(await screen.findByRole('button', { name: 'Resume' }));
  await user.click(copy());
  const warning = await screen.findByRole('alert');
  expect(warning).toHaveTextContent(/L9 #\^7eb7bae91f7a.*Code anchor evidence changed/);
  expect(warning).toHaveTextContent(/outside.md.*Check policy/);
  expect(warning).not.toHaveTextContent(/Replacement evidence/);
  expect(await navigator.clipboard.readText()).toBe('untouched');
});

it.each(['switch', 'server access loss', 'reader revoked', 'edit', 'fold'])(
  'drops a late read after %s',
  async (change) => {
    const user = userEvent.setup();
    await navigator.clipboard.writeText('untouched');
    let finish!: (read: ReadResult) => void;
    const pending = new Promise<ReadResult>((resolve) => {
      finish = resolve;
    });
    const client = scriptedClient((tool) =>
      tool === 'links' ? { more: false, edges: [] } : pending,
    );
    let session: typeof SESSION = { ...SESSION, vaults: { read: [VAULT], write: [] } };
    client.session = () => Promise.resolve(session);
    const access = vi.spyOn(client, 'session');
    const read = vi.spyOn(client, 'call');
    const view = (project = note, ready = true) =>
      withSession(
        <Resume note={project} day="2026-12-01" historical={false} ready={ready} />,
        client,
        {
          session,
        },
      );
    const { rerender } = render(view());
    await user.click(screen.getByRole('button', { name: 'Resume' }));
    await user.click(copy());
    await waitFor(() => expect(client.calls).toHaveLength(1));
    expect(access).toHaveBeenCalledTimes(1);
    expect(access).toHaveBeenCalledBefore(read);
    const signal = read.mock.calls[0]?.[2]?.signal;
    expect(signal?.aborted).toBe(false);
    if (change === 'switch') rerender(view({ ...note, path: 'other.md' }));
    if (change === 'server access loss') session = SESSION;
    if (change === 'reader revoked') {
      rerender(view(note, false));
      rerender(view());
    }
    if (change === 'edit')
      fireEvent.change(screen.getByLabelText('Handoff Markdown'), { target: { value: 'edited' } });
    if (change === 'fold') await user.click(screen.getByRole('button', { name: 'Resume' }));
    await act(async () => {
      finish(NOTE_READ);
      await pending;
    });
    if (change === 'server access loss') {
      expect(await screen.findByText(/Could not verify/)).toBeVisible();
      expect(access).toHaveBeenCalledTimes(2);
    } else {
      expect(signal?.aborted).toBe(true);
      expect(screen.queryByText(/Checking this note/)).toBeNull();
      expect(access).toHaveBeenCalledTimes(1);
    }
    expect(await navigator.clipboard.readText()).toBe('untouched');
  },
);

it('does not offer a draft on an incomplete read', async () => {
  const user = userEvent.setup();
  inspect({ ...NOTE_READ, truncated: true });
  const button = await screen.findByRole('button', { name: 'Resume' });
  expect(button).toHaveAttribute('aria-disabled', 'true');
  await user.click(button);
  expect(screen.queryByLabelText('Handoff Markdown')).toBeNull();
});

it('preserves edits through a same-revision retry without showing them while unavailable', async () => {
  const user = userEvent.setup();
  const props = { note, day: '2026-12-01', historical: false };
  const client = scriptedClient(() => NOTE_READ);
  const { rerender } = render(withSession(<Resume {...props} ready />, client));
  await user.click(screen.getByRole('button', { name: 'Resume' }));
  fireEvent.change(screen.getByLabelText('Handoff Markdown'), { target: { value: 'edited' } });
  rerender(withSession(<Resume {...props} ready={false} />, client));
  expect(screen.getByRole('button', { name: 'Resume' })).toHaveAttribute('aria-expanded', 'false');
  expect(screen.queryByLabelText('Handoff Markdown')).toBeNull();
  rerender(withSession(<Resume {...props} ready />, client));
  expect(screen.getByLabelText('Handoff Markdown')).toHaveValue('edited');
});

it('keeps a filtered objection open across corrections and ignores project names in pointers', () => {
  const valid = { from: '2026-01-01' };
  const project = buildNote([
    {
      ...NOTE_READ,
      text: [
        '- [decision] Release on Friday #stated',
        '- [contradiction] The venue is closed #stated',
        '- [supersedes] Release on Saturday [[Release#^a]] #stated',
        '- [supersedes] Spruce budget [[Release#^z]] #stated',
        '- [supersedes] Release on Sunday with ``x`` [text](link) [[Release#^c]] #stated',
      ].join('\n'),
      lines: [
        obsLine({
          loc: noteLoc(1, 'a'),
          category: 'decision',
          valid,
          superseded_by: [noteLoc(3, 'c')],
        }),
        obsLine({
          loc: noteLoc(2, 'b'),
          category: 'contradiction',
          valid,
          pointers: [{ type: 'contradicts', target: NOTE, line_id: 'a', resolved: true }],
        }),
        obsLine({
          loc: noteLoc(3, 'c'),
          category: 'supersedes',
          valid,
          superseded_by: [noteLoc(5, 'e')],
          pointers: [{ type: 'supersedes', target: NOTE, line_id: 'a', resolved: true }],
        }),
        obsLine({ loc: noteLoc(4, 'd'), category: 'supersedes', valid }),
        obsLine({
          loc: noteLoc(5, 'e'),
          category: 'supersedes',
          valid,
          pointers: [{ type: 'supersedes', target: NOTE, line_id: 'c', resolved: true }],
        }),
      ],
    },
  ]);
  if (!project) throw new Error('Missing project');
  const { markdown } = handoff(project, '2026-03-01', 'release', 4096);
  expect(markdown).not.toMatch(/Spruce|Friday|Saturday|venue/);
  expect(markdown).toMatch(/Disputed.*Sunday/);
  expect(markdown).toContain('``` Release on Sunday with ``x`` [text](link) [[Release#^c]] ```');
  expect(markdown).toContain('Unresolved: 1');
});

it('distinguishes a decision record’s question from an open follow-up after correction', () => {
  const valid = { from: '2026-01-01' };
  const project = buildNote([
    {
      ...NOTE_READ,
      text: [
        '# Launch',
        '- [question] Which day? #stated',
        '- [question] Which venue? #stated',
        '- [decision] Thursday [[Launch#^a]] [[Other#^b]] #stated',
        '- [supersedes] Friday [[Launch#^c]] #stated',
      ].join('\n'),
      lines: [
        obsLine({ loc: noteLoc(2, 'a'), category: 'question', valid }),
        obsLine({ loc: noteLoc(3, 'b'), category: 'question', valid }),
        obsLine({
          loc: noteLoc(4, 'c'),
          category: 'decision',
          valid: { from: '2026-02-01', to: '2026-03-01' },
          superseded_by: [noteLoc(5, 'd')],
        }),
        obsLine({
          loc: noteLoc(5, 'd'),
          category: 'supersedes',
          valid: { from: '2026-03-01' },
          pointers: [{ type: 'supersedes', target: 'Launch', line_id: 'c', resolved: true }],
        }),
      ],
    },
  ]);
  if (!project) throw new Error('Missing project');
  expect(handoff(project, '2026-01-01', '', 4096).markdown).toMatch(/Open question.*day/);
  const { markdown } = handoff(project, '2026-03-01', '', 4096);
  expect(markdown).toMatch(/Question cited by a decision.*day/);
  expect(markdown).toMatch(/Open question.*venue/);
  expect(markdown).toContain('Unresolved: 2');
  expect(markdown).toContain('Friday');
  expect(markdown).not.toContain('Thursday');
});

it('retires a stated decision only once its correction starts in Now', () => {
  const before = handoff(note, '2026-11-27', '', 4096);
  expect(before.markdown).toContain('30 days');
  expect(before.markdown).not.toMatch(/45 days|Replacement unverified/);
  const after = handoff(note, '2026-11-28', '', 4096);
  expect(after.markdown).toMatch(/Correction.*45 days/);
  expect(after.markdown).not.toMatch(/30 days|Replacement unverified/);
});

it('requires complete reads in one vault, note and revision', () => {
  expect(complete(note, [NOTE_READ])).toBe(true);
  expect(complete(note, [{ ...NOTE_READ, truncated: true }, NOTE_READ])).toBe(true);
  expect(complete(note, [{ ...NOTE_READ, truncated: true }])).toBe(false);
  expect(complete(note, [{ ...NOTE_READ, cut: true }])).toBe(false);
  for (const loc of [
    { ...noteLoc(1, 'abc'), checksum: 'stale' },
    noteLoc(1, 'abc', 'other'),
    noteLoc(1, 'abc', VAULT, 'other.md'),
  ]) {
    expect(complete(note, [{ ...NOTE_READ, loc, truncated: true }, NOTE_READ])).toBe(false);
    expect(complete(note, [{ ...NOTE_READ, lines: [obsLine({ loc })] }])).toBe(false);
  }
});

it('preserves a rejection when an agent guesses it was reversed', () => {
  const project = buildNote([
    {
      ...NOTE_READ,
      text: [
        '- [rejected] Roll out [[Juniper]] region by region #stated',
        '- [supersedes] It might work now #hunch',
      ].join('\n'),
      lines: [
        obsLine({
          loc: noteLoc(1, 'r'),
          category: 'rejected',
          valid: { from: '2026-01-01', to: '2026-02-01' },
          superseded_by: [noteLoc(2, 'h')],
        }),
        obsLine({
          loc: noteLoc(2, 'h'),
          category: 'supersedes',
          provenance: 'hunch',
          valid: { from: '2026-02-01' },
          pointers: [{ type: 'supersedes', target: NOTE, line_id: 'r', resolved: true }],
        }),
      ],
    },
  ]);
  if (!project) throw new Error('Missing project');
  const { markdown } = handoff(project, '2026-03-01', 'Juniper', 4096);
  expect(markdown).toMatch(/Rejected · Replacement unverified.*region by region/);
  expect(markdown).toContain('[rejected]');
  expect(markdown).toMatch(/Limited to text .*Juniper/);
  expect(markdown).not.toContain('might work');
});

it('never matches a replacement by two missing ids', () => {
  const loc = {
    vault: VAULT,
    note: NOTE,
    checksum: note.checksum,
    lines: [2, 2] as [number, number],
  };
  const project = buildNote([
    {
      ...NOTE_READ,
      text: '- [decision] Use the hall #stated\n- [supersedes] Use the park #stated',
      lines: [
        obsLine({
          loc: noteLoc(1, 'a'),
          category: 'decision',
          valid: { from: '2026-01-01' },
          superseded_by: [loc],
        }),
        obsLine({ loc, category: 'supersedes', valid: { from: '2026-02-01' } }),
      ],
    },
  ]);
  if (!project) throw new Error('Missing project');
  expect(handoff(project, '2026-03-01', '', 4096).markdown).toMatch(
    /Decision · Replacement unverified.*hall/,
  );
});

it('does not let a guessed replacement settle a dispute or silently hide a statement', async () => {
  const valid = { from: '2026-01-01', to: '2026-02-01' };
  const superseded_by = [noteLoc(4, 'd')];
  const read: ReadResult = {
    ...NOTE_READ,
    text: [
      '- [decision] Release on Friday #stated',
      '- [contradiction] Venue closed #stated',
      '- [decision] Use the annex #stated',
      '- [supersedes] Venue reopened #hunch',
    ].join('\n'),
    lines: [
      obsLine({ loc: noteLoc(1, 'a'), category: 'decision', valid: { from: valid.from } }),
      obsLine({
        loc: noteLoc(2, 'b'),
        category: 'contradiction',
        valid,
        superseded_by,
        pointers: [{ type: 'contradicts', target: NOTE, line_id: 'a', resolved: true }],
      }),
      obsLine({ loc: noteLoc(3, 'c'), category: 'decision', valid, superseded_by }),
      obsLine({
        loc: noteLoc(4, 'd'),
        category: 'supersedes',
        provenance: 'hunch',
        valid: { from: valid.to },
        pointers: ['b', 'c'].map((line_id) => ({
          type: 'supersedes',
          target: NOTE,
          line_id,
          resolved: true,
        })),
      }),
    ],
  };
  const project = buildNote([read]);
  if (!project) throw new Error('Missing project');
  const { markdown } = handoff(project, '2026-03-01', '', 4096);
  expect(markdown).toMatch(/Disputed.*Friday/);
  expect(markdown).toMatch(/Replacement unverified.*annex/);
  expect(markdown).toMatch(/Disputed · Replacement unverified.*Venue closed/);
  expect(markdown).toMatch(/Unconfirmed.*hunch.*reopened/);
  expect(markdown).not.toContain('**Decision**');
  const past = handoff(project, '2026-12-10', '', 4096, true);
  expect(past.markdown).toMatch(/Disputed.*Friday/);
  expect(past.markdown).not.toMatch(/annex|Venue closed/);
  expect(past.report).toContain('2 replaced or outside date');
  const user = userEvent.setup();
  inspect(read);
  await user.click(await screen.findByRole('button', { name: 'Resume' }));
  expect(screen.getByLabelText('Handoff Markdown')).toHaveValue(past.markdown);
});

it('respects explicit ends and never imports a replacement from another note', () => {
  const project = buildNote([
    {
      ...NOTE_READ,
      text: '- [decision] @effective[2026-01-01,2026-03-01) Use the hall #stated',
      lines: [
        obsLine({
          loc: noteLoc(1, 'a'),
          category: 'decision',
          valid: { from: '2026-01-01', to: '2026-03-01' },
          superseded_by: [noteLoc(4, 'd', VAULT, 'outside.md')],
        }),
      ],
    },
  ]);
  if (!project) throw new Error('Missing project');
  const draft = handoff(project, '2026-02-01', '', 4096);
  expect(draft.markdown).toContain('Replacement unverified');
  expect(draft.markdown).not.toContain('outside.md');
  expect(handoff(project, '2026-03-01', '', 4096).markdown).toBe('');
  const future = {
    ...project,
    rows: project.rows.map((row) => ({ ...row, raw: '- [decision] Use the hall #stated' })),
  };
  expect(handoff(future, '2026-02-01', '', 4096).markdown).toContain('**Decision**');
});

it('keeps objections even when their wording is filtered, and never acts on a guess', () => {
  const valid = { from: '2026-01-01' };
  const project = buildNote([
    {
      ...NOTE_READ,
      text: [
        '- [decision] Release on Friday #stated',
        '- [contradiction] The venue is closed #inferred',
        '- [todo] Force a release #inferred src:[[Private minutes]]',
        '- [next] Call the venue #stated',
      ].join('\n'),
      lines: [
        obsLine({ loc: noteLoc(1, 'a'), category: 'decision', valid }),
        obsLine({
          loc: noteLoc(2, 'b'),
          category: 'contradiction',
          provenance: 'inferred',
          valid,
          pointers: [{ type: 'contradicts', target: NOTE, line_id: 'a', resolved: true }],
        }),
        obsLine({
          loc: noteLoc(3, 'c'),
          category: 'todo',
          provenance: 'inferred',
          valid,
          sources: [{ target: 'Private minutes', resolved: false }],
        }),
        obsLine({ loc: noteLoc(4, 'd'), category: 'next' }),
      ],
    },
  ]);
  if (!project) throw new Error('Missing project');
  const { markdown } = handoff(project, '2026-12-10', 'release', 4096);
  expect(markdown).toMatch(/Disputed.*Friday/);
  expect(markdown).toMatch(/Unconfirmed.*inferred.*Force/);
  expect(markdown).toContain('source unavailable');
  expect(markdown).not.toMatch(/Next action|Private minutes|closed/);
  const all = handoff(project, '2026-12-10', '', 4096);
  expect(all.markdown).toMatch(/Needs review.*Call the venue/);
  expect(all.markdown).not.toContain('Next action');
});

it('fits whole citations including the report, or returns an empty draft with a reason', () => {
  const full = handoff(note, '2026-12-10', '45 days', 4096);
  const exact = bytes(full.markdown);
  expect(exact).toBeGreaterThan(0);
  expect(handoff(note, '2026-12-10', '45 days', exact)).toEqual(full);
  const short = handoff(note, '2026-12-10', '45 days', exact - 1);
  expect(short.markdown).toBe('');
  expect(short.report).toContain('1 over budget');
  expect(handoff(note, '2026-12-10', 'unknown subject', 4096).markdown).toBe('');
});

const original = { ...noteLoc(1, 'a'), checksum: 'original' };
const change = noteLoc(8, 'x', VAULT, 'changes.md');
const withdrawal = noteLoc(4, 'y', VAULT, 'plans.md');

function incoming(from: NoteLoc, to: NoteLoc): Link {
  return { kind: 'relation', name: 'supersedes', depth: 1, from, to };
}

function correction(loc: NoteLoc, id: string, body: string, valid: Validity): ReadResult {
  return {
    loc,
    truncated: false,
    text: `- [supersedes] ${body} [[Launch#^${id}]] #stated`,
    lines: [
      obsLine({
        loc,
        category: 'supersedes',
        valid,
        pointers: [{ type: 'supersedes', target: 'Launch', line_id: id, resolved: true }],
      }),
    ],
  };
}

const reader = { ...SESSION, vaults: { read: [VAULT], write: [] } };

function projectClient(answer: Parameters<typeof scriptedClient>[0]) {
  const project = buildNote([decision()]);
  if (!project) throw new Error('Missing project');
  const client = scriptedClient((tool, args) =>
    tool === 'read' && args.note === NOTE ? decision() : answer(tool, args),
  );
  client.session = () => Promise.resolve(reader);
  const view = (session = reader, path = NOTE) =>
    withSession(
      <Resume note={{ ...project, path }} day="2026-12-10" historical={true} ready />,
      client,
      { session },
    );
  return { client, view };
}

it('walks only generated citations and rechecks a withdrawal before copying the exact edit', async () => {
  const user = userEvent.setup();
  await navigator.clipboard.writeText('untouched');
  let withdrawn = false;
  const { client, view } = projectClient((tool, args) => {
    if (tool === 'links') {
      const edges =
        args.line_id === 'a'
          ? [
              incoming(change, original),
              { ...incoming(noteLoc(3, 'z', VAULT, 'unrelated.md'), original), name: 'endorses' },
            ]
          : args.line_id === 'x' && withdrawn
            ? [incoming(withdrawal, change)]
            : [];
      return { more: false, edges };
    }
    if (args.note === change.note)
      return correction(change, 'a', 'Saturday', {
        from: '2027-01-01',
        ...(withdrawn && { to: '2026-12-10' }),
      });
    return correction(withdrawal, 'x', 'Cancel Saturday', { from: '2026-12-10' });
  });
  render(view());
  await user.click(screen.getByRole('button', { name: 'Resume' }));
  fireEvent.change(screen.getByLabelText('Limit to text (optional)'), {
    target: { value: 'Friday' },
  });
  const editor = screen.getByLabelText('Handoff Markdown');
  const edit = 'My summary #^b';
  fireEvent.change(editor, { target: { value: edit } });
  await user.click(copy());
  expect(await navigator.clipboard.readText()).toBe('untouched');
  const warning = screen.getByRole('alert');
  expect(warning).toHaveTextContent(/Friday.*changes.md.*#\^x.*2027-01-01.*Saturday/);
  expect(warning).toHaveTextContent(/future/i);
  expect(warning).not.toHaveTextContent(/unrelated|Call Ada/);
  const links = (note: string, line_id: string) => ({
    tool: 'links',
    args: {
      vault: VAULT,
      note,
      line_id,
      kind: ['relation'],
      direction: 'in',
      depth: 1,
      limit: 50,
      verbosity: 'concise',
    },
  });
  expect(client.calls).toEqual([
    { tool: 'read', args: { vault: VAULT, note: NOTE, verbosity: 'detailed' } },
    links(NOTE, 'a'),
    {
      tool: 'read',
      args: { vault: VAULT, note: change.note, lines: [8, 8], verbosity: 'detailed' },
    },
    links(change.note, 'x'),
  ]);
  withdrawn = true;
  await user.click(confirm());
  expect(warning).toHaveTextContent(/withdrawn.*2026-12-10/i);
  expect(warning).toHaveTextContent(/plans.md.*#\^y.*Cancel Saturday/);
  expect(editor).toHaveValue(edit);
  expect(await navigator.clipboard.readText()).toBe('untouched');
  await user.click(confirm());
  expect(await navigator.clipboard.readText()).toBe(edit);
});

it('checks both copies of an identical correction and follows their shared withdrawal once', async () => {
  const user = userEvent.setup();
  await navigator.clipboard.writeText('untouched');
  const duplicate = noteLoc(12, 'x', VAULT, change.note);
  const { client, view } = projectClient((tool, args) => {
    if (tool === 'links') {
      if (args.line_id === 'a')
        return { more: false, edges: [incoming(change, original), incoming(duplicate, original)] };
      return { more: false, edges: args.line_id === 'x' ? [incoming(withdrawal, change)] : [] };
    }
    if (args.note === withdrawal.note)
      return correction(withdrawal, 'x', 'Withdraw Saturday', { from: '2026-12-09' });
    const [number] = args.lines as [number, number];
    return correction(number === 8 ? change : duplicate, 'a', 'Saturday', {
      from: '2027-01-01',
      to: '2026-12-09',
    });
  });
  render(view());
  await user.click(screen.getByRole('button', { name: 'Resume' }));
  const text = screen.getByLabelText<HTMLTextAreaElement>('Handoff Markdown').value;
  await user.click(copy());
  expect(await navigator.clipboard.readText()).toBe('untouched');
  expect(screen.getByRole('alert')).toHaveTextContent(
    /changes.md L8.*changes.md L12.*Withdraw Saturday/,
  );
  expect(
    client.calls.filter(({ tool, args }) => tool === 'links' && args.line_id === 'x'),
  ).toHaveLength(1);
  await user.click(confirm());
  expect(await navigator.clipboard.readText()).toBe(text);
});

it('withholds the entire result for incomplete, foreign or unverifiable links and lines', async () => {
  const user = userEvent.setup();
  await navigator.clipboard.writeText('untouched');
  const edge = incoming(change, original);
  const line = correction(change, 'a', 'Saturday', { from: '2026-03-10' });
  let page: unknown;
  let answer: unknown;
  const { client, view } = projectClient((tool, args) =>
    tool === 'read' ? answer : args.line_id === 'a' ? page : { more: false, edges: [] },
  );
  render(view());
  await user.click(screen.getByRole('button', { name: 'Resume' }));
  const editor = screen.getByLabelText('Handoff Markdown');
  fireEvent.change(editor, { target: { value: 'Keep this edit' } });
  async function refused() {
    await user.click(copy());
    const message = screen.getByText(/Could not verify/);
    expect(message).toBeVisible();
    expect(message).toHaveTextContent(/save any edits before resetting/i);
    expect(editor).toHaveValue('Keep this edit');
    expect(screen.queryByText(/Saturday/)).toBeNull();
    expect(await navigator.clipboard.readText()).toBe('untouched');
  }
  for (page of [
    { more: false },
    { edges: [] },
    { more: false, edges: [], vaults: ['other'] },
    { more: false, edges: Array.from({ length: 51 }, () => edge) },
    { more: true, cursor: 'next', edges: [] },
    { more: false, cut: true, edges: [] },
    new Error('denied'),
    ...[
      { ...edge, cut: true },
      incoming({ ...change, cut: true }, original),
      incoming({ ...change, vault: 'other' }, original),
      incoming(change, { ...original, note: 'other.md' }),
      incoming(change, { ...original, checksum: 'stale' }),
      incoming(change, { ...original, lines: [2, 2] }),
      incoming({ ...change, note: 'sources/private.md' }, original),
      incoming({ ...change, lines: [8, 90] }, original),
    ].map((item) => ({ more: false, edges: [item] })),
  ])
    await refused();
  expect(client.calls.every(({ args }) => args.note === NOTE)).toBe(true);
  page = { more: false, edges: [edge] };
  for (answer of [
    new Error('gone'),
    { ...line, truncated: true },
    { ...line, vaults: [] },
    {
      ...line,
      lines: [
        obsLine({
          loc: change,
          category: 'supersedes',
          pointers: [{ type: 'supersedes', target: 'Launch', line_id: 'a', resolved: true }],
        }),
      ],
    },
    { ...line, cut: true },
    { ...line, loc: { ...change, checksum: 'moved' } },
    { ...line, lines: [] },
    correction(change, 'b', 'Saturday', { from: '2026-01-01' }),
    correction(change, 'a', 'Saturday', { from: '2026-02-30' }),
  ])
    await refused();
  answer = line;
  await user.click(copy());
  expect(screen.getByRole('alert')).toHaveTextContent(/Saturday/);
  page = new Error('unavailable');
  await user.click(confirm());
  expect(screen.getByText(/Could not verify/)).toBeVisible();
  expect(screen.queryByRole('alert')).toBeNull();
  expect(await navigator.clipboard.readText()).toBe('untouched');
});

it.each(['viewer', 'project', 'revocation'])(
  'stops a pending links walk on %s change',
  async (reason) => {
    const user = userEvent.setup();
    await navigator.clipboard.writeText('untouched');
    let finish!: (value: unknown) => void;
    const pending = new Promise((resolve) => {
      finish = resolve;
    });
    const { client, view } = projectClient(() => pending);
    const call = vi.spyOn(client, 'call');
    const { rerender } = render(view());
    await user.click(screen.getByRole('button', { name: 'Resume' }));
    await user.click(copy());
    expect(client.calls.at(-1)?.tool).toBe('links');
    const signal = call.mock.calls.at(-1)?.[2]?.signal;
    if (reason === 'viewer')
      rerender(view({ ...reader, caller: { ...reader.caller, actor: 'person:bob' } }));
    if (reason === 'project') rerender(view(reader, 'other.md'));
    if (reason === 'revocation') client.session = () => Promise.resolve(SESSION);
    await act(async () => {
      finish({ more: false, edges: reason === 'revocation' ? [] : [incoming(change, original)] });
      await pending;
    });
    if (reason === 'revocation') expect(screen.getByText(/Could not verify/)).toBeVisible();
    else {
      expect(signal?.aborted).toBe(true);
      expect(client.calls).toHaveLength(2);
    }
    expect(await navigator.clipboard.readText()).toBe('untouched');
  },
);

it('stops an unbounded chain without offering a partial confirmation', async () => {
  const user = userEvent.setup();
  await navigator.clipboard.writeText('untouched');
  const at = (n: number) => (n === 0 ? original : noteLoc(n, 'c' + String(n), VAULT, 'changes.md'));
  const { client, view } = projectClient((tool, args) => {
    if (tool === 'links') {
      const n = args.line_id === 'a' ? 0 : Number(String(args.line_id).slice(1));
      return { more: false, edges: [incoming(at(n + 1), at(n))] };
    }
    const [n] = args.lines as [number, number];
    return correction(at(n), at(n - 1).line_id ?? '', 'Next plan', { from: '2026-06-22' });
  });
  render(view());
  await user.click(screen.getByRole('button', { name: 'Resume' }));
  fireEvent.change(screen.getByLabelText('Limit to text (optional)'), {
    target: { value: 'Friday' },
  });
  await user.click(copy());
  expect(client.calls.filter(({ tool }) => tool === 'links')).toHaveLength(64);
  expect(screen.getByText(/Could not verify/)).toBeVisible();
  expect(screen.queryByRole('alert')).toBeNull();
  expect(await navigator.clipboard.readText()).toBe('untouched');
});
