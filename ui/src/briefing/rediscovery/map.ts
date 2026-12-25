// The guided way to a line on the map: the whole project, then its folder, then its note,
// with the recent line that leads there when there is one. Pure functions over what the
// briefing read; the notes are placed by the Atlas's own layout, and the Atlas itself is
// neither loaded nor changed. Each step also carries the Atlas address of what it shows,
// so an app that has the real map open can drive it instead (`onStep`).

import { fitBounds, type Camera } from '../../atlas/camera';
import {
  layoutVault,
  layoutWorld,
  noteKey,
  type Bounds,
  type Island,
  type PlacedNote,
} from '../../atlas/layout';
import { HOME, atlasSearch, type AtlasLocation } from '../../atlas/url';
import type { Loaded } from '../load';
import { noteName, scopeName, topFolder } from '../scope';
import type { PickedLine } from './check';
import { excludesPath, excludesText, type Rules } from './exclusions';
import type { Trail } from './candidates';

export interface MapStep {
  kind: 'project' | 'folder' | 'note';
  /** What the step shows, in a sentence. */
  text: string;
  /** The same place on the Atlas. */
  location: AtlasLocation;
  href: string;
  /** Where the small map looks. */
  camera: Camera;
}

export interface RevealMap {
  island: Island;
  /** The notes drawn. An excluded note leaves a gap: it is not drawn. */
  notes: PlacedNote[];
  /** The note of the line; undefined when the reading's list does not have it. */
  target: PlacedNote | undefined;
  /** The note of the recent line that leads to it. */
  from: PlacedNote | undefined;
  steps: MapStep[];
}

/** The small map, in its own units. */
export const VIEW = { width: 480, height: 220 } as const;
/** As near as a step goes: a disc and the ones around it. */
const NEAREST = 3;

function step(
  kind: MapStep['kind'],
  text: string,
  place: Partial<AtlasLocation>,
  bounds: Bounds,
  nearest: number,
): MapStep {
  const location: AtlasLocation = { ...HOME, ...place };
  return {
    kind,
    text,
    location,
    href: `/atlas${atlasSearch(location)}`,
    camera: fitBounds(bounds, VIEW, 16, nearest),
  };
}

/** The bounds of some points, with `room` around them. */
function boundsOf(points: ReadonlyArray<{ x: number; y: number }>, room: number): Bounds {
  const xs = points.map((p) => p.x);
  const ys = points.map((p) => p.y);
  return {
    minX: xs.reduce((a, b) => Math.min(a, b), Infinity) - room,
    minY: ys.reduce((a, b) => Math.min(a, b), Infinity) - room,
    maxX: xs.reduce((a, b) => Math.max(a, b), -Infinity) + room,
    maxY: ys.reduce((a, b) => Math.max(a, b), -Infinity) + room,
  };
}

const KINDS: Readonly<Record<string, string>> = {
  endorsed: 'endorses it',
  linked: 'links to this note',
  'same-source': 'cites the same source',
};

/** The first reason that rests on a line of another note, and how that line leads here. */
function trailOf(pick: PickedLine): { trail: Trail; says: string } | undefined {
  for (const reason of pick.reasons) {
    if ('by' in reason && reason.by.note !== pick.note) {
      return { trail: reason.by, says: KINDS[reason.kind] ?? 'leads to it' };
    }
  }
  return undefined;
}

const notesText = (n: number) => (n === 1 ? 'one note' : `${String(n)} notes`);

export function revealMap(loaded: Loaded, pick: PickedLine, rules: Rules): RevealMap | undefined {
  const { scope } = loaded;
  const byFolder = new Map<string, Loaded['listed']>();
  for (const note of loaded.listed) {
    const folder = topFolder(note.path);
    const notes = byFolder.get(folder);
    if (notes) notes.push(note);
    else byFolder.set(folder, [note]);
  }
  const world = layoutWorld([{ id: scope.vault, notes: loaded.listed.length }], []);
  const island = world.byId.get(scope.vault);
  if (!island) return undefined;
  const placed = layoutVault(
    island,
    [...byFolder].map(([path, notes]) => ({ path, notes })),
    [],
  );
  const notes = placed.notes.filter(
    ({ note }) => !excludesPath(rules, note.path) && !excludesText(rules, note.title),
  );
  const at = (path: string) => notes.find((n) => n.key === noteKey(scope.vault, path));
  const target = at(pick.note);
  const trail = trailOf(pick);
  const from = trail && at(trail.trail.note);

  // Whether these are all the notes there are: none left out, and the list read to its end.
  const whole =
    notes.length === loaded.listed.length &&
    !loaded.gaps.some(
      (gap) => gap.kind === 'listing' || (gap.kind === 'cut' && gap.what === 'listing'),
    );
  const { vault } = scope;
  const folder = topFolder(pick.note);
  const steps = [
    step(
      'project',
      whole
        ? `This is ${scopeName(scope)}, with its ${notesText(notes.length)}.`
        : `This is ${scopeName(scope)}, with ${String(notes.length)} of its notes.`,
      { vault, folder: scope.folder === null ? null : topFolder(`${scope.folder}/`) },
      world.bounds,
      NEAREST,
    ),
  ];
  if (target) {
    const siblings = notes.filter((n) => n.folder === folder);
    if (folder !== '') {
      steps.push(
        step(
          'folder',
          `The memory is in the folder ${folder}.`,
          { vault, folder },
          boundsOf(siblings, 24),
          NEAREST * 0.7,
        ),
      );
    }
    const name = pick.title || noteName(pick.note);
    steps.push(
      step(
        'note',
        from
          ? `It is a line of “${name}”. A line of “${trail.trail.title || noteName(trail.trail.note)}”, written down on ${trail.trail.written}, ${trail.says}.`
          : `It is a line of “${name}”.`,
        { vault, folder: folder || null, note: pick.note, line: pick.line },
        boundsOf(from ? [target, from] : [target], 40),
        NEAREST,
      ),
    );
  }
  return { island, notes, target, from, steps };
}
