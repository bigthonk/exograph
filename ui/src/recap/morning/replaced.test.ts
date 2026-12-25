import { describe, expect, it } from 'vitest';

import { ApiError } from '../../api/client';
import type { ReadArgs } from '../../api/generated';
import { readReplaced, type Fate } from './replaced';
import { HARBOR, SCOUT, eveningMemory, readOf, written, type NightMemory } from './testing';

const TODAY = '2026-12-25';

/** A memory with one note `days.md` that holds `ids`, a line each, and what replaced them. */
function chain(ids: readonly string[], replacedBy: Record<string, string[]>): NightMemory {
  const memory = eveningMemory();
  for (const id of ids)
    memory.writes.push(written(id, '2026-12-25T01:00:00Z', SCOUT, 'days.md', [`Day ${id}.`]));
  for (const [id, by] of Object.entries(replacedBy))
    memory.replacedBy[`${id}-0`] = by.map((other) => `${other}-0`);
  return memory;
}

const read = (
  memory: NightMemory,
  ids: readonly string[],
  options: { budget?: number; signal?: AbortSignal } = {},
  superseded?: number,
) =>
  readReplaced(
    memory,
    [{ vault: HARBOR, note: 'days.md', lineIds: ids.map((id) => `${id}-0`) }],
    () => superseded,
    options,
  );

/** A fate in short: its state, and the lines that hold instead. */
const short = (fate: Fate) => [
  fate.state,
  ...('by' in fate ? fate.by.map(({ loc }) => loc.line_id?.replace('-0', '')) : []),
];

describe('what became of a line', () => {
  it.each<[string, Record<string, string[]>, string[]]>([
    ['stands without a replacement', {}, ['stands']],
    ['leads to its replacement', { a: ['b'] }, ['replaced', 'b']],
    ['leads past a correction that was corrected', { a: ['b'], b: ['c'] }, ['replaced', 'c']],
    ['names both lines that disagree', { a: ['b', 'c'] }, ['replaced', 'b', 'c']],
    [
      'names a line two ways lead to once',
      { a: ['b', 'c'], b: ['d'], c: ['d'] },
      ['replaced', 'd'],
    ],
    ['ends in a circle too', { a: ['b'], b: ['a'] }, ['replaced', 'b']],
  ])('%s', async (_, replacedBy, expected) => {
    const memory = chain(['a', 'b', 'c', 'd'], replacedBy);
    const replaced = await read(memory, ['a']);
    expect(short(replaced.of(HARBOR, 'days.md', 'a-0', TODAY))).toEqual(expected);
    expect(replaced.gap).toBeNull();
  });

  it('follows only the replacements that have started', async () => {
    const memory = chain(['a', 'b', 'c'], { a: ['b'], b: ['c'] });
    memory.records['c-0'] = { valid: { from: '2027-01-01' } };
    const replaced = await read(memory, ['a', 'b']);
    const of = (id: string, day: string) => short(replaced.of(HARBOR, 'days.md', id, day));
    expect(of('a-0', TODAY)).toEqual(['replaced', 'b']);
    expect(of('b-0', TODAY)).toEqual(['coming', 'c']);
    expect(replaced.of(HARBOR, 'days.md', 'b-0', TODAY)).toMatchObject({
      by: [{ from: '2027-01-01' }],
    });
    expect(of('a-0', '2027-01-01')).toEqual(['replaced', 'c']);
    expect(of('b-0', '2027-01-01')).toEqual(['replaced', 'c']);
  });

  it('gives each coming replacement the day it starts itself, or none', async () => {
    const memory = chain(['a', 'b', 'c'], { a: ['b', 'c'] });
    memory.records['a-0'] = { valid: { from: TODAY, to: '2027-01-01' } };
    memory.records['b-0'] = { valid: { from: '2027-01-01' } };
    memory.records['c-0'] = { valid: { from: '2027-02-01' } };
    const from = async (budget: number) => {
      const fate = (await read(memory, ['a'], { budget })).of(HARBOR, 'days.md', 'a-0', TODAY);
      return fate.state === 'coming' ? fate.by.map((by) => by.from) : fate.state;
    };
    expect(await from(9)).toEqual(['2027-01-01', '2027-02-01']);
    // With neither read, the line's own end is the start of one of them, and not of which.
    memory.span = 1;
    expect(await from(1)).toEqual([undefined, undefined]);
    memory.replacedBy['a-0'] = ['b-0'];
    expect(await from(1)).toEqual(['2027-01-01']);
  });

  it('reads two replacements far apart in a note without what is between them', async () => {
    const ids = Array.from({ length: 1000 }, (_, i) => `l${String(i)}`);
    const memory = chain(ids, { l0: ['l1', 'l999'] });
    memory.span = 1;
    const replaced = await read(memory, ['l0']);
    expect(short(replaced.of(HARBOR, 'days.md', 'l0-0', TODAY))).toEqual([
      'replaced',
      'l1',
      'l999',
    ]);
    expect(replaced.reads).toBe(3);
  });

  it('follows the first notes of the page to the end before a limit stops the rest', async () => {
    const memory = chain([], {});
    const places = Array.from({ length: 12 }, (_, i) => ({
      vault: HARBOR,
      note: `n${String(i)}.md`,
      lineIds: [`n${String(i)}-0`],
    }));
    for (const [i, { note }] of places.entries()) {
      const id = String(i);
      memory.writes.push(written(`n${id}`, '2026-12-25T01:00:00Z', SCOUT, note, ['Old.']));
      memory.byHand.push(written(`h${id}`, '2026-12-25T02:00:00Z', SCOUT, `h${note}`, ['New.']));
      memory.replacedBy[`n${id}-0`] = [`h${id}-0`];
    }
    const replaced = await readReplaced(memory, places, () => 1, { budget: 8 });
    expect(replaced.gap).toBe('budget');
    expect(
      places.map(({ note, lineIds: [id = ''] }) => {
        const fate = replaced.of(HARBOR, note, id, TODAY);
        return 'by' in fate && fate.by[0]?.record !== undefined;
      }),
    ).toEqual(places.map((_, i) => i < 4));
  });

  it('asks nothing of a note whose listing has no replaced line', async () => {
    const memory = chain(['a'], {});
    const replaced = await read(memory, ['a'], {}, 0);
    expect(memory.calls).toEqual([]);
    expect(replaced).toMatchObject({ reads: 0, gap: null });
    expect(replaced.of(HARBOR, 'days.md', 'a-0', TODAY)).toEqual({ state: 'stands' });
  });

  it('reads a long note on until it has the lines, and a replacement where it is', async () => {
    const memory = chain(['a', 'b', 'c', 'd', 'e', 'f'], { c: ['f'] });
    memory.span = 2;
    const replaced = await read(memory, ['c']);
    expect(short(replaced.of(HARBOR, 'days.md', 'c-0', TODAY))).toEqual(['replaced', 'f']);
    expect(memory.calls.map(({ args }) => (args as ReadArgs).lines)).toEqual([
      undefined,
      [3, 6],
      [6, 6],
    ]);
  });

  it('gives up on a note whose next span does not move on', async () => {
    const memory = chain(['a', 'b'], {});
    memory.override = (_, args) => ({
      ...readOf(memory, { ...args, lines: [2, 2] }),
      truncated: true,
      next: [2, 2],
    });
    const replaced = await read(memory, ['a']);
    expect(memory.calls).toHaveLength(2);
    expect(replaced.gap).toBe('unavailable');
    expect(replaced.of(HARBOR, 'days.md', 'a-0', TODAY)).toEqual({ state: 'unchecked' });
  });
});

