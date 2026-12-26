import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import type { SearchResult } from '../api/generated';
import { CaptureHost, requestCapture } from './capture';
import { Composer } from './Composer';
import { ALICE, fakeApi, fakeMemory, signedIn } from './testing';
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
  const same = within(list).getByText('Same wording').closest('li');
  if (!same) throw new Error('Missing decision');
  fireEvent.click(within(same).getByText('Open decision'));
  expect(within(list).getByText(raw(words))).toBeVisible();
  expect(list).toHaveTextContent('org');
  expect(list).toHaveTextContent('notes/returns.md');
  expect(screen.getByLabelText('What should be remembered?')).toHaveValue(words);
  expect(screen.getByLabelText('Topic')).toHaveValue('Spending');
  expect(screen.getByLabelText('Where or when was this said?')).toHaveValue('Budget meeting');
  expect(transport.appends()).toHaveLength(0);
  fireEvent.click(save);
  fireEvent.keyDown(save, { key: 'Enter', ctrlKey: true });
  await screen.findByRole('dialog', { name: 'Memory saved' });
  expect(transport.appends()).toHaveLength(1);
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
});

it('also offers the check for a new decision in the full composer', async () => {
  const { api, transport } = fakeMemory(seed);
  render(
    signedIn(
      <Composer
        request={{ kind: 'new', vault: 'person/alice', note: '', title: '', checksum: '' }}
        onDone={vi.fn()}
        onCancel={vi.fn()}
      />,
      { api, transport, session: ALICE },
    ),
  );
  change('Text', words);
  expect(screen.queryByRole('button', { name: 'Check related decisions' })).toBeNull();
  change('Category', 'decision');
  fireEvent.click(check());
  expect(await screen.findByText('Same wording')).toBeVisible();
  change('Text', other);
  expect(screen.queryByText('Same wording')).toBeNull();
  expect(transport.appends()).toHaveLength(0);
});
