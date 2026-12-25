// The last look before a line is shown. What the card remembers is a reference, and what
// the briefing read may be hours old by now: access can have been taken away, the line
// edited, replaced or excluded since. So the line is read again, with the access the
// person has at this moment, and everything the card says comes from that answer. The
// same goes for the recent line a reason rests on, and for where the sources are.
//
// Read-only: `read` of one line, `links` for what it cites, and `graph` for the title of a
// note that changed. Any doubt is a no.

import { ApiError, type ApiClient } from '../../api/client';
import type { NoteLoc, ObsLine } from '../../api/generated';
import { isSuperseded, parseLine, textByLine } from '../../provenance';
import type { Loaded } from '../load';
import { noteName } from '../scope';
import {
  isExcluded,
  linesOf,
  originalOf,
  reasonsOf,
  recentOf,
  refusalOf,
  titlesOf,
  trailsOf,
  type Candidate,
  type Ground,
  type LineAt,
  type Original,
  type Reason,
} from './candidates';
import { excludesPath, type Rules } from './exclusions';

/** What a line cites, and where that is. */
export type PickSource =
  { kind: 'note'; note: string; title: string; at?: string } | { kind: 'code'; anchor: string };

/** A line to offer, as the server gave it a moment ago. */
export interface PickedLine {
  vault: string;
  note: string;
  title: string;
  /** The line id. */
  line: string;
  /** What it says, without the tokens the card shows apart. */
  words: string;
  record: ObsLine;
  original: Original;
  reasons: Reason[];
  /** One or more. */
  sources: PickSource[];
}

export type Verdict =
  | { ok: true; pick: PickedLine }
  /**
   * `refused`: it is not there for this person, or no longer fit to be offered.
   * `unknown`: the server did not say, so nothing is shown and it can be asked again.
   */
  | { ok: false; why: 'refused' | 'unknown' };

export interface CheckOptions extends Pick<Ground, 'day' | 'onThisDay' | 'due'> {
  /** The caller's exclusions and the person's own. */
  rules: Rules;
  signal?: AbortSignal;
}

function isNote(loc: unknown): loc is NoteLoc {
  return typeof loc === 'object' && loc !== null && 'note' in loc;
}

/**
 * The title a note has now, from the list of its folder; empty when the list's first page
 * does not have it, and the card then gives the file's name.
 */
async function titleOf(
  api: ApiClient,
  vault: string,
  note: string,
  signal: AbortSignal | undefined,
): Promise<string> {
  const slash = note.lastIndexOf('/');
  const graph = await api.get(
    'graph',
    slash < 0 ? { vault } : { vault, folder: note.slice(0, slash) },
    signal ? { signal } : {},
  );
  const listed = graph.vaults
    .filter(({ id }) => id === vault)
    .flatMap(({ folders = [] }) => folders.flatMap(({ notes }) => notes));
  const now = listed.find(({ path }) => path === note);
  return now && !now.cut ? now.title : '';
}

/** One line of a note as it is now; undefined when the note has no such line there. */
async function readLine(
  api: ApiClient,
  vault: string,
  at: LineAt,
  signal: AbortSignal | undefined,
): Promise<LineAt | undefined> {
  const read = await api.call(
    'read',
    { vault, note: at.note, lines: [at.number, at.number], verbosity: 'detailed' },
    signal ? { signal } : {},
  );
  if (read.cut || !isNote(read.loc) || read.loc.vault !== vault || read.loc.note !== at.note) {
    return undefined;
  }
  const record = read.lines?.find((line) => line.loc.line_id === at.id);
  const raw = textByLine(read).get(at.number);
  if (!record || raw === undefined) return undefined;
  // `read` gives no title. The one read before holds for the same file only.
  const same = read.loc.checksum === at.record.loc.checksum;
  const title = same ? at.title : await titleOf(api, vault, at.note, signal);
  return { ...at, title, record, raw };
}

const slug = (text: string) => text.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '-');

/**
 * Where the notes a line cites are. Undefined when one is excluded, or when the answer was
 * shortened, so that nobody can tell.
 */
async function citedPaths(
  api: ApiClient,
  vault: string,
  at: LineAt,
  rules: Rules,
  signal: AbortSignal | undefined,
): Promise<string[] | undefined> {
  if (!at.record.sources.some((source) => source.resolved)) return [];
  const links = await api.call(
    'links',
    {
      vault,
      note: at.note,
      line_id: at.id,
      kind: ['relation'],
      direction: 'out',
      limit: 50,
      verbosity: 'concise',
    },
    signal ? { signal } : {},
  );
  if (links.more || links.cut) return undefined;
  const paths = new Set(
    (links.edges ?? []).flatMap((edge) =>
      edge.name === 'src' && isNote(edge.to) && edge.to.vault === vault ? [edge.to.note] : [],
    ),
  );
  return [...paths].some((path) => excludesPath(rules, path)) ? undefined : [...paths];
}

