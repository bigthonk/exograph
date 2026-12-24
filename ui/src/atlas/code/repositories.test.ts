import { describe, expect, it } from 'vitest';

import { MAX_REEFS, reefsOf, repositoriesOf } from './repositories';

const HEAD = '30c44bb238f06f1b08a377f226ef44592ac33ab9';
const repo = (id: string) => ({ id, indexed: true, failure: null });

describe('the repositories of the index', () => {
  it('are one entry each, whatever refs they track, in id order', () => {
    const since = '2026-12-01T00:00:00Z';
    expect(
      repositoriesOf({
        repos: [
          { repo: 'b', ref: 'main', lag_seconds: null },
          { repo: 'b', ref: 'next', lag_seconds: 0, indexed: HEAD },
          { repo: 'a', ref: 'main', lag_seconds: null, sync_error: { message: 'No route', since } },
        ],
      }),
    ).toEqual([
      { id: 'a', indexed: false, failure: 'No route' },
      { id: 'b', indexed: true, failure: null },
    ]);
  });

  it('are on the map whether or not a note points at them, once each', () => {
    expect(reefsOf([], [repo('b'), repo('a')])).toEqual(['a', 'b']);
    expect(reefsOf(['b'], [repo('a'), repo('b')])).toEqual(['a', 'b']);
  });

  it('are drawn up to a number, with every one a note points at', () => {
    const list = Array.from({ length: 300 }, (_, i) => repo(`r${String(i).padStart(3, '0')}`));
    const reefs = reefsOf(['zz/last'], list);
    expect(reefs).toHaveLength(MAX_REEFS);
    expect(reefs).toContain('zz/last');
    expect(reefs).toContain('r000');
    const anchored = list.map((r) => r.id);
    expect(reefsOf(anchored, list)).toEqual(anchored);
  });
});
