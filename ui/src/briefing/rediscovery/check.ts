// The last look before a line is shown. What the card remembers is a reference, and what
// the briefing read may be hours old by now: access can have been taken away, the line
// edited, replaced or excluded since. So the line is read again, with the access the
// person has at this moment, and everything the card says comes from that answer. The
// same goes for the recent line a reason rests on, and for where the sources are.
//
// Read-only: `read` of one line, and `links` for what it cites. Any doubt is a no.

import { ApiError, type ApiClient } from '../../api/client';
import type { NoteLoc, ObsLine } from '../../api/generated';
import { isSuperseded, parseLine, textByLine } from '../../provenance';
import type { Loaded } from '../load';
import { noteName } from '../scope';
import {
  isExcluded,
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

/** One line of a note as it is now; undefined when the note has no such line there. */
async function readLine(
  api: ApiClient,
  vault: string,
  at: { note: string; title: string; id: string; number: number },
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
  return record && raw !== undefined ? { ...at, record, raw } : undefined;
}

const slug = (text: string) => text.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '-');

/**
 * What the line cites that can be opened: each source by the path the server says it is
 * at, and unchanged code. Undefined when a source is excluded, or when the answer was
 * shortened, so that nobody can tell.
 */
async function sourcesOf(
  api: ApiClient,
  vault: string,
  at: LineAt,
  rules: Rules,
  signal: AbortSignal | undefined,
): Promise<PickSource[] | undefined> {
  const code = at.record.anchors.flatMap((anchor): PickSource[] =>
    anchor.drift === 'none' ? [{ kind: 'code', anchor: anchor.anchor }] : [],
  );
  const cited = at.record.sources.filter((source) => source.resolved);
  if (cited.length === 0) return code;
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
  if ([...paths].some((path) => excludesPath(rules, path))) return undefined;
  const one = paths.size === 1 && new Set(cited.map((source) => source.target)).size === 1;
  const notes = [...paths].map((path): PickSource => {
    // The title and the place in it, where it is certain which citation led here. Else the
    // file's name: the link is right either way.
    const ref = cited.find(
      ({ target }) => one || target === path || slug(target) === slug(noteName(path)),
    );
    return {
      kind: 'note',
      note: path,
      title: ref?.target ?? noteName(path),
      ...(ref?.at === undefined ? {} : { at: ref.at }),
    };
  });
  return [...notes, ...code];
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
  const numbers = new Map(
    loaded.notes.flatMap((note) =>
      note.lines.map((line) => [`${note.path}\n${line.loc.line_id ?? ''}`, line.loc.lines?.[0]]),
    ),
  );
  const others = await Promise.all(
    trailsOf(candidate.reasons).map(async ({ note, title, line }) => {
      const number = numbers.get(`${note}\n${line}`);
      if (number === undefined) return [];
      try {
        const other = await readLine(api, vault, { note, title, id: line, number }, signal);
        return other && !isSuperseded(other.record) && !isExcluded(other, rules) ? [other] : [];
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
  const sources = await sourcesOf(api, vault, at, rules, signal);
  if (!sources || sources.length === 0) return undefined;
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
