import { useEffect, useRef } from 'react';

/**
 * Says that a listing began again because the index changed under it (design spec 9). It
 * takes the focus when the restart took away what had it.
 */
export function Restarted() {
  const notice = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    if (document.activeElement === document.body) notice.current?.focus();
  }, []);
  return (
    <p ref={notice} tabIndex={-1} role="status" className="rounded-sm text-sm text-fg-muted">
      The index changed. The listing restarted from the first page.
    </p>
  );
}
