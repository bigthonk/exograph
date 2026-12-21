import { describe, expect, it } from 'vitest';

import {
  EMPTY_STATE,
  formatTypedQuery,
  hasClientFilter,
  hasSearch,
  paletteSearchArgs,
  parseSearchParams,
  parseTypedQuery,
  searchHref,
  serializeSearchParams,
  toSearchArgs,
} from './grammar';

describe('search URL grammar', () => {
  it('reads the spec query string and writes it back', () => {
    const params = new URLSearchParams(
      'q=refund+window&scope=notes,code&prov=stated&author=abcd1234&vault=eng&since=2026-01-01&until=2026-02-01&as_of=2026-11-30&drift=1&defect=1',
    );
    const state = parseSearchParams(params);
    expect(state.q).toBe('refund window');
    expect(state.scope).toEqual(['notes', 'code']);
    expect(state.prov).toEqual(['stated']);
    expect(state.author.id).toBe('abcd1234');
    expect(state.vault).toEqual(['eng']);
    expect(state.drift).toBe(true);
    expect(state.defect).toBe(true);
    expect(serializeSearchParams(state).get('q')).toBe('refund window');
    expect(searchHref(state)).toContain('prov=stated');
  });

  it('parses facet tokens out of the field and the palette', () => {
    const state = parseTypedQuery(
      'refund window prov:stated by:abcd1234 by:agent:cursor for:ada vault:eng path:notes/** model:openai/gpt cat:decision is:human is:drifted is:defect',
    );
    expect(state.q).toBe('refund window');
    expect(state.prov).toEqual(['stated']);
    expect(state.author).toMatchObject({
      id: 'abcd1234',
      agent: 'cursor',
      principal: 'ada',
      model: 'openai/gpt',
      kind: 'human',
    });
    expect(state.vault).toEqual(['eng']);
    expect(state.path).toBe('notes/**');
    expect(state.cat).toEqual(['decision']);
    expect(state.drift).toBe(true);
    expect(state.defect).toBe(true);
    expect(formatTypedQuery(state)).toContain('prov:stated');
  });

  it('leaves unknown tokens in the query', () => {
    expect(parseTypedQuery('hello foo:bar').q).toBe('hello foo:bar');
  });

  it('builds detailed search arguments and omits kind unless scope is notes alone', () => {
    const mixed = parseSearchParams(new URLSearchParams('q=refund&cat=decision'));
    expect(toSearchArgs(mixed)?.kind).toBeUndefined();
    const notes = parseSearchParams(new URLSearchParams('q=refund&scope=notes&cat=decision'));
    expect(toSearchArgs(notes)).toMatchObject({
      query: 'refund',
      scope: ['notes'],
      kind: ['decision'],
      verbosity: 'detailed',
    });
    expect(toSearchArgs(EMPTY_STATE)).toBeNull();
  });

  it('asks the palette for eight detailed note hits', () => {
    expect(paletteSearchArgs('refund vault:eng is:human')).toEqual({
      query: 'refund',
      scope: ['notes'],
      limit: 8,
      verbosity: 'detailed',
      vault: ['eng'],
      author: { kind: 'human' },
    });
    expect(paletteSearchArgs('prov:stated')).toBeNull();
  });

  it('treats an empty query with no facets as nothing to search', () => {
    expect(hasSearch(EMPTY_STATE)).toBe(false);
    expect(hasClientFilter({ ...EMPTY_STATE, prov: ['stated'] })).toBe(true);
  });

  it('omits field tokens that cannot round-trip', () => {
    const state = parseSearchParams(
      new URLSearchParams('q=refund&author=abcd&agent=pair+bot&path=notes/a+b'),
    );
    expect(formatTypedQuery(state)).toBe('refund');
    expect(state.author.id).toBe('abcd');
    expect(state.author.agent).toBe('pair bot');
    expect(state.path).toBe('notes/a b');
  });

  it('round-trips a typed query through the field text', () => {
    const typed =
      'refund window prov:stated by:abcd1234 vault:eng path:notes/** cat:decision is:ai is:drifted';
    const state = parseTypedQuery(typed);
    expect(parseTypedQuery(formatTypedQuery(state))).toEqual(state);
    expect(parseTypedQuery('refund as_of:2026-11-30').as_of).toBe('2026-11-30');
  });

  it('keeps literal spacing and does not treat a ref as an Inspector time', () => {
    const state = parseTypedQuery('fn  main path:src/**', { ...EMPTY_STATE, mode: 'literal' });
    expect(state.q).toBe('fn  main');
    expect(state.path).toBe('src/**');
  });
});
