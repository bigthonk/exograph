// The live trace: events from the stream, pause, replay, and the filters of spec 8.6.

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';

import { forgetEvidence, isEvidenceLookup } from '../atlas/live/evidence';
import { publishActivity } from '../atlas/presentation/stream';
import { discardLiveEvents, publishLiveEvent } from './bus';
import { publishMemoryChange, WRITE_SETTLE_MS } from './changes';
import { agentName, spokenSummary } from './format';
import { isOwnCall } from './own';
import { resolveLiveSource } from './source';
import { publishLiveState, readLiveState, resetLiveState } from './state';
import type { LiveEvent, LiveSource, StreamStatus } from './types';

const ANNOUNCE_MS = 2000;
const REPLAY_MS = 400;
const REPLAY_WRITE_MS = 800;
const MAX_EVENTS = 1000;

/** The viewer's chain, which tells their own calls from anyone else's; unknown is undefined. */
type Viewer = readonly string[] | undefined;

/** A session the drawer can show: its agent and when its first step kept was. */
export interface TraceSession {
  id: string;
  agent: string;
  started: string;
}

export interface LiveTrace {
  status: StreamStatus;
  polling: boolean;
  events: readonly LiveEvent[];
  /** Calls eligible for the session chooser, before narrowing to one session. */
  listed: readonly LiveEvent[];
  viewerKey: string;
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
  /** The sessions present, newest start first. */
  sessions: readonly TraceSession[];
  announcement: string;
  assertive: string;
  lostMessage: string;
  deniedToken: string | null;
  gap: boolean;
  limited: boolean;
  reconnected: boolean;
  setPaused: (paused: boolean) => void;
  setShowOwn: (on: boolean) => void;
  setSession: (session: string | null) => void;
  replay: () => void;
  stopReplay: () => void;
  retry: () => void;
}

function visibleOf(
  events: readonly LiveEvent[],
  showOwn: boolean,
  session: string | null,
  viewer: Viewer,
) {
  return events.filter((event) => {
    if (!showOwn && isOwnCall(event, viewer)) return false;
    if (session !== null && event.session !== session) return false;
    return true;
  });
}

/**
 * Registers the session of `event` (its agent and start, the earliest step seen) and
 * forgets sessions with no step left in `kept`.
 */
function remember(
  known: Map<string, TraceSession>,
  event: LiveEvent,
  kept: readonly LiveEvent[],
): boolean {
  let changed = false;
  const entry = known.get(event.session);
  if (!entry) {
    known.set(event.session, { id: event.session, agent: agentName(event), started: event.t });
    changed = true;
  } else if (event.t < entry.started) {
    // History loads after a live call at times: the session started earlier.
    known.set(event.session, { ...entry, agent: agentName(event), started: event.t });
    changed = true;
  }
  const present = new Set(kept.map((e) => e.session));
  for (const id of known.keys()) {
    if (!present.has(id)) {
      known.delete(id);
      changed = true;
    }
  }
  return changed;
}

/** The registered sessions with a step in `listed`, newest start first. */
function sessionsOf(known: readonly TraceSession[], listed: readonly LiveEvent[]) {
  const present = new Set(listed.map((e) => e.session));
  return known
    .filter((session) => present.has(session.id))
    .sort((a, b) => (a.started === b.started ? 0 : a.started < b.started ? 1 : -1));
}

/**
 * The newest MAX_EVENTS of `sorted` (oldest first). Over the cap, the oldest call of
 * another session goes before any of `keep`'s, so a chosen quiet session is not pushed
 * out by a busy one.
 */
function prune(sorted: LiveEvent[], keep: string | null): LiveEvent[] {
  if (sorted.length <= MAX_EVENTS) return sorted;
  const over = sorted.length - MAX_EVENTS;
  if (keep === null) return sorted.slice(over);
  const next = [...sorted];
  for (let n = 0; n < over; n += 1) {
    const other = next.findIndex((event) => event.session !== keep);
    next.splice(other === -1 ? 0 : other, 1);
  }
  return next;
}

/** Whether `events` still hold a step of `session` the drawer can list. */
function holds(
  events: readonly LiveEvent[],
  session: string | null,
  showOwn: boolean,
  viewer: Viewer,
): boolean {
  return events.some(
    (event) => event.session === session && (showOwn || !isOwnCall(event, viewer)),
  );
}

/**
 * Whether `event` can be the latest session the drawer follows: a call the list shows,
 * and not one of the atlas's evidence lookups, which are listed but never lead.
 */
function leads(event: LiveEvent, showOwn: boolean, viewer: Viewer): boolean {
  return (showOwn || !isOwnCall(event, viewer)) && !isEvidenceLookup(event, viewer);
}

