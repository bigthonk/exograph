// The lineage of the selected line below 1100px: a 400px drawer over the page from the
// right, modal (design spec 4, 11). It takes the focus, keeps Tab inside, closes on
// Escape, its Close button or a click outside, and gives the focus back to its opener.
// It sits at the end of <body>, outside the app, and the whole app behind it (frame,
// heading and view) is inert while it is open: neither reached nor read.

import {
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
  type RefObject,
} from 'react';
import { createPortal } from 'react-dom';

import { Button } from '../components/Button';
import { useOverlay } from '../keyboard/useOverlay';

const FOCUSABLE =
  'a[href], summary, button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export function LineageDrawer({
  onClose,
  returnFocus,
  children,
}: {
  onClose: () => void;
  /** What gets the focus back on close: the line list, or the button that opened it. */
  returnFocus: RefObject<HTMLElement | null>;
  children: ReactNode;
}) {
  const panel = useRef<HTMLDivElement>(null);
  // The frame's keys (g chords, /, ?) go quiet behind it, as the view's own do.
  useOverlay(true);
  const [host] = useState(() => document.createElement('div'));

  // First in, last out: the app turns inert before the panel takes the focus, and comes
  // back before the focus goes back to it.
  useEffect(() => {
    document.body.append(host);
    const behind = [...document.body.children].filter(
      (el) => el !== host && !el.hasAttribute('inert'),
    );
    for (const el of behind) el.setAttribute('inert', '');
    return () => {
      for (const el of behind) el.removeAttribute('inert');
      host.remove();
    };
  }, [host]);

  useEffect(() => {
    const back = returnFocus.current;
    panel.current?.focus();
    return () => {
      if (back?.isConnected) back.focus();
    };
  }, [returnFocus]);

  const keyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      onClose();
      return;
    }
    if (event.key !== 'Tab' || !panel.current) return;
    const stops = [...panel.current.querySelectorAll<HTMLElement>(FOCUSABLE)];
    const first = stops[0];
    const last = stops[stops.length - 1];
    if (!first || !last) {
      event.preventDefault();
    } else if (
      event.shiftKey &&
      (document.activeElement === first || document.activeElement === panel.current)
    ) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  };

  return createPortal(
    <div className="fixed inset-0 z-20">
      <div
        className="absolute inset-0 bg-overlay motion-safe:animate-fade-in"
        onClick={onClose}
        aria-hidden="true"
      />
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-label="Why this line"
        tabIndex={-1}
        onKeyDown={keyDown}
        className="absolute inset-y-0 right-0 flex w-[400px] max-w-full flex-col overflow-y-auto border-l border-line bg-surface p-4 shadow-lg"
      >
        <div className="mb-2 flex justify-end">
          <Button variant="ghost" className="h-8" onClick={onClose}>
            Close
          </Button>
        </div>
        {children}
      </div>
    </div>,
    host,
  );
}
