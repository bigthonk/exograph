// One highlight for each event: which steps the map plays, and which are left to growth,
// to a replay, or to the words alone.

import { describe, expect, it, vi } from 'vitest';

import { additions, GROWN_AT_ONCE } from '../growth';
import type { Scene } from '../model';
import { MAX_STROKES } from '../trails/painter';
import type { TrailSource, TrailStep } from '../trails';
import { LATE_MS, LiveStory, SAME_LINK_MS, WAIT_MS, type StoryView } from './story';
import { edge, mapOf, NO_FILTERS, projectOf, SHED, VAULT } from './testing';

const T0 = Date.parse('2026-12-25T12:00:00.000Z');
const NOTES = ['pump.md', 'digest.md', 'scout.md', 'beds.md'];
const at = (note: string, vault = VAULT) => ({ vault, note });

let ids = 0;
function step(
  kind: TrailStep['pulse']['kind'],
  places: TrailStep['pulse']['places'],
  more: { from?: TrailStep['pulse']['from']; source?: TrailSource; time?: number } = {},
): TrailStep {
  ids += 1;
  return {
    id: String(ids),
    source: more.source ?? 'live',
    at: 0,
    tool: kind === 'write' || kind === 'evidence' ? 'note_append' : 'read',
    actor: 'agent:ada-helper',
    time: new Date(T0 + (more.time ?? 0)).toISOString(),
    pulse: { kind, places, ...(more.from ? { from: more.from } : {}) },
  };
}

/** A story over one map, told step by step as React would. */
function telling(scene: Scene = mapOf()) {
  const story = new LiveStory();
  const state = { scene, replay: 'none' as StoryView['replay'], steps: [] as TrailStep[] };
  let now = 0;
  const tell = () => {
    const view = { scene: state.scene, project: projectOf(state.scene), replay: state.replay };
    story.follow(state.steps, view, now, T0 + now);
  };
  return {
    story,
    state,
    pass: (ms: number) => {
      now += ms;
      tell();
    },
    add: (...steps: TrailStep[]) => {
      state.steps = [...state.steps, ...steps];
      tell();
    },
    /** The map gets another scene: the story hears it first, then growth, as in AtlasCanvas. */
    index: (next: Scene) => {
      const base = { asOf: null, completeVaults: new Set([VAULT]), filters: NO_FILTERS };
      const before = { ...base, focusedVault: null, scene: state.scene };
      state.scene = next;
      tell();
      const changes = additions(before, { ...before, scene: next });
      return { changes, told: story.grew(changes, now) };
    },
    playing: () =>
      story
        .playing()
        .map(({ pulse, source }) => [
          source,
          pulse.kind,
          pulse.places.map((place) => place.note ?? place.vault ?? place.repo),
        ]),
  };
}

describe('a write', () => {
  it('rings a note the map has, once', () => {
    const { add, playing, pass } = telling();
    add(step('write', [at('pump.md')]));
    pass(100);
    expect(playing()).toEqual([['live', 'write', ['pump.md']]]);
  });

  it('of a new note is left to growth, before and after the note is indexed', () => {
    const { add, playing, index } = telling();
    add(step('write', [at('new.md')]));
    expect(playing()).toEqual([]);
    const { changes } = index(mapOf([...NOTES, 'new.md']));
    expect(changes.notes).toHaveLength(1);
    expect(playing()).toEqual([]);
    // The bloom was that write's. The next is an event of its own, however soon it comes.
    add(step('write', [at('new.md')]));
    expect(playing()).toEqual([['live', 'write', ['new.md']]]);
  });

  it('of a new note past those growth draws has its ring', () => {
    const { add, playing, index } = telling();
    const many = Array.from({ length: GROWN_AT_ONCE + 1 }, (_, i) => `n${i}.md`);
    const { changes } = index(mapOf([...NOTES, ...many]));
    for (const { note } of changes.notes) add(step('write', [at(note.path)]));
    expect(playing()).toEqual([['live', 'write', [changes.notes.at(-1)?.note.path]]]);
  });

  it('of a new note that growth drew first is not rung again; the next one is', () => {
    const { add, playing, index, pass } = telling();
    index(mapOf([...NOTES, 'new.md']));
    pass(200);
    add(step('write', [at('new.md')]));
    expect(playing()).toEqual([]);
    pass(200);
    add(step('write', [at('new.md')]));
    expect(playing()).toEqual([['live', 'write', ['new.md']]]);
  });
});

