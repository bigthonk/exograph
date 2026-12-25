// Frames by stamp: what the lines stamped by a day say. No tool takes a point in write
// time (eval/time_axes), so every note of the scope is read once, with its links, and each
// frame is worked out from the stamps on its lines. The rules are those of
// docs/decisions/2026-12-23-knowledge-at-time.md as far as a stamp can carry them: a line
// with no usable stamp is in no count, and a replacement ends the line it replaces only
// from the day that the replacement itself is stamped.

import type { GraphEdge, GraphNote, Link as ServerLink, NoteLoc } from '../../api/generated';
import { noteKey } from '../../atlas/layout';
import { parseLine, rawLine } from '../../provenance';
import { span, stampedBy, type Side } from '../model';
import { dayBefore } from './days';
import {
  noneOf,
  stateOf,
  type Link,
  type PartFrame,
  type PartHistory,
  byStamp,
  edgeId,
  isOwn,
  linksListed,
} from './frame';
import { add, listsAll, type HistorySource, type Listing, type Part } from './listing';
import { MAX_IN_FLIGHT, type Requests } from './requests';
import type { Absence, Gap, HistoryNode } from './types';

/** Lines asked for at once, and the fewest worth asking for when answers come back cut. */
const READ_LINES = 400;
const FEWEST_LINES = 25;
/** The most links one answer holds (contract 3.1). */
const LINKS_PAGE = 200;

/** How far a note was read. */
interface Reading {
  checksum: string | undefined;
  /** Lines asked for at once. */
  size: number;
  lines: readonly Side[];
  /** The lines still to read; undefined at the start, null when there are none. */
  next: [number, number] | null | undefined;
  links: ReadonlyArray<{ edge: GraphEdge; at: number | undefined }>;
  /** Where the links go on; undefined at the start, null when there are none. */
  cursor: string | null | undefined;
}

const UNREAD: Reading = {
  checksum: undefined,
  size: READ_LINES,
  lines: [],
  next: undefined,
  links: [],
  cursor: undefined,
};

/** A note as read: every observation line, and every link with the line that carries it. */
interface NoteRecord {
  lines: readonly Side[];
  links: ReadonlyArray<{ edge: GraphEdge; line: Side | undefined }>;
  /** Why its links are missing. */
  linksGap: Gap | null;
}

export interface Corpus {
  /** By path. */
  records: ReadonlyMap<string, NoteRecord>;
  /** Notes that could not be read, by path, and why. */
  unread: ReadonlyMap<string, Absence>;
  /** The vault closed while it was read, or nothing says that it did not. */
  closed: Gap | null;
}

/** Whether every note of the scope was listed, and read to its end with its links. */
export function readsAll(now: Listing, { records, unread, closed }: Corpus): boolean {
  const linked = [...records.values()].every(({ linksGap }) => linksGap === null);
  return listsAll(now) && closed === null && unread.size === 0 && linked;
}

/** Reads the listed notes that have lines, in path order. */
export async function readCorpus(
  source: HistorySource,
  requests: Requests,
  part: Part,
  now: Listing,
): Promise<Corpus> {
  const records = new Map<string, NoteRecord>();
  const unread = new Map<string, Absence>();
  const gone: string[] = [];
  const linking = new Set(now.edges.map((e) => e.from.note));
  const cut = now.gaps.includes('cut');
  // A note that is not found was removed, or its vault closed. The server words the two
  // alike, so one request is kept back to ask for the vault at the end.
  requests.keepBack(1);
  const waiting = now.notes.filter(({ lines }) => lines > 0).values();
  // Each worker reads a note with its links before it takes the next, so a load that runs
  // out of requests has whole notes to show.
  const work = async () => {
    for (const { path, lines } of waiting) {
      const hasLinks = cut || linking.has(path);
      const {
        reading,
        gap,
        gone: isGone,
      } = await readNote(source, requests, part.vault, path, hasLinks);
      if (isGone) gone.push(path);
      const { lines: read, next } = reading;
      // Another version of the note than was listed: it is not known what else changed.
      if (next === null && read.length !== lines) unread.set(path, 'changed');
      else if (gap && (next !== null || gap === 'changed' || isGone)) unread.set(path, gap);
      else records.set(path, recordOf(reading, gap));
    }
  };
  await Promise.all(Array.from({ length: MAX_IN_FLIGHT }, work));
  const still =
    gone.length === 0
      ? null
      : await requests.ask((options) => source.get('graph', { vault: part.vault }, options), true);
  requests.keepBack(-1);
  if (still === null) return { records, unread, closed: null };
  if (!still.ok) {
    const closed = still.error?.code === 'not_found' ? 'access' : still.gap;
    return { records: new Map(), unread, closed };
  }
  const page = still.value;
  const there = page.vaults.flatMap((v) => v.folders?.flatMap((f) => f.notes) ?? []);
  for (const path of gone) {
    // Removed only if this listing got past its place without it. One that is there again
    // was away for a moment.
    const passed = !page.more || there.some((note) => note.path > path);
    const back = there.some((note) => note.path === path);
    unread.set(path, passed && !back ? 'removed' : 'changed');
  }
  return { records, unread, closed: null };
}

