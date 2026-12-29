import {
  act,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import type { SearchResult } from '../api/generated';
import { CaptureHost, requestCapture } from './capture';
import { Composer } from './Composer';
import { ALICE, fakeApi, fakeMemory, signedIn } from './testing';
import { useComposer } from './useComposer';
import { forgetVaultSources } from './useVaultSources';

const words = 'Set the refund limit to $500';
const other = 'Set the refund limit to $750';
const unrelated = 'Set the refund limit reminder to repeat at every Friday meeting';
const raw = (body: string) =>
  `- [decision] ${body} #stated (by:bob@5e6f7a8b 2026-12-18) (unsourced - owner fiat, review) (2026-12-18)`;
const seed = {
  'org\nnotes/returns.md': {
    title: 'Returns',
    lines: [raw(other), raw(unrelated), raw(words), raw(words).replace('[decision]', '[fact]')],
  },
  'person/bob\nnotes/private.md': { title: 'Private', lines: [raw(words)] },
};

afterEach(() => {
  vi.useRealTimers();
  forgetVaultSources();
});

const check = () => screen.getByRole('button', { name: 'Check related decisions' });
const change = (label: string, value: string) => {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
};

function deferredSearch() {
  let resolve: (answer: SearchResult) => void = () => undefined;
  const promise = new Promise<SearchResult>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

async function open(search?: () => unknown) {
  const memory = fakeMemory(seed);
  const api = search
    ? fakeApi((tool) => (tool === 'search' ? search() : new Error('unavailable')))
    : memory.api;
  const sessionCheck = vi.spyOn(api, 'session').mockResolvedValue(ALICE);
  const view = (session = ALICE) =>
    signedIn(<CaptureHost />, { api, transport: memory.transport, session });
  const { rerender } = render(view());
  act(() => {
    requestCapture();
  });
  await screen.findByLabelText('What should be remembered?');
  change('What should be remembered?', words);
  return {
    ...memory,
    sessionCheck,
    api,
    switchSession: (session: typeof ALICE) => {
      rerender(view(session));
    },
  };
}

it('capture-1 opens cited decisions from another topic without changing the draft or writing', async () => {
  const { api, transport } = await open();
  change('Topic', 'Spending');
  change('Where or when was this said?', 'Budget meeting');
  const save = screen.getByRole('button', { name: 'Save' });
  await waitFor(() => {
    expect(save).not.toHaveAttribute('aria-disabled');
  });
  expect(api.calls.filter((c) => c.tool === 'search')).toHaveLength(0);
  fireEvent.click(check());
  const list = await screen.findByRole('list', { name: 'Related decisions' });
  expect(api.calls.filter((c) => c.tool === 'search')).toEqual([
    {
      tool: 'search',
      args: {
        query: 'refund limit',
        vault: ALICE.vaults.read,
        scope: ['notes'],
        kind: ['decision'],
        limit: 20,
        verbosity: 'detailed',
      },
    },
  ]);
  const rows = within(list).getAllByRole('listitem');
  expect(rows).toHaveLength(2);
  expect(rows[0]).toHaveTextContent('Same wording');
  expect(rows[0]).toHaveTextContent(words);
  expect(rows[1]).toHaveTextContent('Possible overlap');
  expect(rows[1]).toHaveTextContent(other);
  expect(list).not.toHaveTextContent(/private|conflict|contradict/i);
  expect(list).not.toHaveTextContent(unrelated);
  expect(list).toHaveTextContent('org');
  expect(list).toHaveTextContent('notes/returns.md');
  const same = within(list).getByText('Same wording').closest('li');
  if (!same) throw new Error('Missing decision');
  fireEvent.click(within(same).getByText('Open decision'));
  const preview = screen.getByRole('dialog', { name: 'Compare decisions' });
  expect(within(preview).getByText(raw(words))).toBeVisible();
  expect(within(preview).getByText(words)).toBeVisible();
  expect(save).toHaveAttribute('aria-disabled', 'true');
  fireEvent.click(within(preview).getByRole('button', { name: 'Back to draft' }));
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'));
  expect(screen.getByLabelText('What should be remembered?')).toHaveValue(words);
  expect(screen.getByLabelText('Topic')).toHaveValue('Spending');
  expect(screen.getByLabelText('Where or when was this said?')).toHaveValue('Budget meeting');
  expect(transport.appends()).toHaveLength(0);
  fireEvent.click(save);
  fireEvent.keyDown(save, { key: 'Enter', ctrlKey: true });
  await screen.findByRole('dialog', { name: 'Memory saved' });
  expect(transport.appends()).toHaveLength(1);
  expect(transport.appends()[0]?.args).toMatchObject({
    title: 'Spending',
    note: 'notes/spending.md',
  });
  expect(transport.appends()[0]?.args.observations).toMatchObject([
    { text: words, unsourced: 'Budget meeting' },
  ]);
});

it('finds a changed verb and amount beside a literal match and an unrelated reminder', async () => {
  const { rival } = await open();
  const raised = 'Raise the refund limit to $750';
  rival('org', 'notes/returns.md', raw(raised));
  fireEvent.click(check());
  const list = await screen.findByRole('list', { name: 'Related decisions' });
  expect(list).toHaveTextContent(raised);
  expect(list).toHaveTextContent(words);
  expect(list).not.toHaveTextContent(unrelated);
});

it.each([
  ['Ship v2 in Q3', 'Ship in'],
  ['v2 Q3', 'v2 Q3'],
  ['İstanbul', 'İstanbul'],
])('uses original spelling to find an exact repeat of %s', async (phrase, query) => {
  const { api, rival } = await open();
  rival('org', 'notes/returns.md', raw(phrase));
  change('What should be remembered?', phrase);
  fireEvent.click(check());
  expect(await screen.findByText('Same wording')).toBeVisible();
  expect(api.calls.find((c) => c.tool === 'search')?.args).toMatchObject({ query });
});

it('compares decisions independently of code evidence and preserves cited anchors', async () => {
  const { rival, api } = await open();
  const anchor = 'code://example.test/acme/payments/src/refund.rs@' + 'a'.repeat(40);
  const earlier = words + ' ' + anchor.replace('a'.repeat(40), 'b'.repeat(40));
  rival('org', 'notes/code.md', raw(earlier));
  rival('org', 'notes/code.md', raw('Enable logging ' + anchor));
  change('What should be remembered?', words + ' ' + anchor);
  fireEvent.click(check());
  const list = await screen.findByRole('list', { name: 'Related decisions' });
  expect(api.calls.find((c) => c.tool === 'search')?.args).toMatchObject({ query: 'refund limit' });
  expect(within(list).getAllByText('Same wording')).toHaveLength(2);
  expect(within(list).getAllByText('Code anchors differ.')).toHaveLength(2);
  expect(within(list).getByText(words)).toBeVisible();
  expect(within(list).getByText(earlier)).toBeVisible();
  expect(list).toHaveTextContent(other);
  expect(list).not.toHaveTextContent('Enable logging');
});

it.each(['', '.'])('checks an anchor alone by full literal text, suffix %j', async (suffix) => {
  const { rival, api } = await open();
  const anchor = 'code://example.test/acme/payments/src/refund.rs@' + 'a'.repeat(40);
  rival('org', 'notes/code.md', raw(anchor + suffix));
  rival('org', 'notes/code.md', raw('Enable logging ' + anchor));
  change('What should be remembered?', anchor + suffix);
  fireEvent.click(check());
  const list = await screen.findByRole('list', { name: 'Related decisions' });
  expect(api.calls.find((c) => c.tool === 'search')?.args).toMatchObject({
    query: anchor + suffix,
    mode: 'literal',
  });
  expect(list).toHaveTextContent('Same wording');
  expect(list).not.toHaveTextContent('Enable logging');
});

it('finds changed amounts with attached units beside an exact match', async () => {
  const { rival } = await open();
  rival('org', 'notes/logs.md', raw('Keep logs 90days'));
  rival('org', 'notes/logs.md', raw('Keep logs 30days'));
  change('What should be remembered?', 'Keep logs 90days');
  fireEvent.click(check());
  const list = await screen.findByRole('list', { name: 'Related decisions' });
  expect(list).toHaveTextContent('Keep logs 90days');
  expect(list).toHaveTextContent('Keep logs 30days');
});

it('finds a changed currency amount alongside an exact match', async () => {
  const { rival } = await open();
  rival('org', 'notes/pay.md', raw('Set the limit to USD500'));
  rival('org', 'notes/pay.md', raw('Set the limit to USD750'));
  change('What should be remembered?', 'Set the limit to USD500');
  fireEvent.click(check());
  const list = await screen.findByRole('list', { name: 'Related decisions' });
  expect(list).toHaveTextContent('Set the limit to USD500');
  expect(list).toHaveTextContent('Set the limit to USD750');
  expect(within(list).getAllByRole('listitem')[1]).toHaveTextContent('Set the limit to USD750');
});

it('can find a different amount when there is only one other word', async () => {
  const { rival } = await open();
  rival('org', 'notes/pay.md', raw('Pay USD500'));
  rival('org', 'notes/pay.md', raw('Pay USD750'));
  change('What should be remembered?', 'Pay USD500');
  fireEvent.click(check());
  const list = await screen.findByRole('list', { name: 'Related decisions' });
  expect(list).toHaveTextContent('Pay USD500');
  expect(list).toHaveTextContent('Pay USD750');
});

it('shows dated decisions from a partial word match without reporting missing data', async () => {
  const { hits = [] } = await fakeMemory(seed).api.call('search', { query: 'refund' });
  const hit = hits[0];
  if (!hit?.line) throw new Error('Missing decision');
  const valid = { from: '2025-01-01', to: '2025-07-01' };
  await open(() => ({
    more: false,
    match: 'partial',
    words: 2,
    hits: [{ ...hit, line: { ...hit.line, valid }, matched: 1 }],
  }));
  change('What should be remembered?', 'Set the refund ceiling to $500');
  fireEvent.click(check());
  const list = await screen.findByRole('list', { name: 'Related decisions' });
  expect(list).toHaveTextContent(other);
  expect(list).toHaveTextContent('2025-01-01 until 2025-07-01');
  expect(screen.queryByText(/check was incomplete/)).toBeNull();
});

it('reports truncation when four matches fit in one page', async () => {
  const { rival } = await open();
  rival('org', 'notes/first.md', raw(words));
  rival('org', 'notes/second.md', raw(words));
  fireEvent.click(check());
  const list = await screen.findByRole('list', { name: 'Related decisions' });
  expect(within(list).getAllByRole('listitem')).toHaveLength(3);
  expect(screen.getByText(/check was incomplete/)).toBeVisible();
});

it('rejects a hit outside the caller’s vaults and reports the missing data', async () => {
  const { hits = [] } = await fakeMemory(seed).api.call('search', { query: 'refund' });
  await open(() => ({ more: false, hits: [hits.at(-1)] }));
  fireEvent.click(check());
  expect(await screen.findByText(/check was incomplete/)).toBeVisible();
  expect(screen.queryByRole('list', { name: 'Related decisions' })).toBeNull();
  expect(screen.queryByText(/private.md/)).toBeNull();
});

it('marks a corrected decision as historical and cites its replacement in the same vault', async () => {
  const { hits = [] } = await fakeMemory(seed).api.call('search', { query: 'refund' });
  const hit = hits[2];
  if (!hit?.line) throw new Error('Missing decision');
  const by = { ...hit.line.loc, note: 'notes/revised.md', line_id: 'bbbbbbbbbbbb' };
  await open(() => ({
    more: false,
    hits: [
      {
        ...hit,
        line: { ...hit.line, valid: { from: '2025-01-01', to: '2024-12-01' } },
        superseded_by: [by, { ...by, vault: 'person/bob', note: 'notes/private.md' }],
      },
      hits[0],
    ],
  }));
  fireEvent.click(check());
  const list = await screen.findByRole('list', { name: 'Related decisions' });
  expect(list).toHaveTextContent(words);
  expect(list).toHaveTextContent('Replaced');
  expect(list).toHaveTextContent('never: a newer line replaces it');
  expect(within(list).getAllByRole('listitem')[0]).toHaveTextContent(other);
  expect(list).toHaveTextContent('notes/revised.md');
  expect(list).toHaveTextContent('bbbbbbbbbbbb');
  expect(list).not.toHaveTextContent('private.md');
  expect(screen.getByText(/check was incomplete/)).toBeVisible();
});

it('keeps the check across an equivalent session refresh and a refused save', async () => {
  const { api, switchSession, transport } = await open();
  change('Topic', 'Spending');
  change('Where or when was this said?', 'Budget meeting');
  const save = screen.getByRole('button', { name: 'Save' });
  await waitFor(() => {
    expect(save).not.toHaveAttribute('aria-disabled');
  });
  fireEvent.click(check());
  const list = await screen.findByRole('list', { name: 'Related decisions' });
  switchSession({ ...ALICE, vaults: { ...ALICE.vaults, read: [...ALICE.vaults.read] } });
  expect(api.calls.filter((c) => c.tool === 'search')).toHaveLength(1);
  const append = vi
    .spyOn(transport, 'append')
    .mockRejectedValueOnce(new ApiError(422, 'invalid_line', 'Line refused'));
  fireEvent.click(save);
  expect(await screen.findByRole('alert')).toHaveTextContent('Line refused');
  expect(append).toHaveBeenCalledTimes(1);
  expect(list).toBeVisible();
});

it('keeps a decision until the day its replacement starts', async () => {
  const { hits = [] } = await fakeMemory(seed).api.call('search', { query: 'refund' });
  const hit = hits[0];
  if (!hit?.line) throw new Error('Missing decision');
  await open(() => ({
    more: false,
    hits: [
      {
        ...hit,
        line: { ...hit.line, valid: { from: '2026-12-18', to: '2099-01-01' } },
        superseded_by: [{ ...hit.loc, line_id: 'bbbbbbbbbbbb' }],
      },
    ],
  }));
  fireEvent.click(check());
  expect(await screen.findByText(other)).toBeVisible();
  expect(screen.getByText(/Will be replaced from 2099-01-01/)).toBeVisible();
});

it('does not show hits outside the vaults the server says it searched', async () => {
  const { hits } = await fakeMemory(seed).api.call('search', { query: 'refund' });
  await open(() => ({ more: false, vaults: ['person/alice'], hits }));
  fireEvent.click(check());
  expect(await screen.findByText(/check was incomplete/)).toBeVisible();
  expect(screen.queryByRole('list', { name: 'Related decisions' })).toBeNull();
});

it.each([
  { more: true, hits: [] },
  { more: false, hits: [], unindexed: { notes: true } },
  { more: false, hits: [], partial: [{}] },
  { more: false, hits: [], cut: true },
  { more: false, hits: [], vaults: ['org'] },
  { more: false },
])('distinguishes missing data from no matches for %j', async (answer) => {
  await open(() => answer);
  fireEvent.click(check());
  expect(await screen.findByText(/check was incomplete/)).toBeVisible();
  expect(screen.queryByText(/No close matches/)).toBeNull();
});

it('times out even if search ignores abort and ignores that answer after retry', async () => {
  const pending = deferredSearch();
  const search = vi
    .fn()
    .mockReturnValueOnce(pending.promise)
    .mockReturnValueOnce(new Error('private details'))
    .mockReturnValue({ more: false, hits: [] });
  const { transport } = await open(search);
  vi.useFakeTimers();
  fireEvent.click(check());
  fireEvent.click(check());
  expect(search).toHaveBeenCalledTimes(1);
  await act(() => vi.advanceTimersByTimeAsync(4000));
  expect(screen.getByText(/timed out/)).toBeVisible();
  vi.useRealTimers();
  fireEvent.click(check());
  expect(await screen.findByText(/could not be checked/)).toBeVisible();
  expect(screen.queryByText(/private details/)).toBeNull();
  fireEvent.click(check());
  expect(await screen.findByText(/No close matches/)).toBeVisible();
  await act(async () => {
    pending.resolve(await fakeMemory(seed).api.call('search', { query: 'refund' }));
  });
  expect(screen.getByText(/No close matches/)).toBeVisible();
  expect(screen.getByLabelText('What should be remembered?')).toHaveValue(words);
  expect(transport.appends()).toHaveLength(0);
});

it.each(['words', 'topic', 'scope', 'session', 'kind', 'mode'])(
  'discards late answers after changing %s',
  async (field) => {
    const pending = deferredSearch();
    const { switchSession } = await open(() => pending.promise);
    fireEvent.click(check());
    expect(screen.getByText(/Checking readable/)).toBeVisible();
    if (field === 'words') {
      change('What should be remembered?', other);
      change('What should be remembered?', words);
    } else if (field === 'topic') change('Topic', 'Spending');
    else if (field === 'scope') change('Who can see it', 'team/launch');
    else if (field === 'session')
      switchSession({ ...ALICE, vaults: { ...ALICE.vaults, read: ['person/alice'] } });
    else if (field === 'mode') {
      fireEvent.click(screen.getByRole('radio', { name: 'Correct a memory' }));
      fireEvent.click(screen.getByRole('radio', { name: 'Add a memory' }));
    } else fireEvent.click(screen.getByRole('radio', { name: 'Fact' }));
    await act(async () => {
      pending.resolve({ more: false, hits: [] });
      await pending.promise;
    });
    expect(
      screen.queryByText(/Checking readable|No close matches|check was incomplete/),
    ).toBeNull();
  },
);

it('withdraws results when access changes and never sends an empty vault filter', async () => {
  const { api, switchSession } = await open();
  fireEvent.click(check());
  expect(await screen.findByText('Same wording')).toBeVisible();
  switchSession({ ...ALICE, vaults: { ...ALICE.vaults, read: [] } });
  expect(screen.queryByText('Same wording')).toBeNull();
  expect(screen.getByText(/No readable vault list/)).toBeVisible();
  expect(api.calls.filter((c) => c.tool === 'search')).toHaveLength(1);
  fireEvent.click(screen.getByRole('radio', { name: 'It is written in a source' }));
  expect(screen.getByText(/source documents could not be listed/)).toBeVisible();
  expect(screen.queryByText(/Listing the source documents/)).toBeNull();
});

it('keeps the usual save rules when no decision was opened', async () => {
  const { switchSession, transport, sessionCheck } = await open();
  switchSession({ ...ALICE, cut: true });
  change('Topic', 'Spending');
  change('Where or when was this said?', 'Budget meeting');
  const save = screen.getByRole('button', { name: 'Save' });
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'));
  fireEvent.click(save);
  await screen.findByRole('dialog', { name: 'Memory saved' });
  expect(sessionCheck).not.toHaveBeenCalled();
  expect(transport.appends()).toHaveLength(1);
});

it('also offers the check for a new decision in the full composer', async () => {
  const { api, transport } = fakeMemory(seed);
  const onCancel = vi.fn();
  const view = (session = ALICE) =>
    signedIn(
      <Composer
        request={{ kind: 'new', vault: 'person/alice', note: '', title: '', checksum: '' }}
        onDone={vi.fn()}
        onCancel={onCancel}
      />,
      { api, transport, session },
    );
  const { rerender } = render(view());
  change('Text', words);
  expect(screen.queryByRole('button', { name: 'Check related decisions' })).toBeNull();
  change('Category', 'decision');
  fireEvent.click(check());
  expect(await screen.findByText('Same wording')).toBeVisible();
  change('Text', other);
  expect(screen.queryByText('Same wording')).toBeNull();
  fireEvent.click(check());
  const [button] = await screen.findAllByText('Open decision');
  if (!button) throw new Error('Missing decision');
  fireEvent.click(button);
  expect(screen.getByRole('dialog', { name: 'Compare decisions' })).toBeVisible();
  rerender(
    view({ ...ALICE, caller: { ...ALICE.caller, actor: 'person:bob', chain: ['person:bob'] } }),
  );
  expect(onCancel).toHaveBeenCalledOnce();
  expect(screen.queryByText(raw(other))).toBeNull();
  expect(screen.queryByDisplayValue(other)).toBeNull();
  expect(transport.appends()).toHaveLength(0);
});

async function compareInCapture(
  prepare?: (memory: Awaited<ReturnType<typeof open>>) => Promise<void>,
) {
  const memory = await open();
  memory.rival('person/alice', 'notes/spending.md', raw('Choose the budget'), 'Spending');
  change('Topic', 'Spending');
  change('Where or when was this said?', 'Budget meeting');
  const save = screen.getByRole('button', { name: 'Save' });
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'));
  await prepare?.(memory);
  fireEvent.click(check());
  const match = (await screen.findByText('Same wording')).closest('li');
  if (!match) throw new Error('Missing decision');
  fireEvent.click(within(match).getByText('Open decision'));
  return { ...memory, save, back: screen.getByRole('button', { name: 'Back to draft' }) };
}

async function returnedDraft() {
  const memory = await compareInCapture();
  fireEvent.click(memory.back);
  await waitFor(() => expect(memory.save).not.toHaveAttribute('aria-disabled'));
  return memory;
}

const comparedNote = 'notes/returns.md';
const update = () => screen.findByRole('region', { name: 'Updated comparison' });

it.each(['unchanged', 'removed', 'shorter copy'])(
  'checks every replacement ID beyond the three displayed (%s)',
  async (scenario) => {
    const count = scenario === 'shorter copy' ? 2 : 4;
    const { back, save, edit, api, transport } = await compareInCapture(async (memory) => {
      for (let i = 1; i <= count; i++) {
        memory.rival(
          'org',
          comparedNote,
          raw(`Change ${String(i)} [[Returns#^${memory.idOf(words)}]]`).replace(
            '[decision]',
            '[supersedes]',
          ),
        );
      }
      if (scenario === 'shorter copy') {
        const search = await memory.api.call('search', { query: 'refund', vault: ['org'] });
        const hit = search.hits?.find((h) => h.line?.loc.line_id === memory.idOf(words));
        if (!hit?.line?.superseded_by) throw new Error('No replacements');
        hit.superseded_by = hit.line.superseded_by;
        hit.line.superseded_by = hit.superseded_by.slice(0, 1);
        vi.spyOn(memory.api, 'call').mockResolvedValueOnce(search);
      }
    });
    const preview = screen.getByRole('dialog', { name: 'Compare decisions' });
    expect(within(preview).getAllByText(/^Replacement ·/)).toHaveLength(Math.min(count, 3));
    fireEvent.click(back);
    await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'));
    if (scenario === 'removed')
      edit('org', comparedNote, (line) => (line.includes('Change 4') ? raw('Withdrawn') : line));
    if (scenario === 'shorter copy') {
      const read = await api.call('read', {
        vault: 'org',
        note: comparedNote,
        verbosity: 'detailed',
      });
      const selected = read.lines?.find((l) => l.superseded_by?.length);
      if (!selected?.superseded_by || !selected.loc.lines) throw new Error('No replacements');
      read.superseded = [{ line: selected.loc.lines[0], by: selected.superseded_by }];
      selected.superseded_by = selected.superseded_by.slice(0, 1);
      vi.spyOn(api, 'call').mockResolvedValueOnce(read);
    }
    fireEvent.click(save);
    if (scenario === 'removed') {
      expect(await update()).toHaveTextContent('no longer listed');
      expect(transport.appends()).toHaveLength(0);
      fireEvent.click(screen.getByText('Use updated comparison'));
      fireEvent.click(save);
    }
    await screen.findByRole('dialog', { name: 'Memory saved' });
    expect(transport.appends()).toHaveLength(1);
  },
);

it('does not offer a comparison with incomplete replacement identities', async () => {
  const hit = (await fakeMemory(seed).api.call('search', { query: 'refund' })).hits?.[0];
  if (!hit?.line) throw new Error('Missing decision');
  hit.superseded_by = [{ ...hit.line.loc, cut: true }];
  await open(() => ({ more: false, hits: [hit] }));
  fireEvent.click(check());
  expect(await screen.findByText(/check was incomplete/)).toBeVisible();
  expect(screen.getByText(/Cannot compare/)).toBeVisible();
  expect(screen.queryByText('Open decision')).toBeNull();
});

it('ignores an edit to another result and finds the selected line after it moves across pages', async () => {
  const { save, edit, rehead, transport } = await returnedDraft();
  edit('org', comparedNote, (line) => (line === raw(other) ? raw('Changed elsewhere') : line));
  rehead('org', comparedNote, Array<string>(401).fill(''));
  fireEvent.click(save);
  await screen.findByRole('dialog', { name: 'Memory saved' });
  expect(transport.appends()).toHaveLength(1);
});

it('detects a correction from another note even when the original checksum stays the same', async () => {
  const { save, api, rival, idOf, transport, switchSession } = await returnedDraft();
  const correction = 'notes/revised.md';
  rival(
    'org',
    correction,
    raw(`Raise to $900 [[Returns#^${idOf(words)}]]`).replace('[decision]', '[supersedes]'),
  );
  const read = (note: string) => api.call('read', { vault: 'org', note, verbosity: 'detailed' });
  const original = await read(comparedNote);
  const by = (await read(correction)).lines?.[0]?.loc;
  const selected = original.lines?.find((l) => l.loc.line_id === idOf(words));
  if (!by || !selected) throw new Error('Missing decision');
  selected.superseded_by = [by];
  vi.spyOn(api, 'call').mockResolvedValueOnce(original);
  fireEvent.click(save);
  expect(await update()).toHaveTextContent('Raise to $900');
  switchSession({ ...ALICE, vaults: { ...ALICE.vaults, read: ['person/alice'] } });
  expect(screen.queryByText(/Raise to/)).toBeNull();
  expect(screen.queryByText(raw(words))).toBeNull();
  expect(screen.getByLabelText('What should be remembered?')).toHaveValue(words);
  expect(save).toHaveAttribute('aria-disabled', 'true');
  expect(transport.appends()).toHaveLength(0);
});

it('checks just the opened decision on every save, including after editing and renewed review', async () => {
  const { save, rival, transport, idOf, api } = await returnedDraft();
  const revised = words + ' per order';
  change('What should be remembered?', revised);
  const field = screen.getByLabelText<HTMLTextAreaElement>('What should be remembered?');
  field.setSelectionRange(4, 10, 'backward');
  const correct = (amount: string) =>
    rival(
      'org',
      comparedNote,
      raw(`Use ${amount} [[Returns#^${idOf(words)}]]`).replace('[decision]', '[supersedes]'),
    );
  correct('$900');
  fireEvent.click(save);
  fireEvent.click(save);
  const changed = await update();
  expect(changed).toHaveTextContent('Use $900');
  expect(changed).toHaveTextContent(revised);
  expect(changed).not.toHaveTextContent(other);
  expect(save).toHaveAttribute('aria-disabled', 'true');
  fireEvent.keyDown(field, { key: 'Enter', ctrlKey: true });
  expect(transport.appends()).toHaveLength(0);
  fireEvent.click(within(changed).getByText('Use updated comparison'));
  expect(field).toHaveFocus();
  expect([field.selectionStart, field.selectionEnd, field.selectionDirection]).toEqual([
    4,
    10,
    'backward',
  ]);
  correct('$950');
  fireEvent.click(save);
  expect(await update()).toHaveTextContent('Use $950');
  fireEvent.click(screen.getByText('Use updated comparison'));
  expect(transport.appends()).toHaveLength(0);
  fireEvent.click(save);
  fireEvent.click(save);
  await screen.findByRole('dialog', { name: 'Memory saved' });
  expect(transport.appends()).toHaveLength(1);
  expect(transport.appends()[0]?.args.observations).toMatchObject([{ text: revised }]);
  expect(api.calls.filter((c) => c.tool === 'search')).toHaveLength(1);
});

it('requires a deliberate return from a withdrawn decision and never substitutes another hit', async () => {
  const { save, edit, transport } = await returnedDraft();
  edit('org', comparedNote, (line) => (line === raw(words) ? raw('Different decision') : line));
  fireEvent.click(save);
  const changed = await update();
  expect(changed).toHaveTextContent('no longer in this note');
  expect(changed).not.toHaveTextContent(other);
  expect(changed).not.toHaveTextContent('Different decision');
  fireEvent.click(within(changed).getByText('Continue without this comparison'));
  expect(transport.appends()).toHaveLength(0);
  fireEvent.click(save);
  await screen.findByRole('dialog', { name: 'Memory saved' });
  expect(transport.appends()).toHaveLength(1);
});

it.each(['denied', 'missing', 'cut', 'redirect', 'empty details', 'no details'])(
  'keeps the selection and draft after a %s comparison read',
  async (failure) => {
    const { save, sessionCheck, api, transport } = await returnedDraft();
    const read = await api.call('read', {
      vault: 'org',
      note: comparedNote,
      verbosity: 'detailed',
    });
    const before = api.calls.length;
    if (failure === 'denied')
      sessionCheck.mockResolvedValueOnce({
        ...ALICE,
        vaults: { ...ALICE.vaults, read: ['person/alice'] },
      });
    else if (failure === 'missing')
      vi.spyOn(api, 'call').mockRejectedValueOnce(new ApiError(404, 'not_found', 'private detail'));
    else if (failure === 'cut') vi.spyOn(api, 'call').mockResolvedValueOnce({ ...read, cut: true });
    else if (failure === 'redirect')
      vi.spyOn(api, 'call').mockResolvedValueOnce({
        ...read,
        loc: { ...read.loc, note: 'notes/private.md' },
      });
    else {
      if (failure === 'empty details') read.lines = [];
      else delete read.lines;
      vi.spyOn(api, 'call').mockResolvedValueOnce(read);
    }
    fireEvent.click(save);
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Could not verify the compared decision',
    );
    expect(screen.queryByText(/private detail|private\.md|no longer in this note/i)).toBeNull();
    expect(screen.getByLabelText('What should be remembered?')).toHaveValue(words);
    expect(transport.appends()).toHaveLength(0);
    if (failure === 'denied') expect(api.calls.slice(before)).toEqual([]);
    fireEvent.click(save);
    await screen.findByRole('dialog', { name: 'Memory saved' });
    expect(transport.appends()).toHaveLength(1);
  },
);

it.each(['cancel', 'caller', 'permissions'])(
  'drops a late comparison read after a change of %s',
  async (why) => {
    const { save, api, transport, switchSession } = await returnedDraft();
    const read = await api.call('read', {
      vault: 'org',
      note: comparedNote,
      verbosity: 'detailed',
    });
    let finish = () => {};
    const pending = new Promise<typeof read>((resolve) => {
      finish = () => resolve(read);
    });
    const call = vi.spyOn(api, 'call').mockReturnValueOnce(pending);
    fireEvent.click(save);
    await waitFor(() => expect(call).toHaveBeenCalledOnce());
    if (why === 'cancel') {
      fireEvent.click(screen.getByText('Cancel'));
      act(() => {
        requestCapture();
      });
      await screen.findByLabelText('What should be remembered?');
      change('What should be remembered?', other);
    } else if (why === 'caller') {
      switchSession({
        ...ALICE,
        caller: { ...ALICE.caller, actor: 'person:bob', chain: ['person:bob'] },
      });
    } else switchSession({ ...ALICE, vaults: { ...ALICE.vaults, read: ['person/alice'] } });
    await act(async () => {
      finish();
      await pending;
    });
    expect(transport.appends()).toHaveLength(0);
    if (why === 'caller') expect(screen.queryByDisplayValue(words)).toBeNull();
    else
      expect(screen.getByLabelText('What should be remembered?')).toHaveValue(
        why === 'cancel' ? other : words,
      );
  },
);

it('rechecks the destination if an edit unmounts the open comparison', async () => {
  const { save, sessionCheck, transport } = await compareInCapture();
  change('What should be remembered?', other);
  expect(screen.queryByRole('dialog', { name: 'Compare decisions' })).toBeNull();
  await waitFor(() => expect(sessionCheck).toHaveBeenCalledOnce());
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'));
  expect(screen.getByLabelText('What should be remembered?')).toHaveValue(other);
  expect(transport.appends()).toHaveLength(0);
});

it('guards the write itself during comparison and before confirming a change', async () => {
  const { api, transport, rival } = fakeMemory(seed);
  vi.spyOn(api, 'session').mockResolvedValue(ALICE);
  const vault = 'person/alice';
  const note = 'notes/spending.md';
  rival(vault, note, raw('Choose the budget'), 'Spending');
  const { result } = renderHook(
    () =>
      useComposer({ kind: 'new', vault, note, title: 'Spending', checksum: '' }, (d) => ({
        ...d,
        category: 'decision',
        text: words,
        evidence: 'unsourced',
        unsourced: 'Meeting',
      })),
    { wrapper: ({ children }) => signedIn(children, { api, transport, session: ALICE }) },
  );
  await waitFor(() => expect(result.current.phase).toBe('ready'));
  act(() => {
    result.current.decision.open();
  });
  await act(async () => {
    await result.current.submit();
  });
  expect(transport.appends()).toHaveLength(0);
  rival(vault, note, raw('Raise the budget'));
  act(() => {
    result.current.decision.back();
  });
  await waitFor(() => expect(result.current.decision.confirm).toBeDefined());
  await act(async () => {
    await result.current.submit();
  });
  expect(transport.appends()).toHaveLength(0);
  act(() => {
    result.current.decision.confirm?.();
  });
  await act(async () => {
    await result.current.submit();
  });
  expect(transport.appends()).toHaveLength(1);
});

it('shows an intervening correction before allowing one save against the new revision', async () => {
  const { save, back, rival, transport, idOf } = await compareInCapture();
  const correction = raw(`Raise the budget [[Spending#^${idOf('Choose the budget')}]]`).replace(
    '[decision]',
    '[supersedes]',
  );
  rival('person/alice', 'notes/spending.md', correction);
  fireEvent.click(back);
  expect(save).toHaveAttribute('aria-disabled', 'true');
  fireEvent.keyDown(save, { key: 'Enter', ctrlKey: true });
  const diff = await screen.findByRole('region', { name: 'What changed' });
  expect(diff).toHaveTextContent('Raise the budget');
  fireEvent.click(save);
  expect(transport.appends()).toHaveLength(0);
  fireEvent.click(within(diff).getByRole('button', { name: 'Keep this destination' }));
  fireEvent.click(save);
  fireEvent.click(save);
  await screen.findByRole('dialog', { name: 'Memory saved' });
  expect(transport.appends()).toHaveLength(1);
  expect(transport.appends()[0]?.args).toMatchObject({
    vault: 'person/alice',
    note: 'notes/spending.md',
    observations: [{ text: words, unsourced: 'Budget meeting' }],
  });
});

it('returns from a comparison when only the concise destination fits', async () => {
  const { transport, save, back } = await compareInCapture();
  const read = transport.read.bind(transport);
  transport.read = async (args, id, signal) => {
    const page = await read(args, id, signal);
    return args.verbosity === 'detailed' ? { ...page, cut: true } : page;
  };
  fireEvent.click(back);
  await waitFor(() => expect(save).not.toHaveAttribute('aria-disabled'));
  expect(transport.calls.at(-1)).toMatchObject({ op: 'read', args: { verbosity: 'concise' } });
  expect(transport.appends()).toHaveLength(0);
});

it.each(['write', 'read', 'missing', 'network', 'redirect', 'cut'])(
  'keeps save off after a failed return check (%s)',
  async (failure) => {
    const { sessionCheck, transport, save, back } = await compareInCapture();
    if (failure === 'missing')
      vi.spyOn(transport, 'read').mockRejectedValue(
        new ApiError(404, 'not_found', 'Not available'),
      );
    else if (failure === 'network') sessionCheck.mockRejectedValue(new Error('Private details'));
    else if (failure === 'cut') sessionCheck.mockResolvedValue({ ...ALICE, cut: true });
    else if (failure === 'redirect')
      vi.spyOn(transport, 'read').mockResolvedValue({
        loc: { vault: 'person/alice', note: 'notes/different.md', checksum: 'other' },
        text: '',
        truncated: false,
      });
    else
      sessionCheck.mockResolvedValue({
        ...ALICE,
        vaults: { ...ALICE.vaults, [failure]: ['org'] },
      });
    fireEvent.click(back);
    await screen.findByRole('alert');
    expect(screen.queryByText(/Private details/)).toBeNull();
    expect(screen.queryByText(/Same wording/)).toBeNull();
    expect(screen.getByLabelText('What should be remembered?')).toHaveValue(words);
    expect(save).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(save);
    fireEvent.keyDown(save, { key: 'Enter', metaKey: true });
    expect(transport.appends()).toHaveLength(0);
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('dialog')).toBeNull();
  },
);

