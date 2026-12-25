import { describe, expect, it } from 'vitest';

import { readAtlasLocation } from '../../atlas/url';
import { worldToScreen } from '../../atlas/camera';
import { loadProject, type Loaded } from '../load';
import { candidatesOf } from './candidates';
import { checkCandidate } from './check';
import { rulesOf, type Exclusions } from './exclusions';
import { VIEW, revealMap } from './map';
import { START } from './state';
import { ALICE, EVENINGS, LENDING, LINE, PROJECT, TODAY, VAULT, lanternClient } from './testing';

async function reveal(
  exclusions: Exclusions = {},
  listed: (path: string) => boolean = () => true,
  gaps: Loaded['gaps'] = [],
) {
  const api = lanternClient();
  const loaded = await loadProject(api, PROJECT);
  const rules = rulesOf(exclusions);
  const [first] = candidatesOf(loaded, { viewer: ALICE, day: TODAY, state: START, rules });
  if (!first) throw new Error('no candidate');
  const verdict = await checkCandidate(api, loaded, first, { day: TODAY, onThisDay: true, rules });
  if (!verdict.ok) throw new Error(verdict.why);
  const shown = {
    ...loaded,
    // The titles of the reading may be old; the words use those the look gave.
    listed: loaded.listed
      .filter((note) => listed(note.path))
      .map((note) => ({ ...note, title: 'An old title' })),
    gaps,
  };
  const map = revealMap(shown, verdict.pick, rules);
  if (!map) throw new Error('no map');
  return map;
}

describe('the guided map', () => {
  it('goes from the project to the folder to the note, each with its Atlas address', async () => {
    const { steps } = await reveal();
    expect(steps.map(({ kind, text }) => [kind, text])).toEqual([
      ['project', 'This is team/lantern, with its 4 notes.'],
      ['folder', 'The memory is in the folder decisions.'],
      [
        'note',
        'It is a line of “Lantern lending”. A line of “Winter evenings”, written down on 2026-12-05, links to this note.',
      ],
    ]);
    const places = steps.map(({ href }) =>
      readAtlasLocation(new URL(href, 'http://localhost').searchParams),
    );
    expect(places[0]).toMatchObject({ vault: VAULT, folder: null, note: null });
    expect(places[1]).toMatchObject({ vault: VAULT, folder: 'decisions', note: null });
    expect(places[2]).toMatchObject({ vault: VAULT, note: LENDING, line: LINE.loans });
  });

  it('has the note, and the one that leads to it, in view at the last step', async () => {
    const { steps, target, from } = await reveal();
    const camera = steps.at(-1)?.camera;
    if (!camera || !target || !from) throw new Error('not placed');
    expect([target.note.path, from.note.path]).toEqual([LENDING, EVENINGS]);
    for (const { x, y } of [target, from]) {
      const at = worldToScreen(camera, VIEW, x, y);
      expect(at.x).toBeGreaterThan(0);
      expect(at.x).toBeLessThan(VIEW.width);
      expect(at.y).toBeGreaterThan(0);
      expect(at.y).toBeLessThan(VIEW.height);
    }
  });

  it('does not draw what is left out, says so, and moves nothing for it', async () => {
    const whole = await reveal();
    const less = await reveal({ folders: ['people'] });
    expect(less.steps[0]?.text).toBe('This is team/lantern, with 3 of its notes.');
    expect(less.notes.map(({ note }) => note.path)).not.toContain('people/volunteers.md');
    expect([less.target?.x, less.target?.y]).toEqual([whole.target?.x, whole.target?.y]);
  });

  it('stays with the project when the list of notes stopped before the note', async () => {
    const { steps, target } = await reveal({}, (path) => path !== LENDING, [
      { kind: 'listing', listed: 3, total: 4 },
    ]);
    expect(steps[0]?.text).toBe('This is team/lantern, with 3 of its notes.');
    expect(target).toBeUndefined();
    expect(steps.map(({ kind }) => kind)).toEqual(['project']);
  });
});
