// The last look before a line is shown. What the card remembers is a reference, and what
// the briefing read may be hours old by now: access can have been taken away, the line
// edited, replaced or excluded since. So the line is read again, with the access the
// person has at this moment, and everything the card says comes from that answer. The
// same goes for the recent line a reason rests on, and for where the sources are.
//
// Read-only: `read` of one line, `links` for what it cites, and `graph` for the titles. Any
// doubt is a no.

import { ApiError, type ApiClient } from '../../api/client';
import type { NoteLoc, ObsLine } from '../../api/generated';
import { isSuperseded, parseLine, textByLine } from '../../provenance';
import type { Loaded } from '../load';
import { noteName } from '../scope';
import {
  isCut,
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
import { excludesPath, excludesText, type Rules } from './exclusions';
import { textsOf } from './words';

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

/** The most pages of one folder's list read for a title (200 notes each). */
const PAGES = 10;

/**
 * The titles some notes have now, by path. The vault's first page lists every source and
 * the first notes; a note that is not on it is looked for in its own folder. One that is
 * on neither has no known title.
 */
async function titlesNow(
  api: ApiClient,
  vault: string,
  paths: readonly string[],
  signal: AbortSignal | undefined,
): Promise<Map<string, string>> {
  const titles = new Map<string, string>();
  const list = async (query: { vault: string; folder?: string; cursor?: string }) => {
    const graph = await api.get('graph', query, signal ? { signal } : {});
    for (const one of graph.vaults) {
      if (one.id !== vault) continue;
      const notes = (one.folders ?? []).flatMap((folder) => folder.notes);
      for (const { path, title, cut } of [...notes, ...(one.sources ?? [])]) {
        if (!cut) titles.set(path, title);
      }
    }
    return graph.more ? graph.cursor : undefined;
  };
  await list({ vault });
  const folderOf = (path: string) => path.slice(0, Math.max(0, path.lastIndexOf('/')));
  const missing = paths.filter((path) => !titles.has(path));
  await Promise.all(
    [...new Set(missing.map(folderOf))].map(async (folder) => {
      const wanted = missing.filter((path) => folderOf(path) === folder);
      let cursor: string | undefined;
      for (let page = 0; page < PAGES && !wanted.every((path) => titles.has(path)); page += 1) {
        cursor = await list({ vault, ...(folder && { folder }), ...(cursor && { cursor }) });
        if (cursor === undefined) break;
      }
    }),
  );
  return titles;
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
  // Half a line may lack the words that speak against it.
  if (read.cut || read.truncated || !isNote(read.loc)) return undefined;
  if (read.loc.vault !== vault || read.loc.note !== at.note) return undefined;
  const record = read.lines?.find((line) => line.loc.line_id === at.id);
  const raw = textByLine(read).get(at.number);
  return record && raw !== undefined ? { ...at, record, raw } : undefined;
}

/** Where a line leads: the notes it cites, and the notes it links to. */
interface Ways {
  cited: string[];
  linked: string[];
}

/** Undefined when the answer was shortened, so that nobody can tell. */
async function waysOf(
  api: ApiClient,
  vault: string,
  at: LineAt,
  signal: AbortSignal | undefined,
): Promise<Ways | undefined> {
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
  const cited = new Set<string>();
  const linked = new Set<string>();
  for (const { name, to } of links.edges ?? []) {
    if (isNote(to) && to.vault === vault) (name === 'src' ? cited : linked).add(to.note);
  }
  return { cited: [...cited], linked: [...linked] };
}

/**
 * Whether rules exclude a line, now that it is known where its sources are and what it and
 * they are called. A title that is not known may have any word in it.
 */
function isOut(at: LineAt, ways: Ways, titles: ReadonlyMap<string, string>, rules: Rules) {
  const unsure = (title: string | undefined) => rules.words.length > 0 && !title;
  return (
    isExcluded(at, rules) ||
    unsure(at.title) ||
    ways.cited.some((path) => {
      const title = titles.get(path);
      return excludesPath(rules, path) || unsure(title) || excludesText(rules, title ?? '');
    })
  );
}

/**
 * What a line cites that can be opened: the notes it cites, by the titles they have, and
 * code that is unchanged. The place in a note is given when a citation names that note, by
 * its path or its title, and all that do give the same place.
 */
function sourcesOf(at: LineAt, { cited }: Ways, titles: ReadonlyMap<string, string>): PickSource[] {
  const isPath = (target: string, path: string) => target === path || `${target}.md` === path;
  const leadsTo = (target: string) => {
    const byPath = cited.filter((path) => isPath(target, path));
    return byPath.length > 0 ? byPath : cited.filter((path) => titles.get(path) === target);
  };
  const notes = cited.map((path): PickSource => {
    const refs = at.record.sources.filter(({ resolved, target }) => {
      const [first, ...others] = resolved ? leadsTo(target) : [];
      return first === path && others.length === 0;
    });
    const places = new Set(refs.map((source) => source.at));
    const [place] = places;
    return {
      kind: 'note',
      note: path,
      title: titles.get(path) || noteName(path),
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
  const line = await readLine(api, vault, candidate.at, signal);
  if (!line || refusalOf(line, when.day, rules) !== undefined) return undefined;
  const original = originalOf(line.record);
  const ways = await waysOf(api, vault, line, signal);
  if (!original || !ways) return undefined;
  // The recent lines the reasons rest on. One that cannot be read takes only its own
  // reason with it.
  const known = new Map(linesOf(loaded).map((one) => [`${one.note}\n${one.id}`, one]));
  const read = await Promise.all(
    trailsOf(candidate.reasons).map(async (trail) => {
      const before = known.get(`${trail.note}\n${trail.line}`);
      if (!before) return [];
      try {
        const at = await readLine(api, vault, before, signal);
        if (!at || isCut(at.record) || isSuperseded(at.record)) return [];
        const leads = await waysOf(api, vault, at, signal);
        return leads ? [{ at, ways: leads }] : [];
      } catch (error) {
        if (signal?.aborted) throw error;
        return [];
      }
    }),
  );
  const others = read.flat();
  // `read` gives no titles, and those of the reading may be old. They are asked for last,
  // so that they are no older than the lines.
  const titles = await titlesNow(
    api,
    vault,
    [{ at: line, ways }, ...others].flatMap((one) => [one.at.note, ...one.ways.cited]),
    signal,
  );
  const named = (at: LineAt): LineAt => ({ ...at, title: titles.get(at.note) ?? '' });
  const at = named(line);
  if (isOut(at, ways, titles, rules)) return undefined;
  const recent = others.flatMap((other) => {
    const now = named(other.at);
    if (isOut(now, other.ways, titles, rules)) return [];
    // Where its links lead is known now, and no longer read from their names.
    const linksTo = (note: string) => other.ways.linked.includes(note);
    return recentOf([now], when.day).map((one) => ({ ...one, linksTo }));
  });
  const reasons = reasonsOf(at, original, { ...when, recent, uniqueTitle: titlesOf(loaded) });
  const sources = sourcesOf(at, ways, titles);
  if (reasons.length === 0 || sources.length === 0) return undefined;
  const pick: PickedLine = {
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
  // Whatever way a word of the notes came in, it is not shown.
  return excludesText(rules, ...textsOf(pick)) ? undefined : pick;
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
