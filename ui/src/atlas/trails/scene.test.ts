// Where a place is and what is linked, from what the atlas has loaded.

import { describe, expect, it } from 'vitest';

import { SESSION } from '../../test/fixtures';
import { answerFromWorld, makeFixtureWorld } from '../fixture';
import { NO_FILTERS, buildScene, buildWorld, type SceneEdge } from '../model';
import { linkedBy, sceneProject } from './scene';

const fixture = makeFixtureWorld(SESSION.vaults.read, 60);
const world = buildWorld(
  fixture.vaults.map((v) => ({ id: v.id, notes: v.notes.length })),
  fixture.reefs,
);
const scene = buildScene(
  world,
  fixture.vaults.map((v) => {
    const answer = answerFromWorld(fixture, { vault: v.id }, { pageSize: 100_000 });
    const vault = answer.vaults[0];
    return {
      id: v.id,
      folders: vault?.folders ?? [],
      sources: vault?.sources ?? [],
      edges: answer.edges,
    };
  }),
);
const first = [...scene.notes.values()][0];
if (!first) throw new Error('fixture too small');
const { vault, path } = first.note;
const camera = {
  zoom: 2,
  project: ({ x, y }: { x: number; y: number }) => ({ x: x * 2 + 10, y: y * 2 }),
};
const project = sceneProject(scene, camera, NO_FILTERS, null);

describe('where a place is', () => {
  it('is the note’s own place, through the camera as it is now', () => {
    expect(project({ vault, note: path })).toEqual({
      state: 'shown',
      x: first.x * 2 + 10,
      y: first.y * 2,
      r: first.r * 2,
    });
    const reef = world.reefs[0];
    expect(project({ repo: reef?.repo ?? '' })).toMatchObject({ x: (reef?.x ?? 0) * 2 + 10 });
  });

  it('is missing, and not its vault’s place, for a note the map does not show', () => {
    expect(project({ vault, note: 'not/loaded.md' })).toEqual({ state: 'missing' });
    expect(project({ repo: 'never-indexed' })).toEqual({ state: 'missing' });
    const hidden = { ...NO_FILTERS, hiddenVaults: new Set([vault]) };
    const filtered = sceneProject(scene, camera, hidden, null);
    expect(filtered({ vault, note: path })).toEqual({ state: 'missing' });
    expect(filtered({ vault })).toEqual({ state: 'missing' });
  });

  it('is refused for a vault the overview does not list, once there is an overview', () => {
    const secret = { vault: 'team/elsewhere', note: 'a.md' };
    expect(project(secret)).toEqual({ state: 'refused' });
    const empty = buildScene(buildWorld([], []), []);
    expect(sceneProject(empty, camera, NO_FILTERS, null)(secret)).toEqual({ state: 'missing' });
  });
});

describe('what the map links', () => {
  const end = (edge: SceneEdge) =>
    edge.toNote
      ? { vault: edge.toNote.note.vault, note: edge.toNote.note.path }
      : edge.toShelf
        ? { vault: edge.toShelf.vault, note: edge.toShelf.path }
        : { repo: edge.toReef?.repo ?? '' };
  const linked = linkedBy(scene.edges, null);

  it('is every edge it draws, both ways', () => {
    for (const kind of ['relation', 'citation', 'anchor']) {
      const edge = scene.edges.find((e) => e.kind === kind);
      if (!edge) throw new Error(`the fixture has no ${kind}`);
      const from = { vault: edge.from.note.vault, note: edge.from.note.path };
      expect(linked(from, end(edge))).toBe(true);
      expect(linked(end(edge), from)).toBe(true);
    }
  });

  it('is not two notes that are only linked to a third', () => {
    const joined = new Set(
      scene.edges.filter((e) => e.toNote).map((e) => `${e.from.key}|${e.toNote?.key ?? ''}`),
    );
    const apart = [...scene.notes.values()].find(
      (n) =>
        n !== first && !joined.has(`${first.key}|${n.key}`) && !joined.has(`${n.key}|${first.key}`),
    );
    expect(
      linked(
        { vault, note: path },
        { vault: apart?.note.vault ?? '', note: apart?.note.path ?? '' },
      ),
    ).toBe(false);
  });

  it('leaves out a relation that was not there on the day shown', () => {
    const edge = scene.edges.find((e) => e.kind === 'relation' && e.toNote);
    if (!edge?.toNote) throw new Error('the fixture has no relation');
    const gone = { ...edge, from: { ...edge.from, note: { ...edge.from.note, valid_lines: 0 } } };
    const from = { vault: edge.from.note.vault, note: edge.from.note.path };
    expect(linkedBy([gone], null)(from, end(edge))).toBe(true);
    expect(linkedBy([gone], '2026-01-01')(from, end(edge))).toBe(false);
  });
});
