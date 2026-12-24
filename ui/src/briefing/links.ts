// The ways on from an item of the briefing. Each address carries the vault, the note and
// the line, so the view it opens shows that line without a search.

import { NO_CODE } from '../atlas/code/place';
import { atlasSearch } from '../atlas/url';
import { inspectHref } from '../provenance';
import type { Item } from './digest';
import { topFolder } from './scope';

/** Where the Atlas shows a line: its vault, its top folder, its note. */
export function atlasHref(item: Pick<Item, 'vault' | 'note' | 'line'>): string {
  return `/atlas${atlasSearch({
    vault: item.vault,
    folder: topFolder(item.note) || null,
    note: item.note,
    line: item.line,
    decision: null,
    compare: null,
    source: null,
    asOf: null,
    live: false,
    ...NO_CODE,
  })}`;
}

/** Where the Inspector shows a line, with what it cites and what replaced it. */
export function evidenceHref(item: Pick<Item, 'vault' | 'note' | 'line'>): string {
  return inspectHref({ vault: item.vault, note: item.note, line: item.line });
}
