// A modal dialog: the one way the UI shows something over the frame (the command
// palette, the keyboard map, and the dialogs views add). It moves focus in, keeps Tab
// inside, closes on Escape or a click outside, and gives focus back to whatever had it
// (design spec, section 7). The frame behind it is made inert by Shell.

import {
  useEffect,
  useId,
  useRef,
  type KeyboardEvent,
  type ReactNode,
  type RefObject,
} from 'react';

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export function Dialog({
  title,
  hideTitle = false,
  onClose,
  initialFocus,
  returnFocus,
  onKeyDown,
  width = 'max-w-[560px]',
  children,
}: {
  /** Its accessible name, shown as its heading unless `hideTitle`. */
  title: string;
  hideTitle?: boolean;
  onClose: () => void;
  /** What gets focus on open; else the first control in it. */
  initialFocus?: RefObject<HTMLElement | null>;
  /**
   * What gets focus back on close. Pass it when the page behind turns inert as the
   * dialog opens: a browser blurs a focused element that becomes inert, so by the time
   * the dialog mounts, the control that opened it no longer has focus.
   */
  returnFocus?: RefObject<Element | null>;
  /** Keys the content handles first; call preventDefault to keep them from the dialog. */
  onKeyDown?: (event: KeyboardEvent<HTMLDivElement>) => void;
  width?: string;
  children: ReactNode;
}) {
  const panel = useRef<HTMLDivElement>(null);
  const titleId = useId();

  useEffect(() => {
    const opener = returnFocus?.current ?? document.activeElement;
    const first = initialFocus?.current ?? panel.current?.querySelector<HTMLElement>(FOCUSABLE);
    (first ?? panel.current)?.focus();
    return () => {
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus();
    };
  }, [initialFocus, returnFocus]);

  const keyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    onKeyDown?.(event);
    if (event.defaultPrevented) return;
    if (event.key === 'Escape') {
      event.preventDefault();
      onClose();
    } else if (event.key === 'Tab' && panel.current) {
      const stops = [...panel.current.querySelectorAll<HTMLElement>(FOCUSABLE)];
      const first = stops[0];
      const last = stops[stops.length - 1];
      if (!first || !last) {
        event.preventDefault();
      } else if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
  };

  return (
    <div className="fixed inset-0 z-40 flex items-start justify-center px-4 pt-[12vh]">
      <div
        className="absolute inset-0 bg-overlay motion-safe:animate-fade-in"
        onClick={onClose}
        aria-hidden="true"
      />
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        onKeyDown={keyDown}
        className={`relative flex max-h-[76vh] w-full ${width} flex-col overflow-x-hidden overflow-y-auto rounded-xl border border-line bg-surface shadow-lg motion-safe:animate-pop-in`}
      >
        <h2 id={titleId} className={hideTitle ? 'sr-only' : 'shrink-0 px-6 pt-6 text-lg text-fg'}>
          {title}
        </h2>
        {children}
      </div>
    </div>
  );
}
