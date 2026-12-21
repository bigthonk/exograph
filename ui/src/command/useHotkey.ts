import { useEffect } from 'react';

/** Calls `handler` on Cmd+K (Apple) or Ctrl+K (elsewhere), wherever focus is. */
export function useCommandHotkey(handler: () => void) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key.toLowerCase() === 'k' && (event.metaKey || event.ctrlKey) && !event.altKey) {
        event.preventDefault();
        handler();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
    };
  }, [handler]);
}
