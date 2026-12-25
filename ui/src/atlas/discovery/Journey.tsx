// The journey over the map: the drawing, the panel with its controls, and what ties them
// to the player. The host puts it in the map's own positioned box and takes it away when
// `onExit` says so.

import {
  useContext,
  useEffect,
  useEffectEvent,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type RefObject,
} from 'react';

import { Button } from '../../components/Button';
import { KeyboardContext } from '../../keyboard/context';
import { useTheme } from '../../theme/theme-context';
import { JourneyChoices, JourneyDetails, JourneyHeading } from './JourneyDetails';
import { JourneyMap } from './JourneyMap';
import { JourneyPlayer, type Durations } from './player';
import { planRoute, stopsOf } from './route';
import { aim, stepsOf, type View } from './steps';
import type { Access, CameraPort, JourneyActions, JourneyMapInput, Suggestion } from './types';
import { stepText } from './words';

export interface JourneyProps extends JourneyActions {
  suggestion: Suggestion;
  access: Access;
  map: JourneyMapInput;
  /** Read when the journey opens. A later one is used by the next journey. */
  camera: CameraPort;
  /** The camera and the focus are back where they were: take the journey away. */
  onExit: () => void;
  /** Takes the focus if what had it before the journey is gone. */
  returnFocus?: RefObject<HTMLElement | null>;
}

/** Until the map is measured. */
const FIRST_VIEW: View = { width: 640, height: 440, inset: { right: 0, bottom: 0 } };

function duration(token: string): number {
  const value = getComputedStyle(document.documentElement).getPropertyValue(token).trim();
  const ms = Number.parseFloat(value) * (value.endsWith('ms') ? 1 : 1000);
  return Number.isFinite(ms) ? ms : 0;
}

function durations(): Durations {
  return { fly: duration('--duration-slow'), draw: duration('--duration-live') };
}

/** The map's size, less what the panel covers: a side of it, or the foot on a narrow one. */
function measure(box: HTMLElement, panel: HTMLElement): View {
  const { clientWidth: width, clientHeight: height } = box;
  if (width === 0 || height === 0) return FIRST_VIEW;
  const atFoot = panel.offsetWidth > width * 0.6;
  return {
    width,
    height,
    inset: atFoot
      ? { right: 0, bottom: height - panel.offsetTop }
      : { right: width - panel.offsetLeft, bottom: 0 },
  };
}

function sameView(a: View, b: View): boolean {
  return (
    a.width === b.width &&
    a.height === b.height &&
    a.inset.right === b.inset.right &&
    a.inset.bottom === b.inset.bottom
  );
}

/** Each suggestion is a journey of its own, which borrows the camera and the focus anew. */
export function Journey(props: JourneyProps) {
  return <OneJourney key={props.suggestion.id} {...props} />;
}

