import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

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
        query: 'set the refund limit to',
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

it('bounds the list and ignores replaced lines and hits outside the caller’s vaults', async () => {
  const memory = fakeMemory(seed);
  const { hits = [] } = await memory.api.call('search', { query: 'refund' });
  const first = hits[0];
  if (!first?.line) throw new Error('Missing decision');
  const extra = [1, 2, 3, 4].map((n) => {
    const loc = { ...first.line?.loc, line_id: String(n) };
    return { ...first, loc, text: [raw(words)], line: { ...first.line, loc } };
  });
  await open(() => ({
    more: true,
    hits: [{ ...first, superseded_by: [first.loc] }, hits.at(-1), ...extra],
  }));
  fireEvent.click(check());
  const list = await screen.findByRole('list', { name: 'Related decisions' });
  expect(within(list).getAllByRole('listitem')).toHaveLength(3);
  expect(list).not.toHaveTextContent(other);
  expect(list).not.toHaveTextContent('private.md');
  expect(screen.getByText(/check was incomplete/)).toBeVisible();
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
