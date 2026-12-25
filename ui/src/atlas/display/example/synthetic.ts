// An invented private source for the example and the tests: the Atlas's own fixture world,
// through the same adapter a real one uses. It asks no server.

import { answerFromWorld, makeFixtureWorld } from '../../fixture';
import { buildScene, buildWorld, type Scene } from '../../model';
import { activityFromPulse, frameFromScene } from '../from-atlas';
import type { DisplayFrame, DisplaySink, PrivateSource } from '../types';

export function syntheticScene(notes = 260): Scene {
  const world = makeFixtureWorld(['org', 'team/orchard', 'person/alex'], notes);
  const overview = answerFromWorld(world, {});
  const loaded = overview.vaults.map(({ id }) => {
    const answer = answerFromWorld(world, { vault: id }, { pageSize: notes });
    const vault = answer.vaults[0];
    return {
      id,
      folders: vault?.folders ?? [],
      sources: vault?.sources ?? [],
      edges: answer.edges,
    };
  });
  return buildScene(
    buildWorld(
      overview.vaults,
      overview.reefs.map((r) => r.repo),
    ),
    loaded,
  );
}

/** A source whose connection the example's buttons drop, restore and end. */
export function syntheticSource(viewer: string, scene = syntheticScene()) {
  const frame: DisplayFrame = frameFromScene(scene);
  const relations = scene.edges.filter((e) => e.kind === 'relation' && e.toNote);
  let sink: DisplaySink | null = null;
  let lost = false;
  let opened = 0;
  let calls = 0;
  /** One traversal along a link the scene has, as `pulseFor` would describe the call. */
  const call = () => {
    const edge = relations[calls++ % Math.max(1, relations.length)];
    if (!edge?.toNote || lost) return;
    const place = ({ note }: typeof edge.from) => ({ vault: note.vault, note: note.path });
    const activity = activityFromPulse({
      kind: 'traverse',
      from: place(edge.from),
      places: [place(edge.toNote)],
    });
    if (activity) sink?.activity(activity);
  };
  const source: PrivateSource = {
    viewer,
    open: (given, signal) => {
      opened += 1;
      sink = given;
      lost = false;
      const timer = setInterval(call, 2500);
      signal.addEventListener('abort', () => {
        clearInterval(timer);
        if (sink === given) sink = null;
      });
      given.frame(frame);
      given.status('live');
    },
  };
  return {
    source,
    call,
    lose: () => {
      lost = true;
      sink?.status('lost');
    },
    recover: () => {
      lost = false;
      sink?.frame(frame);
      sink?.status('live');
    },
    deny: () => {
      sink?.status('denied');
    },
    /** How often the source was opened, and whether it is open now. */
    stats: () => ({ opened, open: sink !== null }),
  };
}
