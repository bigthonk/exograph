// Where the citations of one line lead back to (issue 879): the recorded origins they end
// at, and every path there. Five citations can rest on one report, so what is counted is
// origins, never citations. The rules are those of examples/source-lineage/lineage.py.
//
// `traceOrigins` asks the server, one call at a time and only when a person asks for it;
// `countOrigins` counts over what was read, and is a pure function. A trace says nothing
// about truth or independence: two origins may repeat each other with no link to show it.
// What was served to a writer is no citation, and is not asked for here.

import { ApiError, type ApiClient } from '../api/client';
import type { CodeLoc, CommitLoc, Drift, Link, LinkEnd, NoteLoc, ObsLine } from '../api/generated';
import { barePath, linkTarget, textParts } from './model';
import { isSource, rawLine } from './note';

/** The most steps a path follows from the line. */
export const MAX_DEPTH = 8;
/** The most places all paths of one trace visit, a place met twice counted twice. */
export const MAX_VISITS = 128;
/** The most `links` and `read` calls one trace makes, whatever it finds. */
export const MAX_CALLS = 64;
/** The most pages of `links` read for one line, and the edges of each. */
export const MAX_PAGES = 4;
export const PAGE_LIMIT = 50;
/** The most lines read of a cited note that is not a source. */
export const MAX_LINES = 2000;

/** Why a path stops before an origin, or may have missed one. */
export type GapReason =
  /** A citation or endorsement leads to nothing in this vault. */
  | 'unresolved'
  /** A cited name is that of several notes: the link leads to one of them. */
  | 'ambiguous'
  /** Cited code that is not available here. */
  | 'code'
  /** The line names more, or less, than its links lead to. */
  | 'mismatch'
  /** More citations than the pages read. */
  | 'pages'
  /** The server shortened its answer. */
  | 'cut'
  /** Two answers of one trace come from different versions. */
  | 'changed'
  /** Gone, or no longer readable. */
  | 'unread'
  | 'failed'
  /** The citation names a note, and the note holds several lines, or none. */
  | 'several'
  | 'empty'
  | 'long'
  /** The line cites nothing; `own` when it says it is the owner's own call. */
  | 'bare'
  | 'own'
  | 'cycle'
  | 'depth'
  | 'calls'
  | 'visits';

export type Via = 'src' | 'endorses' | 'anchor';

/** One citation of a line, and where the server says it leads. */
interface Cite {
  via: Via;
  to: NoteLoc | CodeLoc | CommitLoc;
  drift?: Drift | undefined;
  /** Where in the source it points, as written (`m4`), when it is certain which source. */
  at: string[];
}

interface LineNode {
  kind: 'line';
  line: ObsLine;
  raw: string | undefined;
  cites: Cite[];
  problems: GapReason[];
}
type Node = LineNode | { kind: 'source' } | { kind: 'gap'; reason: GapReason };

/** What a trace read: the line, and each cited place by `placeKey`. */
export interface CitationGraph {
  root: LineNode;
  places: ReadonlyMap<string, Node>;
}

/** One step of a path: how it was reached, and where it is. */
export interface Hop {
  /** Undefined for the line the trace starts at. */
  via: Via | undefined;
  loc: NoteLoc | CodeLoc | CommitLoc;
  line?: ObsLine;
  raw?: string | undefined;
  drift?: Drift | undefined;
  at: string[];
}
/** From the traced line, which is the first hop. */
export type Path = [Hop, ...Hop[]];

export interface Origin {
  key: string;
  /** The first place found in it: one document or file is one origin, whatever part is cited. */
  loc: NoteLoc | CodeLoc | CommitLoc;
  /** The versions cited: a note's checksum, or each pinned commit. */
  versions: string[];
  paths: Path[];
}

export interface Gap {
  key: string;
  reason: GapReason;
  paths: Path[];
}

export interface OriginCount {
  /** Most paths first. */
  origins: Origin[];
  /** Where paths stopped short. Any gap means that origins may be missing. */
  gaps: Gap[];
  /** How many paths reach an origin. */
  paths: number;
  complete: boolean;
}

export function isNote(loc: LinkEnd): loc is NoteLoc {
  return 'note' in loc;
}