/** How far a note is read now, and why it is not to its end. */
interface NoteRead {
  reading: Reading;
  gap: Gap | null;
  gone?: true;
}

async function readNote(
  source: HistorySource,
  requests: Requests,
  vault: string,
  note: string,
  hasLinks: boolean,
): Promise<NoteRead> {
  let reading = UNREAD;
  while (reading.next !== null) {
    const { size, next, checksum } = reading;
    const args = { vault, note, verbosity: 'detailed' as const, max_lines: size };
    const answer = await requests.ask((options) =>
      source.call('read', next ? { ...args, lines: next } : args, options),
    );
    if (!answer.ok) return { reading, ...refusal(answer) };
    const read = answer.value;
    const { loc } = read;
    if (!('note' in loc) || loc.note !== note || loc.vault !== vault) {
      return { reading, gap: 'failed' };
    }
    if (checksum !== undefined && loc.checksum !== checksum) return { reading, gap: 'changed' };
    if (read.cut) {
      // A shortened answer drops lines without saying which: ask for fewer at a time.
      if (size / 2 < FEWEST_LINES) return { reading, gap: 'cut' };
      reading = { ...reading, size: Math.floor(size / 2) };
      continue;
    }
    if (read.truncated && !read.next) return { reading, gap: 'failed' };
    const more = (read.lines ?? []).map((line) => ({ line, raw: rawLine(read, line) }));
    reading = {
      ...reading,
      checksum: loc.checksum,
      lines: [...reading.lines, ...more],
      next: read.truncated ? (read.next ?? null) : null,
    };
  }
  while (hasLinks && reading.cursor !== null) {
    const { cursor, checksum } = reading;
    const args = { vault, note, direction: 'out' as const, limit: LINKS_PAGE };
    const answer = await requests.ask((options) =>
      source.call(
        'links',
        { ...args, kind: ['relation', 'anchor'], ...(cursor === undefined ? {} : { cursor }) },
        options,
      ),
    );
    if (!answer.ok) return { reading, ...refusal(answer) };
    const { edges, more, cut, cursor: next } = answer.value;
    if (cut) return { reading, gap: 'cut' };
    if (more && next === undefined) return { reading, gap: 'failed' };
    const found = (edges ?? []).flatMap(({ from: at, ...link }) =>
      'note' in at ? [{ at, edge: graphEdge({ from: at, ...link }, at) }] : [],
    );
    // Line numbers belong to one version of the note.
    if (found.some(({ at }) => at.checksum !== checksum)) return { reading, gap: 'changed' };
    const links = found.flatMap(({ at, edge }) => (edge ? [{ edge, at: at.lines?.[0] }] : []));
    reading = {
      ...reading,
      links: [...reading.links, ...links],
      cursor: more ? (next ?? null) : null,
    };
  }
  return { reading, gap: null };
}

/** A note whose lines were all read; `gap` says why its links were not. */
function recordOf({ lines, links }: Reading, gap: Gap | null): NoteRecord {
  if (gap) return { lines, links: [], linksGap: gap };
  const byNumber = new Map(lines.map((side) => [side.line.loc.lines?.[0], side]));
  return {
    lines,
    links: links.map(({ edge, at }) => ({
      edge,
      line: at === undefined ? undefined : byNumber.get(at),
    })),
    linksGap: null,
  };
}

function refusal(answer: { gap: Gap; error?: { code: string } }): { gap: Gap; gone?: true } {
  if (answer.error?.code === 'not_found') return { gap: 'failed', gone: true };
  return { gap: answer.error?.code === 'cursor_expired' ? 'changed' : answer.gap };
}

