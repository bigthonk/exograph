import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import type { NoteAppendArgs, NoteLoc, ReadResult } from '../api/generated';
import { ROUTES } from '../app/router';
import { SessionProvider } from '../app/session';
import { fakeClient, SESSION } from '../test/fixtures';
import '../test/views';
import { ThemeProvider } from '../theme/theme';

const vault = 'team/blue';
const read = ['person/alice', 'agent/codex', 'org', vault, 'team/readonly'];
const write = ['person/alice', 'org', vault, 'team/blind'];
const button = (name: string) => screen.getByRole('button', { name });
const prompt = (name: string) => screen.getByRole<HTMLTextAreaElement>('textbox', { name }).value;

async function setup(vaults = { read, write }) {
  const answers: { read?: ReadResult } = {};
  const api = fakeClient(answers, { ...SESSION, vaults });
  const router = createMemoryRouter(ROUTES, { initialEntries: ['/setup?os=Linux&client=codex'] });
  render(
    <ThemeProvider>
      <SessionProvider client={api}>
        <RouterProvider router={router} />
      </SessionProvider>
    </ThemeProvider>,
  );
  const user = userEvent.setup();
  await user.selectOptions(await screen.findByLabelText('What did you find?'), 'matches');
  await user.click(button('Check two assistants'));
  return { user, answers, api };
}

it('leaves a private-only session on the single-client path', async () => {
  const { api } = await setup({ read: ['person/alice', 'agent/codex'], write: ['person/alice'] });
  expect(screen.getByText(/No shared vault/)).toBeVisible();
  expect(screen.queryByLabelText('Shared vault')).toBeNull();
  expect(prompt('Test prompt')).toContain('person/alice');
  expect(api.calls.filter((c) => c.tool !== 'review')).toEqual([]);
});

it('offers only shared scopes with both permissions and stops at a different root', async () => {
  const { user } = await setup();
  const select = screen.getByLabelText<HTMLSelectElement>('Shared vault');
  expect([...select.options].map((o) => o.value)).toEqual(['', 'org', vault]);
  await user.selectOptions(select, vault);
  const second = screen.getByLabelText<HTMLSelectElement>('Second assistant');
  expect([...second.options].map((o) => o.value)).not.toContain('codex');
  await user.selectOptions(second, 'cursor');
  await user.selectOptions(screen.getByLabelText('Second registration'), 'different');
  expect(screen.getByText(/different root for the second assistant/i)).toBeVisible();
  expect(screen.queryByLabelText('Shared marker prompt')).toBeNull();
  expect(screen.queryByLabelText('Read-only prompt')).toBeNull();
});

async function begin() {
  const state = await setup();
  const { user, answers } = state;
  await user.selectOptions(screen.getByLabelText('Shared vault'), vault);
  await user.selectOptions(screen.getByLabelText('Second assistant'), 'cursor');
  await user.selectOptions(screen.getByLabelText('Second registration'), 'matches');
  expect(screen.queryByLabelText('Shared marker prompt')).toBeNull();
  await user.click(button('Prepare shared marker'));
  const task = prompt('Shared marker prompt');
  expect(task).toContain('server.chain is person:alice then agent:codex');
  expect(task).toContain(`both server.vaults and server.write_vaults include ${vault}`);
  expect(task).toContain('Stop on any error');
  await user.click(button('Copy shared marker prompt'));
  expect(await navigator.clipboard.readText()).toBe(task);
  const args = JSON.parse(
    task.slice(task.indexOf('{'), task.lastIndexOf('}') + 1),
  ) as NoteAppendArgs;
  expect(args.vault).toBe(vault);
  const body = args.observations?.[0]?.text;
  if (!body) throw new Error('Missing marker');
  const loc = {
    vault,
    note: args.note,
    checksum: 'sha256:' + 'a'.repeat(64),
    line_id: 'abc123456789',
  };
  const line = {
    loc: { ...loc, lines: [2, 2] },
    author: {
      id: '12345678',
      kind: 'ai',
      origin: 'record',
      identity_trust: 'local',
      owners: {},
      actor: 'agent:codex',
      chain: ['person:alice', 'agent:codex'],
    },
    category: 'decision',
    provenance: 'stated',
    write_id: 'session.1',
    sources: [],
    anchors: [],
    pointers: [],
  } satisfies NonNullable<ReadResult['lines']>[number];
  answers.read = {
    loc: { vault, note: args.note, checksum: loc.checksum },
    text: `# ${args.title}\n- [decision] ${body} #stated (by:codex@12345678 2026-12-23) (unsourced - owner fiat, setup chat) (2026-12-23)`,
    truncated: false,
    lines: [line],
  };
  return { ...state, args, body, line, loc };
}

