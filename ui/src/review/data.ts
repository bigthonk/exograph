// The Review Inbox's data (design spec 8.5, 16): `GET /api/review`, filtered on the
// server to the vaults the caller reads, a page at a time; and the size of each of the
// three queues, for the filter strip.

import { useCallback, useEffect, useRef, useState } from 'react';

import type { ApiClient } from '../api/client';
import type { Review, ReviewItem, ReviewKind, ReviewQuery } from '../api/generated';
import type { FetchPage } from '../components/usePagedList';
import { quietFailure } from '../live/changes';

export const REVIEW_KINDS: readonly ReviewKind[] = ['defect', 'drift', 'inference'];

export function isReviewKind(value: string | null): value is ReviewKind {
  return value !== null && (REVIEW_KINDS as readonly string[]).includes(value);
}

/** Items to a page. */
export const PAGE = 50;

/** The filter's words: plural, for the strip; singular, for an item's badge. */
export const KIND_WORDS: Record<ReviewKind, { many: string; one: string }> = {
  defect: { many: 'Defects', one: 'Defect' },
  drift: { many: 'Drifted', one: 'Drift' },
  inference: { many: 'Unreviewed inferences', one: 'Unreviewed inference' },
};

/** One item, wherever it is shown: a line can be in more than one queue. */
export function itemKey(item: Pick<ReviewItem, 'kind' | 'vault' | 'note' | 'line_id'>): string {
  return `${item.kind}\n${item.vault}\n${item.note}\n${item.line_id}`;
}

/** A page fetcher over the typed client. */
export function reviewPages(api: ApiClient): FetchPage<{ kind?: ReviewKind }, ReviewItem> {
  return async (query, page, signal) => {
    const q: ReviewQuery = { limit: page.limit ?? PAGE };
    if (query.kind) q.kind = query.kind;
    if (page.cursor) q.cursor = page.cursor;
    const review: Review = await api.get('review', q, { signal });
    return {
      items: review.items,
      more: review.more,
      cursor: review.cursor,
      total: review.total,
      cut: review.cut === true || review.items.some((i) => i.cut),
    };
  };
}

/** The window event the inbox fires when a write may have changed the queue. */
export const REVIEW_CHANGED = 'exograph:review-changed';

export type Counts = Partial<Record<ReviewKind, number>>;

/**
 * How many items each queue holds; `refresh` asks again. `refreshQuietly` is the same
 * for a memory that changed under the page (live/changes.ts), and leaves counts that
 * are on their way to finish instead of starting them over.
 */
export function useReviewCounts(api: ApiClient): {
  counts: Counts;
  refresh: () => void;
  refreshQuietly: () => void;
} {
  const [counts, setCounts] = useState<Counts>({});
  const [generation, setGeneration] = useState(0);
  const onTheirWay = useRef(0);
  useEffect(() => {
    const controller = new AbortController();
    onTheirWay.current = REVIEW_KINDS.length;
    const over = () => {
      if (!controller.signal.aborted) onTheirWay.current -= 1;
    };
    for (const kind of REVIEW_KINDS) {
      api.get('review', { kind, limit: 1 }, { signal: controller.signal }).then(
        (review) => {
          over();
          if (!controller.signal.aborted) setCounts((c) => ({ ...c, [kind]: review.total }));
        },
        (error: unknown) => {
          // The list itself shows the error; the strip only leaves the count out.
          over();
          if (!controller.signal.aborted) quietFailure(error);
        },
      );
    }
    return () => {
      onTheirWay.current = 0;
      controller.abort();
    };
  }, [api, generation]);
  const refresh = useCallback(() => {
    setGeneration((g) => g + 1);
  }, []);
  const refreshQuietly = useCallback(() => {
    if (onTheirWay.current === 0) setGeneration((g) => g + 1);
  }, []);
  return { counts, refresh, refreshQuietly };
}
