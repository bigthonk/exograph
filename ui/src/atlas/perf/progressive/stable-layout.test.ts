// The prototype's stable layout (issue 423: stable layout during updates): a note that
// is drawn stays where it is while pages arrive and when a note is written, and a
// reload shows one arrangement for one set of notes.

import { describe, expect, it } from 'vitest';

import { groundRadius, type PlacedNote } from '../../layout';
import { noteAt, seededPaths } from '../listing-fixture';
import { folderCounts } from '../seed-plan';
import {
  SPACING,
  assignSlots,
  capacity,
  homeSlot,
  stableVault,
  stableWorld,
  type FolderCount,
} from './stable-layout';

const VAULT = 'team/platform';

function foldersOf(paths: readonly string[]) {
  const folders = new Map<string, string[]>();
  for (const path of paths) {
    const top = path.includes('/') ? (path.split('/')[0] ?? '') : '';
    folders.set(top, [...(folders.get(top) ?? []), path]);
  }
  return [...folders].map(([path, notes]) => ({
    path,
    notes: notes.map((p) => noteAt(VAULT, p)),
  }));
}

function lay(paths: readonly string[], index: readonly FolderCount[] | null, total: number) {
  const island = stableWorld([{ id: VAULT, notes: total }], []).byId.get(VAULT);
  if (!island) throw new Error('no island');
  return { island, layout: stableVault(island, index, foldersOf(paths), []) };
}

const places = (notes: readonly PlacedNote[]) =>
  new Map(notes.map((n) => [n.key, `${n.x.toFixed(3)},${n.y.toFixed(3)}`]));

function shuffled<T>(items: readonly T[], seed: number): T[] {
  const out = [...items];
  let s = seed;
  for (let i = out.length - 1; i > 0; i--) {
    s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
    const j = s % (i + 1);
    [out[i], out[j]] = [out[j] as T, out[i] as T];
  }
  return out;
}

describe('capacity', () => {
  it('keeps a quarter to spare and changes only at a step', () => {
    expect([0, 1, 6, 7, 8, 9, 12, 13, 100, 600, 6000].map(capacity)).toEqual([
      8, 8, 8, 11, 11, 16, 16, 23, 128, 1024, 8192,
    ]);
    for (let notes = 0; notes < 3000; notes += 7) {
      expect(capacity(notes)).toBeGreaterThanOrEqual(Math.ceil(notes * 1.25));
      expect(capacity(notes + 1)).toBeGreaterThanOrEqual(capacity(notes));
    }
    // A count grows to the next step without its capacity, and so its ground, changing.
    const held = new Set(Array.from({ length: 159 }, (_, i) => capacity(1000 + i)));
    expect([...held]).toEqual([1448]);
    expect(capacity(1159)).toBe(2048);
  });

  it('spaces notes as the production layout does', () => {
    expect(groundRadius(4) - groundRadius(1)).toBeCloseTo(SPACING);
  });
});

describe('slots', () => {
  const paths = seededPaths(VAULT, 400).filter((p) => p.startsWith('decisions/'));

  it('gives every note a slot of its own, within the capacity', () => {
    const cap = capacity(paths.length);
    const slots = assignSlots(paths, cap);
    expect(slots.size).toBe(paths.length);
    expect(new Set(slots.values()).size).toBe(paths.length);
    for (const slot of slots.values()) {
      expect(slot).toBeGreaterThanOrEqual(0);
      expect(slot).toBeLessThan(cap);
    }
    // Most notes sit on their home slot or close after it.
    const far = paths.filter((p) => Math.abs((slots.get(p) ?? 0) - homeSlot(p, cap)) > 8);
    expect(far.length).toBeLessThan(paths.length / 10);
  });

  it('depends only on the set of notes, not on their order', () => {
    const cap = capacity(paths.length);
    const one = assignSlots(paths, cap);
    for (const seed of [1, 2, 3]) {
      expect(assignSlots(shuffled(paths, seed), cap)).toEqual(one);
    }
  });

  it('seats a listing page by page without moving a note of an earlier page', () => {
    const cap = capacity(paths.length);
    const whole = assignSlots(paths, cap);
    for (const upTo of [1, 50, 99, paths.length - 1]) {
      const part = assignSlots(paths.slice(0, upTo), cap);
      for (const [path, slot] of part) expect(whole.get(path)).toBe(slot);
    }
  });

  it('keeps the seats it is given, and seats a new note on a free slot', () => {
    const cap = capacity(paths.length + 1);
    const before = assignSlots(paths, cap);
    // A note that sorts before every other: path order alone would seat it first.
    const added = ['decisions/aaa-new.md', ...paths];
    const kept = assignSlots(added, cap, before);
    for (const [path, slot] of before) expect(kept.get(path)).toBe(slot);
    expect(new Set(kept.values()).size).toBe(added.length);
    // Seating again from the seats given changes nothing.
    expect(assignSlots(added, cap, kept)).toEqual(kept);
    // A kept seat that is out of range, or taken twice, is not kept.
    const broken = new Map([...before].map(([path]) => [path, cap + 5]));
    expect(assignSlots(paths, cap, broken)).toEqual(before);
    const [a, b] = paths;
    const twice = assignSlots(
      paths,
      cap,
      new Map([
        [a ?? '', 3],
        [b ?? '', 3],
      ]),
    );
    expect(twice.get(a ?? '')).toBe(3);
    expect(twice.get(b ?? '')).not.toBe(3);
    expect(new Set(twice.values()).size).toBe(paths.length);
  });

  it('fills every slot when it must, and refuses more notes than slots', () => {
    const full = assignSlots(paths.slice(0, 16), 16);
    expect([...full.values()].sort((x, y) => x - y)).toEqual(
      Array.from({ length: 16 }, (_, i) => i),
    );
    expect(() => assignSlots(paths.slice(0, 17), 16)).toThrow('do not fit');
  });
});

