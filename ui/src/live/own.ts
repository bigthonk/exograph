// Which calls are the viewer's own (design spec 8.6): a call through this inspector's
// API (`via: "ui"`) made with the viewer's own chain. Anyone else's calls through the
// API, an agent holding a token say, are marked `via: "ui"` too, and are always shown,
// as the server decides (src/mcp/events/view.rs).

import type { LiveEvent } from './types';

/**
 * Whether `event` is the viewer's own call. `viewer` is the session's chain; while it is
 * not known, every call through the API counts as the viewer's.
 */
export function isOwnCall(event: LiveEvent, viewer: readonly string[] | undefined): boolean {
  if (event.via !== 'ui') return false;
  if (viewer === undefined) return true;
  const chain = event.chain;
  return (
    chain !== undefined &&
    chain.length === viewer.length &&
    chain.every((identity, i) => identity === viewer[i])
  );
}
