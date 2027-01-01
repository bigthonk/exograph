import { useEffect, useLayoutEffect, useRef, useState } from 'react';

import { useReadySession } from '../../app/session-context';
import { Button } from '../../components/Button';
import { Dialog } from '../../components/Dialog';
import { useOverlay } from '../../keyboard/useOverlay';
import { useLiveState } from '../../live/state';
import type { GraphExport } from '../../sharing/privacy';
import { AmbientDisplay } from '../display';
import type { SoundPreferences } from '../sonification';
import { useFeed } from './feed';
import { confirmedRing, type MapView } from './ring';
import { graphAudio } from './sound';

interface Props extends MapView {
  hasNotes: boolean;
  mapOpen: boolean;
  idleMotion: boolean;
  setIdleMotion: (next: boolean) => void;
  display: boolean;
  setDisplay: (next: boolean) => void;
}

export function Presentation(props: Props) {
  const { idleMotion, setIdleMotion, display, setDisplay } = props;
  const session = useReadySession();
  const { status } = useLiveState();
  const opener = useRef<HTMLButtonElement>(null);
  const [settings, setSettings] = useState(false);
  // Back can return to code while the dialog is open, hiding its toolbar.
  if (settings && !props.mapOpen) setSettings(false);
  useOverlay(settings);
  // The full display lives outside the app. Hide the underlying private tree
  // and trace announcements from assistive technology while it is open.
  useEffect(() => {
    if (!display) return;
    const root = document.getElementById('root');
    if (!root || root.inert) return;
    root.inert = true;
    return () => {
      root.inert = false;
    };
  }, [display]);
  const [message, setMessage] = useState('');
  const [ring, setRing] = useState<{
    model: GraphExport;
    view: MapView;
    viewer: typeof session;
  } | null>(null);
  // Never recompute a size band without a new confirmation. Leave the display in
  // place on invalidation so a cover stays up and Atlas isn't exposed behind it.
  if (
    ring &&
    (ring.view.snapshot !== props.snapshot ||
      ring.view.filters !== props.filters ||
      ring.view.focusedVault !== props.focusedVault ||
      ring.viewer !== session ||
      status !== 'live')
  )
    setRing(null);

  const [preferences, setPreferences] = useState<SoundPreferences>({
    volume: 0.4,
    quiet: false,
    layers: false,
    muted: false,
  });
  const [audio] = useState(() => graphAudio({ ...preferences }));
  const loading =
    props.snapshot.status === 'loading' ||
    props.snapshot.pendingAsOf !== undefined ||
    (!props.hasNotes &&
      props.focusedVault !== null &&
      props.snapshot.vaults.get(props.focusedVault)?.status === 'loading');
  const historical = props.snapshot.asOf !== null;
  const available =
    props.mapOpen && props.hasNotes && !loading && !historical && status !== 'denied';
  const [listener, setListener] = useState<string | null>(null);
  const source = useFeed(props, session, listener && !display ? audio.sound.play : null);
  if (listener && (!available || listener !== source.viewer)) setListener(null);
  // Map audio belongs to one viewer while the controls are in reach. The display
  // owns its own gesture and stops its audio when that private view ends.
  useLayoutEffect(() => {
    if (listener) return audio.sound.stop;
  }, [audio, listener]);
  const configure = (next: Partial<SoundPreferences>) => {
    audio.configure(next);
    setPreferences({ ...preferences, ...next });
  };
  const mute = () => {
    audio.sound.stop();
    setListener(null);
  };
  const present = (model: GraphExport | null) => {
    mute();
    setRing(model && { model, view: props, viewer: session });
    setSettings(false);
    setDisplay(true);
  };
  const close = () => {
    // Restore after the app becomes interactive again.
    const button = opener.current;
    requestAnimationFrame(() => button?.focus({ preventScroll: true }));
    setRing(null);
    setDisplay(false);
  };

  return (
    <>
      <button
        ref={opener}
        type="button"
        aria-haspopup="dialog"
        title="Display and sound"
        onClick={() => {
          setMessage('');
          setSettings(true);
        }}
        className="inline-flex min-h-8 shrink-0 items-center gap-1 rounded-md border border-line-control px-2 py-1 text-sm text-fg hover:bg-surface-2"
      >
        <svg
          aria-hidden="true"
          width="16"
          height="16"
          viewBox="0 0 16 16"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.4"
        >
          <rect x="1" y="2" width="14" height="10" rx="2" />
          <path d="M8 12v3m-4 0h8" />
        </svg>
        <span className="sr-only lg:not-sr-only">Display and sound</span>
        {listener && (
          <>
            <span aria-hidden="true">♪</span>
            <span className="sr-only">, Atlas sound on</span>
          </>
        )}
      </button>
      {settings && (
        <Dialog
          title="Display and sound"
          returnFocus={opener}
          onClose={() => setSettings(false)}
          onKeyDown={(event) => event.stopPropagation()}
        >
          <div className="space-y-3 overflow-y-auto px-6 py-4 text-md text-fg">
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={idleMotion}
                onChange={(event) => setIdleMotion(event.currentTarget.checked)}
              />
              Idle motion
            </label>
            <p className="text-sm text-fg-muted">
              Notes fade gently after four quiet seconds unless motion is reduced.
            </p>
            {!available && (
              <p className="text-sm text-fg">
                {loading
                  ? 'Wait for Atlas to load'
                  : historical
                    ? 'Return to Now'
                    : status === 'denied'
                      ? 'Reconnect the live stream'
                      : 'Open a vault and clear any filters hiding all notes'}{' '}
                to use Atlas sound and show your private graph.
              </p>
            )}
            <fieldset className="space-y-2 border-y border-line py-3">
              <legend className="pr-2 font-medium">Live sound</legend>
              <Button
                aria-pressed={!!listener}
                disabled={!available}
                onClick={(event) => {
                  setMessage('');
                  if (listener) {
                    mute();
                    return;
                  }
                  setListener(source.viewer);
                  void Promise.resolve(audio.sound.start(event.nativeEvent)).catch(() => {
                    setListener(null);
                    setMessage('Sound unavailable. Try again in this window.');
                  });
                }}
              >
                Atlas sound<span aria-hidden="true">{listener ? 'On' : 'Off'}</span>
              </Button>
              <p className="text-sm text-fg-muted">
                Search hits, link walks and appends on loaded notes. The display starts silent and
                has its own Sound button in private mode.
              </p>
              <label className="flex items-center gap-3">
                Volume
                <input
                  type="range"
                  min="0"
                  max="100"
                  value={Math.round(preferences.volume * 100)}
                  onChange={(event) =>
                    configure({ volume: event.currentTarget.valueAsNumber / 100 })
                  }
                />
                <span aria-hidden="true">{Math.round(preferences.volume * 100)}%</span>
              </label>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={preferences.quiet}
                  onChange={(event) => configure({ quiet: event.currentTarget.checked })}
                />
                Quiet mode
              </label>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  disabled={preferences.quiet}
                  checked={preferences.layers}
                  onChange={(event) => configure({ layers: event.currentTarget.checked })}
                />
                Layer busy moments
              </label>
            </fieldset>
            <h3 className="font-medium">Second monitor</h3>
            <p className="text-sm text-fg-muted">
              Move this window to your other screen. Save the sample as wallpaper or choose “Show my
              graph” for a private view. Its shape can identify your project. Leaving the window
              hides it.
            </p>
            <Button variant="primary" onClick={() => present(null)}>
              Open display
            </Button>
            {props.focusedVault && (
              <div className="space-y-2">
                <p className="text-sm text-fg-muted">
                  Show only a size range for all notes matching the filters in {props.focusedVault}.
                  Even a range can identify your project. Requires a complete current vault with at
                  least ten matching notes.
                </p>
                <Button
                  disabled={status !== 'live'}
                  onClick={() => {
                    const model = confirmedRing(props, session);
                    if (model) present(model);
                    else setMessage('No size ring available for this selection.');
                  }}
                >
                  Show anonymous size ring
                </Button>
              </div>
            )}
            <p role="status">{message}</p>
            <Button onClick={() => setSettings(false)}>Done</Button>
          </div>
        </Dialog>
      )}
      {display && (
        <AmbientDisplay
          ring={ring?.model ?? null}
          privateSource={ring || !available ? null : source}
          sound={audio.sound}
          onExit={close}
        />
      )}
    </>
  );
}