function replayDelay(event: LiveEvent): number {
  return event.tool === 'note_append' || event.write ? REPLAY_WRITE_MS : REPLAY_MS;
}

export function useLiveTrace(
  injected?: LiveSource,
  viewer?: readonly string[],
  mayPublish?: () => boolean,
): LiveTrace {
  const [status, setStatus] = useState<StreamStatus>('connecting');
  const [polling, setPolling] = useState(false);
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
  const [streamGap, setStreamGap] = useState(false);
  const [historyGap, setHistoryGap] = useState(false);
  const [limited, setLimited] = useState(false);
  const [reconnected, setReconnected] = useState(false);
  const [generation, setGeneration] = useState(0);
  const pausedRef = useRef(paused);
  // Read by the stream's handler and the callbacks; the render reads `viewer` itself.
  const viewerKey = JSON.stringify(viewer ?? null);
  const owner = useRef(viewerKey);
  const viewerRef = useRef(viewer);
  useLayoutEffect(() => {
    viewerRef.current = viewer;
  }, [viewer]);
  const showOwnRef = useRef(showOwn);
  const sessionLocked = useRef(false);
  const [sessionChosen, setSessionChosen] = useState(false);
  // The chosen session, read by the stream's handler: the atlas paints only its calls.
  const chosenSession = useRef<string | null>(null);
  const stopReplayRef = useRef<() => void>(() => undefined);
  const eventsRef = useRef<LiveEvent[]>([]);
  // Each session's agent and start, fixed when first seen, so the chooser's options
  // neither move nor change while calls arrive, even once old steps are pruned.
  const known = useRef(new Map<string, TraceSession>());
  const [registry, setRegistry] = useState<readonly TraceSession[]>([]);

  /** Follows the latest session of `list` again, as before any choice. */
  const follow = useCallback((list: readonly LiveEvent[], own: boolean) => {
    // A replay plays one session: it ends.
    stopReplayRef.current();
    sessionLocked.current = false;
    chosenSession.current = null;
    publishLiveState({ session: null });
    setSessionChosen(false);
    // Paused, the list stays where it is; resuming moves it to the latest (spec 8.6).
    if (pausedRef.current) return;
    const latestEvent = [...list].reverse().find((event) => leads(event, own, viewerRef.current));
    setSession(latestEvent ? latestEvent.session : null);
  }, []);
  const opened = useRef(false);
  // The stream was lost since it last opened: opening again may follow events nobody
  // received. (A source opens twice at the start, after the history and with the stream.)
  const lostSince = useRef(false);
  const seen = useRef(new Set<string>());
  const epoch = useRef<string | undefined>(undefined);
  const lastSpoken = useRef(0);
  const replayTimer = useRef<number | null>(null);
  const replayingRef = useRef(false);

  useLayoutEffect(() => {
    pausedRef.current = paused;
  }, [paused]);

  useLayoutEffect(() => {
    showOwnRef.current = showOwn;
  }, [showOwn]);

  // Before the stream starts, so that what it says first is not overwritten.
  useLayoutEffect(() => {
    publishLiveState({ status: 'connecting' });
    return () => {
      forgetEvidence();
      discardLiveEvents();
      resetLiveState();
    };
  }, []);

  const discardHistory = useCallback(() => {
    // A write visible in both scopes can point into a vault the viewer lost.
    // The Atlas caches those links by token, which can stay the same.
    forgetEvidence();
    discardLiveEvents();
    epoch.current = undefined;
    seen.current.clear();
    eventsRef.current = [];
    known.current.clear();
    setRegistry([]);
    follow([], showOwnRef.current);
    setSession(null);
    setHeld(0);
    setEvents([]);
    setAnnouncement('');
    setStreamGap(false);
    setHistoryGap(false);
    setLimited(false);
    setReconnected(false);
  }, [follow]);

  useLayoutEffect(() => {
    const controller = new AbortController();
    let cancelled = false;
    opened.current = false;
    // The exported hook can also be used without the signed-in host's scope key.
    if (owner.current !== viewerKey) {
      owner.current = viewerKey;
      discardHistory();
      lostSince.current = false;
      lastSpoken.current = 0;
      setDeniedToken(null);
      setAssertive('');
      setLostMessage('Live connection lost');
      setPolling(false);
      setStatus('connecting');
      pausedRef.current = false;
      setPausedState(false);
      setShowOwn(false);
      publishLiveState({ status: 'connecting', polling: false, showOwn: false });
      // Restart with the default filter, never the previous viewer's opt-in.
      if (showOwn) return;
    }
    const source = resolveLiveSource(injected, showOwn);
    source.start(
      {
        onOpen: (checking = false) => {
          if (!cancelled) {
            setPolling(checking);
            opened.current = true;
            // A lost stream that opens again resumes where it stopped when it can; a
            // write it could not resume over is read by looking again (changes.ts).
            if (lostSince.current) {
              setReconnected(true);
              publishMemoryChange('look');
            }
            lostSince.current = false;
            const current = readLiveState();
            if (current.status !== 'live' || current.polling !== checking) {
              publishLiveState({ status: 'live', polling: checking });
            }
            setStatus('live');
            setAssertive('');
          }
        },
        onHistory: (file) => {
          if (cancelled) return;
          // Retry and "Show my own calls" reload history without a resume cursor.
          if (epoch.current && file !== epoch.current) discardHistory();
          epoch.current = file;
          // A fresh snapshot replaces the paging warning. It cannot prove that
          // a gap in the live stream was filled.
          setHistoryGap(false);
        },
        onEvent: (event, history) => {
          if (cancelled) return;
          // The file may have first appeared after an empty history page.
          if (event.cursor) epoch.current = event.cursor.split('-')[0];
          const live = !history && (!mayPublish || mayPublish());
          if (live) publishActivity();
          const key = `${event.session}-${String(event.seq)}`;
          if (seen.current.has(key)) return;
          seen.current.add(key);
          if (seen.current.size > MAX_EVENTS * 2) {
            seen.current = new Set([...seen.current].slice(seen.current.size - MAX_EVENTS));
          }
          // A write that lands while the page is open: every view reads again, whatever
          // the drawer lists (a paused list, a chosen session). The stream carries the
          // viewer's own calls only while they are shown.
          // The history loaded before the stream opened is older than what the views
          // read, but the index may not have shown them a write of its last seconds: a
          // page opened just after an assistant wrote reads again too.
          if (
            event.ok &&
            (event.write !== undefined || event.tool === 'note_append') &&
            (opened.current || Math.abs(Date.now() - Date.parse(event.t)) <= WRITE_SETTLE_MS)
          ) {
            publishMemoryChange('write');
          }
          const sorted = [...eventsRef.current, event].sort((a, b) => {
            if (a.t !== b.t) return a.t < b.t ? -1 : 1;
            return a.seq - b.seq;
          });
          const next = prune(sorted, sessionLocked.current ? chosenSession.current : null);
          if (next.length < sorted.length) setLimited(true);
          eventsRef.current = next;
          if (remember(known.current, event, next)) setRegistry([...known.current.values()]);
          setEvents(next);
          const hiddenOwn = isOwnCall(event, viewerRef.current) && !showOwnRef.current;
          // The atlas's own evidence lookups are listed with the viewer's calls, but they
          // neither take the drawer's session, nor paint, count or speak.
          const lookup = isEvidenceLookup(event, viewerRef.current);
          if (!hiddenOwn && !lookup) {
            if (!pausedRef.current && !sessionLocked.current && !replayingRef.current) {
              // The latest session is the newest call's, not the last to arrive: history
              // loads after live calls at times.
              const latestEvent = [...next]
                .reverse()
                .find((e) => leads(e, showOwnRef.current, viewerRef.current));
              setSession(latestEvent ? latestEvent.session : event.session);
            }
            // Once the person chose a session in the drawer, only its calls are steps of
            // the list: counted while paused, painted on the atlas and announced.
            const shown = !sessionLocked.current || event.session === chosenSession.current;
            if (opened.current && pausedRef.current && shown) setHeld((n) => n + 1);
            // The atlas paints live calls, not the history loaded before the stream opened.
            if (opened.current && shown && live) {
              publishLiveEvent(event);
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
          discardHistory();
          // The events of the old file are gone, and with them any write not yet seen.
          publishMemoryChange('look');
        },
        onGap: (reason) => {
          if (cancelled) return;
          if (reason === 'limit') {
            setLimited(true);
            return;
          }
          if (!opened.current) {
            setHistoryGap(true);
            return;
          }
          // A gap while listening may have hidden a new write.
          setStreamGap(true);
          publishMemoryChange('look');
        },
        onLost: (message, refused) => {
          if (cancelled) return;
          if (refused) {
            cancelled = true;
            discardHistory();
            if (!message || message === 'Live connection lost') message = 'Trace access refused';
          }
          lostSince.current = true;
          publishLiveState(refused ? { status: 'lost', session: false } : { status: 'lost' });
          setStatus('lost');
          setLostMessage(message ?? 'Live connection lost');
          setAssertive(message ?? 'Live connection lost');
        },
        onDenied: (_message, token) => {
          if (cancelled) return;
          cancelled = true;
          discardHistory();
          setDeniedToken(token ?? null);
          publishLiveState({ status: 'denied', session: false });
          setStatus('denied');
          setLostMessage('Trace access denied');
          setAssertive('Trace access denied');
        },
      },
      controller.signal,
    );
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [injected, generation, showOwn, discardHistory, viewerKey, mayPublish]);

  const sourceEvents = replayed ?? events;
  const visible = useMemo(
    () => visibleOf(sourceEvents, showOwn, session, viewer),
    [sourceEvents, showOwn, session, viewer],
  );
  const latestVisible = visibleOf(events, showOwn, session, viewer);
  const latest = latestVisible.length > 0 ? latestVisible[latestVisible.length - 1] : undefined;

  const setPaused = useCallback(
    (next: boolean) => {
      setPausedState(next);
      if (!next) {
        setHeld(0);
        const latestEvent = [...events]
          .reverse()
          .find((event) => leads(event, showOwn, viewerRef.current));
        if (latestEvent && !sessionLocked.current) setSession(latestEvent.session);
      }
    },
    [events, showOwn],
  );

  const chooseSession = useCallback(
    (next: string | null) => {
      if (next === null) {
        // Following again: show the latest session at once, as a new step would.
        follow(eventsRef.current, showOwnRef.current);
        return;
      }
      stopReplayRef.current();
      setHeld(0);
      sessionLocked.current = true;
      chosenSession.current = next;
      publishLiveState({ session: next });
      setSessionChosen(true);
      setSession(next);
    },
    [follow],
  );

  const changeShowOwn = useCallback(
    (on: boolean) => {
      publishLiveState({ showOwn: on });
      setShowOwn(on);
      // A chosen session of the viewer's own calls only leaves the list once they hide.
      if (
        !on &&
        sessionLocked.current &&
        !holds(eventsRef.current, chosenSession.current, false, viewerRef.current)
      ) {
        follow(eventsRef.current, false);
        setAnnouncement('Following the latest session: the chosen one has only your own calls.');
      }
    },
    [follow],
  );
  const listed = useMemo(() => visibleOf(events, showOwn, null, viewer), [events, showOwn, viewer]);
  const sessions = useMemo(() => sessionsOf(registry, listed), [registry, listed]);

  const stopReplay = useCallback(() => {
    if (replayTimer.current !== null) {
      window.clearTimeout(replayTimer.current);
      replayTimer.current = null;
    }
    if (replayingRef.current) {
      publishLiveState({ replaying: false, stopped: readLiveState().stopped + 1 });
    }
    replayingRef.current = false;
    setReplaying(false);
    setReplayed(null);
  }, []);

  const replay = useCallback(() => {
    stopReplay();
    const steps = visibleOf(events, showOwn, session, viewerRef.current);
    if (steps.length === 0) return;
    replayingRef.current = true;
    publishLiveState({ replaying: true });
    setReplaying(true);
    setReplayed([]);
    let i = 0;
    const play = () => {
      const step = steps[i];
      if (!step || (mayPublish && !mayPublish())) {
        replayingRef.current = false;
        publishLiveState({ replaying: false });
        setReplaying(false);
        setReplayed(null);
        replayTimer.current = null;
        return;
      }
      setReplayed((prev) => [...(prev ?? []), step]);
      // Replay redraws the recorded step on the atlas too, without calling the tool.
      // The atlas's own evidence lookups replay in the list, but paint nothing.
      if (!isEvidenceLookup(step, viewerRef.current)) {
        publishLiveEvent(step, { replayed: true });
      }
      i += 1;
      replayTimer.current = window.setTimeout(play, replayDelay(step));
    };
    play();
  }, [events, session, showOwn, stopReplay, mayPublish]);

  const retry = useCallback(() => {
    // The trace request itself rechecks reach and backs off while offline.
    // Never merge this new snapshot into evidence from before the interruption.
    discardHistory();
    publishLiveState({ status: 'connecting' });
    setStatus('connecting');
    setGeneration((n) => n + 1);
  }, [discardHistory]);

  useEffect(() => {
    stopReplayRef.current = stopReplay;
  }, [stopReplay]);
  useLayoutEffect(() => () => stopReplay(), [stopReplay]);

  return {
    status,
    polling,
    events,
    listed,
    viewerKey,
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
    gap: historyGap || streamGap,
    limited,
    reconnected,
    setPaused,
    setShowOwn: changeShowOwn,
    setSession: chooseSession,
    replay,
    stopReplay,
    retry,
  };
}
