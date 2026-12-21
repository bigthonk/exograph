// The atlas's part of the address (design spec 2):
// /atlas?vault=<id>&folder=<path>&note=<path>&line=<line_id>&as_of=<when>&live=1
// Query strings are part of the view and are restored by Back.

import { inspectHref, type ComposeKind } from '../provenance';

export interface AtlasLocation {
  vault: string | null;
  folder: string | null;
  note: string | null;
  line: string | null;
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
    asOf: get('as_of'),
    live: params.get('live') === '1',
  };
}

/** The query string for a location, in the spec's parameter order, without empty ones. */
export function atlasSearch(location: AtlasLocation): string {
  const params = new URLSearchParams();
  if (location.vault !== null) params.set('vault', location.vault);
  if (location.folder !== null) params.set('folder', location.folder);
  if (location.note !== null) params.set('note', location.note);
  if (location.line !== null) params.set('line', location.line);
  if (location.asOf !== null) params.set('as_of', location.asOf);
  if (location.live) params.set('live', '1');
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
