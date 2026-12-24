import { describe, expect, it } from 'vitest';

import { EMPTY_STATE, parseSearchParams, type SearchState } from '../../search/grammar';
import { NO_FILTERS } from '../model';
import { HOME, atlasSearch, readAtlasLocation } from '../url';
import { pathMatches, placePasses } from './facets';
import { addressOf, atlasHref, facetsOf, refusal, requestOf, typedRequest } from './request';

const read = (search: string) => readAtlasLocation(new URLSearchParams(search));
const search = (over: Partial<SearchState>): SearchState => ({ ...EMPTY_STATE, q: 'x', ...over });

describe('a search in the address', () => {
  it('comes back as it went, whatever its facets', () => {
    const state = search({
      q: 'retry & budget=1',
      mode: 'literal',
      scope: ['notes'],
      prov: ['stated', 'hunch'],
      author: { kind: 'ai', agent: 'claude code' },
      vault: ['org', 'team/pay'],
      path: 'services/**',
      cat: ['rule'],
      since: '2026-01-01',
      drift: true,
      as_of: '2026-10-20',
    });
    const address = atlasSearch({ ...HOME, ...addressOf(state), asOf: state.as_of });
    expect(requestOf(read(address))).toEqual(state);
  });

  it('is absent from every address the atlas had before', () => {
    expect(requestOf(read('?vault=org&folder=a&note=a%2Fb.md&as_of=2026-03-01'))).toBeNull();
    expect(requestOf(read('?q=%20'))).toBeNull();
    expect(atlasSearch(read('?vault=org&note=a.md'))).toBe('?vault=org&note=a.md');
  });
});

describe('Show on Atlas', () => {
  it('asks for the same notes as Search, with its date', () => {
    const state = parseSearchParams(
      new URLSearchParams('q=retry+budget&vault=org&as_of=2026-03-01'),
    );
    const made = atlasHref(state);
    if (!('href' in made)) throw new Error(made.why);
    const url = new URL(made.href, 'http://x');
    expect(url.pathname).toBe('/atlas');
    expect(requestOf(read(url.search))).toEqual({ ...state, scope: ['notes'] });
  });

  it('leaves out a category Search itself did not apply', () => {
    const both = atlasHref(search({ cat: ['rule'], scope: ['notes', 'code'] }));
    const notes = atlasHref(search({ cat: ['rule'], scope: ['notes'] }));
    expect(JSON.stringify(both)).not.toContain('rule');
    expect(JSON.stringify(notes)).toContain('rule');
  });

  it('says why it cannot: no notes in scope, or a commit for a date', () => {
    expect(atlasHref(search({ scope: ['code'] }))).toMatchObject({
      why: expect.stringContaining('notes') as string,
    });
    expect(atlasHref(search({ as_of: 'v3.2' }))).toMatchObject({
      why: expect.stringContaining('date') as string,
    });
  });
});

describe('the field', () => {
  it('takes the tokens of Search, and keeps the facets it cannot spell', () => {
    const over = search({ scope: ['notes'], since: '2026-01-01', prov: ['stated'] });
    const next = typedRequest('budget vault:org', over);
    expect(next).toMatchObject({ q: 'budget', vault: ['org'], since: '2026-01-01', prov: [] });
  });

  it('moves a typed date to the map, and refuses a branch or no words', () => {
    expect(typedRequest('budget as_of:2026-03-01', search({})).as_of).toBe('2026-03-01');
    expect(typedRequest('budget', search({ as_of: '2026-03-01' })).as_of).toBe('2026-03-01');
    expect(refusal(typedRequest('budget as_of:main', search({})))).toContain('date');
    expect(refusal(typedRequest('vault:org', search({})))).toContain('words');
    // What the address would drop is no vault, so the filters' own word on it stands.
    expect(typedRequest('budget vault:,', search({})).vault).toEqual([]);
  });
});

