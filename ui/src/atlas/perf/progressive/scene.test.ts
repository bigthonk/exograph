// The prototype's scene is the production scene with another layout: the same notes,
// the same edges, and a memory of seats for as long as a page is open.

import { describe, expect, it } from 'vitest';

import { noteKey } from '../../layout';
import { buildScene, buildWorld, type SceneEdge } from '../../model';
import type { GraphEdge } from '../../types';
import { listingPages, noteAt, seededPaths } from '../listing-fixture';
import { mergePages } from '../placement';
import { buildStableScene, type SeatMemory, type StableLoaded } from './scene';
import { stableWorld } from './stable-layout';

const A = 'team/platform';
const B = 'team/payments';

function vault(id: string, paths: readonly string[], edges: GraphEdge[] = []): StableLoaded {
  const listing = mergePages(
    id,
    listingPages(id, paths, {
      edges,
      sources: [{ path: 'sources/review-00.md', title: 'Review 0' }],
    }),
  );
  return listing;
}

const describeEdge = (edge: SceneEdge) =>
  [
    edge.kind,
    edge.name ?? '',
    edge.from.key,
    edge.toNote?.key ?? '',
    edge.toShelf ? noteKey(edge.toShelf.vault, edge.toShelf.path) : '',
    edge.toReef?.repo ?? '',
  ].join(' | ');

describe('the stable scene', () => {
  const pathsA = seededPaths(A, 120);
  const pathsB = seededPaths(B, 60);
  const [a0 = '', a1 = '', a2 = ''] = pathsA;
  const [b0 = ''] = pathsB;
  const edges: GraphEdge[] = [
    { kind: 'relation', name: 'depends_on', from: { vault: A, note: a0 }, to: { note: a1 } },
    { kind: 'relation', name: 'part_of', from: { vault: A, note: a1 }, to: { vault: B, note: b0 } },
    { kind: 'citation', from: { vault: A, note: a2 }, to: { note: 'sources/review-00.md' } },
    { kind: 'anchor', from: { vault: A, note: a2 }, to: { repo: 'payments' } },
    // Not drawn: an end that is not placed, a repository with no reef, a vault not on the map.
    { kind: 'relation', name: 'x', from: { vault: A, note: a0 }, to: { note: 'nowhere.md' } },
    { kind: 'anchor', from: { vault: A, note: a0 }, to: { repo: 'unknown' } },
    { kind: 'relation', name: 'x', from: { vault: A, note: a0 }, to: { vault: 'other', note: a1 } },
    { kind: 'relation', name: 'x', from: { vault: A, note: 'nowhere.md' }, to: { note: a1 } },
  ];
  const overview = [
    { id: A, notes: pathsA.length },
    { id: B, notes: pathsB.length },
  ];
  const loaded = [vault(A, pathsA, edges), vault(B, pathsB)];

  it('holds the notes and resolves the edges production does', () => {
    const production = buildScene(buildWorld(overview, ['payments']), loaded);
    const stable = buildStableScene(stableWorld(overview, ['payments']), loaded);
    expect([...stable.notes.keys()].sort()).toEqual([...production.notes.keys()].sort());
    expect(stable.edges.map(describeEdge).sort()).toEqual(
      production.edges.map(describeEdge).sort(),
    );
    expect(stable.edges).toHaveLength(4);
    expect([...stable.edgesByNote.keys()].sort()).toEqual(
      [...production.edgesByNote.keys()].sort(),
    );
    // The shelf holds the same sources; the island under it is sized for a capacity.
    expect(stable.vaults.get(A)?.shelf.map((cell) => cell.path)).toEqual(
      production.vaults.get(A)?.shelf.map((cell) => cell.path),
    );
    // The hit test's grid holds every note once.
    const inGrid = [...stable.grid.values()].flat();
    expect(inGrid).toHaveLength(stable.notes.size);
  });

  it('leaves out a vault that has no island', () => {
    const scene = buildStableScene(stableWorld([overview[0] ?? { id: A, notes: 0 }], []), loaded);
    expect([...scene.vaults.keys()]).toEqual([A]);
    expect(scene.notes.size).toBe(pathsA.length);
  });

  it('remembers seats while a vault stays loaded, and forgets a vault that left', () => {
    const world = stableWorld(overview, []);
    const memory: SeatMemory = new Map();
    const first = buildStableScene(world, loaded, memory);
    expect([...memory.keys()].sort()).toEqual([B, A].sort());
    // A note that sorts first in its folder is written, and the folder keeps its
    // capacity: no note that was drawn moves.
    const more = ['services/aaa-new.md', ...pathsA];
    const second = buildStableScene(world, [vault(A, more), vault(B, pathsB)], memory);
    for (const [key, note] of first.notes) {
      expect(second.notes.get(key)?.x).toBe(note.x);
      expect(second.notes.get(key)?.y).toBe(note.y);
    }
    expect(second.notes.size).toBe(first.notes.size + 1);
    // The same input again changes nothing, as React may build a scene twice.
    const again = buildStableScene(world, [vault(A, more), vault(B, pathsB)], memory);
    for (const [key, note] of second.notes) {
      expect(again.notes.get(key)?.x).toBe(note.x);
      expect(again.notes.get(key)?.y).toBe(note.y);
    }
    buildStableScene(world, [vault(B, pathsB)], memory);
    expect([...memory.keys()]).toEqual([B]);
  });

  it('places the notes of a vault whose listing has only begun', () => {
    const world = stableWorld(overview, []);
    const pages = listingPages(A, pathsA, { pageSize: 50 });
    const partial = mergePages(A, pages.slice(0, 1));
    const scene = buildStableScene(world, [partial]);
    expect(scene.notes.size).toBe(50);
    // Every folder of the vault has its region already.
    expect(scene.vaults.get(A)?.folders.length).toBe(partial.folderIndex?.length);
    expect(noteAt(A, a0).path).toBe(a0);
  });
});
