// Frames by date of effect: the server lists the vault as of each day (GET /api/graph with
// `as_of`), and this reads the answers without adding to them.
//
// Two things in such an answer are not of its day. A relation is there as soon as both of
// its notes have a line that applies, whatever the date of the line that makes it; and a
// link that no observation line carries is there on every day. The first are told by their
// kind, the second by listing a day before the first date of the scope: whatever that
// answer holds, no date put there. Both go to `undatedEdges`.

import { noteKey } from '../../atlas/layout';
import { edgeId, noneOf, type Link, type PartFrame } from './frame';
import { add, isListing, listsAll, type Listed, type Listing, type Part } from './listing';
import type { Absence, Gap, HistoryNode } from './types';

/** The links of a listing that no date put there; null when that is not known. */
export function undatedOf(before: Listed | undefined): ReadonlySet<string> | null {
  if (!isListing(before) || before.gaps.length > 0) return null;
  return new Set(before.edges.map(edgeId));
}

/**
 * `part` on `day`. `now` is its listing at the start of the load, `then` its listing as of
 * the day, `undated` the links no date put there.
 */
export function effectiveFrame(
  part: Part,
  day: string,
  now: Listing,
  then: Listed | undefined,
  undated: ReadonlySet<string> | null,
): PartFrame {
  if (!isListing(then)) return noneOf(part, then?.none ?? 'budget', now.total, 'effective');
  const listed = new Map(then.notes.map((note) => [note.path, note]));
  const gaps: Gap[] = [];
  add(gaps, ...now.gaps, ...then.gaps);
  // Why a note that this listing leaves out is not in it.
  const left: Absence = listsAll(then)
    ? 'removed'
    : (then.gaps.find((g) => g !== 'cut') ?? 'pages');
  const nodes: HistoryNode[] = [];
  const absent = new Map<string, Absence>();
  for (const note of now.notes) {
    const id = noteKey(note.vault, note.path);
    const at = listed.get(note.path);
    listed.delete(note.path);
    if (!at) absent.set(id, left);
    // Another version of the note than the other frames show.
    else if (at.lines !== note.lines) absent.set(id, 'changed');
    else if (at.valid_lines === 0) absent.set(id, 'no-evidence');
    else {
      const { vault, path, title, prov, kinds, categories, valid_lines: lines } = at;
      const counts = { lines, applies: lines, unclear: 0, applyingIds: null, stamps: null };
      nodes.push({ id, vault, path, title, prov, kinds, categories, ...counts });
    }
  }
  const reasons = [...absent.values()];
  // Notes that were not there at the start of the load are in no frame of it.
  const arrived = listsAll(now) ? [...listed.values()] : [];
  for (const note of arrived) absent.set(noteKey(note.vault, note.path), 'changed');
  if (arrived.length > 0 || reasons.some((why) => why === 'removed' || why === 'changed')) {
    add(gaps, 'changed');
  }
  const links = then.edges.map((edge): Link => {
    const dated = edge.kind !== 'relation' && undated !== null && !undated.has(edgeId(edge));
    return { edge, dated };
  });
  const known: readonly Absence[] = ['no-evidence', 'removed'];
  return {
    coverage: {
      vault: part.vault,
      folder: part.folder,
      state: gaps.length === 0 ? 'whole' : 'part',
      gaps,
      total: now.total,
      listed: now.notes.length,
      answered: nodes.length + reasons.filter((why) => known.includes(why)).length,
      unplacedLines: null,
    },
    nodes,
    links,
    // An end of effect after the day is on record today, and says nothing of the day.
    sourceDates: then.ticks.filter((tick) => tick <= day),
    absent,
    linksUnread: new Map(then.gaps.includes('cut') ? nodes.map((n) => [n.id, 'cut']) : []),
  };
}
