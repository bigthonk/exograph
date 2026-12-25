// The presentation surface: the graph across the window or the whole screen, a line that
// says what is shown, and a few controls that step aside. Mounting it is the opt-in, and it
// always starts with the illustration.

import {
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from 'react';
import { createPortal } from 'react-dom';

import type { GraphExport } from '../../sharing/privacy';
import { ringFrame } from '../presentation/ring';
import { Button } from '../../components/Button';
import { KeyboardContext } from '../../keyboard/context';
import { isCharacterKey } from '../../keyboard/keys';
import { DisplayEngine, type DisplayState, type Ended } from './engine';
import type { DisplaySound, PrivateSource } from './types';
import { saveWallpaper } from './wallpaper';

/** How long the controls and the pointer stay after the last sign of a person. */
export const CONTROLS_MS = 4000;

const ENDED: Record<Ended, string> = {
  away: 'Your graph was hidden when you left this window.',
  covered: 'Your graph was hidden by the cover.',
  session: 'Your graph was hidden because the session ended or changed.',
  failed: 'Your graph could not be opened.',
};
const NO_FULLSCREEN = 'The browser refused full screen. The display still fills this window.';
const NO_SOUND = 'Sound unavailable. Try again in this window.';
const NO_WALLPAPER = 'The wallpaper could not be saved.';

const plural = (n: number, one: string) => `${n.toLocaleString()} ${n === 1 ? one : `${one}s`}`;

function caption({ view, stream, notes, paused }: DisplayState): string {
  const words = view === 'illustration' ? ['Illustration, not your graph'] : ['Your graph'];
  if (view === 'private') {
    if (notes) {
      words.push(
        notes.drawn < notes.total
          ? `${notes.drawn.toLocaleString()} of ${plural(notes.total, 'note')}`
          : plural(notes.total, 'note'),
      );
    }
    if (stream === 'connecting') words.push('connecting');
    if (stream === 'lost') {
      words.push(
        notes
          ? `disconnected, as of ${new Date(notes.at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`
          : 'disconnected',
      );
    }
  }
  if (paused) words.push('paused');
  return words.join(' · ');
}

export interface AmbientDisplayProps {
  /** Close was chosen: unmount the display. Focus goes back to what opened it. */
  onExit: () => void;
  /**
   * The signed-in person's graph, or null when nobody is signed in. Nothing is read from
   * it until they choose "Show my graph". A new `viewer` closes the private view; a new
   * `open` for the same viewer is used the next time they ask.
   */
  privateSource?: PrivateSource | null;
  ring?: GraphExport | null;
  /** Without it there is no sound control. */
  sound?: DisplaySound | null;
}

export function AmbientDisplay({
  onExit,
  privateSource = null,
  ring = null,
  sound = null,
}: AmbientDisplayProps) {
  const viewer = privateSource?.viewer;
  const [engine] = useState(() => new DisplayEngine());
  const state = useSyncExternalStore(engine.subscribe, engine.getState);
  const root = useRef<HTMLDivElement>(null);
  const still = useRef<HTMLCanvasElement>(null);
  const moving = useRef<HTMLCanvasElement>(null);
  const bar = useRef<HTMLDivElement>(null);
  const uncover = useRef<HTMLButtonElement>(null);
  const [full, setFull] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [announceRingEnd, setAnnounceRingEnd] = useState(() => ring !== null);
  const [controls, setControls] = useState(true);
  // Outside the app's frame (the example page) there is no provider, and the keys are on.
  const keyboard = useContext(KeyboardContext);
  const registerOverlay = keyboard?.registerOverlay;
  const characterKeys = keyboard?.characterKeys ?? true;

  useLayoutEffect(() => {
    engine.setRing(ring && ringFrame(ring));
  }, [engine, ring]);

  // Before the paint, so that a viewer who has changed never sees the last one's graph.
  useLayoutEffect(() => {
    engine.setSource(privateSource);
    engine.setSound(sound);
  }, [engine, privateSource, sound]);

  useLayoutEffect(() => {
    if (!root.current || !still.current || !moving.current) return;
    return engine.attach({ box: root.current, still: still.current, moving: moving.current });
  }, [engine]);

  useEffect(() => registerOverlay?.(), [registerOverlay]);

  // Focus comes in, stays in, and goes back to the control that opened the display.
  useEffect(() => {
    const opener = document.activeElement;
    root.current?.focus({ preventScroll: true });
    const strayed = (event: FocusEvent) => {
      if (event.target instanceof Node && !root.current?.contains(event.target)) {
        root.current?.focus({ preventScroll: true });
      }
    };
    document.addEventListener('focusin', strayed);
    return () => {
      document.removeEventListener('focusin', strayed);
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus();
    };
  }, []);

  // The control that had the focus can go (the cover, a sound that ended with its view).
  useEffect(() => {
    if (state.covered) uncover.current?.focus();
    else if (!root.current?.contains(document.activeElement)) {
      root.current?.focus({ preventScroll: true });
    }
  }, [state.covered, state.view, viewer]);

  // Closing needs no step of its own: a browser leaves full screen when the element goes.
  useEffect(() => {
    const changed = () => {
      setFull(document.fullscreenElement !== null && document.fullscreenElement === root.current);
    };
    document.addEventListener('fullscreenchange', changed);
    return () => {
      document.removeEventListener('fullscreenchange', changed);
    };
  }, []);

  const toggleFull = () => {
    const box = root.current;
    if (!box) return;
    setProblem(null);
    if (document.fullscreenElement === box) {
      void document.exitFullscreen().catch(() => {});
      return;
    }
    const refused = () => {
      setProblem(NO_FULLSCREEN);
    };
    // Some browsers have no such call, and some have it and throw.
    try {
      box.requestFullscreen({ navigationUI: 'hide' }).catch(refused);
    } catch {
      refused();
    }
  };

  // Controls step aside when nobody has moved or typed for a while. One the keyboard went to
  // keeps them; one that was pressed by hand gives the focus up, so that no key can reach a
  // control that cannot be seen.
  const wakeControls = useRef(() => {});
  useEffect(() => {
    let timer = 0;
    let typed = false;
    const hide = () => {
      timer = 0;
      if (bar.current?.contains(document.activeElement)) {
        if (typed) return;
        root.current?.focus({ preventScroll: true });
      }
      setControls(false);
    };
    const seen = (event?: Event) => {
      // A pointer that only moves leaves the focus where the keyboard put it.
      if (event && event.type !== 'pointermove') typed = event.type === 'keydown';
      window.clearTimeout(timer);
      timer = 0;
      if (document.visibilityState === 'hidden') return;
      setControls(true);
      timer = window.setTimeout(hide, CONTROLS_MS);
    };
    const visibility = () => {
      seen();
    };
    wakeControls.current = seen;
    const kinds = ['pointermove', 'pointerdown', 'keydown'] as const;
    for (const kind of kinds) window.addEventListener(kind, seen, true);
    document.addEventListener('visibilitychange', visibility);
    seen();
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener('visibilitychange', visibility);
      for (const kind of kinds) window.removeEventListener(kind, seen, true);
    };
  }, []);

  const onKey = (event: KeyboardEvent) => {
    // The page behind hears nothing while the display is up.
    event.stopPropagation();
    // A held Enter presses a button again and again, and by then it may be another button:
    // Uncover takes the focus from Cover.
    if (event.repeat && (event.key === 'Enter' || event.key === ' ')) {
      event.preventDefault();
      return;
    }
    if (event.key === 'Tab') {
      const stops = [...(root.current?.querySelectorAll<HTMLElement>('button') ?? [])];
      const first = stops[0];
      const last = stops[stops.length - 1];
      const at = document.activeElement;
      if (event.shiftKey ? at === first || at === root.current : at === last) {
        event.preventDefault();
        (event.shiftKey ? last : first)?.focus();
      }
      return;
    }
    if (event.key === 'Escape') {
      event.preventDefault();
      if (event.repeat) return;
      if (document.fullscreenElement === root.current) toggleFull();
      // The cover stays: taking it off, or closing to the page behind it, is a choice.
      else if (!state.covered) onExit();
      return;
    }
    if (state.covered || !characterKeys || event.repeat || !isCharacterKey(event)) return;
    const run = {
      c: () => {
        engine.cover();
      },
      p: () => {
        engine.togglePause();
      },
      f: toggleFull,
    }[event.key.toLowerCase()];
    if (!run) return;
    event.preventDefault();
    run();
  };
  const latestKey = useRef(onKey);
  useLayoutEffect(() => {
    latestKey.current = onKey;
  });
  useEffect(() => {
    // On the window and in the capture phase: a key reaches the display wherever the focus is.
    const listen = (event: KeyboardEvent) => {
      latestKey.current(event);
    };
    window.addEventListener('keydown', listen, true);
    return () => {
      window.removeEventListener('keydown', listen, true);
    };
  }, []);

  const isPrivate = state.view === 'private';
  // Both, if there are both: an older refusal must not hide why the graph has gone.
  if (isPrivate && announceRingEnd) setAnnounceRingEnd(false);
  const ringEnded = announceRingEnd && !ring && !isPrivate;
  const message = [
    state.ended && ENDED[state.ended],
    ringEnded && 'The size ring ended because the selection or connection changed.',
    problem,
  ]
    .filter(Boolean)
    .join(' ');
  if (!isPrivate && problem === NO_SOUND) setProblem(null);
  return createPortal(
    <div
      ref={root}
      role="dialog"
      aria-modal="true"
      aria-label="Graph display"
      tabIndex={-1}
      className={`fixed inset-0 z-50 overflow-hidden bg-bg text-fg outline-none ${controls || state.covered ? '' : 'cursor-none'}`}
    >
      <canvas ref={still} aria-hidden="true" className="absolute inset-0 size-full" />
      <canvas ref={moving} aria-hidden="true" className="absolute inset-0 size-full" />
      {state.covered ? (
        <div className="absolute inset-0 flex flex-col items-center justify-center gap-4 bg-bg">
          <p className="text-lg text-fg-muted">Display covered</p>
          <Button
            ref={uncover}
            onClick={() => {
              engine.uncover();
            }}
          >
            Uncover
          </Button>
        </div>
      ) : (
        <>
          <p className="absolute top-4 left-4 rounded-sm bg-bg px-2 py-1 text-sm text-fg-muted tabular-nums">
            {ring && !isPrivate
              ? `${ring.summary} ${ring.warning}${state.paused ? ' · paused' : ''}`
              : caption(state)}
            {isPrivate && privateSource?.loadedOnly && ' · Loaded notes matching Atlas filters'}
          </p>
          <div
            ref={bar}
            role="toolbar"
            aria-label="Display controls"
            onFocus={() => {
              wakeControls.current();
            }}
            className={`absolute inset-x-4 bottom-4 flex flex-wrap items-center justify-center gap-2 transition-opacity duration-(--duration-base) ${controls ? '' : 'pointer-events-none opacity-0'}`}
          >
            <Button
              aria-keyshortcuts={characterKeys ? 'c' : undefined}
              onClick={() => {
                engine.cover();
              }}
            >
              Cover
            </Button>
            <Button
              aria-keyshortcuts={characterKeys ? 'p' : undefined}
              onClick={() => {
                engine.togglePause();
              }}
            >
              {state.paused ? 'Resume' : 'Pause'}
            </Button>
            <Button aria-keyshortcuts={characterKeys ? 'f' : undefined} onClick={toggleFull}>
              {full ? 'Leave full screen' : 'Full screen'}
            </Button>
            {state.available ? (
              // A button for each action and viewer, not one that changes: a Space that went
              // down on Hide, or on Show for somebody else, must not come up on this one.
              <Button
                key={JSON.stringify([state.view, viewer])}
                onClick={() => {
                  if (isPrivate) engine.hidePrivate();
                  else engine.showPrivate();
                }}
              >
                {isPrivate ? 'Hide my graph' : 'Show my graph'}
              </Button>
            ) : null}
            {isPrivate && sound ? (
              <Button
                aria-pressed={state.sound}
                onClick={(event) => {
                  setProblem(null);
                  engine.toggleSound(event.nativeEvent, () => setProblem(NO_SOUND));
                }}
              >
                Sound
              </Button>
            ) : null}
            {isPrivate || ring ? null : (
              <Button
                onClick={() => {
                  setProblem(null);
                  saveWallpaper().catch(() => {
                    setProblem(NO_WALLPAPER);
                  });
                }}
              >
                Save illustration as wallpaper
              </Button>
            )}
            <Button onClick={onExit}>Close</Button>
          </div>
        </>
      )}
      <p
        role="status"
        className={`absolute top-16 left-4 rounded-sm bg-bg px-2 text-sm text-fg ${state.covered ? 'sr-only' : ''}`}
      >
        {message}
      </p>
    </div>,
    document.body,
  );
}
