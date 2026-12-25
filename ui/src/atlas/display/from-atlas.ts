// From what the Atlas already holds to what the display takes. Titles, authors, sources and
// repositories stay behind. The ids are the Atlas's note keys, a vault and a path, so they
// are private too: the display matches them in memory and never shows them.

import type { AtlasPulse, FiringPlace } from '../firing';
import { noteKey, type PlacedNote } from '../layout';
import type { Scene } from '../model';
import type { DisplayActivity, DisplayFrame } from './types';

/**
 * The scene's notes and the links between them. `visible` is the Atlas's own filter, so a
 * note hidden there, and every link to it, is absent here.
 */
export function frameFromScene(
  scene: Scene,
  visible: (note: PlacedNote) => boolean = () => true,
): DisplayFrame {
  const shown = new Set<PlacedNote>();
  for (const note of scene.notes.values()) if (visible(note)) shown.add(note);
  return {
    nodes: [...shown].map(({ key, x, y, r }) => ({ id: key, x, y, r })),
    links: scene.edges.flatMap(({ from, toNote }) =>
      toNote && shown.has(from) && shown.has(toNote) ? [{ from: from.key, to: toNote.key }] : [],
    ),
  };
}

const idOf = (place: FiringPlace | undefined) =>
  place?.vault !== undefined && place.note !== undefined
    ? noteKey(place.vault, place.note)
    : undefined;

/** What `pulseFor` made of a live event, or null when it names no note. */
export function activityFromPulse(pulse: AtlasPulse): DisplayActivity | null {
  if (pulse.kind === 'refused') return null;
  const nodes = pulse.places.map(idOf).filter((id) => id !== undefined);
  if (nodes.length === 0) return null;
  const from = idOf(pulse.from);
  return { kind: pulse.kind, nodes, ...(from === undefined ? {} : { from }) };
}
