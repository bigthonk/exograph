// The atlas's Live firing mode (design spec 8.6). Live is off by default. While it is on,
// the atlas paints each new call the frame's live stream receives (GET /api/events, read
// as a fetch stream with Authorization) through useAtlasFiring, in the frame it arrives
// in. It shares the trace drawer's one stream, so a dropped connection says "Live
// connection lost" in the drawer, and "Show my own calls" rules both alike.

import { useEffect } from 'react';

import { subscribeLiveEvents } from '../../live/bus';
import { useAtlasFiring } from '../firing';
import { pulseFor } from './pulse';

/** Paints live events on the atlas while `on`. */
export function useLiveFiring(on: boolean) {
  const { fire } = useAtlasFiring();
  useEffect(() => {
    if (!on) return;
    return subscribeLiveEvents((event) => {
      const pulse = pulseFor(event);
      if (pulse) fire(pulse);
    });
  }, [on, fire]);
}
