import { expect, it } from 'vitest';

import type { NoteLoc, ObsLine } from '../api/generated';
import { currentFirst } from './lineOrder';

const TODAY = '2026-12-25';

interface Given {
  from?: string;
  to?: string;
  written?: string;
  by?: string;
  /** The line's own dates, as its text has them. */
  effective?: string;
}

const loc = (id: string): NoteLoc => ({ vault: 'org', note: 'a.md', line_id: id }) as NoteLoc;

function shown(id: string, { from, to, written, by, effective }: Given = {}) {
  return {
    line: {
      loc: loc(id),
      ...(from ? { valid: { from, ...(to ? { to } : {}) } } : {}),
      ...(written ? { written } : {}),
      ...(by ? { superseded_by: [loc(by)] } : {}),
    } as unknown as ObsLine,
    raw: `- [fact] ${id} #stated${effective ? ` ${effective}` : ''} ^${id}`,
  };
}

/** The ids in the order listed; `starts` tells when a line of the note starts to hold. */
function order(
  lines: Array<ReturnType<typeof shown>>,
  day = TODAY,
  starts: Record<string, string> = {},
) {
  return currentFirst(lines, day, (at) => starts[at.line_id ?? '']).map(
    ({ line }) => line.loc.line_id,
  );
}

it('puts what replaced a line before it, and keeps the order of the file otherwise', () => {
  expect(
    order([
      shown('old', { from: '2026-12-01', to: '2026-12-10', by: 'new' }),
      shown('undated'),
      shown('older', { by: 'undated' }),
      shown('new', { from: '2026-12-10' }),
    ]),
  ).toEqual(['undated', 'new', 'old', 'older']);
  const plain = [shown('c'), shown('a', { from: '2026-12-01' }), shown('b')];
  expect(order(plain)).toEqual(['c', 'a', 'b']);
  expect(order([])).toEqual([]);
});

it('puts a line that starts later after those that hold, and one that has ended after both', () => {
  expect(
    order([
      shown('ended', { from: '2026-11-01', to: '2026-12-25' }),
      shown('later', { from: '2026-12-26' }),
      shown('last-day', { from: '2026-11-01', to: '2026-12-26' }),
      shown('today', { from: '2026-12-25' }),
    ]),
  ).toEqual(['last-day', 'today', 'later', 'ended']);
});

it('goes by the replacements of the day shown', () => {
  const lines = [
    shown('old', { from: '2026-11-01', by: 'new' }),
    shown('other', { from: '2026-11-02' }),
  ];
  const starts = { new: '2026-11-28' };
  expect(order(lines, '2026-11-25', starts)).toEqual(['old', 'other']);
  expect(order(lines, '2026-11-28', starts)).toEqual(['other', 'old']);
});

it('keeps a line first until the day a correction of it starts', () => {
  for (const own of ['', '@effective[2026-12-01,2026-12-26)']) {
    const lines = [
      shown('now', { from: '2026-12-01', to: '2026-12-26', by: 'next', effective: own }),
      shown('next', { from: '2026-12-26' }),
    ];
    const starts = { next: '2026-12-26' };
    expect(order(lines, '2026-12-25', starts)).toEqual(['now', 'next']);
    expect(order(lines, '2026-12-26', starts)).toEqual(['next', 'now']);
  }
});
