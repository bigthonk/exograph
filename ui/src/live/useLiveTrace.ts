// The live trace: events from the stream, pause, replay, and the filters of spec 8.6.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { publishLiveEvent } from './bus';
import { agentName, spokenSummary } from './format';
import { resolveLiveSource } from './source';
import type { LiveEvent, LiveSource, StreamStatus } from './types';

const ANNOUNCE_MS = 2000;
const REPLAY_MS = 400;
const REPLAY_WRITE_MS = 800;
const MAX_EVENTS = 1000;

/** A session the drawer can show: its agent, its latest step and how many steps it has. */
export interface TraceSession {
  id: string;
  agent: string;
  latest: string;
  steps: number;
}

export interface LiveTrace {
  status: StreamStatus;
  events: readonly LiveEvent[];
  visible: readonly LiveEvent[];
  latest: LiveEvent | undefined;
  paused: boolean;
  waiting: number;
  showOwn: boolean;
  replaying: boolean;
  /** The session shown: the one chosen, or the latest one's while following. */
  session: string | null;
  /** True once the person chose a session; null follows the latest again. */
  sessionChosen: boolean;
  /** The sessions present, most recently active first. */
  sessions: readonly TraceSession[];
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

function sessionsOf(events: readonly LiveEvent[]): TraceSession[] {
  const byId = new Map<string, TraceSession>();
  for (const event of events) {
    const known = byId.get(event.session);
    if (known) {
      known.steps += 1;
      if (event.t >= known.latest) {
        known.latest = event.t;
        known.agent = agentName(event);
      }
    } else {
      byId.set(event.session, {
        id: event.session,
        agent: agentName(event),
        latest: event.t,
        steps: 1,
      });
    }
  }
  return [...byId.values()].sort((a, b) =>
    a.latest === b.latest ? 0 : a.latest < b.latest ? 1 : -1,
  );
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
  const [sessionChosen, setSessionChosen] = useState(false);
  // The chosen session, read by the stream's handler: the atlas paints only its calls.
  const chosenSession = useRef<string | null>(null);
  const opened = useRef(false);
  const seen = useRef(new Set<string>());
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
          if (!hiddenOwn) {
            if (!pausedRef.current && !sessionLocked.current && !replayingRef.current) {
              setSession(event.session);
            }
            if (opened.current && pausedRef.current) setHeld((n) => n + 1);
            // The atlas paints live calls, not the history loaded before the stream opened,
            // and once the person chose a session in the drawer, only that session's.
            const shown = !sessionLocked.current || event.session === chosenSession.current;
            if (opened.current && shown) publishLiveEvent(event);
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
          // The file was made anew: the chosen session is gone, so follow the latest again.
          sessionLocked.current = false;
          chosenSession.current = null;
          setSessionChosen(false);
          setSession(null);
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

  const chooseSession = useCallback(
    (next: string | null) => {
      sessionLocked.current = next !== null;
      chosenSession.current = next;
      setSessionChosen(next !== null);
      if (next !== null) {
        setSession(next);
        return;
      }
      // Following again: show the latest session at once, as a new step would.
      const latestEvent = [...events].reverse().find((event) => showOwn || event.via !== 'ui');
      setSession(latestEvent ? latestEvent.session : null);
    },
    [events, showOwn],
  );
  const sessions = useMemo(() => sessionsOf(visibleOf(events, showOwn, null)), [events, showOwn]);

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
      publishLiveEvent(step);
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
    sessionChosen,
    sessions,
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
