// From the boundary's templates to what the two renderers draw. Nothing here has a type for
// a note: a `GraphExport` is one of three fixed templates, so there are three stills, nine
// pairs and nine movies in all, whatever memory they were asked for from.

import type { MovieFrame, MovieInput } from '../movie';
import type { PortraitInput, PortraitSnapshot } from '../portrait';
import type { GraphExport } from '../privacy';

/** 6, 8 and 12 marks all stand evenly on a circle of 24 places, so a shared place is kept. */
const PLACES = 24;
const REACH = 100;

type Place = number;

function places({ marks }: GraphExport): Place[] {
  return Array.from({ length: marks }, (_, i) => (i * PLACES) / marks);
}

const nameOf = (place: Place) => `mark ${String(place).padStart(2, '0')}`;

/** Each place joined to the next one round, and the last to the first. */
function ring(at: readonly Place[]) {
  return at.map((place, i) => ({
    from: nameOf(place),
    to: nameOf(at[(i + 1) % at.length] ?? place),
  }));
}

function snapshot(model: GraphExport): PortraitSnapshot {
  const at = places(model);
  return { source: 'sanitized', nodes: at.map((p) => ({ key: nameOf(p) })), edges: ring(at) };
}

export function portraitInput(after: GraphExport, before: GraphExport | null): PortraitInput {
  return before
    ? { before: snapshot(before), after: snapshot(after) }
    : { snapshot: snapshot(after) };
}

/**
 * The movie goes from one ring to the other a mark at a time, in equal steps. The steps are
 * made up, as the marks are: they say nothing about when anything was written.
 */
export function movieInput(before: GraphExport, after: GraphExport): MovieInput {
  const from = places(before);
  const to = places(after);
  const joining = to.filter((p) => !from.includes(p));
  const leaving = from.filter((p) => !to.includes(p));
  const steps = Math.max(1, joining.length, leaving.length);
  const frames = Array.from({ length: steps + 1 }, (_, step): MovieFrame => {
    const at = [
      ...from.filter((p) => !leaving.slice(0, step).includes(p)),
      ...joining.slice(0, step),
    ].sort((a, b) => a - b);
    return {
      at: step,
      nodes: at.map((place) => {
        const angle = (2 * Math.PI * place) / PLACES - Math.PI / 2;
        return { id: nameOf(place), x: REACH * Math.cos(angle), y: REACH * Math.sin(angle) };
      }),
      edges: ring(at),
    };
  });
  const caption = ({ band }: GraphExport) => `Illustration: ${band} notes`;
  return {
    frames,
    captions: [
      { at: 0, text: caption(before) },
      ...(after === before ? [] : [{ at: steps, text: caption(after) }]),
    ],
  };
}
