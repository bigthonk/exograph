import { describe, expect, it } from 'vitest';

import { atlasSearch, readAtlasLocation } from '../url';
import {
  childTowards,
  codeHref,
  crumbsOf,
  parentOf,
  placeOf,
  placeOfDefinition,
  placeOfLoc,
  readCodeParams,
  type CodePlace,
} from './place';

const symbol: CodePlace = {
  repo: 'larkspur/tidepool',
  path: 'src/pricing/discount.rs',
  symbol: 'Discount.apply',
  at: 10,
};
const at = (path: string | null): CodePlace => ({ ...symbol, path, symbol: null, at: null });

describe('a place in the code', () => {
  it.each([symbol, { ...symbol, at: null }, at('src/a dir/#1?.rs'), at('src'), at(null)])(
    'is the same after a trip through the address: %o',
    (place) => {
      const params = new URL(codeHref(place), 'http://atlas.test').searchParams;
      expect(placeOf(readCodeParams(params))).toEqual(place);
    },
  );

  it('is kept beside the selection on the map, which it does not change', () => {
    const search = '?vault=eng&note=rota.md&as_of=2026-12-01&repo=a%2Fb&path=src&symbol=run&at=3';
    const loc = readAtlasLocation(new URLSearchParams(search));
    expect(loc).toMatchObject({ vault: 'eng', note: 'rota.md', repo: 'a/b', symbol: 'run', at: 3 });
    expect(atlasSearch(loc)).toBe(search);
  });

  it.each([
    ['path=src&symbol=run', { repo: null, path: null, symbol: null, at: null }],
    ['repo=a&symbol=run&at=3', { repo: 'a', path: null, symbol: null, at: null }],
    ['repo=a&path=%2Fsrc%2F&at=3', { repo: 'a', path: 'src', symbol: null, at: null }],
    ['repo=a&path=x&symbol=run&at=-1', { repo: 'a', path: 'x', symbol: 'run', at: null }],
    ['repo=a&path=x&symbol=run&at=soon', { repo: 'a', path: 'x', symbol: 'run', at: null }],
  ])('drops the parts of %s that name nothing', (query, expected) => {
    expect(readCodeParams(new URLSearchParams(query))).toEqual(expected);
  });

  it('goes up one level at a time, from the symbol to the map', () => {
    const paths = [];
    for (let place: CodePlace | null = symbol; place; place = parentOf(place)) paths.push(place);
    expect(paths).toEqual([
      symbol,
      at('src/pricing/discount.rs'),
      at('src/pricing'),
      at('src'),
      at(null),
    ]);
    expect(crumbsOf(symbol, 'the shop').map((c) => c.text)).toEqual([
      'the shop',
      'src',
      'pricing',
      'discount.rs',
      'Discount.apply',
    ]);
  });

  it('knows which child of a level leads to a place under it', () => {
    expect(childTowards(at('src'), symbol)).toEqual(at('src/pricing'));
    expect(childTowards(at('src/pricing/discount.rs'), symbol)).toEqual(symbol);
    expect(childTowards(at('src/pric'), symbol)).toBeNull();
    expect(childTowards(symbol, symbol)).toBeNull();
    expect(childTowards({ ...at(null), repo: 'other' }, symbol)).toBeNull();
  });

  it('is made from a location the server gave', () => {
    const loc = {
      repo: 'a',
      path: 'x.rs',
      commit: '30c44bb238f06f1b08a377f226ef44592ac33ab9',
      lines: [4, 6] as [number, number],
    };
    expect(placeOfLoc(loc)).toEqual({ repo: 'a', path: 'x.rs', symbol: null, at: null });
    expect(placeOfDefinition(loc).at).toBeNull();
    expect(placeOfDefinition({ ...loc, symbol: 'run' })).toMatchObject({ symbol: 'run', at: 4 });
  });
});