it('withdraws the comparison and the whole capture on a caller switch', async () => {
  const { api, switchSession, transport } = await compareInCapture();
  const before = api.calls.filter((c) => c.tool === 'graph').length;
  switchSession({
    ...ALICE,
    caller: { ...ALICE.caller, actor: 'person:bob', chain: ['person:bob'] },
  });
  expect(screen.queryByText(raw(words))).toBeNull();
  expect(screen.queryByDisplayValue(words)).toBeNull();
  expect(screen.queryByDisplayValue('Spending')).toBeNull();
  act(() => {
    requestCapture();
  });
  await screen.findByLabelText('What should be remembered?');
  expect(api.calls.filter((c) => c.tool === 'graph')).toHaveLength(before + 1);
  switchSession(ALICE);
  expect(screen.queryByDisplayValue(words)).toBeNull();
  expect(transport.appends()).toHaveLength(0);
});

it('returns by keyboard to the full draft selection, retaining source and target until cancel', async () => {
  const { api, transport } = fakeMemory(seed);
  const sessionCheck = vi.spyOn(api, 'session').mockResolvedValue(ALICE);
  const cancel = vi.fn();
  const user = userEvent.setup();
  render(
    signedIn(
      <Composer
        request={{
          kind: 'new',
          vault: 'team/launch',
          note: 'notes/budget.md',
          title: '',
          checksum: '',
        }}
        onDone={vi.fn()}
        onCancel={cancel}
      />,
      { api, transport, session: ALICE },
    ),
  );
  change('Category', 'decision');
  change('Text', words);
  await waitFor(() => expect(screen.getByLabelText('Title')).toBeEnabled());
  change('Title', 'Budget');
  change('Source 1 title', 'Launch call 2026-12-17');
  change('Source 1 place', 'm9');
  const field = screen.getByLabelText<HTMLTextAreaElement>('Text');
  field.focus();
  field.setSelectionRange(3, 10, 'backward');
  fireEvent.click(check());
  (await screen.findAllByText('Open decision'))[0]?.focus();
  await user.keyboard('{Enter}');
  const back = screen.getByRole('button', { name: 'Back to draft' });
  expect(back).toHaveFocus();
  await user.tab();
  expect(back).toHaveFocus();
  await user.keyboard('{Control>}{Enter}{/Control}');
  expect(transport.appends()).toHaveLength(0);
  await user.keyboard('{Escape}');
  expect(cancel).not.toHaveBeenCalled();
  expect(field).toHaveFocus();
  expect([field.selectionStart, field.selectionEnd, field.selectionDirection]).toEqual([
    3,
    10,
    'backward',
  ]);
  await waitFor(() => expect(sessionCheck).toHaveBeenCalled());
  expect(screen.getByLabelText('Vault')).toHaveValue('team/launch');
  expect(screen.getByLabelText('Note')).toHaveValue('notes/budget.md');
  expect(screen.getByLabelText('Title')).toHaveValue('Budget');
  expect(screen.getByLabelText('Source 1 title')).toHaveValue('Launch call 2026-12-17');
  expect(screen.getByLabelText('Source 1 place')).toHaveValue('m9');
  await user.keyboard('{Escape}');
  expect(cancel).toHaveBeenCalledTimes(1);
  expect(transport.appends()).toHaveLength(0);
});