/** A `links` answer's edge as the graph names it; undefined for the kinds a graph leaves out. */
function graphEdge(link: ServerLink, { vault, note }: NoteLoc): GraphEdge | undefined {
  const from = { vault, note };
  const { to, name } = link;
  if (link.kind === 'anchor') {
    return 'repo' in to ? { kind: 'anchor', from, to: { repo: to.repo } } : undefined;
  }
  if (!('note' in to) || name === undefined) return undefined;
  if (name === 'supersedes' || name === 'endorses') return undefined;
  const end = { vault: to.vault, note: to.note };
  return name === 'src'
    ? { kind: 'citation', from, to: end }
    : { kind: 'relation', name, from, to: end };
}

// ---- one line on one day ----

/** Finds a line that was read, by where the server says it is. */
type Find = (loc: NoteLoc) => Side | undefined;

type Standing = 'applies' | 'does-not' | 'unclear';

/** The lines that replaced a line, with their stamps; those that cannot be placed are left out. */
function replacementsOf({ line }: Side, find: Find) {
  return (line.superseded_by ?? []).flatMap((loc) => {
    const later = find(loc)?.line;
    const written = span(later?.written);
    // Without a start, a replacement counts from its stamp (contract 4.2).
    return later && written ? [{ later, written, start: later.valid?.from ?? written.first }] : [];
  });
}

/** Whether a line's own text gives its end; null when its text is not there. */
function endsItself({ raw }: Side): boolean | null {
  return raw === undefined ? null : parseLine(raw).effective?.to !== undefined;
}

/**
 * Whether nothing read says when a line stopped applying: its end comes from a replacement
 * that was not read, or has no stamp. The end that the server gives it today is no day of
 * the past, so it is not used.
 */
function endUntold(side: Side, find: Find): boolean {
  if (side.line.valid?.to === undefined || endsItself(side) === true) return false;
  const all = side.line.superseded_by?.length ?? 0;
  return all === 0 || endsItself(side) === null || replacementsOf(side, find).length < all;
}

/**
 * Whether a line applies on `day` by what is stamped by that day. An end of the line's own
 * holds, whatever replaced it; one that a replacement set holds only when that replacement is stamped by the day.
 */
function standingOn(side: Side, day: string, find: Find): Standing {
  const { valid } = side.line;
  if (!valid || day < valid.from) return 'does-not';
  if (valid.to !== undefined && endsItself(side) === true) {
    return day < valid.to ? 'applies' : 'does-not';
  }
  let unclear = endUntold(side, find);
  for (const { later, start } of replacementsOf(side, find)) {
    if (start > day) continue;
    const stamped = stampedBy(later, day);
    if (stamped === 'by') return 'does-not';
    if (stamped !== 'after') unclear = true;
  }
  return unclear ? 'unclear' : 'applies';
}

/**
 * The days on which a line starts to count, or its standing changes; and the first day of a
 * stamp of a month or a year, from when it is not known whether the line counts.
 */
function changeDays(side: Side, find: Find): string[] {
  const { line } = side;
  const written = span(line.written);
  if (written === undefined) return [];
  const stamp = written.last;
  const days = [
    line.valid?.from,
    line.valid?.to,
    ...replacementsOf(side, find).flatMap((r) => [r.start, r.written.first, r.written.last]),
  ];
  const changed = days.filter(
    (day): day is string =>
      day !== undefined &&
      day > stamp &&
      standingOn(side, day, find) !== standingOn(side, dayBefore(day), find),
  );
  return [written.first, stamp, ...changed];
}

// ---- frames ----

/** The history of `part` by stamp, up to `today`: no day after it can be known. */
export function knowledgeOf(part: Part, now: Listing, corpus: Corpus, today: string): PartHistory {
  const byLine = new Map<string, Side>();
  for (const [path, { lines }] of corpus.records) {
    for (const side of lines) byLine.set(`${path}\n${side.line.loc.line_id ?? ''}`, side);
  }
  const find: Find = (loc) =>
    loc.vault === part.vault && loc.line_id !== undefined
      ? byLine.get(`${loc.note}\n${loc.line_id}`)
      : undefined;
  const linked = new Set(now.edges.map(edgeId));
  const gaps: Gap[] = [];
  add(gaps, ...now.gaps.filter((gap) => gap !== 'cut'));
  for (const why of corpus.unread.values()) {
    add(gaps, why === 'removed' ? 'changed' : (why as Gap));
  }
  // A link that the listing does not have was written since, and other lines may have been.
  const newer =
    !now.gaps.includes('cut') &&
    [...corpus.records.values()].some(({ links }) =>
      links.some(({ edge }) => !isOwn(edge) && !linked.has(edgeId(edge))),
    );
  if (newer) add(gaps, 'changed');
  const changes = new Set<string>();
  let placed = true;
  for (const record of corpus.records.values()) {
    if (record.linksGap) add(gaps, record.linksGap);
    for (const side of record.lines) {
      for (const day of changeDays(side, find)) changes.add(day);
      if (span(side.line.written) === undefined || endUntold(side, find)) placed = false;
    }
  }
  return {
    changes: [...changes],
    changesKnown: placed && !newer && listsAll(now) && corpus.unread.size === 0,
    steady: !gaps.includes('changed'),
    frame: (day) =>
      day > today
        ? noneOf(part, 'future', now.total, 'knowledge')
        : frameBy(part, day, now, corpus, gaps, find),
  };
}

