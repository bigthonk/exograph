// What stands on the map beside the trails: a badge where each agent was last seen, and the
// ink of a claim just reinforced. They follow the camera, which moves without React: their
// places are looked up on each frame, and drawn again when one has moved.

import { useEffect, useState } from 'react';
import { flushSync } from 'react-dom';

import type { FiringPlace } from '../firing';
import { PresenceOverlay, type PresenceRow } from '../presence';
import { ResonanceMark, useArrival } from '../resonance';
import type { Project } from '../trails';
import type { Reinforced } from './useReinforcement';

/** How long the claim keeps its mark on the map. The panel keeps it longer. */
export const MARK_MS = 6_000;
/** Across the mark on the map, in CSS pixels. */
const MARK_SIZE = 44;
/** Between a place and the badge over it: past the rings that open round the place. */
const GAP = 8;

interface Point {
  x: number;
  y: number;
}

export function Markers({
  rows,
  claim,
  project,
  hidden = false,
}: {
  rows: readonly PresenceRow[];
  /** The claim reinforced last. */
  claim: Reinforced | undefined;
  project: Project;
  /** Not seen now, so nothing follows the camera. The time of each mark runs on. */
  hidden?: boolean;
}) {
  const [, redraw] = useState('');
  const spot = (place: FiringPlace): (Point & { r: number }) | null => {
    const at = project(place);
    return at.state === 'shown' ? at : null;
  };
  const badge = (place: FiringPlace): Point | null => {
    const at = spot(place);
    // Whole pixels, so that two agents at one note share a row.
    return at && { x: Math.round(at.x), y: Math.round(at.y - at.r - GAP) };
  };
  const [faded, setFaded] = useState(0);
  const news = claim && claim.id !== faded ? claim : undefined;
  const about = news?.resonance.claim;
  const none = rows.length === 0 && !about;

  useEffect(() => {
    if (none || hidden) return;
    let frame = 0;
    let last = '';
    const look = () => {
      frame = requestAnimationFrame(look);
      const places = [...rows.map(({ target }) => target), ...(about ? [about] : [])];
      const now = JSON.stringify(places.map((place) => project(place)));
      if (now === last) return;
      last = now;
      // In the frame the map moves in, as the trails do.
      flushSync(() => {
        redraw(now);
      });
    };
    frame = requestAnimationFrame(look);
    return () => {
      cancelAnimationFrame(frame);
    };
  }, [none, hidden, rows, about, project]);

  const at = about ? spot({ vault: about.vault, note: about.note }) : null;
  return (
    <>
      <PresenceOverlay rows={rows} project={badge} />
      {news ? <Ink key={news.id} claim={news} at={at} onFaded={setFaded} /> : null}
    </>
  );
}

/** The mark of the claim, over its note, for as long as it is news. */
function Ink({
  claim,
  at,
  onFaded,
}: {
  claim: Reinforced;
  at: Point | null;
  onFaded: (id: number) => void;
}) {
  const { id } = claim;
  const arrival = useArrival(claim.resonance, claim.before);
  const [left] = useState(() => MARK_MS - (performance.now() - claim.at));
  useEffect(() => {
    const timer = window.setTimeout(() => {
      onFaded(id);
    }, left);
    return () => {
      window.clearTimeout(timer);
    };
  }, [left, id, onFaded]);
  if (left <= 0 || !at || arrival.origins.length === 0) return null;
  return (
    <div
      aria-hidden="true"
      data-testid="reinforced-mark"
      style={{ left: at.x, top: at.y }}
      className="pointer-events-none absolute -translate-x-1/2 -translate-y-1/2"
    >
      <ResonanceMark resonance={claim.resonance} arrival={arrival} size={MARK_SIZE} decorative />
    </div>
  );
}