const noteKey = (loc: { vault: string; note: string }) => `${loc.vault}\n${loc.note}`;
const placeKey = (loc: NoteLoc) => `${noteKey(loc)}\n${loc.line_id ?? ''}`;

/** One origin whatever line, span or version of it is cited; a whole commit is its own. */
function originKey(loc: NoteLoc | CodeLoc | CommitLoc): string {
  if (isNote(loc)) return `note\n${noteKey(loc)}`;
  return 'path' in loc ? `code\n${loc.repo}\n${loc.path}` : `commit\n${loc.repo}\n${loc.commit}`;
}

/** Tells two ends apart by every part of their place. */
function endKey(loc: NoteLoc | CodeLoc | CommitLoc): string {
  if (isNote(loc)) return `${placeKey(loc)}\n${loc.checksum}`;
  if (!('path' in loc)) return originKey(loc);
  return `${originKey(loc)}\n${loc.commit}\n${loc.symbol ?? ''}\n${(loc.lines ?? []).join('-')}`;
}

// ---- counting ----

/**
 * The origins and the paths to them, over what was read. Shorter paths come first, so
 * what is nearest to the line is there when a limit cuts the rest.
 */
export function countOrigins(graph: CitationGraph): OriginCount {
  const origins = new Map<string, Origin>();
  const gaps = new Map<string, Gap>();
  const gap = (reason: GapReason, path: Path) => {
    const last = path[path.length - 1] ?? path[0];
    const key = `${reason}\n${endKey(last.loc)}`;
    const found = gaps.get(key);
    if (found) found.paths.push(path);
    else gaps.set(key, { key, reason, paths: [path] });
  };

  const start: Path = [
    {
      via: undefined,
      loc: graph.root.line.loc,
      line: graph.root.line,
      raw: graph.root.raw,
      at: [],
    },
  ];
  const queue: Array<{ path: Path; node: Node | undefined }> = [{ path: start, node: graph.root }];
  let visits = 0;
  for (const { path, node } of queue) {
    if (visits >= MAX_VISITS) {
      gap('visits', start);
      break;
    }
    visits += 1;
    const last = path[path.length - 1] ?? path[0];
    if (path.length > MAX_DEPTH + 1) {
      gap('depth', path);
    } else if (last.via === 'anchor' || node?.kind === 'source') {
      const key = originKey(last.loc);
      const version = isNote(last.loc) ? last.loc.checksum : last.loc.commit;
      const found = origins.get(key) ?? { key, loc: last.loc, versions: [], paths: [] };
      if (!found.versions.includes(version)) found.versions.push(version);
      found.paths.push(path);
      origins.set(key, found);
    } else if (node === undefined) {
      gap('calls', path);
    } else if (node.kind === 'gap') {
      gap(node.reason, path);
    } else if (path.slice(0, -1).some((hop) => hop.line && sameLine(hop.line, node.line))) {
      gap('cycle', path);
    } else {
      for (const problem of node.problems) gap(problem, path);
      for (const cite of node.cites) {
        const to = cite.via === 'anchor' || !isNote(cite.to) ? undefined : placeOf(graph, cite.to);
        const hop: Hop = {
          via: cite.via,
          loc: to?.kind === 'line' ? to.line.loc : cite.to,
          drift: cite.drift,
          at: cite.at,
          ...(to?.kind === 'line' ? { line: to.line, raw: to.raw } : {}),
        };
        queue.push({ path: [...path, hop], node: to });
      }
    }
  }

  const list = [...origins.values()].sort(
    (a, b) => b.paths.length - a.paths.length || (a.key < b.key ? -1 : 1),
  );
  return {
    origins: list,
    gaps: [...gaps.values()],
    paths: list.reduce((sum, origin) => sum + origin.paths.length, 0),
    complete: gaps.size === 0,
  };
}

function placeOf(graph: CitationGraph, loc: NoteLoc): Node | undefined {
  return graph.places.get(placeKey(loc));
}

function sameLine(a: ObsLine, b: ObsLine): boolean {
  return a === b || placeKey(a.loc) === placeKey(b.loc);
}

// ---- in words ----

