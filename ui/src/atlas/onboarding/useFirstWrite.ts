import { useEffect, useState } from 'react';

import { subscribeLiveDiscard, subscribeLiveEvents } from '../../live/bus';
import { WRITE_SETTLE_MS } from '../../live/changes';
import type { FirstWrite } from './stage';

/** How long a saved note may stay off the map before the page says that it is late. */
export const LATE_MS = WRITE_SETTLE_MS + 5000;

/**
 * The first write the live stream delivers into a vault the caller reads, and whether it is
 * late on the map. A replayed step, a refused call and a read are not writes.
 */
export function useFirstWrite(readable: readonly string[]): {
  write: FirstWrite | null;
  late: boolean;
} {
  const [seen, setSeen] = useState<FirstWrite | null>(null);
  const [lateFor, setLateFor] = useState<FirstWrite | null>(null);
  // The trace cannot confirm any more that these names are the viewer's to see (bus.ts):
  // they go, and only a later write is named.
  useEffect(
    () =>
      subscribeLiveDiscard(() => {
        setSeen(null);
        setLateFor(null);
      }),
    [],
  );
  // Vault ids hold no line break.
  const vaults = readable.join('\n');
  useEffect(() => {
    const inReach = new Set(vaults.split('\n'));
    return subscribeLiveEvents(({ ok, write }, { replayed }) => {
      if (replayed || !ok || !write || !inReach.has(write.vault)) return;
      const line = write.line_ids[0];
      const next = {
        vault: write.vault,
        note: write.note,
        ...(line === undefined ? {} : { line }),
      };
      setSeen((first) => (first && inReach.has(first.vault) ? first : next));
    });
  }, [vaults]);
  // A vault that went out of reach is not named any more.
  const write = seen && readable.includes(seen.vault) ? seen : null;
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
