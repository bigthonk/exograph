// The plan of a seeded root (issue 423): the same root every time, of the size asked
// for, so that two runs of the benchmark measure the same thing.

import { describe, expect, it } from 'vitest';

import {
  BIG_VAULT,
  FOLDERS,
  LINES_PER_NOTE,
  SOURCES_PER_VAULT,
  VAULTS,
  firstNoteOf,
  folderCounts,
  newNoteArgs,
  seedFiles,
  seedSize,
  split,
  titleOfPath,
  vaultCounts,
} from './seed-plan';

describe('the seeded root', () => {
  it('splits a total into whole shares that sum to it', () => {
    expect(split(10, [50, 30, 20])).toEqual([5, 3, 2]);
    expect(split(7, [50, 30, 20])).toEqual([4, 2, 1]);
    expect(split(1, [10, 10, 20, 60])).toEqual([0, 0, 0, 1]);
    for (const total of [0, 1, 999, 1000, 10_000, 100_001]) {
      const shares = split(
        total,
        FOLDERS.map(([, percent]) => percent),
      );
      expect(shares.reduce((a, b) => a + b, 0)).toBe(total);
    }
  });

  it('has exactly the notes asked for, over its vaults and their folders', () => {
    for (const notes of [1000, 10_000, 100_000]) {
      const vaults = vaultCounts(notes);
      expect(vaults.map((v) => v.id)).toEqual(VAULTS.map(([id]) => id));
      expect(vaults.reduce((sum, v) => sum + v.notes, 0)).toBe(notes);
      for (const vault of vaults) {
        expect(folderCounts(vault.notes).reduce((sum, f) => sum + f.notes, 0)).toBe(vault.notes);
      }
      const size = seedSize(notes);
      expect(size.lines).toBe(notes * LINES_PER_NOTE);
      expect(size.bigVault.id).toBe(BIG_VAULT);
      expect(size.bigVault.notes).toBe(Math.max(...vaults.map((v) => v.notes)));
    }
  });

  it('plans the same files every time, each path once', () => {
    const first = [...seedFiles(300)];
    const again = [...seedFiles(300)];
    expect(again).toEqual(first);
    expect(first).toHaveLength(300 + VAULTS.length * SOURCES_PER_VAULT);
    expect(new Set(first.map((f) => `${f.vault}\n${f.path}`)).size).toBe(first.length);
    // Every folder of the largest vault holds its share.
    const big = first.filter((f) => f.vault === BIG_VAULT && !f.path.startsWith('sources/'));
    for (const folder of folderCounts(big.length)) {
      const held = big.filter((f) =>
        folder.path === '' ? !f.path.includes('/') : f.path.startsWith(`${folder.path}/`),
      );
      expect(held).toHaveLength(folder.notes);
    }
  });

  it('writes notes of four sourced, dated lines', () => {
    const note = [...seedFiles(40)].find((f) => !f.path.startsWith('sources/'));
    const lines = note?.body.split('\n').filter((line) => line.startsWith('- [')) ?? [];
    const observations = lines.filter((line) => line.includes('src:[['));
    expect(observations).toHaveLength(LINES_PER_NOTE);
    for (const line of observations)
      expect(line).toMatch(/#stated src:\[\[.+\]\] \(2026-\d\d-\d\d\)$/);
  });

  it("names a folder's first note, and a seeded note's title", () => {
    const first = firstNoteOf(BIG_VAULT, 600, 'decisions');
    expect(first).toMatch(/^decisions\/note-\d{6}\.md$/);
    const all = [...seedFiles(1000)].filter(
      (f) => f.vault === BIG_VAULT && f.path.startsWith('decisions/'),
    );
    expect(first).toBe(all.map((f) => f.path).sort()[0]);
    const file = all.find((f) => f.path === first);
    expect(file?.body).toContain(`title: ${titleOfPath(BIG_VAULT, first ?? '')}\n`);
    expect(firstNoteOf(BIG_VAULT, 600, 'no-such-folder')).toBeNull();
    expect(() => titleOfPath(BIG_VAULT, 'decisions/other.md')).toThrow('not a seeded note');
  });

  it('plans writes that sort before and after the seeded notes of their folder', () => {
    const early = newNoteArgs(BIG_VAULT, 1);
    const late = newNoteArgs(BIG_VAULT, 1, { tag: 'zz', folder: 'services' });
    expect(early.note).toBe('decisions/bench-write-0001.md');
    expect(early.note < 'decisions/note-000000.md').toBe(true);
    expect(late.note > 'services/note-999999.md').toBe(true);
    expect(newNoteArgs(BIG_VAULT, 2).note).not.toBe(early.note);
    expect(early.observations).toHaveLength(1);
    expect(early.observations[0]?.sources).toHaveLength(1);
  });
});
