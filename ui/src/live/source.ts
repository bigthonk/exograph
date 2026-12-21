// Chooses the live source. Until GET /api/events is on main, the drawer plays the
// fixture stream. Tests pass a source of their own. Switch this to createEventStream
// once the activity backend has merged.

import { createFixtureSource } from './fixture';
import type { LiveSource } from './types';

export function resolveLiveSource(injected?: LiveSource): LiveSource {
  if (injected) return injected;
  return createFixtureSource();
}
