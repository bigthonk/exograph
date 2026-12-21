import { describe, expect, it } from 'vitest';

import { createSseParser, parseLiveEvent } from './parse';

describe('the SSE parser', () => {
  it('reads id, event and data, and ignores comments', () => {
    const parser = createSseParser();
    const frames = parser.push(
      'retry: 1000\n: exograph live activity\n\nid: ab-1\nevent: call\ndata: {"seq":1}\n\n: heartbeat\n\n',
    );
    expect(frames).toEqual([{ id: 'ab-1', event: 'call', data: '{"seq":1}' }]);
  });

  it('holds an incomplete frame until the blank line arrives', () => {
    const parser = createSseParser();
    expect(parser.push('id: ab-2\nevent: call\ndata: {"seq":')).toEqual([]);
    expect(parser.push('2}\n\n')).toEqual([{ id: 'ab-2', event: 'call', data: '{"seq":2}' }]);
  });
});

describe('a live event', () => {
  it('reads the required fields and the optional ones the drawer shows', () => {
    const event = parseLiveEvent(
      JSON.stringify({
        seq: 4,
        t: '2026-12-21T14:02:14.000Z',
        session: 's1',
        tool: 'note_append',
        ok: true,
        ms: 12,
        transport: 'http',
        chain: ['person:ada', 'agent:cursor-ada'],
        write: {
          vault: 'team/platform',
          note: 'notes/refund-window.md',
          line_ids: ['a1b2c3d4e5f6'],
        },
      }),
      'ab-4',
    );
    expect(event?.tool).toBe('note_append');
    expect(event?.write?.line_ids).toEqual(['a1b2c3d4e5f6']);
    expect(event?.cursor).toBe('ab-4');
  });

  it('rejects a payload that is missing a required field', () => {
    expect(parseLiveEvent('{"seq":1}')).toBeNull();
  });
});
