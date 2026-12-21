// A ComposeRequest for a line known only by where it is (a review item, an activity
// row): the note is read at `detailed` as the signed-in caller, a span at a time, until
// the line turns up, so the composer gets the note's title and checksum and the line's
// ObsLine and raw text, exactly as the inspector would hand them over.

import { ApiError, type ApiClient } from '../api/client';
import type { ReadResult } from '../api/generated';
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
