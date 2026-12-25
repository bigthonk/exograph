// A recorded call as a step of the trail. It reads only what the event names: the server
// cut that to what the viewer may read (design spec 8.6).

import type { LiveEvent } from '../../live/types';
import { agentName } from '../../live/format';
import type { AtlasPulse } from '../firing';
import { firingPlace, pulseFor } from '../live/pulse';
import type { TrailSource, TrailStep } from './types';

/**
 * The atlas's pulse for the event, but for a `read`: its `touched` are the places the
 * answer links to, and only its `subject` was read. Without a subject the viewer may see,
 * nothing says what was read. A refusal is marked at the caller's own vault or nowhere.
 */
export function trailPulse(event: LiveEvent): AtlasPulse | null {
  if (event.ok && event.tool === 'read') {
    const place = event.subject ? firingPlace(event.subject) : null;
    return place ? { kind: 'read', places: [place] } : null;
  }
  if (!event.ok && event.error?.code === 'refused') {
    // Only the caller is marked. The subject is what was asked for.
    const caller = { ...event };
    delete caller.subject;
    return pulseFor(caller) ?? { kind: 'refused', places: [] };
  }
  return pulseFor(event);
}

export function trailStep(
  id: string,
  source: TrailSource,
  at: number,
  event: LiveEvent,
  pulse: AtlasPulse,
): TrailStep {
  const step: TrailStep = {
    id,
    source,
    at,
    tool: event.tool,
    actor: agentName(event),
    time: event.t,
    pulse,
  };
  if (pulse.kind === 'write' && event.write) step.lines = event.write.line_ids.length;
  return step;
}
