// One vault's notes and links on one day, or now: GET /api/graph with all its pages.

import type { ApiClient } from '../../api/client';
import type { Graph, GraphEdge, GraphNote, GraphQuery } from '../../api/generated';
import type { Requests } from './requests';
import type { Gap } from './types';

/** What the reader asks: the typed client, or a stand-in with its two calls. */
export type HistorySource = Pick<ApiClient, 'get' | 'call'>;

/** One vault of a scope. */
export interface Part {
  vault: string;
  folder: string | null;
}

export interface Listing {
  notes: GraphNote[];
  edges: GraphEdge[];
  /** Days a line of the scope starts or stops applying (on a day: of the lines that apply). */
  ticks: readonly string[];
  /** Notes in the scope, listed or not. */
  total: number;
  pages: number;
  /** Why it is not the whole answer; empty when it is. */
  gaps: Gap[];
}

/** A listing, or the reason there is none at all. */
export type Listed = Listing | { none: Gap };

export function isListing(listed: Listed | undefined): listed is Listing {
  return listed !== undefined && !('none' in listed);
}

/** Lists at most `maxNotes` notes of `part`, as they are on `day`, or now. */
export async function listPart(
  source: HistorySource,
  requests: Requests,
  part: Part,
  day: string | null,
  maxNotes: number,
): Promise<Listed> {
  const first = await listOnce(source, requests, part, day, maxNotes);
  // The vault changed between two pages: the pages read do not belong together.
  return first ?? (await listOnce(source, requests, part, day, maxNotes)) ?? { none: 'changed' };
}

/** Null when the server let the cursor expire. */
async function listOnce(
  source: HistorySource,
  requests: Requests,
  part: Part,
  day: string | null,
  maxNotes: number,
): Promise<Listed | null> {
  let listing: Listing | undefined;
  let cursor: string | undefined;
  for (;;) {
    const query: GraphQuery = { vault: part.vault };
    if (part.folder !== null) query.folder = part.folder;
    if (day !== null) query.as_of = day;
    if (cursor !== undefined) query.cursor = cursor;
    const answer = await requests.ask((options) => source.get('graph', query, options));
    if (!answer.ok) {
      if (answer.error?.code === 'cursor_expired') return null;
      // A vault that is not there and one the viewer may not read are worded alike. What
      // was read of it before goes too.
      if (answer.error?.code === 'not_found') return { none: 'access' };
      if (!listing) return { none: answer.gap };
      add(listing.gaps, answer.gap);
      return listing;
    }
    const page: Graph = answer.value;
    const vault = page.vaults.find((v) => v.id === part.vault);
    // An answer for another day is not this day's, whatever it holds.
    if (!vault || (day !== null && page.resolved?.date !== day)) return { none: 'failed' };
    listing ??= {
      notes: [],
      edges: [],
      ticks: page.ticks,
      total: vault.notes,
      pages: 0,
      gaps: [],
    };
    for (const folder of vault.folders ?? []) listing.notes.push(...folder.notes);
    listing.edges.push(...page.edges);
    listing.pages += 1;
    if (page.cut || vault.cut) add(listing.gaps, 'cut');
    if (listing.notes.length > maxNotes) {
      listing.notes.length = maxNotes;
      add(listing.gaps, 'pages');
      return listing;
    }
    if (!page.more || page.cursor === undefined) {
      if (page.more) add(listing.gaps, 'failed');
      return listing;
    }
    if (listing.notes.length >= maxNotes) {
      add(listing.gaps, 'pages');
      return listing;
    }
    cursor = page.cursor;
  }
}

/** Whether every note was listed: links or dates may still be `cut`. */
export function listsAll(listing: Listing): boolean {
  return listing.gaps.every((gap) => gap === 'cut');
}

export function add(gaps: Gap[], ...more: readonly Gap[]) {
  for (const gap of more) if (!gaps.includes(gap)) gaps.push(gap);
}