/** "1 path", "4 paths". */
export const some = (n: number, one: string) => `${String(n)} ${one}${n === 1 ? '' : 's'}`;

/** How many paths lead to how many origins. */
export function originsSentence({ origins, paths, complete }: OriginCount): string {
  const n = origins.length;
  if (n === 0) return 'Incomplete: no path was followed to a recorded origin.';
  const lead = `${some(paths, 'citation path')} ${paths === 1 ? 'leads' : 'lead'} to`;
  if (!complete) return `Incomplete: ${lead} ${some(n, 'recorded origin')} so far.`;
  return n === 1 && paths > 1
    ? `${lead} the same recorded origin.`
    : `${lead} ${some(n, 'recorded origin')}.`;
}

/** What the numbers do and do not say. */
export function originsMeaning({ origins, paths }: OriginCount): string {
  const repeated =
    paths > origins.length
      ? 'Paths that end at one origin repeat it: they are not separate confirmations. '
      : '';
  const separate =
    origins.length > 1
      ? 'Separate origins are not proven independent: one can repeat another without a link that says so.'
      : '';
  return `${repeated}${separate}`.trim();
}

// ---- reading ----

/** The caller lost the vault during the trace, so nothing it read may be shown. */
export class AccessEnded extends Error {
  override readonly name = 'AccessEnded';
}

/** This place cannot be followed, and why. */
class Stop extends Error {
  readonly reason: GapReason;
  constructor(reason: GapReason) {
    super(reason);
    this.reason = reason;
  }
}

/** Whether the server shortened any part of an answer (contract 3.2). */
function wasCut(value: unknown): boolean {
  if (typeof value !== 'object' || value === null) return false;
  if (Array.isArray(value)) return value.some(wasCut);
  return (value as { cut?: unknown }).cut === true || Object.values(value).some(wasCut);
}

/** What a trace can start from: a line with an id that cites, anchors or endorses something. */
export function canTrace(line: ObsLine): boolean {
  return (
    line.loc.line_id !== undefined &&
    (line.sources.length > 0 ||
      line.anchors.length > 0 ||
      line.pointers.some((p) => p.type === 'endorses'))
  );
}

/**
 * Follows what `line` cites, and what that cites, to its recorded origins, nearest first
 * and at most `MAX_CALLS` calls. Each line met is read and its links listed once, and
 * each source is read once, however many paths go through it. The line itself is not
 * read again: its id is the checksum of its text, so its citations are the ones shown,
 * even when its note has gained other lines since the page read it.
 *
 * A place that cannot be followed is a gap of the answer. It rejects when the server
 * could not be reached or asks to wait, when the line's own links cannot be read, on
 * abort, and with `AccessEnded` when the caller can no longer read the vault.
 */
