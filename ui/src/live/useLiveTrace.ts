// The live trace: events from the stream, pause, replay, and the filters of spec 8.6.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { spokenSummary } from './format';
import { resolveLiveSource } from './source';
import type { LiveEvent, LiveSource, StreamStatus } from './types';

const ANNOUNCE_MS = 2000;
const REPLAY_MS = 400;
const REPLAY_WRITE_MS = 800;
const MAX_EVENTS = 1000;

export interface LiveTrace {
  status: StreamStatus;
  events: readonly LiveEvent[];
  visible: readonly LiveEvent[];
  latest: LiveEvent | undefined;
  paused: boolean;
  waiting: number;
  showOwn: boolean;
  replaying: boolean;
  session: string | null;
  announcement: string;
  assertive: string;
  gap: boolean;
  setPaused: (paused: boolean) => void;
  setShowOwn: (on: boolean) => void;
  setSession: (session: string | null) => void;
  replay: () => void;
  stopReplay: () => void;
  retry: () => void;
}

function visibleOf(events: readonly LiveEvent[], showOwn: boolean, session: string | null) {
  return events.filter((event) => {
    if (!showOwn && event.via === 'ui') return false;
    if (session && event.session !== session) return false;
    return true;
  });
}

function replayDelay(event: LiveEvent): number {
  return event.tool === 'note_append' || event.write ? REPLAY_WRITE_MS : REPLAY_MS;
}

export function useLiveTrace(injected?: LiveSource): LiveTrace {
  const [status, setStatus] = useState<StreamStatus>('connecting');
  const [events, setEvents] = useState<LiveEvent[]>([]);
  const [replayed, setReplayed] = useState<LiveEvent[] | null>(null);
  const [paused, setPausedState] = useState(false);
  const [held, setHeld] = useState(0);
  const [showOwn, setShowOwn] = useState(false);
  const [session, setSession] = useState<string | null>(null);
  const [replaying, setReplaying] = useState(false);
  const [announcement, setAnnouncement] = useState('');
  const [assertive, setAssertive] = useState('');
  const [gap, setGap] = useState(false);
  const [generation, setGeneration] = useState(0);
  const pausedRef = useRef(paused);
  const showOwnRef = useRef(showOwn);
  const lastSpoken = useRef(0);
  const replayTimer = useRef<number | null>(null);

  useEffect(() => {
    pausedRef.current = paused;
  }, [paused]);

  useEffect(() => {
    showOwnRef.current = showOwn;
  }, [showOwn]);

  useEffect(() => {
    const controller = new AbortController();
    let cancelled = false;
    const source = resolveLiveSource(injected, showOwn);
    source.start(
      {
        onOpen: () => {
          if (!cancelled) {
            setStatus('live');
            setAssertive('');
          }
        },
        onEvent: (event) => {
          if (cancelled) return;
          setEvents((prev) => {
            if (prev.some((e) => e.seq === event.seq && e.session === event.session)) return prev;
            const next = [...prev, event];
            return next.length > MAX_EVENTS ? next.slice(next.length - MAX_EVENTS) : next;
          });
          const hiddenOwn = event.via === 'ui' && !showOwnRef.current;
          if (!hiddenOwn) {
            setSession(event.session);
            if (pausedRef.current) setHeld((n) => n + 1);
            const now = Date.now();
            if (now - lastSpoken.current >= ANNOUNCE_MS) {
              lastSpoken.current = now;
              setAnnouncement(spokenSummary(event));
            }
          }
        },
        onReset: () => {
          if (cancelled) return;
          setEvents([]);
          setHeld(0);
          setGap(false);
        },
        onGap: () => {
          if (!cancelled) setGap(true);
        },
        onLost: () => {
          if (cancelled) return;
          setStatus('lost');
          setAssertive('Live connection lost');
        },
        onDenied: () => {
          if (cancelled) return;
          setStatus('denied');
          setAssertive('Live connection lost');
        },
      },
      controller.signal,
    );
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [injected, generation, showOwn]);

  const sourceEvents = replayed ?? events;
  const visible = useMemo(
    () => visibleOf(sourceEvents, showOwn, session),
    [sourceEvents, showOwn, session],
  );
  const latestVisible = visibleOf(events, showOwn, session);
  const latest = latestVisible.length > 0 ? latestVisible[latestVisible.length - 1] : undefined;

  const setPaused = useCallback((next: boolean) => {
    setPausedState(next);
    if (!next) setHeld(0);
  }, []);

  const stopReplay = useCallback(() => {
    if (replayTimer.current !== null) {
      window.clearTimeout(replayTimer.current);
      replayTimer.current = null;
    }
    setReplaying(false);
    setReplayed(null);
  }, []);

  const replay = useCallback(() => {
    stopReplay();
    const steps = visibleOf(events, showOwn, session);
    if (steps.length === 0) return;
    setReplaying(true);
    setReplayed([]);
    let i = 0;
    const play = () => {
      const step = steps[i];
      if (!step) {
        setReplaying(false);
        setReplayed(null);
        replayTimer.current = null;
        return;
      }
      setReplayed((prev) => [...(prev ?? []), step]);
      i += 1;
      replayTimer.current = window.setTimeout(play, replayDelay(step));
    };
    play();
  }, [events, session, showOwn, stopReplay]);

  const retry = useCallback(() => {
    setStatus('connecting');
    setGeneration((n) => n + 1);
  }, []);

  useEffect(() => () => stopReplay(), [stopReplay]);

  return {
    status,
    events,
    visible,
    latest,
    paused,
    waiting: held,
    showOwn,
    replaying,
    session,
    announcement,
    assertive,
    gap,
    setPaused,
    setShowOwn,
    setSession,
    replay,
    stopReplay,
    retry,
  };
}
