// Where the citations of one line lead back to (issue 879): the recorded origins they end
// at, and every path there. Five citations can rest on one report, so what is counted is
// origins, never citations. The rules are those of examples/source-lineage/lineage.py.
//
// `traceOrigins` asks the server, one call at a time and only when a person asks for it;
// `countOrigins` counts over what was read, and is a pure function. A trace says nothing
// about truth or independence: two origins may repeat each other with no link to show it.
// What was served to a writer is no citation, and is not asked for here.

import { ApiError, type ApiClient } from '../api/client';
import type {
  CodeLoc,
  CommitLoc,
  Drift,
  Link,
  LinkEnd,
  NoteLoc,
  ObsLine,
  ReadResult,
} from '../api/generated';
import { parseFrontmatter } from './frontmatter';
import { linkTarget, textParts } from './model';
import { isSource, noteTitle, rawLine, textByLine } from './note';

/** The most steps a path follows from the line. */
export const MAX_DEPTH = 8;
/** The most places all paths of one trace visit, a place met twice counted twice. */
export const MAX_VISITS = 128;
/** The most `links`, `read` and `search` calls one trace makes, whatever it finds. */
export const MAX_CALLS = 64;
/** The most pages of `links` read for one line, and the edges of each. */
export const MAX_PAGES = 4;
export const PAGE_LIMIT = 50;
/** The most lines read of a cited note that is not a source. */
export const MAX_LINES = 2000;
/** The lines read of a note to learn its title. */
const TITLE_LINES = 50;

/** Why a path stops before an origin, or may have missed one. */
export type GapReason =
  /** A citation or endorsement leads to nothing in this vault. */
  | 'unresolved'
  /** A cited name is that of several notes: the link leads to one of them. */
  | 'ambiguous'
  /** Which note a cited name means could not be asked. */
  | 'lookup'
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
  /** Whether the line cites it, endorses it or both. */
  relations: Set<'src' | 'endorses'>;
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
/** One citation or endorsement as the line has it. */
interface Naming {
  via: 'src' | 'endorses';
  name: string;
  /** Undefined when it names a whole note, null when the record does not say. */
  lineId: string | undefined | null;
  at?: string | undefined;
}

/**
 * The note a name means, or why that is not certain. `yields` is the name by which it is
 * the path of the note, when a source of that title or file name would be meant first.
 */
