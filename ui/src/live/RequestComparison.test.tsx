import { act, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { finishedCall } from './fixture';
import { TraceDrawer } from './TraceDrawer';
import type { LiveEvent, LiveSource, StreamHandlers } from './types';
import { useLiveTrace } from './useLiveTrace';

const timetable = { kind: 'note', vault: 'org', note: 'timetable.md' };
const original = { ...timetable, line_id: 'aaaabbbbcccc' };
const correction = { ...timetable, line_id: '111122223333' };
const other = { ...original, vault: 'team/rail' };
const commit = { kind: 'commit', repo: 'rails', commit: 'f'.repeat(40) };

function search(seq: number, session: string, fields: Partial<LiveEvent> = {}) {
  return finishedCall({
    seq,
    session,
    tool: 'search',
    t: '2026-12-21T10:00:00.000Z',
    args_summary: 'Alder departure',
    ...fields,
  });
}

const before = search(1, 'first', {
  touched: [
    { ...original, rank: 1 },
    { ...other, rank: 2 },
    { ...commit, rank: 3 },
  ],
  counts: { hits: 3 },
});
const write = search(3, 'writer', {
  tool: 'note_append',
  write: { ...timetable, line_ids: [correction.line_id] },
});
const after = search(5, 'second', {
  touched: [
    { ...correction, rank: 1 },
    { ...commit, rank: 2 },
    { ...original, rank: 3 },
  ],
  counts: { hits: 3 },
});

function Drawer({
  source,
  viewer,
  open = true,
}: {
  source: LiveSource;
  viewer: string;
  open?: boolean;
}) {
  const trace = useLiveTrace(source, [viewer]);
  return (
    <TraceDrawer
      trace={trace}
      open={open}
      onOpenChange={() => undefined}
      onSelect={() => {
        throw new Error('Unexpected Atlas navigation');
      }}
    />
  );
}

function load(...events: LiveEvent[]) {
  let stream: StreamHandlers;
  const source: LiveSource = {
    start(handlers) {
      stream = handlers;
      for (const event of events) handlers.onEvent(event);
      handlers.onOpen();
    },
  };
  const { rerender } = render(<Drawer source={source} viewer="person:ada" />);
  return {
    send: (action: (handlers: StreamHandlers) => void) => act(() => action(stream)),
    show: (open: boolean) => rerender(<Drawer source={source} viewer="person:ada" open={open} />),
    switchViewer: () => rerender(<Drawer source={source} viewer="person:lee" />),
  };
}

const chooser = () => screen.getByRole('combobox', { name: 'Session' });
const choose = (value: string) => fireEvent.change(chooser(), { target: { value } });
const button = (name: string) => screen.getByRole('button', { name });
const panel = () => screen.getByRole('region', { name: 'Request comparison' });

function compare(second = 5) {
  choose('first');
  fireEvent.click(button('Inspect request #1'));
  fireEvent.click(button('Compare across sessions'));
  choose('second');
  fireEvent.click(button(`Inspect request #${String(second)}`));
  fireEvent.click(button('Compare with #1'));
  return panel();
}

describe('comparing visible requests across sessions', () => {
  it('compares the Alder searches around a correction by keyboard, even in reverse order', async () => {
    const user = userEvent.setup();
    const { send } = load(after, write, before, search(6, 'second'));
    button('Inspect request #5').focus();
    await user.keyboard('{Enter}{Tab}');
    expect(button('Compare across sessions')).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(chooser()).toHaveFocus();
    fireEvent.click(button('Inspect request #6'));
    expect(screen.queryByRole('button', { name: 'Compare with #5' })).toBeNull();
    await user.selectOptions(chooser(), 'first');
    button('Inspect request #1').focus();
    await user.keyboard('{Enter}{Tab}{Enter}');
    const view = panel();
    expect(view).toHaveFocus();
    expect(view).toHaveTextContent(/#1 search.*#5 search/);
    expect(view).toHaveTextContent('Query summaries match');
    expect(view).not.toHaveTextContent('Alder departure');
    expect(view).toHaveTextContent('vault team/rail');
    const rows = within(view).getAllByRole('row');
    expect(rows.find((row) => row.textContent.includes(commit.commit))).toHaveTextContent(
      /Rank 3.*Rank 2/,
    );
    expect(rows.find((row) => row.textContent.includes('team/rail · timetable'))).toHaveTextContent(
      /Rank 2.*Not listed/,
    );
    expect(rows.find((row) => row.textContent.includes(correction.line_id))).toHaveTextContent(
      /Not listed.*Rank 1/,
    );
    expect(view).toHaveTextContent(/#3.*111122223333/);
    expect(view).toHaveTextContent('Skipped results');
    send((h) => {
      h.onLost();
      h.onOpen();
      h.onGap();
    });
    expect(view).toHaveTextContent('Reconnected');
    expect(view).toHaveTextContent('Gap in trace');
    await user.click(button('Clear comparison'));
    expect(view).not.toBeInTheDocument();
    expect(chooser()).toHaveFocus();
  });

  it('omits hidden, failed and out-of-interval writes, including after toggling own calls', () => {
    const hidden = {
      ...write,
      seq: 2,
      via: 'ui' as const,
      chain: ['person:ada'],
      write: { ...timetable, note: 'hidden.md', line_ids: ['deadbeef0000'] },
    };
    load(before, hidden, write, { ...hidden, seq: 4, ok: false, chain: ['agent:worker'] }, after, {
      ...hidden,
      seq: 6,
      chain: ['agent:worker'],
    });
    const own = screen.getByLabelText('Show my own calls');
    fireEvent.click(own);
    expect(compare()).toHaveTextContent('hidden.md');
    fireEvent.click(own);
    expect(screen.queryByRole('region', { name: 'Request comparison' })).toBeNull();
    const view = compare();
    expect(view).not.toHaveTextContent(/hidden.md|deadbeef0000/);
    expect(view).toHaveTextContent('#3');
  });

  it('distinguishes failed, missing and empty answers without exposing failed references', () => {
    load(
      { ...before, ok: false, error: { code: 'refused', message: 'private' } },
      search(5, 'second', { counts: { hits: 0 } }),
    );
    const view = compare();
    expect(view).toHaveTextContent('Request failed');
    expect(view).toHaveTextContent('0 visible hits');
    expect(view).not.toHaveTextContent(/private|timetable|team\/rail|summaries match/);
    expect(view).toHaveTextContent('No visible writes recorded');
  });

  it('does not claim a miss when the other result is missing', () => {
    load(before, finishedCall({ seq: 5, session: 'second', tool: 'search' }));
    const view = compare();
    expect(view).toHaveTextContent('Count unavailable');
    expect(view).toHaveTextContent('Unknown');
    expect(view).not.toHaveTextContent(/0 visible hits|Not listed/);
  });

  it('shows incomplete answers and writes without inventing an identifier or a reason', () => {
    load(before, search(2, 'writer', { tool: 'note_append' }), {
      ...after,
      args_summary: 'Different question',
      counts: { hits: 7 },
    });
    const view = compare();
    expect(view).toHaveTextContent('Query summaries differ');
    expect(view).not.toHaveTextContent('Different question');
    expect(view).toHaveTextContent('Only 3 locations listed');
    expect(view).toHaveTextContent('Write details unavailable');
    expect(view).not.toHaveTextContent('No visible writes');
  });

  it('orders and bounds intervening writes even when a third session arrives late', () => {
    const { send } = load(before, { ...after, seq: 50 });
    compare(50);
    send((h) => {
      for (let seq = 22; seq >= 2; seq--) h.onEvent({ ...write, seq });
      h.onGap('limit');
    });
    expect(panel()).toHaveTextContent(/#2 .*#21 .*Showing the first 20 of 21 writes/);
    expect(panel()).not.toHaveTextContent('#22');
    expect(panel()).toHaveTextContent('History limit reached');
  });

  it('keeps incomplete identifiers separate even when the visible fields coincide', () => {
    const partial = { kind: 'note', vault: 'org' };
    load(
      { ...before, touched: [{ ...partial, rank: 1 }] },
      { ...after, touched: [{ ...partial, rank: 2 }] },
    );
    const view = compare();
    expect(within(view).getAllByText('Identifier unavailable')).toHaveLength(2);
    expect(within(view).getAllByText('Only 1 location listed.')).toHaveLength(2);
    expect(within(view).getAllByText('Unknown')).toHaveLength(2);
  });

  it('keeps repeated unranked locations in order across reads and clears on session navigation', () => {
    const read = { tool: 'read', subject: timetable, counts: { lines: 3 } };
    load(
      { ...before, ...read, touched: [original, correction, original] },
      { ...after, ...read, touched: [original, original, correction] },
    );
    const view = compare();
    const rows = within(view).getAllByRole('row');
    expect(rows).toHaveLength(4);
    expect(rows[1]).toHaveTextContent(/aaaabbbbcccc.*Item 1.*Item 1/);
    expect(rows[3]).toHaveTextContent(/aaaabbbbcccc.*Item 3.*Item 2/);
    expect(view).not.toHaveTextContent(/Query summaries|Rank/);
    choose('first');
    expect(view).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Clear comparison' })).toBeNull();
  });

  it('discards a comparison on close', () => {
    const { show } = load(before, after);
    compare();
    show(false);
    show(true);
    expect(screen.queryByRole('region', { name: 'Request comparison' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Clear comparison' })).toBeNull();
  });

  it.each(['viewer', 'reset', 'refusal', 'replay', 'eviction'])(
    'forgets both selections on %s',
    (reason) => {
      const { send, switchViewer } = load(before, after);
      const view = compare();
      if (reason === 'viewer') switchViewer();
      if (reason === 'reset')
        send((h) => {
          h.onReset();
          h.onEvent({ ...before });
          h.onEvent({ ...after });
        });
      if (reason === 'refusal') send((h) => h.onLost(undefined, true));
      if (reason === 'replay') fireEvent.click(button('Replay this session'));
      if (reason === 'eviction') {
        send((h) => {
          for (let seq = 6; seq < 1005; seq++) h.onEvent(search(seq, 'third'));
        });
        expect(screen.getByText(/no longer visible/i)).toBeInTheDocument();
        choose('');
        expect(screen.queryByText(/no longer visible/i)).toBeNull();
      }
      expect(view).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Clear comparison' })).toBeNull();
    },
  );
});
