// The morning recap: what changed while the person was away. README.md in this folder.

import { clearReminders } from './deferred';
import { forgetSeen as forgetVisit } from './seen';

export { MorningRecap } from './MorningRecap';
export { useMorning, type Morning } from './useMorning';
export { viewerOf } from './seen';
export type { DiscoveryCard, DiscoveryProps } from './slot';

/** Briefing's "Forget what this browser keeps" covers both independent entries. */
export function forgetSeen(viewer: string) {
  forgetVisit(viewer);
  return clearReminders(viewer);
}
