// A ComposeRequest for a line known only by where it is (a review item, an activity
// row): the note is read at `detailed` as the signed-in caller, a span at a time, until
// the line turns up, so the composer gets the note's title and checksum and the line's
// ObsLine and raw text, exactly as the inspector would hand them over.

import { ApiError, type ApiClient } from '../api/client';
import type { NoteLoc, ReadResult } from '../api/generated';
import type { ComposeKind, ComposeRequest } from '../provenance';
import { noteTitle, rawLine, textByLine } from '../provenance';

export interface LinePlace {
  vault: string;
  note: string;
  line_id: string;
}

export async function loadComposeRequest(
  api: ApiClient,
  kind: Exclude<ComposeKind, 'new'>,
  place: LinePlace,
  signal?: AbortSignal,
): Promise<ComposeRequest> {
  const options = signal ? { signal } : {};
  let first: ReadResult | undefined;
  let read: ReadResult | undefined;
  // A long note is read in pieces (spec 8.3), as far as `next` leads; a span asked for
  // twice would never end, so it ends the search instead.
  const asked = new Set<string>();
  for (;;) {
    const lines = read?.next;
    const span = JSON.stringify(lines ?? null);
    if (asked.has(span)) break;
    asked.add(span);
    read = await api.call(
      'read',
      lines
        ? { vault: place.vault, note: place.note, lines, verbosity: 'detailed' }
        : { vault: place.vault, note: place.note, verbosity: 'detailed' },
      options,
    );
    first ??= read;
    const line = read.lines?.find((l) => l.loc.line_id === place.line_id);
    if (line) {
      const loc = 'note' in first.loc ? first.loc : undefined;
      const raw = rawLine(read, line);
      return {
        kind,
        vault: loc?.vault ?? place.vault,
        note: loc?.note ?? place.note,
        title: noteTitle(textByLine(first), place.note),
        checksum: 'note' in read.loc ? read.loc.checksum : (loc?.checksum ?? ''),
        line,
        ...(raw === undefined ? {} : { raw }),
      };
    }
    if (!read.truncated || !read.next) break;
  }
  throw new ApiError(
    404,
    'not_found',
    `Line ${place.line_id} is not in ${place.note} any more, or not in a part you can read.`,
  );
}

/** The most replacements followed from an old line to the current one. */
export const MAX_REPLACED = 100;

/**
 * As `loadComposeRequest`, for the line that holds now: a replacement may itself have been
 * replaced, so the chain is followed to its end, by its latest line where it branches. A
 * line without an id cannot be followed; without a place either, it may be the latest.
 */
export async function loadCurrentRequest(
  api: ApiClient,
  kind: Exclude<ComposeKind, 'new'>,
  place: LinePlace,
  signal?: AbortSignal,
): Promise<ComposeRequest> {
  const unfollowed = (why: string) =>
    new ApiError(409, 'ambiguous', `${why} Search for the version that holds now instead.`);
  const been = new Set<string>();
  let request = await loadComposeRequest(api, kind, place, signal);
  for (let hops = 0; ; hops += 1) {
    been.add(request.line?.loc.line_id ?? '');
    const replacements = request.line?.superseded_by ?? [];
    if (replacements.length === 0) return request;
    const at = (l: NoteLoc) =>
      l.lines?.[0] ?? (l.line_id === undefined ? Number.MAX_SAFE_INTEGER : 0);
    const latest = replacements
      .filter((l) => l.line_id === undefined || !been.has(l.line_id))
      .sort((a, b) => at(a) - at(b))
      .at(-1);
    if (!latest) throw unfollowed('These lines replace each other.');
    if (hops === MAX_REPLACED) throw unfollowed('This memory was replaced too many times.');
    const { vault, note, line_id } = latest;
    if (line_id === undefined) {
      throw unfollowed('This memory was replaced by a line that has no id.');
    }
    request = await loadComposeRequest(api, kind, { vault, note, line_id }, signal);
  }
}