describe('a link that evidence and growth both know', () => {
  const evidence = (places = [at('beds.md')], from = at('scout.md')) =>
    step('evidence', places, { from });

  it('is drawn by evidence alone when that comes first', () => {
    const { add, playing, index } = telling();
    add(evidence());
    const { changes, told } = index(
      mapOf(NOTES, [edge('digest.md', 'pump.md'), edge('scout.md', 'beds.md')]),
    );
    expect(changes.edges).toHaveLength(1);
    expect(told).toEqual(new Set(changes.edges));
    expect(playing()).toEqual([['live', 'evidence', ['beds.md']]]);
  });

  it('is drawn by growth alone when that comes first', () => {
    const { add, playing, index } = telling();
    const { told } = index(mapOf(NOTES, [edge('scout.md', 'beds.md')]));
    expect(told.size).toBe(0);
    add(evidence([at('beds.md'), at('pump.md')]));
    expect(playing()).toEqual([['live', 'evidence', ['pump.md']]]);
    // Growth answered for one write. The evidence of the next is its own event.
    add(evidence());
    expect(playing()).toHaveLength(2);
  });

  it('is told apart from one much earlier', () => {
    const { add, index, pass } = telling();
    add(evidence());
    pass(SAME_LINK_MS);
    expect(index(mapOf(NOTES, [edge('scout.md', 'beds.md')])).told.size).toBe(0);
  });

  it('is left to growth past what a trail draws, and to evidence past what growth does', () => {
    const many = Array.from({ length: 12 }, (_, i) => `n${i}.md`);
    const links = many.map((note) => edge('scout.md', note));
    const first = telling(mapOf([...NOTES, ...many], []));
    first.add(evidence(many.map((note) => at(note))));
    expect(first.index(mapOf([...NOTES, ...many], links)).told.size).toBe(MAX_STROKES);

    const second = telling(mapOf([...NOTES, ...many], []));
    second.index(mapOf([...NOTES, ...many], links));
    second.add(evidence(many.map((note) => at(note))));
    expect(second.playing()[0]?.[2]).toHaveLength(many.length - GROWN_AT_ONCE);
  });

  it('from a note not on the map yet waits for it, then plays from its start', () => {
    const { add, playing, index, pass, story } = telling();
    add(evidence([at('beds.md')], at('new.md')));
    pass(3_000);
    expect(playing()).toEqual([]);
    const { changes, told } = index(mapOf([...NOTES, 'new.md'], [edge('new.md', 'beds.md')]));
    expect(playing()).toEqual([['live', 'evidence', ['beds.md']]]);
    expect(story.playing()[0]?.at).toBe(3_000);
    // Growth blooms the note and leaves the link.
    expect(changes.notes).toHaveLength(1);
    expect(told.size).toBe(1);
  });

  it('waits no longer than the index takes', () => {
    const { add, playing, index, pass } = telling();
    add(evidence([at('beds.md')], at('new.md')));
    pass(WAIT_MS);
    index(mapOf([...NOTES, 'new.md']));
    expect(playing()).toEqual([]);
  });
});

describe('a place with no note drawn', () => {
  it('stands at its vault once, however many notes were touched there', () => {
    const { add, playing } = telling();
    add(step('hit', [at('a.md', SHED), at('b.md', SHED), at('pump.md')]));
    expect(playing()).toEqual([['live', 'hit', [SHED, 'pump.md']]]);
  });

  it('gives no line from the middle of a vault', () => {
    const { add, story } = telling();
    add(step('traverse', [at('pump.md')], { from: at('a.md', SHED) }));
    add(step('evidence', [at('pump.md')], { from: at('a.md', SHED) }));
    expect(story.playing().map(({ pulse }) => [pulse.kind, pulse.from])).toEqual([
      ['traverse', undefined],
    ]);
  });

  it('sets nothing off again when its vault loads', () => {
    const { add, playing, state, pass } = telling({ ...mapOf(), vaults: new Map() });
    add(step('read', [at('pump.md')]));
    expect(playing()).toEqual([['live', 'read', [VAULT]]]);
    state.scene = mapOf();
    pass(50);
    expect(playing()).toEqual([['live', 'read', [VAULT]]]);
  });
});

