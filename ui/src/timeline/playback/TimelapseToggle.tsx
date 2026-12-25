// The scrubber's button for the timelapse, and the sheet it opens.

import { Suspense, lazy, useEffect, useRef } from 'react';

import { Button } from '../../components/Button';
import type { TimelapseProps } from './Timelapse';
import type { TimelapseSwitch } from './useTimelapse';

const Timelapse = lazy(() => import('./Timelapse').then((m) => ({ default: m.Timelapse })));

export function TimelapseToggle({ timelapse: { open, start } }: { timelapse: TimelapseSwitch }) {
  const button = useRef<HTMLButtonElement>(null);
  // The sheet closed and took the focus with it: it goes back to what opened the sheet.
  const was = useRef(open);
  useEffect(() => {
    const lost = document.activeElement === null || document.activeElement === document.body;
    if (was.current && !open && lost) button.current?.focus();
    was.current = open;
  }, [open]);
  return (
    <Button ref={button} className="h-8" aria-expanded={open} onClick={start}>
      Timelapse
    </Button>
  );
}

export function TimelapseSheet(props: TimelapseProps) {
  return (
    <Suspense
      fallback={
        <div className="absolute inset-x-0 bottom-0 z-30 flex items-center justify-between border-t border-line bg-surface-2 p-4 text-md text-fg-muted">
          <p role="status">Opening the timelapse…</p>
          <Button className="h-8 text-sm" onClick={props.onClose}>
            Cancel
          </Button>
        </div>
      }
    >
      <Timelapse {...props} />
    </Suspense>
  );
}