function OneJourney({
  suggestion,
  access,
  map,
  camera,
  onExit,
  returnFocus,
  onInspect,
  onDismiss,
  onReview,
}: JourneyProps) {
  const { reducedMotion } = useTheme();
  const headingId = useId();
  const box = useRef<HTMLDivElement>(null);
  const panel = useRef<HTMLElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const currentLeg = useRef<HTMLLIElement>(null);
  const [player] = useState(() => new JourneyPlayer(camera, durations));
  const [view, setView] = useState(FIRST_VIEW);
  const route = useMemo(() => planRoute(suggestion, access), [suggestion, access]);
  const steps = useMemo(() => stepsOf(route), [route]);
  const progress = useSyncExternalStore(player.subscribe, player.getProgress);
  const last = steps.length - 1;
  const at = Math.min(progress.step, last);
  const step = steps[at] ?? { id: 'overview' as const };

  useLayoutEffect(() => {
    const boxNode = box.current;
    const panelNode = panel.current;
    if (!boxNode || !panelNode) return;
    const look = () => {
      const next = measure(boxNode, panelNode);
      setView((now) => (sameView(now, next) ? now : next));
    };
    look();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(look);
    observer.observe(boxNode);
    observer.observe(panelNode);
    return () => {
      observer.disconnect();
    };
  }, []);

  // The steps can change under the journey, when a source changes or a vault closes. It
  // stays on the step it shows, or on the nearest that is left.
  const shownSteps = useRef(steps);
  useLayoutEffect(() => {
    const id = shownSteps.current[player.getProgress().step]?.id;
    shownSteps.current = steps;
    const found = steps.findIndex((s) => s.id === id);
    player.update(
      {
        steps: steps.length,
        aim: (index) => {
          const target = steps[index];
          return target && route ? aim(target, route, map, view) : null;
        },
      },
      found < 0 ? player.getProgress().step : found,
    );
  }, [player, steps, route, map, view]);
  useLayoutEffect(() => {
    player.reframe();
  }, [player, route, map, view]);
  useLayoutEffect(() => {
    player.reduceMotion(reducedMotion);
  }, [player, reducedMotion]);

  // The camera is borrowed only while there is something to show on the map.
  const shown = route !== null;
  const open = useEffectEvent(() => player.open(!reducedMotion));
  const exit = useEffectEvent(() => {
    player.close(onExit);
  });
  useLayoutEffect(() => {
    if (shown) return open();
    // It was given back a moment ago, so an exit under way has nothing left to wait for.
    if (player.getProgress().closing) exit();
  }, [player, shown]);

  // Focus moves into the panel, and back to what had it. If the person has gone elsewhere
  // by then, it stays with them.
  const giveBack = useEffectEvent((opener: Element | null) => {
    const active = document.activeElement;
    if (active && active !== document.body && !panel.current?.contains(active)) return;
    const target =
      opener instanceof HTMLElement && opener !== document.body && opener.isConnected
        ? opener
        : returnFocus?.current;
    target?.focus({ preventScroll: true });
  });
  useLayoutEffect(() => {
    const opener = document.activeElement;
    heading.current?.focus({ preventScroll: true });
    return () => {
      giveBack(opener);
    };
  }, []);
  // What had the focus in the panel can go, with its evidence or with Play. The heading
  // takes it then.
  const inside = useRef(true);
  useLayoutEffect(() => {
    if (inside.current && document.activeElement === document.body) {
      heading.current?.focus({ preventScroll: true });
    }
  }, [route, reducedMotion]);

  // The list keeps up with the map, unless the person is reading in it.
  useLayoutEffect(() => {
    if (!list.current?.contains(document.activeElement)) {
      currentLeg.current?.scrollIntoView({ block: 'nearest' });
    }
  }, [at]);

  const close = () => {
    player.close(onExit);
  };
  // Escape leaves from wherever the focus is: a person who drags the map takes it out of the
  // panel. On the document, it comes after anything on the page that uses the key itself and
  // before the atlas, which listens on the window and leaves alone a key dealt with here.
  const overlayOpen = useContext(KeyboardContext)?.overlayOpen ?? false;
  const onKeyDown = useEffectEvent((event: KeyboardEvent) => {
    if (event.key !== 'Escape' || event.defaultPrevented || overlayOpen) return;
    event.preventDefault();
    close();
  });
  useEffect(() => {
    const listen = (event: KeyboardEvent) => {
      onKeyDown(event);
    };
    document.addEventListener('keydown', listen);
    return () => {
      document.removeEventListener('keydown', listen);
    };
  }, []);

  const pause = () => {
    player.pause();
  };

  return (
    <div ref={box} className="@container pointer-events-none absolute inset-0 overflow-hidden">
      {route ? (
        <JourneyMap player={player} route={route} step={step} map={map} view={view} />
      ) : null}
      <section
        ref={panel}
        aria-labelledby={headingId}
        onFocus={() => {
          inside.current = true;
        }}
        onBlur={(event) => {
          inside.current = event.currentTarget.contains(event.relatedTarget);
        }}
        className="pointer-events-auto absolute inset-x-3 bottom-3 flex h-1/2 flex-col gap-3 rounded-lg border border-line bg-surface p-3 shadow-md @3xl:top-3 @3xl:left-auto @3xl:h-auto @3xl:w-80"
      >
        <div className="flex items-start justify-between gap-2">
          <div className="flex flex-col gap-1 text-sm">
            <JourneyHeading id={headingId} ref={heading} route={route} />
          </div>
          <Button variant="ghost" onClick={close}>
            Close
          </Button>
        </div>
        {route ? (
          <>
            <p role="status" className="text-sm text-fg">
              {stepText(step, route)}
              {progress.moved ? ' You moved the map, so the journey stopped here.' : ''}
            </p>
            <div role="group" aria-label="Journey" className="flex flex-wrap items-center gap-2">
              <Button
                aria-disabled={at === 0}
                className="aria-disabled:text-fg-subtle"
                onClick={() => {
                  if (at > 0) player.choose(at - 1);
                }}
              >
                Back
              </Button>
              {reducedMotion ? null : (
                <Button
                  onClick={() => {
                    if (progress.playing) player.pause();
                    else player.play();
                  }}
                >
                  {progress.playing ? 'Pause' : at === last ? 'Play again' : 'Play'}
                </Button>
              )}
              <Button
                aria-disabled={at === last}
                className="aria-disabled:text-fg-subtle"
                onClick={() => {
                  if (at < last) player.choose(at + 1);
                }}
              >
                Next
              </Button>
            </div>
            <div
              ref={list}
              onFocus={pause}
              onPointerDown={pause}
              onWheel={pause}
              className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto"
            >
              <JourneyDetails
                suggestion={suggestion}
                route={route}
                {...('leg' in step ? { current: step.index } : {})}
                legRef={currentLeg}
                onLeg={(index) => {
                  player.choose(steps.findIndex((s) => 'leg' in s && s.index === index));
                }}
                offMap={stopsOf(route).flatMap((p) => (map.locate(p) ? [] : [p.title]))}
                onInspect={onInspect}
              />
              <JourneyChoices
                suggestion={suggestion}
                onReview={onReview}
                onDismiss={(id) => {
                  if (progress.closing) return;
                  onDismiss(id);
                  close();
                }}
              />
            </div>
          </>
        ) : null}
      </section>
    </div>
  );
}
