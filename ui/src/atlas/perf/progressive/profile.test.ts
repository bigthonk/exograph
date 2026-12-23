// The rendering profile's inputs. The timings themselves need a browser's canvas and
// are taken by the benchmark (../bench.mjs).

import { describe, expect, it } from 'vitest';

import { listingPages, seededPaths } from '../listing-fixture';
import { mergePages } from '../placement';
import { ZOOMS, firstNotes } from './profile';
import { lodFor } from '../../lod';

describe('the rendering profile', () => {
  const listing = mergePages(
    'team/platform',
    listingPages('team/platform', seededPaths('team/platform', 300)),
  );

  it('cuts a listing to its first notes, in the order the page holds them', () => {
    const cut = firstNotes(listing.folders, 100);
    const kept = cut.flatMap((f) => f.notes.map((n) => n.path));
    expect(kept).toHaveLength(100);
    expect(kept.sort()).toEqual(
      listing.folders
        .flatMap((f) => f.notes.map((n) => n.path))
        .sort()
        .slice(0, 100),
    );
    expect(cut.map((f) => f.path)).toEqual([...cut.map((f) => f.path)].sort());
    expect(cut.every((f) => f.notes.length > 0)).toBe(true);
    expect(firstNotes(listing.folders, 1000).flatMap((f) => f.notes)).toHaveLength(300);
    expect(firstNotes(listing.folders, 0)).toEqual([]);
  });

  it('measures a frame at each level of detail the map has', () => {
    const levels = ZOOMS.map(([zoom]) => JSON.stringify(lodFor(zoom)));
    expect(new Set(levels).size).toBe(ZOOMS.length);
  });
});
