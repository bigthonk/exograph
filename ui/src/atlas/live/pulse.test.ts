// What the atlas paints for each tool (design spec 8.6, the Tool and Atlas table).

import { describe, expect, it } from 'vitest';

import { finishedCall } from '../../live/fixture';
import type { LiveEvent } from '../../live/types';
import { eventPlaces, pulseFor } from './pulse';

const HANDBOOK = { kind: 'note', vault: 'org', note: 'handbook.md' };
const ONCALL = { kind: 'note', vault: 'org', note: 'oncall.md' };
const REPO = { kind: 'code', repo: 'exograph', path: 'src/main.rs' };

function call(patch: Partial<LiveEvent>): LiveEvent {
  return { ...finishedCall({ seq: 1, tool: 'read' }), touched: [], ...patch };
}

describe('the pulse for a live event', () => {
  it('pulses the hit notes of a search', () => {
    expect(pulseFor(call({ tool: 'search', touched: [HANDBOOK, ONCALL, HANDBOOK] }))).toEqual({
      kind: 'hit',
      places: [
        { vault: 'org', note: 'handbook.md' },
        { vault: 'org', note: 'oncall.md' },
      ],
    });
  });

  it('makes the note or code reef glow for read, map, symbol and history', () => {
    for (const tool of ['read', 'map', 'symbol', 'history']) {
      expect(pulseFor(call({ tool, subject: HANDBOOK }))).toEqual({
        kind: 'read',
        places: [{ vault: 'org', note: 'handbook.md' }],
      });
    }
    expect(pulseFor(call({ tool: 'map', touched: [REPO] }))).toEqual({
      kind: 'read',
      places: [{ repo: 'exograph' }],
    });
  });

  it('runs links from the subject to each target', () => {
    expect(pulseFor(call({ tool: 'links', subject: HANDBOOK, touched: [ONCALL, REPO] }))).toEqual({
      kind: 'traverse',
      places: [{ vault: 'org', note: 'oncall.md' }, { repo: 'exograph' }],
      from: { vault: 'org', note: 'handbook.md' },
    });
  });

  it('grows a write in its note, with trails back to the subject', () => {
    expect(
      pulseFor(
        call({
          tool: 'note_append',
          subject: ONCALL,
          // What the write touched is not the new line: only the written note grows.
          touched: [REPO],
          write: { vault: 'org', note: 'handbook.md', line_ids: ['a1b2c3'] },
        }),
      ),
    ).toEqual({
      kind: 'write',
      places: [{ vault: 'org', note: 'handbook.md' }],
      from: { vault: 'org', note: 'oncall.md' },
    });
  });

  it('marks the caller of a refused call, and paints no other failure', () => {
    const refusal = {
      tool: 'read',
      ok: false,
      subject: HANDBOOK,
      error: { code: 'refused' },
    };
    const refused = call({ ...refusal, chain: ['agent:alice-assistant', 'person:alice'] });
    expect(pulseFor(refused)).toEqual({
      kind: 'refused',
      places: [{ vault: 'agent/alice-assistant' }],
    });
    const noChain = call(refusal);
    delete noChain.chain;
    expect(pulseFor(noChain)).toEqual({
      kind: 'refused',
      places: [{ vault: 'org', note: 'handbook.md' }],
    });
    expect(pulseFor({ ...refused, error: { code: 'not_found' } })).toBeNull();
  });

  it('paints nothing for an event that names no place', () => {
    expect(pulseFor(call({ tool: 'search', touched: [] }))).toBeNull();
    expect(pulseFor(call({ tool: 'status' }))).toBeNull();
  });
});

describe('the places a trace step focuses', () => {
  it('lists the write, then the subject, then what the call touched, once each', () => {
    expect(
      eventPlaces(
        call({
          subject: ONCALL,
          touched: [HANDBOOK, ONCALL, { kind: 'commit', commit: 'abc' }],
          write: { vault: 'org', note: 'handbook.md', line_ids: [] },
        }),
      ),
    ).toEqual([
      { vault: 'org', note: 'handbook.md' },
      { vault: 'org', note: 'oncall.md' },
    ]);
  });
});
