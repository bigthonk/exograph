// The comparison of the two layouts the benchmark publishes (issue 423): what one new
// note, and drawing page by page, do to notes already drawn.

import { describe, expect, it } from 'vitest';

import { displacement } from './displacement';
import { listingPages, seededPaths } from './listing-fixture';
import { arrival, mergePages, productionPlaces, stablePlaces } from './placement';
import type { SeatMemory } from './progressive/scene';
import { capacity } from './progressive/stable-layout';

const VAULT = 'team/platform';
const paths = seededPaths(VAULT, 600);
const overview = { vaults: [{ id: VAULT, notes: paths.length }], reefs: [] };

describe('a listing as the page holds it', () => {
  it('merges pages by folder and reads the index and sources from the first', () => {
    const pages = listingPages(VAULT, paths, {
      sources: [{ path: 'sources/a.md', title: 'A' }],
    });
    expect(pages).toHaveLength(3);
    const listing = mergePages(VAULT, pages);
    expect(listing.loaded).toBe(600);
    expect(listing.total).toBe(600);
    expect(listing.partial).toBe(false);
    expect(listing.sources).toEqual([{ path: 'sources/a.md', title: 'A' }]);
    expect(listing.folders.reduce((n, f) => n + f.notes.length, 0)).toBe(600);
    expect(listing.folderIndex?.reduce((n, f) => n + f.notes, 0)).toBe(600);
    expect(listing.folders.map((f) => f.path)).toEqual(listing.folderIndex?.map((f) => f.path));
  });

  it('keeps no more than the cap, and says the listing is partial', () => {
    const pages = listingPages(VAULT, paths);
    const listing = mergePages(VAULT, pages, 250);
    expect(listing.loaded).toBe(250);
    expect(listing.total).toBe(600);
    expect(listing.partial).toBe(true);
    // The page stops asking at the cap: two pages of three are enough to say so.
    expect(mergePages(VAULT, pages.slice(0, 2), 400).partial).toBe(true);
    expect(mergePages(VAULT, pages.slice(0, 2), 401).partial).toBe(false);
  });
});

describe('the two layouts', () => {
  const before = mergePages(VAULT, listingPages(VAULT, paths));
  // A note that sorts first in the vault's first folder.
  const added = ['decisions/aaa-new.md', ...paths];
  const after = mergePages(VAULT, listingPages(VAULT, added));
  const grown = { vaults: [{ id: VAULT, notes: added.length }], reefs: [] };

  it('production moves many notes for one new note that sorts early', () => {
    const moved = displacement(productionPlaces(overview, before), productionPlaces(grown, after));
    expect(moved.compared).toBe(600);
    expect(moved.added).toBe(1);
    expect(moved.moved).toBeGreaterThan(60);
  });

  it('the stable layout moves none in an open page, and a handful after a reload', () => {
    const memory: SeatMemory = new Map();
    const open = stablePlaces(overview, before, memory);
    expect(displacement(open, stablePlaces(grown, after, memory)).moved).toBe(0);
    const reloaded = displacement(open, stablePlaces(grown, after));
    expect(reloaded.added).toBe(1);
    expect(reloaded.moved).toBeLessThan(20);
  });

  it('drawing page by page moves most notes in production and none in the stable layout', () => {
    const pages = listingPages(VAULT, paths);
    const production = arrival(overview, VAULT, pages, productionPlaces);
    expect(production.steps).toBe(2);
    expect(production.notes).toBe(600);
    // The last page's notes were never drawn before a later page.
    expect(production.drawnBefore).toBe(400);
    expect(production.movedAtLeastOnce).toBeGreaterThan(300);
    expect(production.worstStep?.moved).toBeGreaterThan(150);
    const stable = arrival(overview, VAULT, pages, stablePlaces);
    expect(stable.steps).toBe(2);
    expect(stable.notes).toBe(600);
    expect(stable.movedAtLeastOnce).toBe(0);
    expect(stable.worstStep?.moved).toBe(0);
  });

  it('moves the notes drawn when a folder outgrows its capacity, even in an open page', () => {
    // The stable layout's limit: the folder nearest its next step, filled until past it.
    const room = (notes: number) => {
      let more = 0;
      while (capacity(notes + more + 1) === capacity(notes)) more += 1;
      return more;
    };
    const [tight] = [...(before.folderIndex ?? [])]
      .filter((f) => f.path !== '')
      .sort((a, b) => room(a.notes) - room(b.notes));
    if (!tight) throw new Error('the listing names no folder');
    const more = Array.from(
      { length: room(tight.notes) + 1 },
      (_, i) => `${tight.path}/zz-grow-${String(i).padStart(4, '0')}.md`,
    );
    const all = [...paths, ...more].sort();
    const larger = mergePages(VAULT, listingPages(VAULT, all));
    const memory: SeatMemory = new Map();
    const open = stablePlaces(overview, before, memory);
    const moved = displacement(
      open,
      stablePlaces({ vaults: [{ id: VAULT, notes: all.length }], reefs: [] }, larger, memory),
    );
    expect(moved.compared).toBe(600);
    expect(moved.added).toBe(more.length);
    // The folders' sectors shift with the one that grew: most notes are somewhere else.
    expect(moved.moved).toBeGreaterThan(300);
    expect(moved.movedOffPlace).toBeGreaterThan(300);
  });

  it('stays stable when the listing stops at the cap', () => {
    const pages = listingPages(VAULT, paths);
    const stable = arrival(overview, VAULT, pages, stablePlaces, 450);
    expect(stable.notes).toBe(450);
    expect(stable.movedAtLeastOnce).toBe(0);
    expect(arrival(overview, VAULT, pages.slice(0, 1), stablePlaces)).toMatchObject({
      steps: 0,
      notes: 200,
      drawnBefore: 0,
      worstStep: null,
    });
  });
});
