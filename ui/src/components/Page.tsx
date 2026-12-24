import { useEffect, useRef, type ReactNode } from 'react';

/** Whether a view has been shown yet: the first one, on load, does not take focus. */
let shownBefore = false;

/**
 * Whether a key has been pressed since the page loaded. Until then nobody has moved focus
 * by keyboard, but a browser takes focus set by a script for that when no control had it
 * before, and would draw the ring on a heading.
 */
let keyPressed = false;
window.addEventListener(
  'keydown',
  () => {
    keyPressed = true;
  },
  { capture: true, once: true },
);

/**
 * Whether a modal dialog is open (the palette, the keyboard map, a composer), or focus
 * is in a dialog. The docked trace drawer is not one: a route change moves focus out
 * of it to the new view's h1, as for any other control (section 7).
 */
function overlayHoldsFocus(): boolean {
  if (document.querySelector('[aria-modal="true"]')) return true;
  const active = document.activeElement;
  return active instanceof Element && active.closest('[role="dialog"]') !== null;
}

/**
 * A view's frame: its one h1 (the sidebar title, and the document's), a line under it,
 * and its content, in a column of at most 1120px padded 24px, 16px below 768px (design
 * spec, section 4). After a route change the h1 takes focus (section 7).
 */
export function Page({
  title,
  description,
  actions,
  children,
  wide = false,
}: {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  /** Use the whole width, as the inspector does. */
  wide?: boolean;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    document.title = `${title} · Exograph`;
  }, [title]);
  useEffect(() => {
    // A view can finish loading after a dialog or overlay has opened, for example a
    // lazy atlas under Cmd+K. The heading must not take focus back from it.
    if (shownBefore && !overlayHoldsFocus()) {
      heading.current?.focus(keyPressed ? undefined : { focusVisible: false });
    }
    shownBefore = true;
  }, []);
  return (
    <div className={`mx-auto w-full p-4 md:p-6 ${wide ? '' : 'max-w-[1120px]'}`}>
      <header className="mb-6 flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0">
          <h1 ref={heading} tabIndex={-1} className="text-xl text-fg">
            {title}
          </h1>
          {description ? <p className="mt-1 text-md text-fg-muted">{description}</p> : null}
        </div>
        {actions ? <div className="flex items-center gap-2">{actions}</div> : null}
      </header>
      {children}
    </div>
  );
}
