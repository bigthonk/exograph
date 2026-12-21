// Mounts the live trace for the signed-in frame. Keys follow design spec section 6:
// `t` toggles the drawer when character keys are on and nothing is being typed.

import { useCallback, useEffect, useState } from 'react';
import { useLocation } from 'react-router';

import { useSession } from '../app/session-context';
import { useCharacterKeys } from '../keyboard/useCharacterKeys';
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
  const { pathname } = useLocation();
  const trace = useLiveTrace(source);
  const [open, setOpen] = useState(false);
  const toggle = useCallback(() => {
    setOpen((value) => !value);
  }, []);
  const onAtlas = pathname === '/atlas' || pathname.startsWith('/atlas/');

  useCharacterKeys(
    onAtlas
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
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      event.preventDefault();
      setOpen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
    };
  }, [open]);

  useEffect(() => {
    if (trace.status === 'denied') signOut();
  }, [trace.status, signOut]);

  const select = useCallback(
    (event: LiveEvent) => {
      onSelect?.(event);
    },
    [onSelect],
  );

  return <TraceDrawer trace={trace} open={open} onOpenChange={setOpen} onSelect={select} />;
}
