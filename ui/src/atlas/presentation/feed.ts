import { useEffectEvent, useLayoutEffect, useMemo, useRef } from 'react';
import type { Session } from '../../api/generated';
import { subscribeLiveEvents } from '../../live/bus';
import { readLiveState, subscribeLiveState } from '../../live/state';
import type { LiveEvent } from '../../live/types';
import {
  activityFromPulse,
  frameFromScene,
  type DisplayActivity,
  type DisplaySink,
  type PrivateSource,
} from '../display';
import { pulseFor } from '../live/pulse';
import { LATE_MS } from '../liveOverlay/story';
import { passes } from '../model';
import type { MapView } from './ring';

// The live delivery budget (DESIGN 8.6). Two samples taken while catching
// up must agree this closely before we trust their clock offset.
const DELIVERY_MS = 500;

// Never open a second stream. The frame has already applied viewer and trace filters.
function follow(send: (event: LiveEvent) => void) {
  let quickest = Infinity;
  let learning = readLiveState().status === 'lost';
  let sample: { at: number; lag: number; polling: boolean } | null = null;
  const stopStatus = subscribeLiveState(({ status }) => {
    if (status === 'lost' && (learning || quickest === Infinity)) {
      learning = true;
      sample = null;
    }
  });
  const stopCalls = subscribeLiveEvents((event, { replayed }) => {
    if (replayed) return;
    // Measure every call, even while muted. As in LiveStory, the quickest
    // arrival accounts for the difference between the two clocks.
    const now = Date.now();
    const lag = now - Date.parse(event.t);
    if (!Number.isFinite(lag)) return;
    // Either sample may include a wait for the next trace page, even
    // when the newer call came in on a stream.
    const { polling, status, replaying } = readLiveState();
    const tolerance = DELIVERY_MS + (polling || sample?.polling ? 1000 : 0);
    // A stalled backlog can mimic live delivery. Compare with the learned
    // offset so even a series of small improvements invalidates it.
    if (sample && sample.lag - lag > tolerance) learning = true;
    quickest = Math.min(quickest, lag);
    if (lag - quickest > LATE_MS) {
      if (learning) sample = null;
      return;
    }

    // Without a pre-loss sample, every call in an oldest-first backlog can
    // look quicker than the last. Wait for consistent lag over a full
    // window. Never play the calls used to catch up.
    if (learning) {
      if (!sample || Math.abs(sample.lag - lag) > tolerance) sample = { at: now, lag, polling };
      if (now - sample.at < LATE_MS) return;
      learning = false;
    }
    if (sample?.polling && !polling && lag <= sample.lag) sample = { at: now, lag, polling };
    if (!replaying && document.visibilityState !== 'hidden' && status === 'live') send(event);
  });
  return () => {
    stopCalls();
    stopStatus();
  };
}

export function useFeed(
  { scene, filters, focusedVault }: Omit<MapView, 'snapshot'>,
  session: Session,
  play: ((kind: DisplayActivity['kind']) => void) | null,
) {
  const viewer = JSON.stringify([session.caller.actor, session.caller.chain, session.vaults.read]);
  const sink = useRef<DisplaySink | null>(null);
  // The map already knows its filters. Defer building a frame until "Show my graph".
  const visible = useMemo(() => {
    const readable = new Set(session.vaults.read);
    return (id: string) => {
      const placed = scene.notes.get(id);
      return placed && readable.has(placed.note.vault) && passes(filters, placed, focusedVault);
    };
  }, [session, scene, filters, focusedVault]);
  const frame = useMemo(
    () => () => frameFromScene(scene, ({ key }) => !!visible(key)),
    [scene, visible],
  );
  useLayoutEffect(() => {
    sink.current?.frame(frame());
  }, [frame]);
  const send = useEffectEvent((event: LiveEvent) => {
    if (!play && !sink.current) return;
    const pulse = pulseFor(event);
    const activity = pulse && activityFromPulse(pulse);
    if (!activity) return;
    sink.current?.activity(activity);
    if (play && activity.nodes.some(visible)) play(activity.kind);
  });
  useLayoutEffect(() => follow(send), []);
  return useMemo<PrivateSource>(
    () => ({
      viewer,
      loadedOnly: true,
      open(target, signal) {
        const reportStatus = () => {
          const { status } = readLiveState();
          target.status(status === 'idle' ? 'connecting' : status);
        };
        reportStatus();
        if (signal.aborted) return;
        target.frame(frame());
        sink.current = target;
        const stopStatus = subscribeLiveState(reportStatus);
        signal.addEventListener(
          'abort',
          () => {
            sink.current = null;
            stopStatus();
          },
          { once: true },
        );
      },
    }),
    [viewer, frame],
  );
}
