// The atlas's part of the address (design spec 2):
// /atlas?vault=<id>&folder=<path>&note=<path>&line=<line_id>&compare=<pair>&source=<path>&as_of=<when>&live=1
// and, for the code of a repository, &repo=<id>&path=<path>&symbol=<name>&at=<line>
// (code/place.ts), which covers the map and leaves the selection under it as it is.
// Query strings are part of the view and are restored by Back. `compare` and `source`
// belong to the scrubber's comparison (src/timeline), and `decision` to the selection
// contract (design/second-mind/SELECTION.md): the atlas only keeps them.

import { inspectHref, type ComposeKind } from '../provenance';
import { readCodeParams, writeCodeParams, type CodeParams } from './code/place';

export interface AtlasLocation extends CodeParams {
  vault: string | null;
  folder: string | null;
  note: string | null;
  line: string | null;
  /**
   * The selection contract's `decision`: the id of the first line of the decision in
   * view. The atlas does not read it; it keeps it while the note and the line stay, so
   * that a change of day does not lose it for the comparison.
   */
  decision: string | null;
  /**
   * The comparison open in the scrubber: `open`, or `<before line id>..<after line id>`,
   * with `@<note>` after it when the replacement is in another note, or one line id for
   * the line in view.
   */
  compare: string | null;
  /** The source open in the comparison, as `read` names it in the note's vault. */
  source: string | null;
  asOf: string | null;
  live: boolean;
}

export function readAtlasLocation(params: URLSearchParams): AtlasLocation {
  const get = (name: string) => {
    const value = params.get(name);
    return value === null || value === '' ? null : value;
  };
  return {
    vault: get('vault'),
    folder: get('folder'),
    note: get('note'),
    line: get('line'),
    decision: get('decision'),
    compare: get('compare'),
    source: get('source'),
    asOf: get('as_of'),
    live: params.get('live') === '1',
    ...readCodeParams(params),
  };
}

/** The query string for a location, in the spec's parameter order, without empty ones. */
export function atlasSearch(location: AtlasLocation): string {
  const params = new URLSearchParams();
  if (location.vault !== null) params.set('vault', location.vault);
  if (location.folder !== null) params.set('folder', location.folder);
  if (location.note !== null) params.set('note', location.note);
  if (location.line !== null) params.set('line', location.line);
  if (location.decision !== null) params.set('decision', location.decision);
  if (location.compare !== null) params.set('compare', location.compare);
  if (location.source !== null) params.set('source', location.source);
  if (location.asOf !== null) params.set('as_of', location.asOf);
  if (location.live) params.set('live', '1');
  writeCodeParams(params, location);
  const text = params.toString();
  return text ? `?${text}` : '';
}

/**
 * The Inspector's address for a note (the shared `inspectHref`: vault always, and the
 * date the atlas shows), with `compose` naming the composer to open for it.
 */
export function inspectorHref(
  vault: string,
  note: string,
  asOf: string | null,
  compose?: ComposeKind,
): string {
  const href = inspectHref({ vault, note, as_of: asOf ?? undefined });
  return compose ? `${href}&compose=${compose}` : href;
}