describe('the filters of the map', () => {
  it('become facets of the search', () => {
    const { state, left } = facetsOf(
      {
        ...NO_FILTERS,
        hiddenVaults: new Set(['team/pay']),
        prov: new Set(['stated']),
        kinds: new Set(['human']),
        categories: new Set(['rule']),
        drifted: true,
      },
      null,
      ['org', 'team/pay'],
    );
    expect(state).toMatchObject({
      vault: ['org'],
      prov: ['stated'],
      author: { kind: 'human' },
      cat: ['rule'],
      drift: true,
    });
    expect(left).toEqual([]);
  });

  it('keep a folder to its vault, and the top to the notes there', () => {
    const folder = (path: string) =>
      facetsOf({ ...NO_FILTERS, folder: path }, 'org', ['org']).state;
    const top = folder('');
    expect(folder('services')).toMatchObject({ vault: ['org'], path: 'services' });
    expect(placePasses(top, 'org', 'index.md')).toBe(true);
    expect(placePasses(top, 'org', 'services/a.md')).toBe(false);
  });

  it('name the vaults that a folder keeps out of the search, but not hidden ones', () => {
    const filters = { ...NO_FILTERS, hiddenVaults: new Set(['team/ops']), folder: 'services' };
    const all = ['org', 'team/ops', 'team/pay'];
    expect(facetsOf(filters, 'org', all).unsearched).toEqual(['team/pay']);
    expect(facetsOf({ ...filters, folder: null }, 'org', all).unsearched).toEqual([]);
    expect(facetsOf(filters, 'org', ['org']).unsearched).toEqual([]);
  });

  it('say when they show no vault, and never bring a hidden one back', () => {
    const hiddenVaults = new Set(['org', 'team/pay']);
    const all = facetsOf({ ...NO_FILTERS, hiddenVaults }, null, ['org', 'team/pay']);
    expect(all.hidden).toBe(true);
    const folder = facetsOf(
      { ...NO_FILTERS, hiddenVaults: new Set(['org']), folder: 'services' },
      'org',
      ['org', 'team/pay'],
    );
    expect(folder.hidden).toBe(false);
    expect(folder.state.vault).toEqual(['team/pay']);
  });

  it('are named when no facet can say them', () => {
    const { state, left } = facetsOf(
      { ...NO_FILTERS, prov: new Set(['none', 'stated']), kinds: new Set(['human', 'ai']) },
      null,
      ['org'],
    );
    expect(left).toEqual(['no provenance tag', 'human or AI author']);
    // Half of an either-or would hide notes the filter shows.
    expect(state.prov).toEqual([]);
    expect(state.author).toEqual({});
  });
});

describe('the path glob', () => {
  // The rules of the server's own (exo_search, glob.rs).
  it.each([
    ['services', 'services/a.md', true],
    ['services', 'services/deep/a.md', true],
    ['services/*.md', 'services/a.md', true],
    ['services/*.md', 'services/deep/a.md', false],
    ['*.md', 'a.md', true],
    ['*.md', 'services/a.md', false],
    ['**/*.md', 'a.md', true],
    ['**/*.md', 'x/y/a.md', true],
    ['x/**/a.md', 'x/a.md', true],
    ['x/**/a.md', 'y/a.md', false],
    ['a*b*c', 'aXbYc', true],
    ['a*b*c', 'aXc', false],
    ['ab*b', 'ab', false],
    ['./x//a.md', 'x/a.md', true],
    ['Services', 'services/a.md', false],
    ['x.md', 'xamd', false],
  ])('%s on %s is %s', (glob, path, matches) => {
    expect(pathMatches(glob, path)).toBe(matches);
  });

  it('matches a vault whole, not what is under its name', () => {
    expect(placePasses(search({ vault: ['team/*'] }), 'team/pay', 'a.md')).toBe(true);
    expect(placePasses(search({ vault: ['team'] }), 'team/pay', 'a.md')).toBe(false);
  });
});
