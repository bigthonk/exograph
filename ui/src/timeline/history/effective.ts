// Frames by date of effect: the server lists the vault as of each day (GET /api/graph with
// `as_of`), and this reads the answers without adding to them.
//
// Two things in such an answer are not of its day. A relation is there as soon as both of
// its notes have a line that applies, whatever the date of the line that makes it; and a
// link that no observation line carries is there on every day. The first are told by their
// kind, the second by listing a day before the first date of the scope: whatever that
// answer holds, no date put there. Both go to `undatedEdges`.

import { noteKey } from '../../atlas/layout';
import {
  covers,
  edgeId,
  linksListed,
  noneOf,
  stateOf,
  type Link,
  type PartFrame,
  type PartHistory,
} from './frame';
import { add, isListing, listsAll, type Listed, type Listing, type Part } from './listing';
import type { Absence, Gap, HistoryNode, VaultCoverage } from './types';

/**
 * The history of `part` from its listings as of each day. `now` is the one at the start of
 * the load, `before` the day whose listing holds only links that no date put there.
 */
export function effectiveOf(
  part: Part,
  now: Listing,
  before: string,
  days: readonly string[],
  scope: readonly Part[],
  answer: (day: string) => Listed | undefined,
): PartHistory {
  const probe = answer(before);
  const start: Start = {
    now,
    notes: new Set(now.notes.map((note) => note.path)),
    links: new Set(now.edges.map(edgeId)),
    ticks: new Set(now.ticks),
  };
  const frames = new Map(
    [before, ...days].map((day) => [day, effectiveFrame(part, day, start, answer(day), probe)]),
  );
  const steady = [...frames.values()].every((f) => !f.coverage.gaps.includes('changed'));
  // Then the frames are of two versions of the vault, and each says so.
  if (!steady) for (const { coverage } of frames.values()) markChanged(coverage);
  // A relation comes and goes with the lines of the note at its far end too, and the
  // listing has no dates of a note outside the scope.
  const leaves = now.edges.some(
    ({ kind, from, to }) =>
      kind === 'relation' && !scope.some((of) => covers(of, to.vault ?? from.vault, to.note ?? '')),
  );
  return {
    changes: now.ticks,
    changesKnown: steady && !leaves && !now.gaps.includes('cut'),
    steady,
    frame: (day) => frames.get(day) ?? noneOf(part, 'budget', now.total, 'effective'),
  };
}

/** The listing at the start, and what is in it. */
interface Start {
  now: Listing;
  notes: ReadonlySet<string>;
  links: ReadonlySet<string>;
  ticks: ReadonlySet<string>;
}

function markChanged(coverage: VaultCoverage) {
  if (coverage.state === 'none' || coverage.gaps.includes('changed')) return;
  coverage.gaps = [...coverage.gaps, 'changed'];
  coverage.state = 'part';
}

/** Whether a later listing has a date or a link that the one at the start has not. */
function isNewer({ now, notes, links, ticks }: Start, then: Listing): boolean {
  if (now.gaps.includes('cut')) return false;
  return (
    then.ticks.some((tick) => !ticks.has(tick)) ||
    then.edges.some((edge) => notes.has(edge.from.note) && !links.has(edgeId(edge)))
  );
}

/** `then` is the listing as of the day, `probe` the one with only undated links. */
function effectiveFrame(
  part: Part,
  day: string,
  start: Start,
  then: Listed | undefined,
  probe: Listed | undefined,
): PartFrame {
  const { now } = start;
  if (!isListing(then)) return noneOf(part, then?.none ?? 'budget', now.total, 'effective');
  const listed = new Map(then.notes.map((note) => [note.path, note]));
  const gaps: Gap[] = [];
  add(gaps, ...now.gaps, ...then.gaps);
  // Without the whole probe no link can be told to be dated, and the frame says why.
  const probed = isListing(probe) ? probe.gaps : [probe?.none ?? 'budget'];
  add(gaps, ...probed);
  const undated = isListing(probe) && probed.length === 0 ? new Set(probe.edges.map(edgeId)) : null;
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
  if (
    arrived.length > 0 ||
    reasons.some((why) => why === 'removed' || why === 'changed') ||
    isNewer(start, then)
  ) {
    add(gaps, 'changed');
  }
  const links = then.edges.map((edge): Link => {
    const dated = edge.kind !== 'relation' && undated !== null && !undated.has(edgeId(edge));
    return { edge, dated };
  });
  const known: readonly Absence[] = ['no-evidence', 'removed'];
  const answered = nodes.length + reasons.filter((why) => known.includes(why)).length;
  return {
    coverage: {
      vault: part.vault,
      folder: part.folder,
      state: stateOf(gaps, answered, now.notes.length),
      gaps,
      total: now.total,
      listed: now.notes.length,
      answered,
      unplacedLines: null,
    },
    nodes,
    links,
    // An end of effect after the day is on record today, and says nothing of the day.
    // One that the listing at the start does not have is of a line written since.
    sourceDates: then.ticks.filter(
      (tick) => tick <= day && (now.gaps.includes('cut') || start.ticks.has(tick)),
    ),
    absent,
    linksUnread: new Map(then.gaps.includes('cut') ? nodes.map((n) => [n.id, 'cut']) : []),
    listedLinks: linksListed(now) ?? new Map(),
  };
}
