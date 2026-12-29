import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { finishedCall } from './fixture';
import { createLiveSource } from './source';
import { TraceDrawer } from './TraceDrawer';
import type { LiveEvent, LiveSource, StreamHandlers } from './types';
import { useLiveTrace } from './useLiveTrace';

const target = { kind: 'note', vault: 'org', note: 'timetable.md' };
const old = 'abcdef012345';
const correction = 'fedcba543210';
const commit = 'a'.repeat(40);

function call(seq: number, fields: Partial<LiveEvent>) {
  return finishedCall({
    tool: 'search',
    seq,
    t: '2026-12-21T10:00:00.000Z',
    ...fields,
  });
}

const lookup = call(2, {
  args_summary: 'private query',
  counts: { hits: 3 },
  touched: [
    { ...target, rank: 1, line_id: old },
    { kind: 'commit', repo: 'rail', commit, rank: 2 },
  ],
});

function append(seq: number, id: string, vault = target.vault) {
  return call(seq, {
    tool: 'note_append',
    write: { vault, note: target.note, line_ids: [id] },
  });
}

function Drawer({ source, open = true }: { source: LiveSource; open?: boolean }) {
  const trace = useLiveTrace(source, ['person:ada']);
  return (
    <TraceDrawer
      trace={trace}
      open={open}
      onOpenChange={() => undefined}
      onSelect={() => {
        throw new Error('Inspection must not navigate to the Atlas');
      }}
    />
  );
}

function load(...events: LiveEvent[]) {
  let stream: StreamHandlers;
  render(
    <Drawer
      source={{
        start(handlers) {
          stream = handlers;
          for (const event of events) handlers.onEvent(event);
          handlers.onOpen();
        },
      }}
    />,
  );
  return (send: (handlers: StreamHandlers) => void) =>
    act(() => {
      send(stream);
    });
}

