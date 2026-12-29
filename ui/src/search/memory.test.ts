import { expect, it } from 'vitest';

import type { Hit } from '../api/generated';
import { SearchMemory, findMark, markOf, type Place } from './memory';

const place = (scroll: number): Place => ({
  pages: 1,
  selected: { index: 0, place: 'p', exact: 'e', lines: 'null', nth: 0 },
  focus: null,
  under: null,
  fromField: false,
  unfolded: [],
  scroll,
  from: 0,
});

it('lets the entry go that was kept longest ago', () => {
  const memory = new SearchMemory();
  for (let i = 0; i < 200; i++) memory.keep(`entry ${String(i)}`, place(i));
  memory.keep('entry 0', place(1000));
  memory.keep('one more', place(1));
  expect(memory.placeOf('entry 1')).toBeNull();
  expect(memory.placeOf('entry 0')?.scroll).toBe(1000);
  expect(memory.placeOf('entry 2')?.scroll).toBe(2);
});

it('knows a hit by its location, whatever order the parts of that come in', () => {
  const line = (n: number, turned: boolean): Hit => {
    const at = { lines: [n, n] as [number, number], symbol: 'window' };
    const file = { repo: 'payments', path: 'a.rs', commit: '3c9d' };
    return { scope: 'code', score: 1, loc: turned ? { ...at, ...file } : { ...file, ...at } };
  };
  const mark = markOf([line(1, false), line(2, false)], 1);
  expect(mark && findMark(mark, [line(2, true), line(1, true)])).toBe(0);
});
