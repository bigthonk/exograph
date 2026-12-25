import { describe, expect, it } from 'vitest';

import type { NoteLoc, ObsLine } from '../api/generated';
import { replacedLaterThan, type Replacement } from './links';

const TODAY = '2026-12-25';
const by = { vault: 'eng', note: 'new.md', checksum: 'x', line_id: 'eeeeeeeeeeee' } as NoteLoc;
const item: Replacement = {
  direction: 'replaced_by',
  vault: 'eng',
  note: 'new.md',
  lineId: 'eeeeeeeeeeee',
  target: undefined,
};
const line = (to: string, raw: string, superseded_by = [by]) => ({
  line: { valid: { from: '2026-12-01', to }, superseded_by } as unknown as ObsLine,
  raw,
});
const none = () => undefined;

describe('replacedLaterThan', () => {
  const plain = line('2027-01-14', '- [decision] X #stated');
  const own = line('2027-03-01', '- [decision] @effective[2026-12-01,2027-03-01) Y #stated');

  it('gives the day a replacement in another note starts, until then', () => {
    expect(replacedLaterThan(item, [plain], TODAY, none)).toEqual({ from: '2027-01-14' });
    expect(replacedLaterThan(item, [plain], '2027-01-14', none)).toBeUndefined();
    expect(replacedLaterThan(item, [], TODAY, none)).toBeUndefined();
    expect(replacedLaterThan({ ...item, direction: 'replaces' }, [plain], TODAY, none)).toBe(
      undefined,
    );
  });

  it('believes the line that can tell, whichever comes first', () => {
    expect(replacedLaterThan(item, [own], TODAY, none)).toBeUndefined();
    for (const lines of [
      [own, plain],
      [plain, own],
    ])
      expect(replacedLaterThan(item, lines, TODAY, none)).toEqual({ from: '2027-01-14' });
  });

  it('gives no day where only the first of two is known', () => {
    const two = line('2027-01-14', '- [decision] X #stated', [{ ...by, line_id: 'a' }, by]);
    expect(replacedLaterThan(item, [two], TODAY, none)).toEqual({ from: undefined });
  });
});
