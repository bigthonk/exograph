// Mounts the live trace for the signed-in frame. Keys follow design spec section 6:
// `t` toggles the drawer when character keys are on and nothing is being typed.
// The host renders once GET /api/trace is in the contract.

import { useCallback, useEffect, useState } from 'react';
import { useLocation } from 'react-router';

import { readToken } from '../api/token';
import { useSession } from '../app/session-context';
import { useKeyboard } from '../keyboard/context';
import { useCharacterKeys } from '../keyboard/useCharacterKeys';
import { liveBackendServed } from './source';
import { TraceDrawer } from './TraceDrawer';
import type { LiveEvent, LiveSource } from './types';
import { useLiveTrace } from './useLiveTrace';

export function LiveHost({
  source,
  onSelect,
}: {
  source?: LiveSource;
  onSelect?: (event: LiveEvent) => void;
}) {
  const { signOut } = useSession();
  const { overlayOpen } = useKeyboard();
  const { pathname } = useLocation();
  const served = source !== undefined || liveBackendServed();
  const trace = useLiveTrace(served ? source : undefined);
  const [open, setOpen] = useState(false);
  const toggle = useCallback(() => {
    setOpen((value) => !value);
  }, []);
  const onAtlas = pathname === '/atlas' || pathname.startsWith('/atlas/');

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
              toggle();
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
    signOut();
  }, [trace.status, trace.deniedToken, signOut]);

  const select = useCallback(
    (event: LiveEvent) => {
      onSelect?.(event);
    },
    [onSelect],
  );

  if (!served) return null;

  return <TraceDrawer trace={trace} open={open} onOpenChange={setOpen} onSelect={select} />;
}
