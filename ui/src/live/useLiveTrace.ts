// The live trace: events from the stream, pause, replay, and the filters of spec 8.6.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { isEvidenceLookup } from '../atlas/live/evidence';
import { publishLiveEvent } from './bus';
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
  lostMessage: string;
  deniedToken: string | null;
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
  const [lostMessage, setLostMessage] = useState('Live connection lost');
  const [deniedToken, setDeniedToken] = useState<string | null>(null);
  const [gap, setGap] = useState(false);
  const [generation, setGeneration] = useState(0);
  const pausedRef = useRef(paused);
  const showOwnRef = useRef(showOwn);
  const sessionLocked = useRef(false);
  const opened = useRef(false);
  const seen = useRef(new Set<string>());
  // The atlas's evidence lookups, by session and seq, as they arrived.
  const lookups = useRef(new Set<string>());
  const lastSpoken = useRef(0);
  const replayTimer = useRef<number | null>(null);
  const replayingRef = useRef(false);

  useEffect(() => {
    pausedRef.current = paused;
  }, [paused]);

  useEffect(() => {
    showOwnRef.current = showOwn;
  }, [showOwn]);

  useEffect(() => {
    const controller = new AbortController();
    let cancelled = false;
    opened.current = false;
    const source = resolveLiveSource(injected, showOwn);
    source.start(
      {
        onOpen: () => {
          if (!cancelled) {
            opened.current = true;
            setStatus('live');
            setAssertive('');
          }
        },
        onEvent: (event) => {
          if (cancelled) return;
          const key = `${event.session}-${String(event.seq)}`;
          if (seen.current.has(key)) return;
          seen.current.add(key);
          if (seen.current.size > MAX_EVENTS * 2) {
            seen.current = new Set([...seen.current].slice(seen.current.size - MAX_EVENTS));
          }
          setEvents((prev) => {
            const next = [...prev, event].sort((a, b) => {
              if (a.t !== b.t) return a.t < b.t ? -1 : 1;
              return a.seq - b.seq;
            });
            return next.length > MAX_EVENTS ? next.slice(next.length - MAX_EVENTS) : next;
          });
          const hiddenOwn = event.via === 'ui' && !showOwnRef.current;
          // The atlas's own evidence lookups are listed with the viewer's calls, but they
          // neither take the drawer's session, nor paint, count or speak.
          const lookup = isEvidenceLookup(event);
          if (lookup) {
            lookups.current.add(key);
            // No more than the trace keeps.
            for (const old of lookups.current) {
              if (lookups.current.size <= MAX_EVENTS) break;
              lookups.current.delete(old);
            }
          }
          if (!hiddenOwn && !lookup) {
            // The viewer's own calls are listed, but the drawer follows agents' sessions.
            const own = event.via === 'ui';
            if (!own && !pausedRef.current && !sessionLocked.current && !replayingRef.current) {
              setSession(event.session);
            }
            if (opened.current && pausedRef.current) setHeld((n) => n + 1);
            // The atlas paints live calls, not the history loaded before the stream opened.
            if (opened.current) publishLiveEvent(event);
            if (opened.current) {
              const now = Date.now();
              if (now - lastSpoken.current >= ANNOUNCE_MS) {
                lastSpoken.current = now;
                setAnnouncement(spokenSummary(event));
              }
            }
          }
        },
        onReset: () => {
          if (cancelled) return;
          seen.current = new Set();
          lookups.current = new Set();
          setEvents([]);
          setHeld(0);
          setGap(false);
        },
        onGap: () => {
          if (!cancelled) setGap(true);
        },
        onLost: (message) => {
          if (cancelled) return;
          setStatus('lost');
          setLostMessage(message ?? 'Live connection lost');
          setAssertive(message ?? 'Live connection lost');
        },
        onDenied: (_message, token) => {
          if (cancelled) return;
          setDeniedToken(token ?? null);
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

  const setPaused = useCallback(
    (next: boolean) => {
      setPausedState(next);
      if (!next) {
        setHeld(0);
        const latestEvent = [...events].reverse().find((event) => showOwn || event.via !== 'ui');
        if (latestEvent && !sessionLocked.current) setSession(latestEvent.session);
      }
    },
    [events, showOwn],
  );

  const chooseSession = useCallback((next: string | null) => {
    sessionLocked.current = next !== null;
    setSession(next);
  }, []);

  const stopReplay = useCallback(() => {
    if (replayTimer.current !== null) {
      window.clearTimeout(replayTimer.current);
      replayTimer.current = null;
    }
    replayingRef.current = false;
    setReplaying(false);
    setReplayed(null);
  }, []);

  const replay = useCallback(() => {
    stopReplay();
    const steps = visibleOf(events, showOwn, session);
    if (steps.length === 0) return;
    replayingRef.current = true;
    setReplaying(true);
    setReplayed([]);
    let i = 0;
    const play = () => {
      const step = steps[i];
      if (!step) {
        replayingRef.current = false;
        setReplaying(false);
        setReplayed(null);
        replayTimer.current = null;
        return;
      }
      setReplayed((prev) => [...(prev ?? []), step]);
      // Replay redraws the recorded step on the atlas too, without calling the tool.
      // The atlas's own evidence lookups replay in the list, but paint nothing.
      if (!lookups.current.has(`${step.session}-${String(step.seq)}`)) {
        publishLiveEvent(step, { replayed: true });
      }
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
    lostMessage,
    deniedToken,
    gap,
    setPaused,
    setShowOwn,
    setSession: chooseSession,
    replay,
    stopReplay,
    retry,
  };
}
