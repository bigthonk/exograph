// Mounts the live trace for the signed-in frame. Keys follow design spec section 6:
// `t` toggles the drawer when character keys are on and nothing is being typed.
// The host renders once GET /api/trace is in the contract.

import { useCallback, useEffect, useState } from 'react';
import { useLocation } from 'react-router';

import { readToken } from '../api/token';
import { useSession } from '../app/session-context';
import { useKeyboard } from '../keyboard/context';
import { isCharacterKey } from '../keyboard/keys';
import { useCharacterKeys } from '../keyboard/useCharacterKeys';
import { useOverlay } from '../keyboard/useOverlay';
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
  const { characterKeys } = useKeyboard();
  const { pathname } = useLocation();
  const served = source !== undefined || liveBackendServed();
  const trace = useLiveTrace(served ? source : undefined);
  const [open, setOpen] = useState(false);
  useOverlay(open);
  const toggle = useCallback(() => {
    setOpen((value) => !value);
  }, []);
  const onAtlas = pathname === '/atlas' || pathname.startsWith('/atlas/');

  useCharacterKeys(
    served && onAtlas
      ? {
          t: () => {
            toggle();
          },
        }
      : {},
  );

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented) return;
      if (event.key === 'Escape') {
        event.preventDefault();
        setOpen(false);
        return;
      }
      // useOverlay quiets the frame's character keys, including the t that opened
      // the drawer. The spec still toggles the drawer with t on the atlas.
      if (event.key === 't' && characterKeys && onAtlas && isCharacterKey(event)) {
        event.preventDefault();
        setOpen(false);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
    };
  }, [open, characterKeys, onAtlas]);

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