describe('live and replay', () => {
  it('are not drawn together: a replay has the map while it plays', () => {
    const { add, playing, state } = telling();
    add(step('read', [at('pump.md')]));
    state.replay = 'playing';
    add(step('read', [at('beds.md')], { source: 'replay' }));
    expect(playing()).toEqual([['replay', 'read', ['beds.md']]]);
    add(step('read', [at('scout.md')]));
    expect(playing()).toEqual([['replay', 'read', ['beds.md']]]);
    state.replay = 'ending';
    add();
    expect(playing()).toEqual([['replay', 'read', ['beds.md']]]);
    // What was live meanwhile does not come late; the next live call takes the map back.
    add(step('read', [at('digest.md')]));
    expect(playing()).toEqual([['live', 'read', ['digest.md']]]);
  });

  it('do not share links: a replay takes none from growth, nor hides one', () => {
    const { add, index, playing, state } = telling();
    state.replay = 'playing';
    add(step('evidence', [at('beds.md')], { from: at('scout.md'), source: 'replay' }));
    expect(index(mapOf(NOTES, [edge('scout.md', 'beds.md')])).told.size).toBe(0);
    add(step('evidence', [at('beds.md')], { from: at('scout.md'), source: 'replay' }));
    expect(playing()).toHaveLength(2);
  });

  it('a replay is not late, however old its calls are', () => {
    const { add, playing, state } = telling();
    add(step('read', [at('pump.md')]));
    state.replay = 'playing';
    add(step('read', [at('beds.md')], { source: 'replay', time: -3_600_000 }));
    expect(playing()).toHaveLength(1);
  });
});

it('a live write that growth will draw ends what a replay left on the map', () => {
  const { add, playing, state } = telling();
  state.replay = 'playing';
  add(step('read', [at('beds.md')], { source: 'replay' }));
  state.replay = 'ending';
  add(step('write', [at('new.md')]));
  expect(playing()).toEqual([]);
});

it('a replayed write leaves the bloom of a new note to the live one', () => {
  const { add, playing, state, index } = telling();
  index(mapOf([...NOTES, 'new.md']));
  state.replay = 'playing';
  add(step('write', [at('new.md')], { source: 'replay' }));
  state.replay = 'none';
  add(step('write', [at('new.md')]));
  expect(playing()).toEqual([]);
});

describe('a stream that was away', () => {
  it('brings its old calls to the words only, with their evidence, and new ones to the map', () => {
    const { add, playing, pass } = telling();
    add(step('read', [at('pump.md')]));
    pass(60_000);
    const old = { time: 60_000 - LATE_MS - 1 };
    add(step('write', [at('beds.md')], old));
    add(step('evidence', [at('pump.md')], { ...old, from: at('beds.md') }));
    add(step('read', [at('scout.md')], { time: 60_000 }));
    expect(playing()).toEqual([
      ['live', 'read', ['pump.md']],
      ['live', 'read', ['scout.md']],
    ]);
  });

  it('counts from the quickest call, so a clock that is off loses nothing', () => {
    const { add, playing, pass } = telling();
    add(step('read', [at('pump.md')], { time: -120_000 }));
    pass(1_000);
    add(step('read', [at('beds.md')], { time: -119_000 }));
    expect(playing()).toHaveLength(2);
  });
});

it('takes nothing along when Live is turned off and on again', () => {
  const { add, index, story, state, playing } = telling();
  add(step('evidence', [at('beds.md')], { from: at('scout.md') }));
  add(step('evidence', [at('beds.md')], { from: at('new.md') }));
  story.reset();
  state.steps = [];
  const { told } = index(mapOf([...NOTES, 'new.md'], [edge('scout.md', 'beds.md')]));
  expect(told.size).toBe(0);
  expect(playing()).toEqual([]);
});

it('keeps no step that was cleared, and tells its listeners only of a change', () => {
  const { add, playing, state, story, pass } = telling();
  const heard = vi.fn();
  const stop = story.subscribe(heard);
  add(step('read', [at('pump.md')]));
  expect(heard).toHaveBeenCalledTimes(1);
  pass(10);
  expect(heard).toHaveBeenCalledTimes(1);
  state.steps = [];
  pass(10);
  expect(playing()).toEqual([]);
  expect(heard).toHaveBeenCalledTimes(2);
  stop();
  add(step('read', [at('pump.md')]));
  expect(heard).toHaveBeenCalledTimes(2);
});
