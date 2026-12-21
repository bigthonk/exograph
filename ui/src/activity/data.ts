// Agent Activity's data (design spec 8.5, 16): `GET /api/activity`, the AI writes of the
// catalog's write table in the vaults the caller reads, newest first, a page at a time.
// Search cannot make this list (it orders by score and filters by a line's own date),
// so the view reads this route only.
//
// The route's types are spec 16's until the route is in docs/contract/api-v1.json; the
// view reads them through `ActivitySourceContext`, so the fetcher is one function.

import { createContext, useContext, useMemo } from 'react';

import { ApiError, type ApiClient, type CallOptions } from '../api/client';
import { ROUTES, type Author } from '../api/generated';
import { useApi } from '../app/session-context';
import type { FetchPage } from '../components/usePagedList';
import { PROVENANCES } from '../provenance';

export type ActivityProvenance = 'stated' | 'inferred' | 'hunch';

/** GET /api/activity parameters (spec 16). */
export interface ActivityQuery {
  cursor?: string;
  limit?: number;
  agent?: string;
  vault?: string;
  provenance?: ActivityProvenance;
  since?: string;
  until?: string;
}

/** One write: one `note_append` an agent made, and the lines it wrote. */
export interface ActivityWrite {
  t: string;
  write_id: string;
  author: Author;
  vault: string;
  note: string;
  lines: Array<{
    line_id: string;
    category: string;
    provenance: string | null;
    text: string;
    cut?: true;
  }>;
  cut?: true;
}

/** GET /api/activity (spec 16). */
export interface Activity {
  writes: ActivityWrite[];
  more: boolean;
  cursor?: string;
  cut?: true;
}

/** The filters of the view, as the URL holds them. */
export interface ActivityFilters {
  agent?: string;
  vault?: string;
  provenance?: ActivityProvenance;
  since?: string;
  until?: string;
}

const DAY = /^\d{4}-\d{2}-\d{2}$/;

/** The filters in the URL, keeping only values the route accepts. */
export function filtersFrom(params: URLSearchParams, vaults: readonly string[]): ActivityFilters {
  const filters: ActivityFilters = {};
  const agent = params.get('agent')?.trim();
  if (agent) filters.agent = agent;
  const vault = params.get('vault');
  if (vault && vaults.includes(vault)) filters.vault = vault;
  const prov = params.get('prov');
  if (prov && (PROVENANCES as readonly string[]).includes(prov)) {
    filters.provenance = prov as ActivityProvenance;
  }
  const since = params.get('since');
  if (since && DAY.test(since)) filters.since = since;
  const until = params.get('until');
  if (until && DAY.test(until)) filters.until = until;
  return filters;
}

/** Writes to a page. */
export const PAGE = 50;

type GetActivity = (
  route: 'activity',
  query: ActivityQuery,
  options?: CallOptions,
) => Promise<Activity>;

/** The page fetcher over the typed client's read routes. */
export function activityPages(api: ApiClient): FetchPage<ActivityFilters, ActivityWrite> {
  return async (filters, page, signal) => {
    if (!('activity' in ROUTES)) {
      throw new ApiError(
        404,
        'not_found',
        'This server does not list agent writes yet: GET /api/activity is not in its API.',
      );
    }
    const query: ActivityQuery = { ...filters, limit: page.limit ?? PAGE };
    if (page.cursor) query.cursor = page.cursor;
    const get = api.get.bind(api) as unknown as GetActivity;
    const activity = await get('activity', query, { signal });
    return {
      items: activity.writes,
      more: activity.more,
      cursor: activity.cursor,
      cut: activity.cut === true || activity.writes.some((w) => w.cut),
    };
  };
}

/** Lets tests give the view other answers. */
export const ActivitySourceContext = createContext<FetchPage<
  ActivityFilters,
  ActivityWrite
> | null>(null);

export function useActivitySource(): FetchPage<ActivityFilters, ActivityWrite> {
  const given = useContext(ActivitySourceContext);
  const api = useApi();
  return useMemo(() => given ?? activityPages(api), [given, api]);
}