function inspect(seq: number) {
  fireEvent.click(screen.getByRole('button', { name: `Inspect request #${String(seq)}` }));
  return screen.getByRole('region', { name: 'Request evidence' });
}

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('request evidence in the trace drawer', () => {
  it('keeps one tool action per write in the live log', () => {
    load(append(1, correction));
    expect(screen.getAllByRole('button', { name: /note_append/ })).toHaveLength(1);
  });

  it('orders a lookup, read and correction by sequence and isolates simultaneous clients', () => {
    const read = call(3, { tool: 'read', subject: target });
    const change = append(5, correction);
    const send = load(
      change,
      { ...append(6, 'bbbbbbbbbbbb'), session: 'second', client: 'other' },
      append(1, '111111111111'),
      read,
      lookup,
      change,
      append(4, '444444444444', 'team/another'),
      { ...append(7, '777777777777'), ok: false },
      { ...append(8, '888888888888'), via: 'ui', chain: ['person:ada'] },
    );
    const chooser = screen.getByRole('combobox', { name: 'Session' });
    fireEvent.change(chooser, { target: { value: lookup.session } });
    const panel = inspect(2);
    expect(panel).toHaveTextContent('3 visible hits');
    expect(panel).toHaveTextContent('org');
    expect(panel).toHaveTextContent(old);
    expect(panel).toHaveTextContent(commit);
    expect(panel).toHaveTextContent('Use unknown');
    expect(panel).toHaveTextContent(/#3 read.*#5 note_append.*fedcba543210/);
    expect(panel.textContent.split(correction)).toHaveLength(2);
    expect(panel).not.toHaveTextContent(
      /private query|bbbbbbbbbbbb|111111111111|444444444444|777777777777|888888888888/,
    );
    send((h) => h.onEvent(append(9, '999999999999')));
    expect(panel).toHaveTextContent('999999999999');
    fireEvent.change(chooser, { target: { value: 'second' } });
    expect(panel).not.toBeInTheDocument();
  });

  it('distinguishes hidden or missing evidence, zero visible hits and refusal', () => {
    load(
      call(1, {}),
      lookup,
      call(3, { counts: { hits: 0 } }),
      call(4, {
        ok: false,
        error: { code: 'unauthorized', message: 'private error' },
        args_summary: 'private target',
        subject: target,
        touched: lookup.touched ?? [],
      }),
      call(5, { tool: 'read', subject: target, ok: false }),
    );
    expect(inspect(1)).toHaveTextContent('Count unavailable');
    expect(inspect(2)).toHaveTextContent('No later successful read or write observed');
    const empty = inspect(3);
    expect(empty).toHaveTextContent('0 visible hits');
    expect(empty).not.toHaveTextContent('Returned identifiers unavailable');
    expect(empty).toHaveTextContent('No note or file to compare');
    const failed = inspect(4);
    expect(failed).toHaveTextContent('Request failed');
    expect(failed).not.toHaveTextContent(/private|timetable|0 visible hits/);
  });

  it('shows only replayed steps and forgets a selection when the file resets', () => {
    vi.useFakeTimers();
    const send = load(lookup, append(3, correction));
    fireEvent.click(screen.getByRole('button', { name: 'Replay this session' }));
    const panel = inspect(2);
    expect(panel).not.toHaveTextContent(correction);
    act(() => {
      vi.advanceTimersByTime(400);
    });
    expect(panel).toHaveTextContent(correction);
    send((h) => {
      h.onReset();
      h.onEvent(call(2, {}));
    });
    expect(panel).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Request evidence' })).toBeNull();
  });

  it('distinguishes empty link and symbol results from missing identifiers', () => {
    load(
      call(1, { tool: 'links', counts: { edges: 0 } }),
      call(2, { tool: 'symbol', counts: { hits: 0, edges: 0 } }),
      call(3, { tool: 'symbol', counts: { hits: 0, edges: 1 } }),
      call(4, { counts: {} }),
    );
    for (const seq of [1, 2]) {
      expect(inspect(seq)).not.toHaveTextContent('Returned identifiers unavailable');
    }
    for (const seq of [3, 4]) {
      expect(inspect(seq)).toHaveTextContent('Returned identifiers unavailable');
    }
  });

  it('bounds the visible timeline and reports omitted evidence', () => {
    load(lookup, ...Array.from({ length: 21 }, (_, i) => append(i + 3, correction)));
    const panel = inspect(2);
    expect(panel).toHaveTextContent('Showing the first 20 of 21 calls');
    expect(panel).toHaveTextContent('1 write omitted');
    expect(panel.textContent.split(correction)).toHaveLength(21);
  });

  it('distinguishes the history limit from a stream gap and flags missing code revisions', () => {
    const send = load(call(1, { touched: [{ kind: 'code', repo: 'rail', path: 'clock.rs' }] }));
    const panel = inspect(1);
    expect(panel).toHaveTextContent('File edits and code revisions are unavailable');
    send((h) => h.onGap('limit'));
    expect(panel).toHaveTextContent('History limit reached');
    expect(panel).not.toHaveTextContent('Gap in trace');
    send((h) => h.onGap());
    expect(panel).toHaveTextContent('Gap in trace. Some steps may be missing.');
  });

  it('discards buffered calls if the file disappears during paging', async () => {
    const fetch = vi
      .fn<typeof globalThis.fetch>()
      .mockResolvedValueOnce(Response.json({ events: [lookup], newest: 'ab-2', older: 'ab-2' }))
      .mockResolvedValueOnce(Response.json({ events: [] }))
      .mockResolvedValueOnce(new Response(new ReadableStream()));
    render(<Drawer source={createLiveSource({ fetch, getToken: () => null })} />);
    await screen.findByText('No calls yet. Live firing starts when an agent uses this memory.');
    expect(screen.queryByRole('log')).toBeNull();
    expect(fetch.mock.calls[2]?.[0]).toBe('/api/events?from=oldest');
  });

  it('reports a refusal even with the drawer closed', () => {
    const source: LiveSource = {
      start: (handlers) => handlers.onLost(undefined, true),
    };
    render(<Drawer source={source} open={false} />);
    expect(screen.getByRole('button')).toHaveTextContent('Trace access refused');
  });

  it('replaces an earlier refusal message if a retry is denied', () => {
    let first = true;
    const source: LiveSource = {
      start(handlers) {
        if (first) handlers.onLost('Earlier refusal', true);
        else handlers.onDenied('unauthorized');
        first = false;
      },
    };
    render(<Drawer source={source} />);
    expect(screen.getByRole('alert')).toHaveTextContent('Earlier refusal');
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Trace access denied');
  });

  it.each([true, false])(
    'a complete reload clears only a paging gap, stream gap = %s',
    (streamGap) => {
      let first = true;
      const source: LiveSource = {
        start(handlers) {
          handlers.onHistory?.('ab');
          handlers.onEvent(lookup);
          if (first) handlers.onGap();
          handlers.onOpen();
          if (first && streamGap) handlers.onGap();
          first = false;
        },
      };
      render(<Drawer source={source} />);
      const panel = inspect(2);
      expect(panel).toHaveTextContent('Gap in trace');
      fireEvent.click(screen.getByLabelText('Show my own calls'));
      if (streamGap) expect(panel).toHaveTextContent('Gap in trace');
      else expect(panel).not.toHaveTextContent('Gap in trace');
    },
  );

  it.each([true, false])('bounds paging across resets, last page failed = %s', async (failed) => {
    const fetch = vi.fn<typeof globalThis.fetch>();
    for (let page = 1; page <= 10; page += 1) {
      const epoch = page < 5 ? 'ab' : 'cd';
      const seq = 11 - page;
      fetch.mockResolvedValueOnce(
        failed && page === 10
          ? new Response('', { status: 500 })
          : Response.json({
              events: [call(seq, {})],
              newest: `${epoch}-10`,
              older: `${epoch}-${String(seq)}`,
              ...(page === 5 ? { reset: true } : {}),
            }),
      );
    }
    fetch.mockResolvedValueOnce(new Response(new ReadableStream()));
    render(<Drawer source={createLiveSource({ fetch, getToken: () => null })} />);
    await screen.findByRole('log');
    const panel = inspect(6);
    expect(panel).toHaveTextContent(failed ? 'Gap in trace' : 'History limit reached');
    expect(panel).not.toHaveTextContent(failed ? 'History limit reached' : 'Gap in trace');
    expect(fetch).toHaveBeenCalledTimes(11);
    expect(fetch.mock.calls[10]?.[0]).toBe('/api/events?from=cd-10');
  });

  it.each([401, 403])('discards pending history on a %i from an older page', async (status) => {
    const fetch = vi
      .fn<typeof globalThis.fetch>()
      .mockResolvedValueOnce(Response.json({ events: [lookup], newest: 'ab-2', older: 'ab-2' }))
      .mockResolvedValueOnce(new Response('', { status }));
    render(<Drawer source={createLiveSource({ fetch, getToken: () => null })} />);
    await screen.findByRole('alert');
    expect(screen.queryByRole('log')).toBeNull();
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it('starts over on a reset during paging, then clears the drawer on stream refusal', async () => {
    let refuse: (response: Response) => void = () => undefined;
    const stream = new Promise<Response>((resolve) => {
      refuse = resolve;
    });
    const fetch = vi
      .fn<typeof globalThis.fetch>()
      .mockResolvedValueOnce(Response.json({ events: [lookup], newest: 'ab-2', older: 'ab-2' }))
      .mockResolvedValueOnce(
        Response.json({ events: [append(3, correction)], newest: 'cd-3', reset: true }),
      )
      .mockReturnValueOnce(stream);
    render(<Drawer source={createLiveSource({ fetch, getToken: () => null })} />);
    await screen.findByRole('log');
    expect(screen.queryByText(/private query/)).toBeNull();
    expect(fetch.mock.calls[2]?.[0]).toBe('/api/events?from=cd-3');
    const panel = inspect(3);
    expect(panel).toHaveTextContent(correction);
    refuse(new Response('', { status: 403 }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Trace access refused');
    expect(panel).not.toBeInTheDocument();
    expect(screen.queryByRole('log')).toBeNull();
  });

  it.each([{ newest: 'cd-1' }, {}])(
    'clears old evidence on an empty replacement page %j',
    async (head) => {
      const fetch = vi
        .fn<typeof globalThis.fetch>()
        .mockResolvedValueOnce(Response.json({ events: [lookup], newest: 'ab-2' }))
        .mockResolvedValueOnce(new Response(new ReadableStream()))
        .mockResolvedValueOnce(Response.json({ events: [], ...head }))
        .mockResolvedValueOnce(new Response(new ReadableStream()));
      render(<Drawer source={createLiveSource({ fetch, getToken: () => null })} />);
      await screen.findByRole('log');
      const panel = inspect(2);
      fireEvent.click(screen.getByLabelText('Show my own calls'));
      await screen.findByText('No calls yet. Live firing starts when an agent uses this memory.');
      expect(panel).not.toBeInTheDocument();
    },
  );

  it('keeps a gap warning when a reload finds a new file and the older page fails', async () => {
    const fetch = vi
      .fn<typeof globalThis.fetch>()
      .mockResolvedValueOnce(Response.json({ events: [lookup], newest: 'ab-2' }))
      .mockResolvedValueOnce(new Response(new ReadableStream()))
      .mockResolvedValueOnce(
        Response.json({ events: [append(3, correction)], newest: 'cd-3', older: 'cd-3' }),
      )
      .mockResolvedValueOnce(new Response('', { status: 500 }))
      .mockResolvedValueOnce(new Response(new ReadableStream()));
    render(<Drawer source={createLiveSource({ fetch, getToken: () => null })} />);
    await screen.findByRole('log');
    const oldPanel = inspect(2);
    fireEvent.click(screen.getByLabelText('Show my own calls'));
    await screen.findByRole('button', { name: /Inspect request #3/ });
    expect(oldPanel).not.toBeInTheDocument();
    expect(inspect(3)).toHaveTextContent('Gap in trace');
  });

  it('reports loss, reconnect and gaps and drops evidence on denial without polling', async () => {
    vi.useFakeTimers();
    const first = new TransformStream<Uint8Array>();
    const next = new TransformStream<Uint8Array>();
    const writer = first.writable.getWriter();
    const resumed = next.writable.getWriter();
    const fetch = vi
      .fn<typeof globalThis.fetch>()
      .mockResolvedValueOnce(Response.json({ events: [lookup], newest: 'ab-2' }))
      .mockResolvedValueOnce(new Response(first.readable));
    vi.stubGlobal('fetch', fetch);
    render(<Drawer source={createLiveSource({ fetch, getToken: () => null })} />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    const panel = inspect(2);
    const encoder = new TextEncoder();
    await act(() => writer.write(encoder.encode('event: gap\ndata: {}\n\n')));
    expect(panel).toHaveTextContent('Gap');
    fetch.mockResolvedValueOnce(new Response(next.readable));
    // End the first response and let the existing retry timer resume it.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(fetch).toHaveBeenCalledTimes(2);
    await act(() => writer.close());
    expect(panel).toHaveTextContent('Disconnected');
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(panel).toHaveTextContent('Reconnected');
    expect(fetch).toHaveBeenCalledTimes(3);
    await act(() => resumed.write(encoder.encode('event: denied\ndata: {}\n\n')));
    expect(panel).not.toBeInTheDocument();
    expect(screen.queryByRole('log')).toBeNull();
  });
});