type Named = { note: string; yields?: string } | { gap: 'ambiguous' | 'lookup' };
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
 * and at most `MAX_CALLS` calls. The links of each line met are listed once and each
 * source is read once, however many paths go through it. The line itself is the one
 * shown even when its note has gained others since, as its id is the checksum of its
 * text. It is read again for what its citations lead to by now.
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
  /** The version of each note met. One trace must not mix two. */
  const versions = new Map<string, string>();
  const places = new Map<string, Node>();
  const lines = new Map<string, LineNode>();
  /** What was asked about each name already. */
  const names = new Map<string, Named>();
  /** The sources a name led to: they were read by it, so not again by path. */
  const confirmed = new Set<string>();

  async function ask<T>(call: () => Promise<T>): Promise<T> {
    signal.throwIfAborted();
    if (calls >= MAX_CALLS) throw new Stop('calls');
    calls += 1;
    return await call();
  }

  /** The gap a failure leaves; a failure of the whole trace is thrown again. */
  function gapOf(error: unknown): GapReason {
    if (error instanceof Stop) return error.reason;
    signal.throwIfAborted();
    if (!(error instanceof ApiError)) throw error;
    if (error.code === 'network' || [401, 429, 503].includes(error.status)) throw error;
    if (error.code === 'not_found' || error.code === 'refused') return 'unread';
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

  /** `depth` steps from the line the trace starts at, which is 0. */
  async function expand(line: ObsLine, raw: string | undefined, depth: number): Promise<LineNode> {
    const known = lines.get(placeKey(line.loc));
    if (known) return known;
    const [edges, problem] = await linksOf(line.loc, depth === 0);
    const problems = new Set<GapReason>(problem ? [problem] : []);
    let of = { line, raw };
    const from = edges[0]?.from;
    if (depth === 0 && from && isNote(from)) {
      // Its text is as shown, but what a citation leads to can have changed since then.
      try {
        of = await readLine(from);
      } catch (error) {
        problems.add(gapOf(error));
      }
    }
    if (wasCut(of.line)) problems.add('cut');
    const { cites, named } = citations(of.line, of.raw, edges, problems);
    // Links that are short leave the answer incomplete, whatever the names mean, and
    // past the last step nothing is asked.
    if (!problem && depth < MAX_DEPTH) await checkNames(cites, named, problems);
    else if (!problem && named.length > 0 && cites.length === 0) problems.add('mismatch');
    if (cites.length === 0 && problems.size === 0) {
      problems.add(of.line.unsourced === undefined ? 'bare' : 'own');
    }
    const kept = cites.filter((cite) => !isNote(cite.to) || sameVersion(cite.to));
    if (kept.length < cites.length) problems.add('changed');
    const node: LineNode = { kind: 'line', ...of, cites: kept, problems: [...problems] };
    lines.set(placeKey(line.loc), node);
    return node;
  }

  /**
   * No link says which name it is of. So each name is looked up, and what the names mean
   * has to be just what is linked: else a link is missing, or leads to another note than
   * a reader of the name would open. Only then is it sure which place in a source is
   * meant for which path.
   */
  async function checkNames(
    cites: readonly Cite[],
    named: readonly Naming[],
    problems: Set<GapReason>,
  ): Promise<void> {
    const ends = cites.flatMap((cite) => (isNote(cite.to) ? [{ cite, to: cite.to }] : []));
    const met = new Set<string>();
    const locate: Array<() => void> = [];
    /** The names that mean each note, and those of them that would yield to a source. */
    const meant = new Map<string, Set<string>>();
    const yielding: Array<[of: string, name: string]> = [];
    let missing = false;
    let unsure = false;
    for (const { via, name, lineId, at } of named) {
      const linked = ends.filter(({ cite }) => cite.relations.has(via));
      const means = await meaning(name, via, new Set(linked.map(({ to }) => to.note)));
      if ('gap' in means) {
        problems.add(means.gap);
        unsure = true;
        continue;
      }
      const of = `${via}\n${means.note}`;
      const as = means.yields ?? name;
      meant.set(of, (meant.get(of) ?? new Set()).add(as));
      if (means.yields !== undefined) yielding.push([of, as]);
      const end = linked.find(
        ({ to }) => to.note === means.note && (lineId === null || to.line_id === lineId),
      );
      if (!end) {
        missing = true;
        continue;
      }
      const key = `${via}\n${endKey(end.to)}`;
      // A source is cited whole, however it is named. Of another note a line is cited:
      // where the record does not say which, a second name may be of a line that is
      // gone and has no link of its own, so it cannot pass for this one.
      if (lineId === null && met.has(key) && !isSource(end.to.note)) {
        missing = true;
        continue;
      }
      met.add(key);
      if (at !== undefined) locate.push(() => end.cite.at.push(at));
    }
    if (unsure) return;
    // Every link comes of a name. So a name that would yield to a source means its note
    // when no other name can: else the link is accounted for, and a source may have it.
    if (yielding.some(([of, name]) => [...(meant.get(of) ?? [])].some((as) => as !== name))) {
      problems.add('ambiguous');
      return;
    }
    const unnamed = ends.some(({ cite, to }) =>
      [...cite.relations].some((via) => !met.has(`${via}\n${endKey(to)}`)),
    );
    if (unnamed) problems.add('ambiguous');
    else if (missing) problems.add('mismatch');
    else for (const add of locate) add();
  }

  /**
   * The note a name means, found as the server finds it for a link: by path, by title,
   * by file name, and then the same without what follows a `#`. `linked` are the notes
   * that links of the line lead to: a name that is the path of one needs no call.
   */
  async function meaning(
    name: string,
    via: Naming['via'],
    linked: ReadonlySet<string>,
  ): Promise<Named> {
    const whole = name.trim().replace(/^(?:\.\/)?\/?/, '');
    const before = whole.split('#', 1)[0]?.trim() ?? '';
    const key = `${via}\n${whole}`;
    const known = names.get(key);
    if (known) return known;
    let means: Named = { gap: 'lookup' };
    try {
      const titles = [...new Set([whole, before || whole])];
      for (const title of titles) {
        const path = [...linked].find((note) => note === title || note === `${title}.md`);
        if (path !== undefined) {
          // A citation takes a source of this title or file name before another note
          // of this path. That source would be linked as well.
          const yields = via === 'src' && !isSource(path) && [...linked].some(isSource);
          return yields ? { note: path, yields: title } : { note: path };
        }
        const read = await readName(title);
        const files = [...linked].filter((note) => isFileOf(note, title));
        // A citation takes the file name of a source before the title of another note.
        const passed =
          read !== undefined && via === 'src' && files.some(isSource) && !read.notes.some(isSource);
        if (!read || read.by === 'case') {
          // `read` takes a title in another case, which a link does not: for a link
          // there is no such title, and what is left is a file name, or the next name.
          if (files.length === 0) continue;
          means = await findFile(title, via);
        } else if (read.by === 'unsure') {
          // Sure only where the title as written and the title in another case come
          // to the same note. With no file of this name linked, a link by this name
          // goes by the title as written, unless it goes by what is before the `#`.
          const titled = oneOf(read.notes, via);
          if (files.length === 0) {
            if (title === titles.at(-1)) means = titled;
          } else {
            const filed = await findFile(title, via);
            const same = 'note' in titled && 'note' in filed && titled.note === filed.note;
            if (passed || same || 'gap' in filed) means = filed;
          }
        } else {
          means =
            read.by === 'title' && passed ? await findFile(title, via) : oneOf(read.notes, via);
        }
        break;
      }
    } catch (error) {
      // Thrown again when the whole trace has failed.
      gapOf(error);
    }
    names.set(key, means);
    return means;
  }

  /** A citation prefers a source, so one source among several notes is what it means. */
  function oneOf(notes: string[], via: Naming['via']): Named {
    const sources = via === 'src' ? notes.filter(isSource) : [];
    const [only, ...others] = sources.length > 0 ? sources : notes;
    return only !== undefined && others.length === 0 ? { note: only } : { gap: 'ambiguous' };
  }

  /**
   * The notes `read` finds, and by what: `case` is a title in another case, and `unsure`
   * a title that the lines read do not show, so that it may be either.
   */
  async function readName(
    name: string,
  ): Promise<{ notes: string[]; by: 'path' | 'title' | 'case' | 'unsure' } | undefined> {
    const { vault } = line.loc;
    const titleOf = async (note: string) => {
      const read = await ask(() =>
        api.call('read', { vault, note, max_lines: TITLE_LINES }, { signal }),
      );
      const { loc } = read;
      if (!isNote(loc) || loc.vault !== vault || !sameVersion(loc)) throw new Stop('changed');
      if (isSource(loc.note)) confirmed.add(noteKey(loc));
      return { note: loc.note, title: titleRead(read, loc.note) };
    };
    const byTitle = (title: string | undefined) =>
      title === undefined ? 'unsure' : title === name ? 'title' : 'case';
    try {
      const { note, title } = await titleOf(name);
      const byPath = note === name || note === `${name}.md`;
      return { notes: [note], by: byPath ? 'path' : byTitle(title) };
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      if (error.code === 'not_found') return undefined;
      if (error.code !== 'ambiguous') throw error;
      const notes = (error.body?.error.candidates ?? []).filter(isNote).map((loc) => loc.note);
      const [first] = notes;
      // Either all of them have the title as written, or none has.
      return { notes, by: first === undefined ? 'case' : byTitle((await titleOf(first)).title) };
    }
  }

  /** `read` knows no file names. A search grouped by path lists the notes that have one. */
  async function findFile(name: string, via: Naming['via']): Promise<Named> {
    const { vault } = line.loc;
    const found = await ask(() =>
      api.call(
        'search',
        {
          query: '^',
          mode: 'regex',
          scope: ['notes'],
          vault: [vault],
          // `*` for whatever a glob could read as its own; the names are compared below.
          path: `**/${name.replace(/[^\p{L}\p{N} _-]+/gu, '*')}.md`,
          group_by: 'path',
          limit: PAGE_LIMIT,
        },
        { signal },
      ),
    );
    const notes = (found.groups ?? [])
      .filter(({ key }) => key.startsWith(`${vault}:`))
      .map(({ key }) => key.slice(vault.length + 1))
      .filter((note) => isFileOf(note, name));
    const short = found.more || found.partial || found.unindexed || wasCut(found);
    if (short || notes.length === 0) return { gap: notes.length > 1 ? 'ambiguous' : 'lookup' };
    return oneOf(notes, via);
  }

  async function follow(to: NoteLoc, via: Via, depth: number): Promise<Node> {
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
    const { line, raw } = await readLine(to);
    return expand(line, raw, depth);
  }

  /** The line cited, or the only line of a note cited whole. */
  async function readLine(to: NoteLoc): Promise<{ line: ObsLine; raw: string | undefined }> {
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
    return { line, raw: rawLine(read, line) };
  }

  /**
   * The last question of every trace, because a vault that closed answers like a note that
   * is gone. Every note of a trace is in the line's vault, so then nothing of it may be
   * shown, not even a count or an error.
   */
  async function checkAccess() {
    const { vaults } = await api.session({ signal });
    signal.throwIfAborted();
    if (!vaults.read.includes(line.loc.vault)) throw new AccessEnded();
  }

  let root: LineNode;
  try {
    root = await expand(line, raw, 0);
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
      node = await follow(cite.to, cite.via, depth);
    } catch (error) {
      node = { kind: 'gap', reason: gapOf(error) };
    }
    places.set(key, node);
    if (node.kind === 'line') {
      queue.push(...node.cites.map((next) => ({ cite: next, depth: depth + 1 })));
    }
  }

  await checkAccess();
  return countOrigins({ root, places });
}

