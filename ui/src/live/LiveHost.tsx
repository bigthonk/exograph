// Mounts the live trace for the signed-in frame. Keys follow design spec section 6:
// `t` toggles the drawer when character keys are on and nothing is being typed.
// The host renders once GET /api/trace is in the contract.

import { useCallback, useMemo, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router';

import { readToken } from '../api/token';
import { useSession } from '../app/session-context';
import { useAtlasFiring } from '../atlas/firing';
import { TRACE_STEP_STATE, eventPlaces } from '../atlas/live/pulse';
import { useKeyboard } from '../keyboard/context';
import { useCharacterKeys } from '../keyboard/useCharacterKeys';
import { onTraceDrawerRequest } from './drawer-request';
import { liveBackendServed } from './source';
import { resetLiveState, withholdLiveState } from './state';
import { TraceDrawer } from './TraceDrawer';
import type { LiveEvent, LiveSource } from './types';
import { traceScope, useTraceAccess } from './useTraceAccess';
import { useLiveTrace } from './useLiveTrace';

/** How long a step clicked away from the atlas waits for the atlas to open. */
const PENDING_FOCUS_MS = 10_000;

interface HostProps {
  source?: LiveSource;
  onSelect?: (event: LiveEvent) => void;
}

export function LiveHost(props: HostProps) {
  const { state } = useSession();
  const scope = state.status === 'ready' ? traceScope(state.session) : undefined;
  const [mounted, setMounted] = useState(scope);
  // Commit an empty filter between viewers even when both follow the latest
  // and the replacement stream opens synchronously.
  useLayoutEffect(() => {
    if (mounted === scope) return;
    withholdLiveState(true);
    let active = true;
    queueMicrotask(() => {
      if (active) setMounted(scope);
    });
    return () => {
      active = false;
    };
  }, [mounted, scope]);
  useLayoutEffect(
    () => () => {
      resetLiveState();
      withholdLiveState(false);
    },
    [],
  );
  if (mounted !== scope || scope === undefined) return null;
  // Tear down the whole lifetime, including the stream, replay and pending Atlas focus.
  return <ScopedHost key={scope} scope={scope} {...props} />;
}

function ScopedHost({ scope, ...props }: HostProps & { scope: string | null }) {
  const { access, check, mayPublish } = useTraceAccess(scope);
  if (access === 'hidden') return null;
  if (access === 'unavailable') {
    return (
      <div
        role="alert"
        className="fixed inset-x-0 bottom-0 z-20 bg-surface p-2 text-sm text-fg md:start-60"
      >
        Trace access could not be confirmed. History cleared. Reload if access changed.{' '}
        <button type="button" className="underline" onClick={check}>
          Try again
        </button>
      </div>
    );
  }
  return (
    <ViewerTrace
      {...props}
      verifying={access === 'checking'}
      check={check}
      mayPublish={mayPublish}
    />
  );
}

function ViewerTrace({
  source,
  onSelect,
  verifying,
  check,
  mayPublish,
}: HostProps & {
  verifying: boolean;
  check: () => void;
  mayPublish: () => boolean;
}) {
  const { signOut, state } = useSession();
  // The viewer's chain tells their own calls from an agent's through the same API.
  const viewer = useMemo(() => {
    if (state.status !== 'ready') return undefined;
    const { actor, chain } = state.session.caller;
    return chain.length > 0 ? chain : [actor];
  }, [state]);
  const { overlayOpen } = useKeyboard();
  const { pathname } = useLocation();
  const served = source !== undefined || liveBackendServed();
  const trace = useLiveTrace(served ? source : undefined, viewer, mayPublish);
  const [open, setOpen] = useState(false);
  const changeOpen = useCallback(
    (next: boolean) => {
      if (next && !open) check();
      setOpen(next);
    },
    [check, open],
  );
  const onAtlas = pathname === '/atlas' || pathname.startsWith('/atlas/');
  // The palette's "Open trace drawer" (spec 5): opens it, or moves focus into it when it
  // is already open.
  const [focusRequest, setFocusRequest] = useState(0);
  useEffect(() => {
    if (!served) return;
    return onTraceDrawerRequest(() => {
      changeOpen(true);
      setFocusRequest((n) => n + 1);
    });
  }, [served, changeOpen]);

  // Like every atlas key, t needs focus in the atlas tree or toolbar (spec 6), or in
  // the drawer it opened, so that the same key closes it again.
  useCharacterKeys(
    served && onAtlas
      ? {
          t: () => {
            const active = document.activeElement;
            if (
              active instanceof Element &&
              active.closest('[data-atlas-keys], [data-trace-drawer]')
            ) {
              changeOpen(!open);
            }
          },
        }
      : {},
  );

  // The drawer is docked, not modal: it registers no overlay, so the frame's and the
  // view's keys keep working while it is open (spec 8.6: the atlas stays usable).
  // Escape closes the topmost overlay first (spec 6). An open dialog is above the
  // drawer and keeps Escape; otherwise the drawer takes it, in the capture phase, and
  // stops it there, so no view's own Escape (a window listener or a React onKeyDown)
  // also clears its selection with the same key.
  useEffect(() => {
    if (!open || overlayOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      event.preventDefault();
      event.stopPropagation();
      setOpen(false);
    };
    window.addEventListener('keydown', onKey, true);
    return () => {
      window.removeEventListener('keydown', onKey, true);
    };
  }, [open, overlayOpen]);

  useEffect(() => {
    if (trace.status !== 'denied') return;
    // A stream that still holds an older token must not sign out a newer one.
    if (trace.deniedToken !== null && trace.deniedToken !== readToken()) return;
    signOut('rejected');
  }, [trace.status, trace.deniedToken, signOut]);

  // Clicking a step focuses its places on the atlas (spec 8.6). Away from the atlas, the
  // step opens it first, and the places are focused once the atlas is listening.
  const navigate = useNavigate();
  const { focus, isListening } = useAtlasFiring();
  const pending = useRef<LiveEvent | null>(null);
  const reachedAtlas = useRef(false);
  const [pendingAt, setPendingAt] = useState(0);
  const select = useCallback(
    (event: LiveEvent) => {
      if (!mayPublish()) return;
      onSelect?.(event);
      const places = eventPlaces(event);
      if (places.length === 0) return;
      if (onAtlas && isListening()) {
        focus(places);
        return;
      }
      pending.current = event;
      reachedAtlas.current = onAtlas;
      setPendingAt(performance.now());
      if (!onAtlas) void navigate('/atlas', { state: TRACE_STEP_STATE });
    },
    [onSelect, onAtlas, isListening, focus, navigate, mayPublish],
  );
  const { events, stopReplay } = trace;
  useLayoutEffect(() => {
    // A successful check can resume the click, but never for an evicted or
    // replaced step, even if its sequence number was reused.
    if (pending.current && !events.includes(pending.current)) pending.current = null;
    if (verifying) stopReplay();
  }, [verifying, events, stopReplay]);

  useEffect(() => {
    if (pendingAt === 0) return;
    if (!onAtlas) {
      // Leaving the atlas before it listened drops the step, so a later visit does not
      // focus it. The render before the navigation lands is not a leave.
      if (reachedAtlas.current) pending.current = null;
      return;
    }
    reachedAtlas.current = true;
    let frame = 0;
    const attempt = () => {
      const step = pending.current;
      if (!step) return;
      // The atlas loads lazily; give up after a while rather than focus much later.
      if (performance.now() - pendingAt > PENDING_FOCUS_MS) {
        pending.current = null;
        return;
      }
      if (mayPublish() && isListening()) {
        pending.current = null;
        focus(eventPlaces(step));
        return;
      }
      frame = requestAnimationFrame(attempt);
    };
    attempt();
    return () => {
      cancelAnimationFrame(frame);
    };
  }, [onAtlas, pendingAt, isListening, focus, mayPublish]);

  if (!served) return null;

  return (
    <TraceDrawer
      trace={trace}
      open={open}
      onOpenChange={changeOpen}
      verifying={verifying}
      check={check}
      onSelect={select}
      focusRequest={focusRequest}
    />
  );
}
