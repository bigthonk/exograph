// The Review entry's sidebar badge (design spec 8.5): the length of the review queue,
// from GET /api/review, not `status.vault.drifted`. Nothing at zero. Read again on every
// navigation, when the inbox says it changed, and when the memory changed or may have
// (live/changes.ts): a write the live stream delivered, or the window coming back.

import { useEffect, useState } from 'react';
import { useLocation } from 'react-router';

import { useApi } from '../app/session-context';
import { useMemoryRefresh } from '../live/useMemoryRefresh';
import { REVIEW_CHANGED } from './data';

export function ReviewBadge() {
  const api = useApi();
  const { key } = useLocation();
  const [total, setTotal] = useState<number>();
  const [asked, setAsked] = useState(0);

  useEffect(() => {
    const again = () => {
      setAsked((n) => n + 1);
    };
    window.addEventListener(REVIEW_CHANGED, again);
    return () => {
      window.removeEventListener(REVIEW_CHANGED, again);
    };
  }, []);
  useMemoryRefresh(() => {
    setAsked((n) => n + 1);
  });

  useEffect(() => {
    const controller = new AbortController();
    api.get('review', { limit: 1 }, { signal: controller.signal }).then(
      (review) => {
        if (!controller.signal.aborted) setTotal(review.total);
      },
      () => {
        // The inbox shows the error; the badge keeps the last count it had.
      },
    );
    return () => {
      controller.abort();
    };
  }, [api, key, asked]);

  if (!total) return null;
  const shown = total > 999 ? '999+' : String(total);
  return (
    <span className="ms-auto min-w-5 rounded-full border border-line bg-surface-2 px-2 text-center text-xs font-medium text-fg tabular-nums">
      <span aria-hidden="true">{shown}</span>
      <span className="sr-only">, {total} to review</span>
    </span>
  );
}
