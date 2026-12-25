import type { ComponentType } from 'react';

import type { Session } from '../../api/generated';
import type { Loaded } from '../../briefing/load';
import type { Scope } from '../../briefing/scope';

/**
 * What a discovery card under the recap is told. All of it is what the viewer may read at
 * the moment, and it changes with that: a card keeps no copy of its own.
 */
export interface DiscoveryProps {
  /** The viewer, with the vaults as the server last told them. */
  session: Session;
  /** The project of the briefing. */
  scope: Scope;
  /** The briefing's latest reading of it, and why a later one failed. */
  loaded: Loaded | undefined;
  error: Error | undefined;
  /** The recap's window in Unix milliseconds, `(since, until]`; null before it is read. */
  window: { since: number; until: number } | null;
}

/** An optional card under the recap. It draws nothing on a day without a discovery. */
export type DiscoveryCard = ComponentType<DiscoveryProps>;