export async function traceOrigins(
  api: ApiClient,
  line: ObsLine,
  raw: string | undefined,
  signal: AbortSignal,
): Promise<OriginCount> {
  let calls = 0;
  /** Something was not found, which is also how a vault that closed answers. */
  const notFound = { any: false };
  /** The version of each note met. One trace must not mix two. */
  const versions = new Map<string, string>();
  const places = new Map<string, Node>();
  const lines = new Map<string, LineNode>();
  /** The note each cited name was read as, or why it means none for certain. */
  const names = new Map<string, { note: string } | { gap: GapReason }>();
  /** The sources a name led to: they were read by it, so not again by path. */
  const confirmed = new Set<string>();

  async function ask<T>(call: () => Promise<T>): Promise<T> {
    signal.throwIfAborted();
    if (calls >= MAX_CALLS) throw new Stop('calls');
    calls += 1;
    const answer = await call();
    signal.throwIfAborted();
    return answer;
  }

  /** The gap a failure leaves; a failure of the whole trace is thrown again. */
  function gapOf(error: unknown): GapReason {
    if (error instanceof Stop) return error.reason;
    signal.throwIfAborted();
    if (!(error instanceof ApiError)) throw error;
    if (error.code === 'network' || [401, 429, 503].includes(error.status)) throw error;
    if (error.code === 'not_found' || error.code === 'refused') {
      notFound.any = true;
      return 'unread';
    }
    return error.code === 'cursor_expired' || error.code === 'stale_checksum'
      ? 'changed'
      : 'failed';
  }

  function sameVersion(loc: NoteLoc): boolean {
    const known = versions.get(noteKey(loc));
    if (known === undefined) versions.set(noteKey(loc), loc.checksum);
    return known === undefined || known === loc.checksum;
  }

  /** Every edge out of a line that a citation can be, and what kept some away. */
  async function linksOf(from: NoteLoc, first: boolean): Promise<[Link[], GapReason | undefined]> {
    const edges: Link[] = [];
    let cursor: string | undefined;
    for (let page = 0; page < MAX_PAGES; page += 1) {
      let body;
      try {
        body = await ask(() =>
          api.call(
            'links',
            {
              vault: from.vault,
              note: from.note,
              ...(from.line_id ? { line_id: from.line_id } : {}),
              direction: 'out',
              depth: 1,
              kind: ['relation', 'anchor'],
              limit: PAGE_LIMIT,
              verbosity: 'concise',
              ...(cursor ? { cursor } : {}),
            },
            { signal },
          ),
        );
      } catch (error) {
        // Without the line's own links there is nothing to show but the error.
        if (first && page === 0) throw error;
        return [edges, gapOf(error)];
      }
      for (const edge of body.edges ?? []) {
        if (
          !isNote(edge.from) ||
          placeKey(edge.from) !== placeKey(from) ||
          !sameVersion(edge.from)
        ) {
          return [edges, 'changed'];
        }
        edges.push(edge);
      }
      if (wasCut(body)) return [edges, 'cut'];
      if (!body.more) return [edges, undefined];
      if (!body.cursor || body.cursor === cursor) return [edges, 'failed'];
      cursor = body.cursor;
    }
    return [edges, 'pages'];
  }

  async function expand(line: ObsLine, raw: string | undefined, first = false): Promise<LineNode> {
    const known = lines.get(placeKey(line.loc));
    if (known) return known;
    const [edges, problem] = await linksOf(line.loc, first);
    const { cites, problems } = citations(line, raw, edges, problem);
    const kept = cites.filter((cite) => !isNote(cite.to) || sameVersion(cite.to));
    if (kept.length < cites.length) problems.add('changed');
    if (wasCut(line)) problems.add('cut');
    const linked = new Set(cites.flatMap((cite) => (isNote(cite.to) ? [cite.to.note] : [])));
    // Links that are short leave the answer incomplete, whatever the names say.
    for (const name of problem ? [] : namesToCheck(line, raw, linked)) {
      const read = names.get(name) ?? (await checkName(line.loc.vault, name));
      names.set(name, read);
      if ('gap' in read) problems.add(read.gap);
      // Read as one note and linked to another. A mismatch says as much already.
      else if (!linked.has(read.note) && !problems.has('mismatch')) {
        problems.add('ambiguous');
      }
    }
    const node: LineNode = { kind: 'line', line, raw, cites: kept, problems: [...problems] };
    lines.set(placeKey(line.loc), node);
    return node;
  }

  /**
   * `links` follows a name that several notes have to one of them, without a word. `read`
   * says so. A citation prefers a source, so one source among them is what it means.
   */
  async function checkName(
    vault: string,
    name: string,
  ): Promise<{ note: string } | { gap: GapReason }> {
    try {
      const { loc } = await ask(() =>
        api.call('read', { vault, note: name, max_lines: 1 }, { signal }),
      );
      if (!isNote(loc) || loc.vault !== vault || !sameVersion(loc)) return { gap: 'changed' };
      if (isSource(loc.note)) confirmed.add(noteKey(loc));
      return { note: loc.note };
    } catch (error) {
      if (!(error instanceof ApiError) || error.code !== 'ambiguous') return { gap: gapOf(error) };
      const sources = (error.body?.error.candidates ?? [])
        .filter(isNote)
        .filter((loc) => isSource(loc.note));
      const [only] = sources;
      return only && sources.length === 1 ? { note: only.note } : { gap: 'ambiguous' };
    }
  }

  async function follow(to: NoteLoc, via: Via): Promise<Node> {
    if (isSource(to.note)) {
      if (via !== 'src') throw new Stop('empty');
      if (confirmed.has(noteKey(to))) return { kind: 'source' };
      // One line says whether it is still there, in this version. Its text is not used.
      const { loc } = await ask(() =>
        api.call('read', { vault: to.vault, note: to.note, max_lines: 1 }, { signal }),
      );
      if (!isNote(loc) || noteKey(loc) !== noteKey(to) || !sameVersion(loc)) {
        throw new Stop('changed');
      }
      return { kind: 'source' };
    }
    const read = await ask(() =>
      api.call(
        'read',
        {
          vault: to.vault,
          note: to.note,
          verbosity: 'detailed',
          ...(to.line_id && to.lines ? { lines: to.lines } : { max_lines: MAX_LINES }),
        },
        { signal },
      ),
    );
    if (!isNote(read.loc) || noteKey(read.loc) !== noteKey(to) || !sameVersion(read.loc)) {
      throw new Stop('changed');
    }
    const found = (read.lines ?? []).filter(
      (l) => to.line_id === undefined || l.loc.line_id === to.line_id,
    );
    if (to.line_id === undefined && found.length > 1) throw new Stop('several');
    if (wasCut(read)) throw new Stop('cut');
    // Identical lines of a note share an id, and cite the same.
    const [line] = found;
    if (to.line_id === undefined && read.truncated) throw new Stop('long');
    if (!line) throw new Stop(to.line_id === undefined ? 'empty' : 'changed');
    if (line.loc.line_id === undefined || !sameVersion(line.loc)) throw new Stop('changed');
    return expand(line, rawLine(read, line));
  }

  /**
   * A vault that closed answers like a note that is gone. Every note of a trace is in the
   * line's vault, so then nothing of it may be shown, not even a count or an error.
   */
  async function checkAccess() {
    const { vaults } = await api.session({ signal });
    signal.throwIfAborted();
    if (!vaults.read.includes(line.loc.vault)) throw new AccessEnded();
  }

  let root: LineNode;
  try {
    root = await expand(line, raw, true);
  } catch (error) {
    if (error instanceof ApiError && error.code === 'not_found') await checkAccess();
    throw error;
  }
  const queue = root.cites.map((cite) => ({ cite, depth: 1 }));
  for (const { cite, depth } of queue) {
    if (cite.via === 'anchor' || !isNote(cite.to) || depth > MAX_DEPTH) continue;
    const key = placeKey(cite.to);
    if (places.has(key)) continue;
    let node: Node;
    try {
      node = await follow(cite.to, cite.via);
    } catch (error) {
      node = { kind: 'gap', reason: gapOf(error) };
    }
    places.set(key, node);
    if (node.kind === 'line') {
      queue.push(...node.cites.map((next) => ({ cite: next, depth: depth + 1 })));
    }
  }

  if (notFound.any) await checkAccess();
  return countOrigins({ root, places });
}