describe('a vault on its island', () => {
  const total = 600;
  const all = seededPaths(VAULT, total);
  const index = folderCounts(total);

  it('places every note on the ground, apart from the others', () => {
    const { island, layout } = lay(all, index, total);
    expect(layout.notes).toHaveLength(total);
    let nearest = Infinity;
    for (const [i, note] of layout.notes.entries()) {
      const fromCentre = Math.hypot(note.x - island.inner.cx, note.y - island.inner.cy);
      expect(fromCentre).toBeLessThanOrEqual(island.inner.r);
      for (const other of layout.notes.slice(i + 1)) {
        nearest = Math.min(nearest, Math.hypot(note.x - other.x, note.y - other.y));
      }
    }
    // The spiral's closest neighbours are a little under one spacing apart.
    expect(nearest).toBeGreaterThan(SPACING * 0.6);
  });

  it('gives every folder its sector before any of its notes has arrived', () => {
    const { layout: empty } = lay([], index, total);
    const { layout: whole } = lay(all, index, total);
    expect(empty.folders.map((f) => f.path)).toEqual(whole.folders.map((f) => f.path));
    expect(empty.folders.map((f) => [f.a0, f.a1, f.labelX, f.labelY])).toEqual(
      whole.folders.map((f) => [f.a0, f.a1, f.labelX, f.labelY]),
    );
    // The sectors go once round the island and do not overlap.
    expect(whole.folders[0]?.a0).toBe(0);
    expect(whole.folders.at(-1)?.a1).toBeCloseTo(Math.PI * 2);
    for (const [i, folder] of whole.folders.entries()) {
      expect(folder.a1).toBeGreaterThan(folder.a0);
      const next = whole.folders[i + 1];
      if (next) expect(next.a0).toBeCloseTo(folder.a1);
    }
  });

  it('draws a listing page by page without moving a note', () => {
    const { layout: whole } = lay(all, index, total);
    const final = places(whole.notes);
    for (const upTo of [200, 400]) {
      const { layout } = lay(all.slice(0, upTo), index, total);
      for (const [key, place] of places(layout.notes)) expect(final.get(key)).toBe(place);
    }
  });

  it('moves no note for a new one while the page is open, and few after a reload', () => {
    const island = stableWorld([{ id: VAULT, notes: total }], []).byId.get(VAULT);
    if (!island) throw new Error('no island');
    const before = stableVault(island, index, foldersOf(all), []);
    const added = [...all, 'decisions/aaa-new.md'].sort();
    const open = stableVault(island, index, foldersOf(added), [], before.seats);
    const was = places(before.notes);
    const now = places(open.notes);
    for (const [key, place] of was) expect(now.get(key)).toBe(place);
    expect(now.size).toBe(was.size + 1);
    expect(new Set(now.values()).size).toBe(now.size);

    const reloaded = places(stableVault(island, index, foldersOf(added), []).notes);
    const moved = [...was].filter(([key, place]) => reloaded.get(key) !== place);
    expect(moved.length).toBeLessThan(20);
    // Only notes of the new note's own folder can have moved.
    for (const [key] of moved) expect(key).toContain('decisions/');
  });

  it('lays a folder out afresh when it outgrows its capacity, and says which seats it gave', () => {
    const island = stableWorld([{ id: VAULT, notes: total }], []).byId.get(VAULT);
    if (!island) throw new Error('no island');
    const few = all.filter((p) => p.startsWith('glossary/'));
    const small = stableVault(island, null, foldersOf(few), []);
    expect(small.seats.get('glossary')?.cap).toBe(capacity(few.length));
    expect(small.seats.get('glossary')?.slots.size).toBe(few.length);
    const more = Array.from({ length: 40 }, (_, i) => `glossary/extra-${String(i)}.md`);
    const grown = stableVault(island, null, foldersOf([...few, ...more]), [], small.seats);
    expect(grown.seats.get('glossary')?.cap).toBe(capacity(few.length + more.length));
    expect(grown.notes).toHaveLength(few.length + more.length);
    expect(new Set(places(grown.notes).values()).size).toBe(grown.notes.length);
  });

  // A limit, held here so that it is known: every folder has room for at least eight
  // notes, and the ground is sized for the vault's notes, so many small folders crowd it.
  it('crowds a vault of many small folders closer than a disc is wide', () => {
    const many = Array.from(
      { length: 200 },
      (_, i) => `folder-${String(i).padStart(3, '0')}/note.md`,
    );
    const { island, layout } = lay(many, null, many.length);
    expect(layout.notes).toHaveLength(many.length);
    let nearest = Infinity;
    for (const [i, note] of layout.notes.entries()) {
      expect(Math.hypot(note.x - island.inner.cx, note.y - island.inner.cy)).toBeLessThanOrEqual(
        island.inner.r,
      );
      for (const other of layout.notes.slice(i + 1)) {
        nearest = Math.min(nearest, Math.hypot(note.x - other.x, note.y - other.y));
      }
    }
    // The smallest disc is 16 px wide (layout.ts, discRadius).
    expect(nearest).toBeLessThan(16);
    expect(nearest).toBeGreaterThan(0);
  });

  it('counts a folder the index does not name, or names too small, by its notes', () => {
    const stale: FolderCount[] = [{ path: 'decisions', notes: 2 }];
    const { layout } = lay(all, stale, total);
    expect(layout.notes).toHaveLength(total);
    expect(layout.folders.map((f) => f.path)).toEqual(
      [...new Set(all.map((p) => (p.includes('/') ? (p.split('/')[0] ?? '') : '')))].sort(),
    );
  });
});
