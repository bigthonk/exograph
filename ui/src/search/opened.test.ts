import { describe, expect, it } from 'vitest';

import type { Hit } from '../api/generated';
import { indexOfOpened, readOpened, withOpened, type Opened } from './opened';

const FILE = { repo: 'github.com/acme/pay', path: 'src/a b&c.rs', commit: '3c9d0e1f2a' };
const COMMIT = { repo: 'payments', commit: '3c9d0e1f2a' };

describe('the open code in the address of Search', () => {
  it.each<[string, Opened]>([
    ['lines of a file', { loc: { ...FILE, lines: [40, 42] }, scope: 'code' }],
    ['a symbol', { loc: { ...FILE, lines: [4, 4], symbol: 'Discount::apply' }, scope: 'code' }],
    ['a whole file', { loc: FILE, scope: 'code' }],
    ['a commit by its message', { loc: COMMIT, scope: 'commits' }],
    ['a commit by its diff', { loc: COMMIT, scope: 'diffs' }],
  ])('comes back as it was written: %s', (_, opened) => {
    const address = withOpened('q=window&path=src%2F**', opened);
    const params = new URLSearchParams(address);
    expect(readOpened(params)).toEqual(opened);
    // Beside the search, whose own parameters stay as they are.
    expect(params.get('q')).toBe('window');
    expect(params.get('path')).toBe('src/**');
  });

  it('is nothing for a search alone', () => {
    expect(withOpened('q=window', null)).toBe('q=window');
    expect(readOpened(new URLSearchParams('q=window&path=src'))).toBeNull();
  });

  it.each([
    'repo=payments&file=a.rs&lines=1-2',
    'commit=3c9d&file=a.rs&lines=1-2',
    'repo=payments&commit=3c9d&file=',
    'repo=payments&commit=3c9d&lines=4-8',
    'repo=payments&commit=3c9d&symbol=window',
    ...['', '4', '0-4', '5-4', '-1-4', '1-2-3', 'a-b', '1-9999999999'].map(
      (lines) => `repo=payments&commit=3c9d&file=a.rs&lines=${lines}`,
    ),
  ])('is nothing for an address that is not whole: %s', (address) => {
    expect(readOpened(new URLSearchParams(address))).toBeNull();
  });

  it('is a commit without a file, whatever scope is named', () => {
    const params = new URLSearchParams('repo=payments&commit=3c9d0e1f2a&in=code');
    expect(readOpened(params)).toEqual({ loc: COMMIT, scope: 'commits' });
  });

  it('finds its hit by the scope as well, whatever order the location is in', () => {
    const hit = (scope: Hit['scope'], loc: Hit['loc']): Hit => ({ scope, loc, score: 1 });
    const hits = [
      hit('commits', COMMIT),
      hit('diffs', { commit: COMMIT.commit, repo: COMMIT.repo }),
      hit('code', { ...FILE, lines: [1, 1] }),
      hit('code', { lines: [2, 2], ...FILE }),
    ];
    expect(indexOfOpened({ loc: COMMIT, scope: 'diffs' }, hits)).toBe(1);
    expect(indexOfOpened({ loc: { ...FILE, lines: [2, 2] }, scope: 'code' }, hits)).toBe(3);
    expect(indexOfOpened({ loc: { ...FILE, lines: [3, 3] }, scope: 'code' }, hits)).toBe(-1);
  });
});
