import { useLayoutEffect, useMemo, useRef } from 'react';
import type { Session } from '../../api/generated';
import { subscribeLiveEvents } from '../../live/bus';
import { readLiveState, subscribeLiveState } from '../../live/state';
import {
  activityFromPulse,
  frameFromScene,
  type DisplayActivity,
  type DisplaySink,
  type PrivateSource,
} from '../display';
import { pulseFor } from '../live/pulse';
import { passes } from '../model';
import type { MapView } from './ring';

// Never open a second stream. The frame has already applied viewer and trace filters.
function follow(send: DisplaySink['activity']) {
  return subscribeLiveEvents((event, meta) => {
    const { status, replaying } = readLiveState();
    if (meta.replayed || replaying || document.visibilityState === 'hidden' || status !== 'live')
      return;
    const pulse = pulseFor(event);
    const activity = pulse && activityFromPulse(pulse);
    if (activity) send(activity);
  });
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
  useLayoutEffect(() => {
    if (!play) return;
    return follow(({ nodes, kind }) => {
      if (nodes.some(visible)) play(kind);
    });
  }, [play, visible]);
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
        const stop = follow(target.activity);
        signal.addEventListener(
          'abort',
          () => {
            sink.current = null;
            stopStatus();
            stop();
          },
          { once: true },
        );
      },
    }),
    [viewer, frame],
  );
}