it('withholds the reader task until this exact shared marker is indexed', async () => {
  const { user, answers, line } = await begin();
  const check = button('Check shared marker');
  const note = answers.read;
  if (!note) throw new Error('Missing note');
  answers.read = { ...note, truncated: true };
  await user.click(check);
  expect(await screen.findByText(/Could not read the complete marker/)).toBeVisible();
  answers.read = { ...note, text: 'Another decision' };
  await user.click(check);
  expect(await screen.findByText(/No matching shared marker/)).toBeVisible();
  answers.read = { ...note, text: note.text.replace(/^# .+/, '# Other title') };
  await user.click(check);
  expect(await screen.findByText(/title differs from this test/)).toBeVisible();
  expect(screen.queryByLabelText('Read-only prompt')).toBeNull();
  expect(screen.queryByLabelText('Correction prompt')).toBeNull();
  answers.read = note;
  line.write_id = '';
  await user.click(check);
  expect(await screen.findByText(/Waiting for an indexed citation/)).toBeVisible();
  expect(check).toHaveFocus();
  expect(screen.queryByLabelText('Read-only prompt')).toBeNull();
  line.write_id = 'session.1';
  await user.keyboard('{Enter}');
  expect(await screen.findByLabelText('Read-only prompt')).toBeVisible();
  await user.selectOptions(screen.getByLabelText('Shared vault'), 'org');
  expect(screen.queryByLabelText('Read-only prompt')).toBeNull();
  expect(button('Prepare shared marker')).toBeVisible();
});

it('withholds the reader task if the first observation is not the marker', async () => {
  const { user, answers, line } = await begin();
  const note = answers.read;
  if (!note) throw new Error('Missing note');
  answers.read = {
    ...note,
    text: `Another decision\n${note.text}`,
    lines: [
      { ...line, loc: { ...line.loc, line_id: 'other' } },
      { ...line, loc: { ...line.loc, lines: [3, 3] } },
    ],
  };
  await user.click(button('Check shared marker'));
  expect(await screen.findByText(/first observation/i)).toBeVisible();
  expect(screen.queryByLabelText('Read-only prompt')).toBeNull();
});

async function saved() {
  const state = await begin();
  const { user, loc, body } = state;
  await user.click(button('Check shared marker'));
  await screen.findByLabelText('Read-only prompt');
  expect(screen.queryByLabelText('Shared marker prompt')).toBeNull();
  const task = prompt('Read-only prompt');
  await user.click(button('Copy read-only prompt'));
  expect(await navigator.clipboard.readText()).toBe(task);
  expect(task).toContain(vault);
  expect(task).toContain(loc.note);
  for (const secret of [body, loc.checksum, loc.line_id, 'person/alice', 'note_append']) {
    expect(task).not.toContain(secret);
  }
  const chain = ['person:alice', 'agent:cursor'];
  const input = screen.getByLabelText('Second assistant’s reply');
  async function submit(value: string) {
    await user.clear(input);
    await user.click(input);
    await user.paste(value);
    await user.click(button('Check citation'));
  }
  return { ...state, submit, chain, input };
}

it('checks both clients against the selected marker and a fresh detailed read', async () => {
  const { api, submit, chain, loc, line, body, user, input } = await saved();
  await submit(body);
  expect(await screen.findByText(/Paste the JSON citation/)).toBeVisible();
  await submit(JSON.stringify({ loc, chain: ['person:alice', 'agent:codex'] }));
  expect(await screen.findByText(/Reader identity unverified/)).toBeVisible();
  for (const changed of [
    { vault: 'person/alice' },
    { note: 'other.md' },
    { lines: [99, 99] },
    { checksum: 'old' },
    { line_id: 'other' },
  ]) {
    await submit(JSON.stringify({ chain, loc: { ...loc, ...changed } }));
    expect(await screen.findByText(/Citation does not match/)).toBeVisible();
  }
  const reply = JSON.stringify({ loc, chain });
  line.author.chain[0] = 'person:bob';
  await submit(reply);
  expect(await screen.findByText(/Writer identity unverified/)).toBeVisible();
  line.author.chain[0] = 'person:alice';
  await submit(reply);
  expect(await screen.findByText(/Shared citation matches/)).toBeVisible();
  expect(screen.getByText(/cannot prove which app read/i)).toBeVisible();
  await user.clear(input);
  expect(screen.queryByText(/Shared citation matches/)).toBeNull();
  const calls = api.calls.filter((c) => c.tool !== 'review');
  expect(calls.length).toBeGreaterThan(1);
  for (const call of calls)
    expect(call).toEqual({ tool: 'read', args: { vault, note: loc.note, verbosity: 'detailed' } });
});

it('keeps a missing read inconclusive and distinguishes reported access limits', async () => {
  const { submit, api, loc, chain } = await saved();
  await submit('NO_ACCESS');
  expect(await screen.findByText(/reports no read access/)).toBeVisible();
  await submit('NOT_FOUND');
  expect(await screen.findByText(/missing or outside/)).toBeVisible();
  await submit('UNKNOWN');
  expect(await screen.findByText(/could not confirm its status or read the marker/)).toBeVisible();
  expect(screen.queryByText(/Shared citation matches/)).toBeNull();
  vi.spyOn(api, 'call').mockRejectedValueOnce(new ApiError(404, 'not_found', 'Missing'));
  await submit(JSON.stringify({ loc, chain }));
  expect(await screen.findByText(/missing or outside/)).toBeVisible();
  expect(screen.queryByText(/Shared citation matches/)).toBeNull();
});

it('cancels a pending check and discards the attempt without disturbing the personal prompt', async () => {
  const { user, api, loc, chain, submit } = await saved();
  const personal = prompt('Test prompt');
  const call = vi.spyOn(api, 'call').mockImplementationOnce(() => new Promise(() => {}));
  await submit(JSON.stringify({ loc, chain }));
  const signal = call.mock.calls[0]?.[2]?.signal;
  const check = button('Check citation');
  expect(check).toHaveFocus();
  expect(check).toHaveAttribute('aria-disabled', 'true');
  await user.keyboard('{Enter}');
  expect(call).toHaveBeenCalledTimes(1);
  await user.click(button('Cancel check'));
  expect(signal?.aborted).toBe(true);
  expect(screen.queryByLabelText('Read-only prompt')).toBeNull();
  expect(prompt('Test prompt')).toBe(personal);
  await user.click(button('Check two assistants'));
  expect(screen.getByLabelText('Shared vault')).toHaveValue('');
});

async function original() {
  const state = await saved();
  const { chain, loc, submit, api } = state;
  await submit(JSON.stringify({ chain, loc }));
  expect(await screen.findByText(/Shared citation matches/)).toBeVisible();
  expect(screen.queryByLabelText('Correction prompt')).toBeNull();
  expect(api.calls.filter((call) => call.tool === 'note_append')).toHaveLength(0);
  return state;
}

it('can stop after the original read without preparing a second write', async () => {
  const { user, api } = await original();
  expect(screen.getByText(/Correction not tested/)).toBeVisible();
  const personal = prompt('Test prompt');
  await user.click(button('Cancel check'));
  expect(prompt('Test prompt')).toBe(personal);
  expect(api.calls.filter((call) => call.tool === 'note_append')).toHaveLength(0);
});

async function confirm() {
  const state = await original();
  const { user, loc, args } = state;
  await user.click(button('Confirm correction'));
  const task = prompt('Correction prompt');
  const change = JSON.parse(
    task.slice(task.indexOf('{'), task.lastIndexOf('}') + 1),
  ) as NoteAppendArgs;
  const text = change.observations?.[0]?.text;
  const marker = text?.split(' ')[1];
  if (!text || !marker) throw new Error('Missing replacement');
  expect(change).toEqual({
    vault,
    note: loc.note,
    expected_checksum: loc.checksum,
    observations: [
      {
        category: 'supersedes',
        provenance: 'stated',
        unsourced: 'setup chat',
        text: `Use ${marker} for this connection test [[${args.title}#^${loc.line_id}]]`,
      },
    ],
  });
  expect(state.body).not.toContain(marker);
  expect(task).toContain('agent:codex');
  expect(task).toContain('server.write_vaults');
  expect(screen.queryByLabelText('Read-only prompt')).toBeNull();
  return { ...state, marker, text };
}

it('keeps the original result when the writer refuses the correction', async () => {
  const { user, api } = await confirm();
  await user.click(button('Write denied'));
  expect(screen.getByText(/Shared citation matches/)).toBeVisible();
  expect(screen.getByText(/Correction not tested.*denied/)).toBeVisible();
  expect(screen.queryByLabelText('Correction prompt')).toBeNull();
  expect(screen.queryByLabelText('Read-only prompt')).toBeNull();
  expect(api.calls.filter((call) => call.tool === 'note_append')).toHaveLength(0);
});

it('cancels a pending correction read and forgets the confirmation', async () => {
  const { user, api } = await confirm();
  const personal = prompt('Test prompt');
  const call = vi.spyOn(api, 'call').mockImplementationOnce(() => new Promise(() => {}));
  await user.click(button('Check saved correction'));
  const signal = call.mock.calls[0]?.[2]?.signal;
  await user.click(button('Cancel check'));
  expect(signal?.aborted).toBe(true);
  await user.click(button('Check two assistants'));
  expect(screen.queryByLabelText('Correction prompt')).toBeNull();
  expect(screen.queryByText(/Shared citation matches/)).toBeNull();
  expect(prompt('Test prompt')).toBe(personal);
  expect(call).toHaveBeenCalledTimes(1);
  expect(call.mock.calls[0]?.[0]).toBe('read');
});

it('requires the saved replacement, its exact citation and the same reader', async () => {
  const { user, answers, line, loc, chain, marker, text, args, api, body } = await confirm();
  await user.click(button('Check saved correction'));
  expect(await screen.findByText(/cannot confirm the correction/i)).toBeVisible();
  expect(screen.queryByLabelText('Read-only prompt')).toBeNull();
  const note = answers.read;
  if (!note) throw new Error('Missing original');
  const checksum = 'sha256:' + 'b'.repeat(64);
  const current: NoteLoc = { ...loc, checksum, line_id: '123456789abc', lines: [3, 3] };
  const pointer = {
    type: 'supersedes' as const,
    target: args.title ?? '',
    line_id: loc.line_id,
    resolved: false,
  };
  const replacement = {
    ...line,
    category: 'supersedes',
    loc: current,
    write_id: 'session.2',
    pointers: [pointer],
  };
  answers.read = {
    ...note,
    loc: { vault, note: loc.note, checksum },
    text: `${note.text}\n- [supersedes] ${text} #stated (by:codex@12345678 2026-12-23) (unsourced - owner fiat, setup chat) (2026-12-23)`,
    lines: [{ ...line, loc: { ...line.loc, checksum }, superseded_by: [current] }, replacement],
  };
  await user.click(button('Check saved correction'));
  expect(screen.queryByLabelText('Read-only prompt')).toBeNull();
  pointer.resolved = true;
  await user.click(button('Check saved correction'));
  await screen.findByLabelText('Read-only prompt');
  const task = prompt('Read-only prompt');
  for (const secret of [
    marker,
    body,
    loc.checksum,
    loc.line_id,
    checksum,
    current.line_id,
    'note_append',
  ]) {
    expect(task).not.toContain(secret);
  }
  expect(task).toContain('superseded_by');
  expect(task).toContain(loc.note);
  const input = screen.getByLabelText('Second assistant’s reply');
  expect(input).toHaveValue('');
  async function submit(value: string) {
    await user.clear(input);
    await user.click(input);
    await user.paste(value);
    await user.click(button('Check citation'));
    expect(screen.getByText(/Shared citation matches/)).toBeVisible();
  }
  await submit('NOT_FOUND');
  expect(await screen.findByText(/missing or outside/)).toBeVisible();
  await submit(JSON.stringify({ chain, loc: current }));
  expect(await screen.findByText(/Paste the replacement marker/)).toBeVisible();
  await submit(JSON.stringify({ chain, marker, loc: { ...current, lines: undefined } }));
  expect(await screen.findByText(/Paste the replacement marker/)).toBeVisible();
  for (const wrong of [
    loc,
    { ...current, lines: [2, 2] },
    { ...current, line_id: loc.line_id },
    { ...current, note: 'other.md' },
  ]) {
    await submit(JSON.stringify({ marker, chain, loc: wrong }));
    expect(await screen.findByText(/Citation does not match/)).toBeVisible();
  }
  await submit(JSON.stringify({ marker: body.split(' ')[1], chain, loc: current }));
  expect(await screen.findByText(/Marker does not match/)).toBeVisible();
  await submit(JSON.stringify({ marker, chain: line.author.chain, loc: current }));
  expect(await screen.findByText(/Reader identity unverified/)).toBeVisible();
  const reply = JSON.stringify({ marker, chain, loc: current });
  await submit(reply);
  expect(await screen.findByText(/Replacement and citation match/)).toBeVisible();
  replacement.write_id = '';
  await submit(reply);
  expect(await screen.findByText(/cannot confirm the correction/i)).toBeVisible();
  expect(screen.queryByText(/Replacement and citation match/)).toBeNull();
  expect(api.calls.filter((call) => call.tool === 'note_append')).toHaveLength(0);
});