/**
 * The title of a note by the first lines read of it, and undefined where they do not
 * show it. The file name is the title only of a note read to its end with no other, and
 * frontmatter that does not close in what was read may hold the title further down.
 */
function titleRead(read: ReadResult, note: string): string | undefined {
  const text = textByLine(read);
  if (!read.truncated) return noteTitle(text, note);
  const lines = [...text.values()];
  const open = /^\uFEFF*---\s*$/.test(lines[0] ?? '') && parseFrontmatter(lines).lines === 0;
  // With no path to fall back on, a title is one that the text gives.
  return open ? undefined : noteTitle(text, '') || undefined;
}

/** Whether the file of `note` has this name, in any folder. */
function isFileOf(note: string, name: string): boolean {
  return `/${note}`.endsWith(`/${name}.md`);
}

/**
 * What a line cites by its edges, and as its own record names it. What is wrong with
 * either goes to `problems`: a citation that leads nowhere is never dropped.
 */
function citations(
  line: ObsLine,
  raw: string | undefined,
  edges: readonly Link[],
  problems: Set<GapReason>,
): { cites: Cite[]; named: Naming[] } {
  const short = problems.size > 0;
  const endorsed = line.pointers.filter((p) => p.type === 'endorses');
  if (line.sources.some((s) => !s.resolved) || endorsed.some((p) => !p.resolved)) {
    problems.add('unresolved');
  }

  // By where they lead: a line both cited and endorsed is one step on, not two.
  const cites = new Map<string, Cite>();
  const anchors = new Set(line.anchors.map((a) => a.anchor));
  const anchored = new Set<string>();
  for (const { kind, name, to, drift } of edges) {
    if (kind === 'anchor') {
      if (drift) anchored.add(drift.anchor);
      // An anchor the line does not have is no citation of it: a mismatch, below.
      if (drift && !anchors.has(drift.anchor)) continue;
      if (!drift || drift.drift === 'unresolved' || !('commit' in to)) problems.add('code');
      else cites.set(endKey(to), { via: 'anchor', relations: new Set(), to, drift, at: [] });
    } else if (kind === 'relation' && (name === 'src' || name === 'endorses')) {
      // Relations stay within a vault (contract 7.8 row 39). Name nothing of another.
      if (!isNote(to) || to.vault !== line.loc.vault) problems.add('changed');
      else {
        const relations = cites.get(endKey(to))?.relations ?? new Set();
        relations.add(name);
        const via = relations.has('src') ? 'src' : name;
        cites.set(endKey(to), { via, relations, to, at: [] });
      }
    }
  }
  // An answer known to be short explains what it lacks.
  if (!short && (anchors.size !== anchored.size || [...anchors].some((a) => !anchored.has(a)))) {
    problems.add('mismatch');
  }

  // The record has the citations in the order they are written, without line ids.
  const written = raw === undefined ? [] : citedNames(raw);
  const idsKnown =
    written.length === line.sources.length &&
    written.every((s, i) => s.title === line.sources[i]?.target);
  const named: Naming[] = [
    ...line.sources.flatMap((s, i): Naming[] =>
      s.resolved
        ? [
            {
              via: 'src',
              name: s.target,
              lineId: idsKnown ? written[i]?.lineId : null,
              at: s.at,
            },
          ]
        : [],
    ),
    ...endorsed.flatMap((p): Naming[] =>
      p.resolved ? [{ via: 'endorses', name: p.target, lineId: p.line_id }] : [],
    ),
  ];
  const order = (cite: Cite) => `${cite.via}\n${endKey(cite.to)}`;
  return {
    cites: [...cites.values()].sort((a, b) => (order(a) < order(b) ? -1 : 1)),
    named,
  };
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