function frameBy(
  part: Part,
  day: string,
  now: Listing,
  corpus: Corpus,
  gaps: readonly Gap[],
  find: Find,
): PartFrame {
  const nodes: HistoryNode[] = [];
  const links: Link[] = [];
  const absent = new Map<string, Absence>();
  const linksUnread = new Map<string, Gap>();
  const dates = new Set<string>();
  let unplaced = 0;
  let answered = 0;
  for (const note of now.notes) {
    const id = noteKey(note.vault, note.path);
    const record = corpus.records.get(note.path);
    if (!record) {
      // A note without lines says nothing on any day, and was not asked for.
      const why = corpus.unread.get(note.path) ?? 'no-evidence';
      absent.set(id, why);
      if (why === 'no-evidence' || why === 'removed') answered += 1;
      continue;
    }
    answered += 1;
    const held: Side[] = [];
    let unsure = 0;
    for (const side of record.lines) {
      const stamped = stampedBy(side.line, day);
      if (stamped === 'by') held.push(side);
      else if (stamped !== 'after') unsure += 1;
    }
    unplaced += unsure;
    if (held.length === 0) {
      absent.set(id, unsure > 0 ? 'unplaced' : 'no-evidence');
      continue;
    }
    const node = nodeOf(id, note, held, day, find);
    nodes.push(node);
    for (const stamp of node.stamps ?? []) dates.add(stamp);
    if (record.linksGap) linksUnread.set(id, record.linksGap);
    for (const { edge, line } of record.links) {
      const stamped = line ? stampedBy(line.line, day) : 'unknown';
      if (stamped === 'after') continue;
      const since = stamped === 'by' ? line?.line.written : undefined;
      links.push({ edge, dated: stamped === 'by', ...(since === undefined ? {} : { since }) });
    }
  }
  return {
    coverage: {
      vault: part.vault,
      folder: part.folder,
      state: stateOf(gaps, answered, now.notes.length),
      gaps,
      total: now.total,
      listed: now.notes.length,
      answered,
      unplacedLines: unplaced,
    },
    nodes,
    links,
    sourceDates: [...dates],
    absent,
    linksUnread,
    listedLinks: linksListed(now) ?? recordedLinks(now, corpus),
  };
}

/** The links of the notes whose links were read, for a listing that lacks some. */
function recordedLinks(now: Listing, { records }: Corpus): Map<string, readonly GraphEdge[]> {
  return new Map(
    now.notes.flatMap(({ vault, path }) => {
      const record = records.get(path);
      if (!record || record.linksGap) return [];
      return [[noteKey(vault, path), record.links.map(({ edge }) => edge)] as const];
    }),
  );
}

function nodeOf(
  id: string,
  { vault, path, title }: GraphNote,
  held: readonly Side[],
  day: string,
  find: Find,
): HistoryNode {
  const prov = { stated: 0, inferred: 0, hunch: 0, none: 0 };
  const kinds = { human: 0, ai: 0 };
  const count: Record<Standing, number> = { applies: 0, 'does-not': 0, unclear: 0 };
  const applying: string[] = [];
  for (const side of held) {
    const { provenance, author } = side.line;
    prov[provenance ?? 'none'] += 1;
    if (author.kind === 'human') kinds.human += 1;
    else if (author.kind === 'ai' || author.kind === 'mixed') kinds.ai += 1;
    const standing = standingOn(side, day, find);
    count[standing] += 1;
    if (standing === 'applies') applying.push(side.line.loc.line_id ?? '');
  }
  return {
    id,
    vault,
    path,
    title,
    prov,
    kinds,
    categories: [...new Set(held.map((side) => side.line.category))].sort(),
    lines: held.length,
    applies: count.applies,
    unclear: count.unclear,
    applyingIds: applying.filter((line) => line !== ''),
    stamps: [...new Set(held.flatMap((side) => side.line.written ?? []))].sort(byStamp),
  };
}
