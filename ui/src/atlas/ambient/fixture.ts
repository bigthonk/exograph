// The invented map of the example and the tests: 1,200 notes, as the server answers them
// (../fixture.ts). No real note, vault or repository is in it.

import { answerFromWorld, makeFixtureWorld } from '../fixture';
import { layoutGroups } from '../layout';
import { buildScene, buildWorld, NO_FILTERS, type Scene } from '../model';
import type { MapInputs } from './marks';

/**
 * A scene of `notes` notes. One vault alone is drawn by its folders, as the Atlas shows a
 * person's first memory; several are drawn as islands.
 */
export function ambientScene(vaults: readonly string[] = ['org'], notes = 1200): Scene {
  const fixture = makeFixtureWorld(vaults, notes);
  const loaded = fixture.vaults.map(({ id }) => {
    const answer = answerFromWorld(fixture, { vault: id }, { pageSize: 100_000 });
    const [vault] = answer.vaults;
    return {
      id,
      folders: vault?.folders ?? [],
      sources: vault?.sources ?? [],
      edges: answer.edges,
    };
  });
  const counts = fixture.vaults.map((v) => ({ id: v.id, notes: v.notes.length }));
  const [only, ...others] = loaded;
  const world =
    only && others.length === 0
      ? layoutGroups(
          counts,
          only.id,
          only.folders.map((f) => ({ path: f.path, notes: f.notes.length })),
          fixture.reefs,
        )
      : buildWorld(counts, fixture.reefs);
  return buildScene(world, loaded);
}

/** The map at rest: nothing chosen, nothing filtered, today. */
export function restingInputs(scene: Scene): MapInputs {
  return {
    scene,
    selected: null,
    focusedVault: null,
    neighbourhood: null,
    filters: NO_FILTERS,
    asOf: null,
    treeFocus: null,
    extraEdges: [],
    openGroup: null,
    repoName: (id) => id.split('/').at(-1) ?? id,
  };
}
