// What the benchmark's page script records for each frame of the map's engine (`probe`
// in bench.mjs), and the questions the benchmark asks of that record (issue 423). They
// are here, apart from the browser, so that they can be tested: which frame ends a
// timing is what the benchmark's numbers rest on.

export interface FrameRecord {
  /** When the frame's script began and ended, in ms on the page's clock. */
  began: number;
  end: number;
  /** The engine planned and painted the scene; false for a moved copy of its last picture. */
  painted: boolean;
  /** What planning and painting cost, as the engine recorded it; null for a moved copy. */
  script: number | null;
  /** The discs of notes the frame painted. */
  discs: number;
  /** How many updates the page had handed the engine when the frame drew. */
  drawn: number;
  /** When the browser's next frame ran; null while it has not. */
  next: number | null;
}

/** The first painted frame that ended at or after `at`: the map as it was by then. */
export function paintedFrom(
  frames: readonly FrameRecord[],
  at: number | null | undefined,
): FrameRecord | null {
  if (at === null || at === undefined) return null;
  return frames.find((f) => f.painted && f.end >= at) ?? null;
}

/** The first frame that painted a note's disc. */
export function firstWithDiscs(frames: readonly FrameRecord[]): FrameRecord | null {
  return frames.find((f) => f.discs > 0) ?? null;
}

/**
 * The first painted frame that drew an update handed over after the first `updates`,
 * and that ended at or after `at`: what an input brought, drawn.
 */
export function drewSince(
  frames: readonly FrameRecord[],
  updates: number,
  at: number,
): FrameRecord | null {
  return frames.find((f) => f.painted && f.drawn > updates && f.end >= at) ?? null;
}

/** The frames that began from `from` to `to` and whose next frame is known. */
export function ranWithin(frames: readonly FrameRecord[], from: number, to: number): FrameRecord[] {
  return frames.filter((f) => f.next !== null && f.began >= from && f.began <= to);
}

/** From a frame's start to the browser's next frame: its script and what followed it. */
export function toNext(frame: FrameRecord): number {
  return (frame.next ?? frame.end) - frame.began;
}

export interface AfterSlow {
  /** Painted frames whose plan and paint took more than the threshold. */
  slow: number;
  /** Of those, how many were followed by a moved copy of the picture. */
  reused: number;
  /**
   * Followed by a painted frame, the page having handed the engine an update between:
   * an update drops the kept picture, whatever else would have had it painted afresh.
   */
  afterUpdate: number;
  /**
   * Followed by a painted frame with no update between (the engine also paints afresh
   * when the camera rests, the picture is older than 200 ms, the zoom has doubled or
   * halved since, a pulse is live, or the canvas was resized or its theme or motion
   * setting changed), or by no frame.
   */
  other: number;
}

/**
 * What followed each frame slow enough for the engine to keep its picture (engine.ts:
 * a frame over SLOW_FRAME_MS is kept, to move while the camera moves, and an update
 * from the page drops it).
 */
export function afterSlow(frames: readonly FrameRecord[], slowMs: number): AfterSlow {
  const found: AfterSlow = { slow: 0, reused: 0, afterUpdate: 0, other: 0 };
  for (const [i, frame] of frames.entries()) {
    if (!frame.painted || frame.script === null || frame.script <= slowMs) continue;
    found.slow += 1;
    const following = frames[i + 1];
    if (!following) found.other += 1;
    else if (!following.painted) found.reused += 1;
    else if (following.drawn > frame.drawn) found.afterUpdate += 1;
    else found.other += 1;
  }
  return found;
}
