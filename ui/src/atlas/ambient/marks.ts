// Which marks of the still map may breathe: the ink of the notes the map has drawn, at the
// places it drew them. Nothing here moves or resizes a note, and what the map does not
// draw is never given a mark, so the layer adds nothing a viewer could not see already.

import { worldToScreen, type Camera, type Viewport } from '../camera';
import type { EngineInputs } from '../engine';
import { planFrame, type FramePlan, type Label } from '../lod';
import { hitIsland, passes } from '../model';

/** What the layer reads of the map's inputs; the page hands the map the same ones. */
export type MapInputs = Pick<
  EngineInputs,
  | 'scene'
  | 'selected'
  | 'focusedVault'
  | 'neighbourhood'
  | 'filters'
  | 'asOf'
  | 'treeFocus'
  | 'extraEdges'
  | 'openGroup'
  | 'repoName'
  | 'projectMatches'
  | 'previewItems'
>;

/** The solid ink of one note, in world units. */
export interface Mark {
  key: string;
  x: number;
  y: number;
  /** The radius of the ink, inside any outline the map draws around it. */
  r: number;
}

/** As render.ts: a solid disc has an outline this wide in the ground's colour, on its edge. */
const OUTLINE_PX = 1.25;
/** As render.ts: a note of a closed group is a dot of this radius, at any zoom. */
const DOT_PX = 1.65;
/** As render.ts: a name has a halo of half its 5 px stroke around it, here with its soft edge. */
const HALO_PX = 3;

function labelsOf(plan: FramePlan): Label[] {
  return [
    ...plan.islands.map((i) => i.label),
    ...plan.groups.flatMap((g) => [g.name, g.count]),
    ...plan.sources.map((s) => s.label),
    ...plan.folders.map((f) => f.label),
    ...plan.reefs.map((r) => r.label),
    ...plan.titles.map((t) => t.label),
    ...plan.edgeLabels,
  ].filter((label) => label !== null);
}

/**
 * The marks of the map at rest, as render.ts draws it with nothing selected or hovered:
 * its solid discs, and the dots of its closed groups, one for every note. The hollow ring
 * of a note without observations stays still, and so does a note under a name, so no text
 * ever changes.
 */
export function marksOf(inputs: MapInputs, camera: Camera, viewport: Viewport): Mark[] {
  const { scene, filters, treeFocus } = inputs;
  const plan = planFrame(scene, camera, viewport, {
    selected: inputs.selected,
    hovered: null,
    repo: treeFocus?.kind === 'repo' ? treeFocus.id : null,
    ...(inputs.repoName ? { repoName: inputs.repoName } : {}),
    focusedVault: inputs.focusedVault ?? hitIsland(scene.world, camera.x, camera.y)?.id ?? null,
    neighbourhood: inputs.neighbourhood,
    filters,
    asOf: inputs.asOf,
    extraEdges: inputs.extraEdges,
    openGroup: inputs.openGroup ?? null,
  });
  const marks: Mark[] = [];
  for (const { key, x, y, r, note } of plan.discs) {
    const ink = r - OUTLINE_PX / 2 / camera.zoom;
    const lines = inputs.asOf === null ? note.lines : note.valid_lines;
    if (ink > 0 && lines > 0) marks.push({ key, x, y, r: ink });
  }
  const closed = new Map(
    plan.groups
      .filter((g) => !g.open && (filters.folder === null || filters.folder === g.group.path))
      .map((g) => [g.group.path, g.group]),
  );
  if (closed.size > 0) {
    for (const note of scene.notes.values()) {
      const group = closed.get(note.folder);
      if (group && passes(filters, note, group.vault))
        marks.push({ key: note.key, x: note.x, y: note.y, r: DOT_PX / camera.zoom });
    }
  }
  const labels = labelsOf(plan);
  return marks.filter((mark) => {
    const at = worldToScreen(camera, viewport, mark.x, mark.y);
    const r = mark.r * camera.zoom;
    const clear = r + HALO_PX;
    if (at.x < -r || at.y < -r || at.x > viewport.width + r || at.y > viewport.height + r)
      return false;
    return !labels.some(
      (label) =>
        Math.abs(at.x - label.x) < label.width / 2 + clear &&
        Math.abs(at.y - label.y) < label.height / 2 + clear,
    );
  });
}