describe('what could not be read', () => {
  it.each<[string, (memory: NightMemory) => void]>([
    ['its note is gone', (memory) => (memory.writes = [])],
    ['the server fails', (memory) => (memory.override = () => new ApiError(0, 'network', 'off'))],
    ['the server shortened its record', (memory) => (memory.records['a-0'] = { cut: true })],
  ])('leaves a line unchecked when %s', async (_, change) => {
    const memory = chain(['a'], {});
    change(memory);
    const replaced = await read(memory, ['a']);
    expect(replaced.of(HARBOR, 'days.md', 'a-0', TODAY)).toEqual({ state: 'unchecked' });
    expect(replaced.gap).toBe('unavailable');
  });

  it('still marks a line whose replacement was not read, and gives the way to it', async () => {
    const memory = chain(['a', 'b'], { a: ['b'] });
    memory.span = 1;
    const replaced = await read(memory, ['a'], { budget: 1 });
    expect(replaced.gap).toBe('budget');
    const fate = replaced.of(HARBOR, 'days.md', 'a-0', TODAY);
    expect(short(fate)).toEqual(['replaced', 'b']);
    expect(fate).toMatchObject({ by: [{ record: undefined }] });
  });

  it('gives no count of replacements from a shortened record', async () => {
    const memory = chain(['a', 'b'], { a: ['b'] });
    memory.records['a-0'] = { cut: true };
    const replaced = await read(memory, ['a']);
    expect(replaced.of(HARBOR, 'days.md', 'a-0', TODAY)).toMatchObject({
      state: 'replaced',
      count: undefined,
    });
    expect(replaced.gap).toBe('unavailable');
    // With one that starts later, another that holds today may have been left out.
    memory.records['b-0'] = { valid: { from: '2027-01-01' } };
    const later = await read(memory, ['a']);
    expect(later.of(HARBOR, 'days.md', 'a-0', TODAY)).toEqual({ state: 'unchecked' });
  });

  it('minds a shortened record of a replacement, and not that of a line nobody asked for', async () => {
    const memory = chain(['a', 'b', 'c'], { a: ['b'] });
    memory.records['c-0'] = { cut: true };
    expect((await read(memory, ['a'])).gap).toBeNull();
    memory.records['b-0'] = { cut: true };
    expect((await read(memory, ['a'])).gap).toBe('unavailable');
  });

  it('rejects when the tab is signed out or the reading was stopped', async () => {
    const memory = chain(['a'], {});
    memory.override = () => new ApiError(401, 'refused', 'signed out');
    await expect(read(memory, ['a'])).rejects.toMatchObject({ status: 401 });
    const stop = new AbortController();
    memory.override = () => {
      stop.abort();
      return new ApiError(0, 'network', 'off');
    };
    await expect(read(memory, ['a'], { signal: stop.signal })).rejects.toMatchObject({
      name: 'AbortError',
    });
  });
});