it('can cancel before the access check finishes without reading or writing afterwards', async () => {
  const { sessionCheck, transport, save, back } = await compareInCapture();
  let finish = () => {};
  sessionCheck.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = () => resolve(ALICE);
      }),
  );
  const reads = () => transport.calls.filter((c) => c.op === 'read');
  const count = reads().length;
  fireEvent.click(back);
  await waitFor(() => expect(sessionCheck).toHaveBeenCalledTimes(1));
  expect(save).toHaveAttribute('aria-disabled', 'true');
  fireEvent.keyDown(save, { key: 'Enter', ctrlKey: true });
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  await act(async () => {
    finish();
    await Promise.resolve();
  });
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(reads()).toHaveLength(count);
  expect(transport.appends()).toHaveLength(0);
});

it('closes the preview when visibility changes without switching the destination', async () => {
  const { switchSession, transport, save } = await compareInCapture();
  switchSession({ ...ALICE, vaults: { read: ['team/launch'], write: ['team/launch'] } });
  expect(screen.queryByText(raw(words))).toBeNull();
  expect(screen.queryByText('Same wording')).toBeNull();
  expect(screen.getByLabelText('Topic')).toHaveValue('Spending');
  expect(save).toHaveAttribute('aria-disabled', 'true');
  fireEvent.click(save);
  expect(transport.appends()).toHaveLength(0);
});
