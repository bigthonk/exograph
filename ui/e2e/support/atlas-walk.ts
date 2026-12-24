interface PerfWindow {
  __exographAtlasPerf?: { frames: number[]; crisp: number[] };
}

/** Runs in the page. The returned function reads the completed walk. */
export function startWalk() {
  const perf = (window as PerfWindow).__exographAtlasPerf;
  if (!perf) throw new Error('the atlas frame probe is off');
  perf.frames.length = 0;
  perf.crisp.length = 0;
  let events = 0;
  let firstInput = Infinity;
  for (const type of ['wheel', 'pointermove', 'pointerdown', 'pointerup', 'keydown']) {
    window.addEventListener(
      type,
      (event) => {
        firstInput = Math.min(firstInput, event.timeStamp);
        events++;
      },
      { capture: true, passive: true },
    );
  }
  if (!PerformanceObserver.supportedEntryTypes.includes('long-animation-frame')) {
    throw new Error('this browser does not report long animation frames');
  }
  // The frame under way now is the load's: it can hold the end of the big listing.
  const from = performance.now();
  // Profiling and locating Fit can take a whole frame before the first input.
  // Decide at the end: a frame delaying a queued input may be reported before
  // the listener runs. Count it if it overlaps the event's original timestamp.
  const candidates: { startTime: number; duration: number }[] = [];
  const collect = (entries: PerformanceEntry[]) => {
    for (const { startTime, duration } of entries) {
      if (startTime >= from) candidates.push({ startTime, duration });
    }
  };
  const observer = new PerformanceObserver((list) => {
    collect(list.getEntries());
  });
  observer.observe({ type: 'long-animation-frame' });
  return () => {
    collect(observer.takeRecords());
    return {
      frames: perf.frames,
      crisp: perf.crisp,
      events,
      long: candidates
        .filter(({ startTime, duration }) => startTime + duration >= firstInput)
        .map(({ duration }) => duration),
    };
  };
}
