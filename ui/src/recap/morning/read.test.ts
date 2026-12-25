import { describe, expect, it } from 'vitest';

import { ApiError } from '../../api/client';
import { layoutWorld, noteKey } from '../../atlas/layout';
import { planRecap } from '../player/plan';
import { readMorning, type ReadingRequest } from './read';
import {
  ALICE,
  EVENING,
  HARBOR,
  MORNING,
  PRIVATE,
  eveningMemory,
  graphOf,
  overnight,
  relation,
  written,
  SCOUT,
  type NightMemory,
} from './testing';

const read = (memory: NightMemory, more: Partial<ReadingRequest> = {}) =>
  readMorning(memory, {
    session: memory.viewer,
    root: 'harbour',
    now: MORNING,
    acknowledged: null,
    ...more,
  });

/** The memory after the night, and the recap marked as seen on the evening before. */
async function afterTheNight() {
  const memory = eveningMemory();
  const evening = await read(memory, { now: EVENING });
  overnight(memory);
  return { memory, acknowledged: evening.window.candidate };
}

const berths = noteKey(HARBOR, 'berths.md');
const pilots = noteKey(HARBOR, 'pilots.md');

describe('a reading for the morning recap', () => {
  it('plays each line at its write, and what is new with the first write to its note', async () => {
    const { memory, acknowledged } = await afterTheNight();
    const { play, window } = await read(memory, { acknowledged });
    expect(play?.changes.map(({ kind, at, contributor }) => [kind, at, contributor])).toEqual([
      ['observation', '2026-12-25T01:10:00.000Z', 'agent:scout'],
      ['observation', '2026-12-25T01:10:00.000Z', 'agent:scout'],
      // A connection has no time and no author of its own, and none is made up.
      ['edge', '', undefined],
      ['observation', '2026-12-25T01:10:40.000Z', 'agent:ledger'],
      ['observation', '2026-12-25T04:00:00.000Z', 'agent:ledger'],
      ['observation', '2026-12-25T04:00:00.000Z', 'agent:ledger'],
      ['note', '', undefined],
      ['edge', '', undefined],
    ]);
    // Every change has its place, and the counts are those of the window.
    const plan = planRecap(play?.changes ?? [], play?.graph);
    expect(plan.hidden.size).toBe(0);
    expect(plan.bursts.map(({ changes }) => changes.length)).toEqual([4, 4]);
    expect(plan.notes.filter(({ added }) => added).map(({ id }) => id)).toEqual([pilots]);
    expect(window.counts).toEqual({
      writes: 3,
      contributors: 2,
      observations: 5,
      appended: 3,
      newNotes: 1,
      newLinks: 2,
    });
  });

  it('puts notes where the Atlas has them, and keeps back the connections that are new', async () => {
    const { memory, acknowledged } = await afterTheNight();
    const { play } = await read(memory, { acknowledged });
    const world = layoutWorld(
      [
        { id: HARBOR, notes: 4 },
        { id: PRIVATE, notes: 1 },
      ],
      [],
    );
    const island = world.byId.get(HARBOR);
    const note = play?.graph.notes.find(({ id }) => id === berths);
    if (!island || !note) throw new Error('not on the map');
    expect(note.title).toBe('Berth plan');
    expect(Math.hypot(note.x - island.cx, note.y - island.cy)).toBeLessThan(island.r);
    expect(play?.graph.edges.map(({ from, to }) => [from, to])).toEqual([
      [berths, noteKey(HARBOR, 'tides.md')],
    ]);
  });

  it('gives the words of a write and the names of what it touches from the same answers', async () => {
    const { memory, acknowledged } = await afterTheNight();
    memory.calls.length = 0;
    const { window, rowOf, titleOf } = await read(memory, { acknowledged });
    const [first] = window.changes;
    if (first?.kind !== 'write') throw new Error('no write');
    expect(rowOf(first)?.lines[0]?.text).toBe('The east berth closes on Mondays');
    expect(titleOf(first)).toBe('Berth plan');
    expect(titleOf({ vault: HARBOR, note: 'sources/pilot-call.md' })).toBe('Pilot call');
    // One page of Activity and one listing of each vault: nothing is asked for twice.
    expect(memory.calls.map(({ tool }) => tool)).toEqual(['activity', 'graph', 'graph']);
  });

  it('plays a change without a write last, and has nothing to play on an empty night', async () => {
    const memory = eveningMemory();
    const evening = await read(memory, { now: EVENING });
    const acknowledged = evening.window.candidate;
    expect((await read(memory, { acknowledged })).play).toBeNull();
    memory.vaults[HARBOR]?.edges.push(relation('tides.md', 'cranes/east.md'));
    memory.writes.push(written('w', '2026-12-25T02:00:00Z', SCOUT, 'berths.md', ['One line']));
    const { play } = await read(memory, { acknowledged });
    expect(play?.changes.map(({ kind }) => kind)).toEqual(['observation', 'edge']);
  });

  it('counts a line of a note that is gone, and neither places nor names the note', async () => {
    const { memory, acknowledged } = await afterTheNight();
    delete memory.vaults[HARBOR]?.notes['berths.md'];
    if (memory.vaults[HARBOR]) memory.vaults[HARBOR].edges = [];
    const { play, titleOf } = await read(memory, { acknowledged });
    expect(planRecap(play?.changes ?? [], play?.graph).hidden.size).toBe(3);
    expect(titleOf({ vault: HARBOR, note: 'berths.md' })).toBeUndefined();
  });

  it('drops a vault that is refused halfway through its pages from the map too', async () => {
    const memory = eveningMemory();
    memory.override = (route, { vault, cursor }) => {
      if (route !== 'graph' || vault !== PRIVATE) return undefined;
      return cursor
        ? new ApiError(404, 'not_found', 'no such vault')
        : { ...graphOf(memory, { vault: PRIVATE }), more: true, cursor: 'next' };
    };
    memory.writes.push(
      written('w', '2026-12-25T02:00:00Z', SCOUT, 'berths.md', ['Kept']),
      written('p', '2026-12-25T02:00:00Z', SCOUT, 'diary.md', ['Withheld'], PRIVATE),
    );
    const reading = await read(memory);
    expect(reading.window.coverage.graph).toBe('denied');
    expect(reading.titleOf({ vault: PRIVATE, note: 'diary.md' })).toBeUndefined();
    expect(reading.play?.changes).toHaveLength(1);
    expect(JSON.stringify([reading.window, reading.play])).not.toMatch(/diary|Withheld/);
  });

  it('goes further only when asked, and reports a limit until then', async () => {
    const memory = eveningMemory();
    memory.override = (route, { cursor }) => {
      const at = Number(cursor ?? 0);
      return route === 'activity' && at < 25
        ? { writes: [], more: true, cursor: String(at + 1) }
        : undefined;
    };
    expect((await read(memory)).window.coverage.activity).toBe('budget');
    expect((await read(memory, { further: 4 })).window.coverage.activity).toBe('complete');
  });

  it('refuses a reading when the access changed under it', async () => {
    const memory = eveningMemory();
    memory.viewer = { ...ALICE, vaults: { read: [HARBOR], write: [] } };
    await expect(read(memory, { session: ALICE })).rejects.toThrow(/viewer changed/);
  });
});
