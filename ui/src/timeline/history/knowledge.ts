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
} from './frame';
import { add, listsAll, type HistorySource, type Listing, type Part } from './listing';
import { MAX_IN_FLIGHT, type Requests } from './requests';
import type { Absence, Gap, HistoryNode } from './types';

/** Lines asked for at once, and the fewest worth asking for when answers come back cut. */
const READ_LINES = 400;
const FEWEST_LINES = 25;
/** The most links one answer holds (contract 3.1). */
const LINKS_PAGE = 200;

/** A note as read: every observation line, and every link with the line that carries it. */
export interface NoteRecord {
  checksum: string;
  lines: readonly Side[];
  links: ReadonlyArray<{ edge: GraphEdge; line: Side | undefined }>;
  /** Why some of its links are missing. */
  linksGap: Gap | null;
}

type Read<T> = { ok: true; value: T } | { ok: false; gap: Gap; gone?: true };

export interface Corpus {
  /** By path. */
  records: ReadonlyMap<string, NoteRecord>;
  /** Notes that could not be read, by path, and why. */
  unread: ReadonlyMap<string, Absence>;
  /** The vault closed while it was read, or nothing says that it did not. */
  closed: Gap | null;
}

/** Reads the listed notes that have lines, in path order, except those already `held`. */
export async function readCorpus(
  source: HistorySource,
  requests: Requests,
  part: Part,
  now: Listing,
  held: ReadonlyMap<string, NoteRecord>,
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
  // Each note is read with its links before the next is begun, so a load that runs out of
  // requests has whole notes to show.
  const work = async () => {
    for (const { path, lines } of waiting) {
      const hasLinks = cut || linking.has(path);
      const read = await readNote(
        source,
        requests,
        part.vault,
        path,
        hasLinks,
        held.get(noteKey(part.vault, path)),
      );
      if (!read.ok) {
        unread.set(path, read.gap);
        if (read.gone) gone.push(path);
        // Another version of the note than was listed: it is not known what else changed.
      } else if (read.value.lines.length !== lines) unread.set(path, 'changed');
      else records.set(path, read.value);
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

async function readNote(
  source: HistorySource,
  requests: Requests,
  vault: string,
  note: string,
  hasLinks: boolean,
  had: NoteRecord | undefined,
): Promise<Read<NoteRecord>> {
  if (had && !had.linksGap) return { ok: true, value: had };
  if (had) return withLinks(source, requests, vault, note, had);
  const lines: Side[] = [];
  let checksum: string | undefined;
  let next: [number, number] | undefined;
  let size = READ_LINES;
  for (;;) {
    const args = { vault, note, verbosity: 'detailed' as const, max_lines: size };
    const answer = await requests.ask((options) =>
      source.call('read', next ? { ...args, lines: next } : args, options),
    );
    if (!answer.ok) return refusal(answer);
    const read = answer.value;
    const { loc } = read;
    if (!('note' in loc) || loc.note !== note || loc.vault !== vault) {
      return { ok: false, gap: 'failed' };
    }
    checksum ??= loc.checksum;
    if (loc.checksum !== checksum) return { ok: false, gap: 'changed' };
    if (read.cut) {
      // A shortened answer drops lines without saying which: ask for fewer at a time.
      if (size / 2 < FEWEST_LINES) return { ok: false, gap: 'cut' };
      size = Math.floor(size / 2);
      continue;
    }
    for (const line of read.lines ?? []) lines.push({ line, raw: rawLine(read, line) });
    if (!read.truncated) break;
    if (!read.next) return { ok: false, gap: 'failed' };
    next = read.next;
  }
  const record: NoteRecord = { checksum, lines, links: [], linksGap: null };
  return hasLinks ? withLinks(source, requests, vault, note, record) : { ok: true, value: record };
}

/** `record` with its links, or with the reason that they are missing. */
async function withLinks(
  source: HistorySource,
  requests: Requests,
  vault: string,
  note: string,
  { checksum, lines }: NoteRecord,
): Promise<Read<NoteRecord>> {
  const links = await readLinks(source, requests, vault, note, checksum);
  if (!links.ok) {
    // Its lines are of a version that is no longer there.
    if (links.gone || links.gap === 'changed') return links;
    return { ok: true, value: { checksum, lines, links: [], linksGap: links.gap } };
  }
  const byNumber = new Map(lines.map((side) => [side.line.loc.lines?.[0], side]));
  return {
    ok: true,
    value: {
      checksum,
      lines,
      links: links.value.map(({ edge, at }) => ({
        edge,
        line: at === undefined ? undefined : byNumber.get(at),
      })),
      linksGap: null,
    },
  };
}

function refusal(answer: { gap: Gap; error?: { code: string } }): Read<never> {
  return answer.error?.code === 'not_found'
    ? { ok: false, gap: 'failed', gone: true }
    : { ok: false, gap: answer.error?.code === 'cursor_expired' ? 'changed' : answer.gap };
}

async function readLinks(
  source: HistorySource,
  requests: Requests,
  vault: string,
  note: string,
  checksum: string,
): Promise<Read<Array<{ edge: GraphEdge; at: number | undefined }>>> {
  const found: Array<{ edge: GraphEdge; at: number | undefined }> = [];
  let cursor: string | undefined;
  for (;;) {
    const answer = await requests.ask((options) =>
      source.call(
        'links',
        {
          vault,
          note,
          direction: 'out',
          kind: ['relation', 'anchor'],
          limit: LINKS_PAGE,
          ...(cursor === undefined ? {} : { cursor }),
        },
        options,
      ),
    );
    if (!answer.ok) return refusal(answer);
    const { edges, more, cut } = answer.value;
    if (cut) return { ok: false, gap: 'cut' };
    for (const link of edges ?? []) {
      if (!('note' in link.from)) continue;
      // Line numbers belong to one version of the note.
      if (link.from.checksum !== checksum) return { ok: false, gap: 'changed' };
      const edge = graphEdge(link, link.from);
      if (edge) found.push({ edge, at: link.from.lines?.[0] });
    }
    if (!more) return { ok: true, value: found };
    if (answer.value.cursor === undefined) return { ok: false, gap: 'failed' };
    cursor = answer.value.cursor;
  }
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
    changesKnown: placed && listsAll(now) && corpus.unread.size === 0,
    // A link that the listing does not have was written since. Were it kept, and the vault at
    // its far end to close, no later listing would tell.
    steady:
      !gaps.includes('changed') &&
      [...corpus.records.values()].every(({ links }) =>
        links.every(({ edge }) => isOwn(edge) || linked.has(edgeId(edge))),
      ),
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
  };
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
