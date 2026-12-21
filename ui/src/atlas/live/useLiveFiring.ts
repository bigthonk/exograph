// The atlas's Live firing mode (design spec 8.6). Live is off by default. While it is on,
// the atlas paints each new call the frame's live stream receives (GET /api/events, read
// as a fetch stream with Authorization) through useAtlasFiring, in the frame it arrives
// in. It shares the trace drawer's one stream, so a dropped connection says "Live
// connection lost" in the drawer, and "Show my own calls" rules both alike. A write's
// evidence trails are evidence.ts's.

import { useEffect } from 'react';

import type { ApiClient } from '../../api/client';
import { readToken } from '../../api/token';
import { subscribeLiveEvents } from '../../live/bus';
import { useAtlasFiring } from '../firing';
import { evidenceFor } from './evidence';
import { pulseFor } from './pulse';

/**
 * Paints live events on the atlas while `on`. A write's evidence trails follow its pulse
 * once `links` answers through `api`, called as the viewer.
 */
export function useLiveFiring(on: boolean, api: Pick<ApiClient, 'call'> | null = null) {
  const { fire } = useAtlasFiring();
  useEffect(() => {
    if (!on) return;
    // Turning Live off, or leaving the atlas, drops the trails still being asked for.
    const controller = new AbortController();
    const stop = subscribeLiveEvents((event, meta) => {
      const pulse = pulseFor(event);
      if (pulse) fire(pulse);
      if (!event.write) return;
      // The token names the viewer the answers are kept for.
      const viewer = readToken() ?? '';
      void evidenceFor(event, api, {
        replayed: meta.replayed,
        signal: controller.signal,
        viewer,
      }).then((trail) => {
        if (trail && !controller.signal.aborted) fire(trail);
      });
    });
    return () => {
      controller.abort();
      stop();
    };
  }, [on, fire, api]);
}
