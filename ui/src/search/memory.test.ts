import { expect, it } from 'vitest';

import { SearchMemory, type Place } from './memory';

const place = (scroll: number): Place => ({
  pages: 1,
  selected: { index: 0, place: 'p', exact: 'e', nth: 0 },
  focus: null,
  fromField: false,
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
