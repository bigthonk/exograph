import { useEffect, useState } from 'react';

import { subscribeLiveEvents } from '../../live/bus';
import { WRITE_SETTLE_MS } from '../../live/changes';
import { useLiveAccess } from '../../live/useLiveAccess';
import type { FirstWrite } from './stage';

/** How long a saved note may stay off the map before the page says that it is late. */
export const LATE_MS = WRITE_SETTLE_MS + 5000;

/**
 * The first write the live stream delivers into a vault the caller reads, and whether it is
 * late on the map. A replayed step, a refused call and a read are not writes.
 *
 * The write is given under the access it was heard under (live/bus.ts) and not after it.
 * Whoever keeps it past the render it was given in keeps `liveAccess()` of that render with
 * it, and lets go of it once that is not the number any more.
 */
export function useFirstWrite(readable: readonly string[]): {
  write: FirstWrite | null;
  late: boolean;
} {
  const [seen, setSeen] = useState<{ write: FirstWrite; access: number } | null>(null);
  const [lateFor, setLateFor] = useState<FirstWrite | null>(null);
  // Once the trace cannot confirm any more that these names are the viewer's to see (bus.ts),
  // this renders again in that turn, and a write heard before it is not given: only a later
  // one is named.
  const access = useLiveAccess();
  // Vault ids hold no line break.
  const vaults = readable.join('\n');
  useEffect(() => {
    const inReach = new Set(vaults.split('\n'));
    return subscribeLiveEvents(({ ok, write }, { replayed, access: heard }) => {
      if (replayed || !ok || !write || !inReach.has(write.vault)) return;
      const line = write.line_ids[0];
      const next = {
        write: {
          vault: write.vault,
          note: write.note,
          ...(line === undefined ? {} : { line }),
        },
        access: heard,
      };
      setSeen((first) =>
        first && first.access === heard && inReach.has(first.write.vault) ? first : next,
      );
    });
  }, [vaults]);
  // A vault that went out of reach is not named any more, and nor is a write from before
  // the trace let go of its calls.
  const write =
    seen && seen.access === access && readable.includes(seen.write.vault) ? seen.write : null;
  useEffect(() => {
    if (!write) return;
    const timer = window.setTimeout(() => {
      setLateFor(write);
    }, LATE_MS);
    return () => {
      window.clearTimeout(timer);
    };
  }, [write]);
  return { write, late: write !== null && lateFor === write };
}
