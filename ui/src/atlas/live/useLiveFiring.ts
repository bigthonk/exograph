// The atlas's Live firing mode (design spec 8.6). Live is off by default. While it is on,
// the atlas reads GET /api/events from now on, as a fetch stream with Authorization, and
// paints each event through useAtlasFiring within the frame it arrives in.

import { useEffect, useState } from 'react';

import { createEventStream } from '../../live/stream';
import type { LiveSource } from '../../live/types';
import { useAtlasFiring } from '../firing';
import { pulseFor } from './pulse';

export type LiveFiringStatus = 'off' | 'connecting' | 'live' | 'lost';

/**
 * Paints live events on the atlas while `on`. A test passes its own `source`; the app
 * reads the event stream from now, without the viewer's own UI calls. A dropped stream
 * retries with backoff; the drawer says so.
 */
export function useLiveFiring(on: boolean, source?: LiveSource): LiveFiringStatus {
  const { fire } = useAtlasFiring();
  const [status, setStatus] = useState<Exclude<LiveFiringStatus, 'off'>>('connecting');
  useEffect(() => {
    if (!on) return;
    const controller = new AbortController();
    const live = source ?? createEventStream({ fromOldest: false });
    live.start(
      {
        onEvent: (event) => {
          const pulse = pulseFor(event);
          if (pulse) fire(pulse);
        },
        onReset: () => undefined,
        onGap: () => undefined,
        onOpen: () => {
          setStatus('live');
        },
        onLost: () => {
          setStatus('lost');
        },
        // The frame's own stream signs out on a denial; here it only stops painting.
        onDenied: () => {
          setStatus('lost');
        },
      },
      controller.signal,
    );
    return () => {
      controller.abort();
      setStatus('connecting');
    };
  }, [on, source, fire]);
  return on ? status : 'off';
}
