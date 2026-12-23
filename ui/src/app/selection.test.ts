import { describe, expect, it } from 'vitest';

import { selectionAfter } from './selection';

describe('the shared selection', () => {
  it('is the address of the view that shows it, without what belongs to the view', () => {
    expect(
      selectionAfter(
        '',
        '?live=1&as_of=2026-11-02&line=k7&folder=ops&note=ops%2Fdeploy.md&vault=org&compose=new',
        true,
      ),
    ).toBe('vault=org&note=ops%2Fdeploy.md&line=k7&as_of=2026-11-02');
  });

  it('keeps the decision and its open source for a view that names them', () => {
    const at = 'vault=org&note=a.md&decision=k1&line=k7&source=sources%2Fmail.md';
    expect(selectionAfter('', `?${at}`, true)).toBe(at);
  });

  it('is gone once the view shows nothing selected', () => {
    expect(selectionAfter('vault=org&note=a.md&as_of=2026-11-02', '', true)).toBe('');
  });

  it('stays where a view names no note, but for the day, which is the one shown', () => {
    const kept = 'vault=org&note=a.md&line=k7&as_of=2026-11-02';
    expect(selectionAfter(kept, '?compose=new&as_of=2026-11-02', false)).toBe(kept);
    expect(selectionAfter(kept, '', false)).toBe('vault=org&note=a.md&line=k7');
    expect(selectionAfter('vault=org&note=a.md', '?as_of=2026-11-03', false)).toBe(
      'vault=org&note=a.md&as_of=2026-11-03',
    );
  });
});