/**
 * What a line cites, by its edges, held against what its own record says it cites: a
 * citation without its edge is a problem, never dropped. Two names for one note leave
 * fewer edges than names, and cannot be told from a missing one.
 */
function citations(
  line: ObsLine,
  raw: string | undefined,
  edges: readonly Link[],
  problem: GapReason | undefined,
): { cites: Cite[]; problems: Set<GapReason> } {
  const problems = new Set<GapReason>(problem ? [problem] : []);
  const endorsed = line.pointers.filter((p) => p.type === 'endorses');
  if (line.sources.some((s) => !s.resolved) || endorsed.some((p) => !p.resolved)) {
    problems.add('unresolved');
  }

  // By where they lead: a line both cited and endorsed is one step on, not two.
  const cites = new Map<string, Cite>();
  const relations = new Map<string, { via: Via; lineId: string }>();
  const anchors = new Set(line.anchors.map((a) => a.anchor));
  const anchored = new Set<string>();
  for (const { kind, name, to, drift } of edges) {
    if (kind === 'anchor') {
      if (drift) anchored.add(drift.anchor);
      // An anchor the line does not have is no citation of it: a mismatch, below.
      if (drift && !anchors.has(drift.anchor)) continue;
      if (!drift || drift.drift === 'unresolved' || !('commit' in to)) problems.add('code');
      else cites.set(endKey(to), { via: 'anchor', to, drift, at: [] });
    } else if (kind === 'relation' && (name === 'src' || name === 'endorses')) {
      // Relations stay within a vault (contract 7.8 row 39). Name nothing of another.
      if (!isNote(to) || to.vault !== line.loc.vault) problems.add('changed');
      else {
        relations.set(`${name}\n${endKey(to)}`, { via: name, lineId: to.line_id ?? '' });
        if (name === 'src' || !cites.has(endKey(to)))
          cites.set(endKey(to), { via: name, to, at: [] });
      }
    }
  }

  // The sources that resolve, by name and by the line each names, if any.
  const resolved = new Set(line.sources.filter((s) => s.resolved).map((s) => s.target));
  const written = (raw === undefined ? [] : citedNames(raw)).filter((s) => resolved.has(s.title));
  const sources = written.length > 0 ? written : [...resolved].map((title) => ({ title }));
  const named = new Map(
    sources.map(({ title, lineId = '' }: { title: string; lineId?: string }) => [
      `${title}\n${lineId}`,
      lineId,
    ]),
  );
  const lineIds = (via: Via) =>
    [...relations.values()].flatMap((r) => (r.via === via ? [r.lineId] : []));
  const expected = {
    src: [...named.values()],
    endorses: [
      ...new Map(
        endorsed.filter((p) => p.resolved).map((p) => [`${p.target}\n${p.line_id}`, p.line_id]),
      ).values(),
    ],
  };
  // An answer known to be short explains what it lacks.
  if (problem === undefined) {
    // Compared as JSON: one source without a line id is not the same as none.
    const same = (a: string[], b: string[]) =>
      JSON.stringify(a.sort()) === JSON.stringify(b.sort());
    if (
      !same([...anchors], [...anchored]) ||
      !same(expected.src, lineIds('src')) ||
      !same(expected.endorses, lineIds('endorses'))
    ) {
      problems.add('mismatch');
    }
  }

  // Where in a source the citation points, when it is certain which source it means.
  const notes = new Set(
    [...cites.values()].flatMap((c) => (c.via === 'src' && isNote(c.to) ? [c.to.note] : [])),
  );
  for (const cite of cites.values()) {
    if (cite.via !== 'src' || !isNote(cite.to)) continue;
    const { note } = cite.to;
    cite.at = line.sources.flatMap((s) =>
      s.resolved &&
      s.at !== undefined &&
      (barePath(s.target) === barePath(note) || (resolved.size === 1 && notes.size === 1))
        ? [s.at]
        : [],
    );
  }

  if (cites.size === 0 && problems.size === 0) {
    problems.add(line.unsourced === undefined ? 'bare' : 'own');
  }
  const order = (cite: Cite) => `${cite.via}\n${endKey(cite.to)}`;
  return {
    cites: [...cites.values()].sort((a, b) => (order(a) < order(b) ? -1 : 1)),
    problems,
  };
}

/** The names a line cites whole notes by, other than the path of one of the notes `linked`. */
function namesToCheck(
  line: ObsLine,
  raw: string | undefined,
  linked: ReadonlySet<string>,
): string[] {
  const paths = new Set([...linked].map(barePath));
  const written = raw === undefined ? [] : citedNames(raw);
  const names = line.sources.filter((s) => s.resolved).map((s) => s.target);
  return [...new Set(names)].filter((name) => {
    // Cited with the id of a line, a name leads to that very line, or has no link.
    const cited = written.filter((s) => s.title === name);
    const byLine = cited.length > 0 && cited.every((s) => s.lineId);
    return !byLine && !paths.has(barePath(name));
  });
}

/** The `src:` citations as written, with the line one names: `src:[[Title#^id]]`. */
function citedNames(raw: string): { title: string; lineId?: string }[] {
  const parts = textParts(raw);
  return parts.flatMap((part, i) => {
    const before = parts[i - 1];
    return part.kind === 'link' &&
      before?.kind === 'text' &&
      /(?:^|[^\p{L}\p{N}_])src:$/u.test(before.text)
      ? [linkTarget(part.target)]
      : [];
  });
}