const isPathOf = (target: string, path: string) => target === path || `${target}.md` === path;

/**
 * What a line cites that can be opened: the notes at `paths`, and code that is unchanged.
 * A note gets the title and the place its citation gives where it is certain which
 * citation led to it, else its file's name: the link is right either way.
 */
function sourcesOf(at: LineAt, paths: readonly string[]): PickSource[] {
  const cited = at.record.sources.filter((source) => source.resolved);
  const targets = [...new Set(cited.map((source) => source.target))];
  // A citation that is a path speaks for that path alone; the others, by title, for what
  // is left.
  const titles = targets.filter((target) => !paths.some((path) => isPathOf(target, path)));
  const rest = paths.filter((path) => !targets.some((target) => isPathOf(target, path)));
  const sameName = (path: string, target: string) => slug(target) === slug(noteName(path));
  const citationOf = (path: string): string | undefined => {
    if (!rest.includes(path)) return targets.find((target) => isPathOf(target, path));
    if (rest.length === 1 && titles.length === 1) return titles[0];
    const like = titles.filter((title) => sameName(path, title));
    const [title] = like;
    return title !== undefined &&
      like.length === 1 &&
      rest.filter((other) => sameName(other, title)).length === 1
      ? title
      : undefined;
  };
  const notes = paths.map((path): PickSource => {
    const target = citationOf(path);
    const places = new Set(cited.filter((s) => s.target === target).map((s) => s.at));
    const [place] = places;
    return {
      kind: 'note',
      note: path,
      title: target === undefined || isPathOf(target, path) ? noteName(path) : target,
      ...(places.size === 1 && place !== undefined ? { at: place } : {}),
    };
  });
  const code = at.record.anchors.filter((a) => a.drift === 'none').map((a) => a.anchor);
  return [...notes, ...[...new Set(code)].map((anchor): PickSource => ({ kind: 'code', anchor }))];
}

async function look(
  api: ApiClient,
  loaded: Loaded,
  candidate: Candidate,
  { rules, signal, ...when }: CheckOptions,
): Promise<PickedLine | undefined> {
  const { vault } = loaded.scope;
  const at = await readLine(api, vault, candidate.at, signal);
  if (!at || refusalOf(at, when.day, rules) !== undefined) return undefined;
  const original = originalOf(at.record);
  if (!original) return undefined;
  // The recent lines the reasons rest on. One that cannot be read takes only its own
  // reason with it.
  const known = new Map(linesOf(loaded).map((line) => [`${line.note}\n${line.id}`, line]));
  const others = await Promise.all(
    trailsOf(candidate.reasons).map(async ({ note, line }) => {
      const before = known.get(`${note}\n${line}`);
      if (!before) return [];
      try {
        const other = await readLine(api, vault, before, signal);
        if (!other || isSuperseded(other.record) || isExcluded(other, rules)) return [];
        // A line that cites something excluded is no reason either.
        return (await citedPaths(api, vault, other, rules, signal)) ? [other] : [];
      } catch (error) {
        if (signal?.aborted) throw error;
        return [];
      }
    }),
  );
  const ground = {
    ...when,
    recent: recentOf(others.flat(), when.day),
    uniqueTitle: titlesOf(loaded),
  };
  const reasons = reasonsOf(at, original, ground);
  if (reasons.length === 0) return undefined;
  const paths = await citedPaths(api, vault, at, rules, signal);
  const sources = paths ? sourcesOf(at, paths) : [];
  if (sources.length === 0) return undefined;
  return {
    vault,
    note: at.note,
    title: at.title,
    line: at.id,
    words: parseLine(at.raw).body,
    record: at.record,
    original,
    reasons,
    sources,
  };
}

/** Reads a candidate again and says whether it can be shown. Rejects only when aborted. */
export async function checkCandidate(
  api: ApiClient,
  loaded: Loaded,
  candidate: Candidate,
  options: CheckOptions,
): Promise<Verdict> {
  try {
    const pick = await look(api, loaded, candidate, options);
    return pick ? { ok: true, pick } : { ok: false, why: 'refused' };
  } catch (error) {
    if (options.signal?.aborted) throw error;
    // The server says "not found" of what this person may not read, and of what is gone.
    const refused = error instanceof ApiError && [401, 403, 404].includes(error.status);
    return { ok: false, why: refused ? 'refused' : 'unknown' };
  }
}
