// Finds code by a symbol's name or by part of a path, for the Atlas's Find code field.
// Only code: notes and commits are never asked for, so they cannot take a place in the
// answer. Three questions of tools the server has: the definitions of the name, the code
// that holds the words, and the files whose path holds the text.

import { ApiError, type ApiClient } from '../../api/client';
import type {
  CodeLoc,
  Hit,
  SearchResult,
  SymbolInfo,
  SymbolResult,
  ToolArgs,
} from '../../api/generated';
import { baseName, placeKey, placeOfDefinition, placeOfLoc, type CodePlace } from './place';

export interface Found {
  place: CodePlace;
  /** What the row is named by: a symbol's qualified name, or a file's name. */
  name: string;
  /** `function`, `struct`, ...; `file`; or `match`, a line inside the symbol or file. */
  kind: string;
  /** The line it was found on, when there is one. */
  line: number | null;
}

export interface FindAnswer {
  found: Found[];
  /** The server had more than it gave. */
  more: boolean;
}

const LIMIT = 20;
/** Repositories whose files are listed by path when no repository is open. */
const PATH_REPOS = 4;

function fromSymbol(symbol: SymbolInfo): Found {
  return {
    place: placeOfDefinition(symbol.loc),
    name: symbol.loc.symbol ?? symbol.name,
    kind: symbol.kind,
    line: symbol.loc.lines?.[0] ?? null,
  };
}

function isCode(hit: Hit): hit is Hit & { loc: CodeLoc } {
  return hit.scope === 'code' && 'path' in hit.loc && 'repo' in hit.loc;
}

function fromHit(hit: Hit & { loc: CodeLoc }): Found {
  const place = placeOfLoc(hit.loc);
  return {
    place,
    name: place.symbol ?? baseName(hit.loc.path),
    kind: 'match',
    line: hit.loc.lines?.[0] ?? null,
  };
}

/** Files whose path holds `text`, in `repo` or in the repositories that have the most. */
async function findFiles(
  api: Pick<ApiClient, 'call'>,
  text: string,
  repo: string | null,
  options: { signal: AbortSignal },
): Promise<FindAnswer> {
  const part = text.replace(/^\/+/, '');
  // A shorter text is in nearly every path, and would have the server read every file.
  // Slashes are in most, and a `*` stands for any text, so neither counts.
  if (part.replace(/[*/]/g, '').length < 3) return { found: [], more: false };
  // Any line of a file whose path holds the text; the groups are then those files.
  const args = {
    query: '.',
    mode: 'regex',
    scope: ['code'],
    path: `**/*${part}*`,
  } satisfies ToolArgs['search'];
  let repos = repo === null ? [] : [repo];
  let more = false;
  if (repo === null) {
    const holding = await api.call('search', { ...args, group_by: 'repo', limit: 20 }, options);
    const ids = (holding.groups ?? []).map((g) => g.key);
    repos = ids.slice(0, PATH_REPOS);
    more = holding.more || ids.length > PATH_REPOS;
  }
  const answers = await Promise.all(
    repos.map((id) =>
      api.call('search', { ...args, repo: [id], group_by: 'path', limit: LIMIT }, options),
    ),
  );
  const found = answers.flatMap((answer, i) =>
    (answer.groups ?? []).map((group): Found => {
      const place = { repo: repos[i] ?? '', path: group.key, symbol: null, at: null };
      return { place, name: baseName(group.key), kind: 'file', line: null };
    }),
  );
  // A file named so comes before the files of a directory named so.
  const named = (f: Found) => (f.name.includes(baseName(text)) ? 0 : 1);
  found.sort((a, b) => named(a) - named(b));
  return { found, more: more || answers.some((a) => a.more) };
}

/**
 * What the index has for `text`, in `repo` or in every repository. A name nothing
 * defines is no failure (the server says `not_found`), it is an empty answer; any other
 * failure rejects.
 */
export async function findCode(
  api: Pick<ApiClient, 'call'>,
  text: string,
  repo: string | null,
  signal: AbortSignal,
): Promise<FindAnswer & { definitions: number }> {
  const options = { signal };
  const within = repo === null ? {} : { repo: [repo] };
  const orNone = <T>(answer: Promise<T>, empty: T): Promise<T> =>
    answer.catch((error: unknown) => {
      if (error instanceof ApiError && error.code === 'not_found') return empty;
      throw error;
    });
  const [defined, matched, files] = await Promise.all([
    orNone<SymbolResult>(
      api.call('symbol', { op: 'definitions', name: text, limit: LIMIT, ...within }, options),
      { symbols: [], more: false, exhaustive: false },
    ),
    orNone<SearchResult>(
      api.call('search', { query: text, scope: ['code'], limit: LIMIT, ...within }, options),
      { hits: [], more: false },
    ),
    orNone<FindAnswer>(findFiles(api, text, repo, options), { found: [], more: false }),
  ]);
  // One place is one row, also for two definitions on one line.
  const defs = new Map(
    (defined.symbols ?? []).map(fromSymbol).map((found) => [placeKey(found.place), found]),
  );
  const definitions = [...defs.values()];
  const found = [...definitions];
  // A hit in the body of a definition listed above, or in a file listed twice, adds
  // nothing: one place is one row.
  const seen = new Set(definitions.map(({ place }) => placeKey({ ...place, at: null })));
  for (const item of [...files.found, ...(matched.hits ?? []).filter(isCode).map(fromHit)]) {
    const key = placeKey(item.place);
    if (seen.has(key)) continue;
    seen.add(key);
    found.push(item);
  }
  return {
    found,
    more: defined.more || matched.more || files.more,
    definitions: definitions.length,
  };
}
