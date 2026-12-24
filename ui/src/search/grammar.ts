// The Search URL and the facet tokens of design spec sections 2 and 8.2.
// Tokens typed in the field (and in the palette) become URL parameters; Back restores them.

import type { ArgAuthorFilter, Scope, SearchArgs } from '../api/generated';

export const SCOPES: readonly Scope[] = ['notes', 'code', 'commits', 'diffs'];
export const DEFAULT_SCOPES: readonly Scope[] = ['notes', 'code'];
export const MODES = ['words', 'literal', 'regex'] as const;
export type Mode = (typeof MODES)[number];
export const PROVENANCES = ['stated', 'inferred', 'hunch'] as const;
export type ProvenanceFilter = (typeof PROVENANCES)[number];

const HEX8 = /^[0-9a-fA-F]{8}$/;

/** Everything the Search view reads from the address bar. */
export interface SearchState {
  q: string;
  mode: Mode;
  scope: Scope[];
  prov: ProvenanceFilter[];
  author: ArgAuthorFilter;
  vault: string[];
  path: string;
  cat: string[];
  since: string;
  until: string;
  as_of: string;
  drift: boolean;
  defect: boolean;
  superseded: boolean;
  anchored: boolean;
}

export const EMPTY_STATE: SearchState = {
  q: '',
  mode: 'words',
  scope: [...DEFAULT_SCOPES],
  prov: [],
  author: {},
  vault: [],
  path: '',
  cat: [],
  since: '',
  until: '',
  as_of: '',
  drift: false,
  defect: false,
  superseded: false,
  anchored: false,
};

function splitList(value: string | null): string[] {
  if (!value) return [];
  return value
    .split(',')
    .map((part) => part.trim())
    .filter((part) => part.length > 0);
}

function asScopes(value: string | null): Scope[] {
  const parsed = splitList(value).filter((part): part is Scope =>
    (SCOPES as readonly string[]).includes(part),
  );
  return parsed.length > 0 ? parsed : [...DEFAULT_SCOPES];
}

function asMode(value: string | null): Mode {
  return value === 'literal' || value === 'regex' ? value : 'words';
}

function asProv(value: string | null): ProvenanceFilter[] {
  return splitList(value).filter((part): part is ProvenanceFilter =>
    (PROVENANCES as readonly string[]).includes(part),
  );
}

function flag(value: string | null): boolean {
  return value === '1' || value === 'true';
}

/** Reads the Search URL. Unknown values fall back to the defaults of section 8.2. */
export function parseSearchParams(params: URLSearchParams): SearchState {
  const author: ArgAuthorFilter = {};
  const authorId = params.get('author');
  if (authorId) author.id = authorId;
  const agent = params.get('agent');
  if (agent) author.agent = agent;
  const principal = params.get('for');
  if (principal) author.principal = principal;
  const model = params.get('model');
  if (model) author.model = model;
  const kind = params.get('kind');
  if (kind === 'human' || kind === 'ai' || kind === 'mixed' || kind === 'unknown') {
    author.kind = kind;
  }
  return {
    q: params.get('q') ?? '',
    mode: asMode(params.get('mode')),
    scope: asScopes(params.get('scope')),
    prov: asProv(params.get('prov')),
    author,
    vault: splitList(params.get('vault')),
    path: params.get('path') ?? '',
    cat: splitList(params.get('cat')),
    since: params.get('since') ?? '',
    until: params.get('until') ?? '',
    as_of: params.get('as_of') ?? '',
    drift: flag(params.get('drift')),
    defect: flag(params.get('defect')),
    superseded: flag(params.get('superseded')),
    anchored: flag(params.get('anchored')),
  };
}

function sameScopes(scope: readonly Scope[]): boolean {
  return (
    scope.length === DEFAULT_SCOPES.length && DEFAULT_SCOPES.every((item) => scope.includes(item))
  );
}

/** Writes a Search URL. Default mode and default scope are omitted. */
export function serializeSearchParams(state: SearchState): URLSearchParams {
  const params = new URLSearchParams();
  if (state.q) params.set('q', state.q);
  if (state.mode !== 'words') params.set('mode', state.mode);
  if (!sameScopes(state.scope)) params.set('scope', state.scope.join(','));
  if (state.prov.length > 0) params.set('prov', state.prov.join(','));
  if (state.author.id) params.set('author', state.author.id);
  if (state.author.agent) params.set('agent', state.author.agent);
  if (state.author.principal) params.set('for', state.author.principal);
  if (state.author.model) params.set('model', state.author.model);
  if (state.author.kind) params.set('kind', state.author.kind);
  if (state.vault.length > 0) params.set('vault', state.vault.join(','));
  if (state.path) params.set('path', state.path);
  if (state.cat.length > 0) params.set('cat', state.cat.join(','));
  if (state.since) params.set('since', state.since);
  if (state.until) params.set('until', state.until);
  if (state.as_of) params.set('as_of', state.as_of);
  if (state.drift) params.set('drift', '1');
  if (state.defect) params.set('defect', '1');
  if (state.superseded) params.set('superseded', '1');
  if (state.anchored) params.set('anchored', '1');
  return params;
}

export function searchHref(state: SearchState): string {
  const query = serializeSearchParams(state).toString();
  return query ? `/search?${query}` : '/search';
}

/** True when the person has asked for something: a query or any facet. */
export function hasSearch(state: SearchState): boolean {
  return (
    state.q.trim().length > 0 ||
    state.prov.length > 0 ||
    Object.keys(state.author).length > 0 ||
    state.vault.length > 0 ||
    state.path.length > 0 ||
    state.cat.length > 0 ||
    state.since.length > 0 ||
    state.until.length > 0 ||
    state.as_of.length > 0 ||
    state.drift ||
    state.defect ||
    state.superseded ||
    state.anchored ||
    state.mode !== 'words' ||
    !sameScopes(state.scope)
  );
}

/** Client-side filters of section 8.2: the server's search has no argument for them. */
export function hasClientFilter(state: SearchState): boolean {
  return state.prov.length > 0 || state.drift || state.defect || state.superseded || state.anchored;
}

function takeToken(token: string, state: SearchState): boolean {
  const lower = token.toLowerCase();
  if (lower.startsWith('prov:')) {
    const value = lower.slice(5);
    if (value === 'stated' || value === 'inferred' || value === 'hunch') {
      if (!state.prov.includes(value)) state.prov = [...state.prov, value];
      return true;
    }
    return false;
  }
  if (lower.startsWith('by:agent:')) {
    const name = token.slice('by:agent:'.length);
    if (!name) return false;
    state.author = { ...state.author, agent: name };
    return true;
  }
  if (lower.startsWith('by:')) {
    const id = token.slice(3);
    if (!HEX8.test(id)) return false;
    state.author = { ...state.author, id: id.toLowerCase() };
    return true;
  }
  if (lower.startsWith('for:')) {
    const name = token.slice(4);
    if (!name) return false;
    state.author = { ...state.author, principal: name };
    return true;
  }
  if (lower.startsWith('vault:')) {
    const id = token.slice(6);
    if (!id) return false;
    if (!state.vault.includes(id)) state.vault = [...state.vault, id];
    return true;
  }
  if (lower.startsWith('path:')) {
    const glob = token.slice(5);
    if (!glob) return false;
    state.path = glob;
    return true;
  }
  if (lower.startsWith('model:')) {
    const model = token.slice(6);
    if (!model) return false;
    state.author = { ...state.author, model };
    return true;
  }
  if (lower.startsWith('cat:')) {
    const cat = token.slice(4);
    if (!cat) return false;
    if (!state.cat.includes(cat)) state.cat = [...state.cat, cat];
    return true;
  }
  if (lower === 'is:human' || lower === 'is:ai') {
    state.author = { ...state.author, kind: lower === 'is:human' ? 'human' : 'ai' };
    return true;
  }
  if (lower === 'is:superseded') {
    state.superseded = true;
    return true;
  }
  if (lower === 'is:anchored') {
    state.anchored = true;
    return true;
  }
  if (lower.startsWith('as_of:')) {
    const when = token.slice(6);
    if (!when) return false;
    state.as_of = when;
    return true;
  }
  if (lower === 'is:drifted') {
    state.drift = true;
    return true;
  }
  if (lower === 'is:defect') {
    state.defect = true;
    return true;
  }
  return false;
}

/**
 * Pulls facet tokens out of typed text. Remaining words stay the query.
 * Tokens the grammar does not recognise stay in the query.
 */
export function parseTypedQuery(text: string, base: SearchState = EMPTY_STATE): SearchState {
  const next: SearchState = {
    ...base,
    prov: [...base.prov],
    author: { ...base.author },
    vault: [...base.vault],
    cat: [...base.cat],
    scope: [...base.scope],
  };
  if (base.mode === 'words') {
    const words: string[] = [];
    for (const token of text.trim().split(/\s+/).filter(Boolean)) {
      if (!takeToken(token, next)) words.push(token);
    }
    next.q = words.join(' ');
    return next;
  }
  // Literal and regex keep the typed spacing. Only recognised facet tokens are removed.
  let rest = text;
  for (const token of text.trim().split(/\s+/).filter(Boolean)) {
    if (!takeToken(token, next)) continue;
    const escaped = token.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    rest = rest.replace(new RegExp(`(^|\\s)${escaped}(?=\\s|$)`), '$1');
  }
  next.q = rest.replace(/^\s+|\s+$/g, '');
  return next;
}

function tokenSafe(value: string): boolean {
  return value.length > 0 && !/\s/.test(value);
}

/** The field text that round-trips a state: query words, then tokens. */
export function formatTypedQuery(state: SearchState): string {
  const tokens: string[] = [];
  for (const prov of state.prov) tokens.push(`prov:${prov}`);
  if (state.author.id && HEX8.test(state.author.id)) tokens.push(`by:${state.author.id}`);
  if (state.author.agent && tokenSafe(state.author.agent)) {
    tokens.push(`by:agent:${state.author.agent}`);
  }
  if (state.author.principal && tokenSafe(state.author.principal)) {
    tokens.push(`for:${state.author.principal}`);
  }
  for (const vault of state.vault) {
    if (tokenSafe(vault)) tokens.push(`vault:${vault}`);
  }
  if (state.path && tokenSafe(state.path)) tokens.push(`path:${state.path}`);
  if (state.author.model && tokenSafe(state.author.model)) {
    tokens.push(`model:${state.author.model}`);
  }
  for (const cat of state.cat) {
    if (tokenSafe(cat)) tokens.push(`cat:${cat}`);
  }
  if (state.author.kind === 'human') tokens.push('is:human');
  if (state.author.kind === 'ai') tokens.push('is:ai');
  if (state.superseded) tokens.push('is:superseded');
  if (state.anchored) tokens.push('is:anchored');
  if (state.drift) tokens.push('is:drifted');
  if (state.defect) tokens.push('is:defect');
  if (state.as_of && tokenSafe(state.as_of)) tokens.push(`as_of:${state.as_of}`);
  return [state.q, ...tokens].filter(Boolean).join(' ');
}

/** Values the typed field cannot spell stay on the URL while the draft is parsed. */
export function draftBase(state: SearchState): SearchState {
  const author: SearchState['author'] = {};
  if (state.author.id && !/^[0-9a-fA-F]{8}$/.test(state.author.id)) author.id = state.author.id;
  if (state.author.kind === 'mixed' || state.author.kind === 'unknown') {
    author.kind = state.author.kind;
  }
  if (state.author.agent && /\s/.test(state.author.agent)) author.agent = state.author.agent;
  if (state.author.principal && /\s/.test(state.author.principal)) {
    author.principal = state.author.principal;
  }
  if (state.author.model && /\s/.test(state.author.model)) author.model = state.author.model;
  return {
    ...EMPTY_STATE,
    mode: state.mode,
    scope: state.scope,
    since: state.since,
    until: state.until,
    as_of: /\s/.test(state.as_of) ? state.as_of : '',
    author,
    path: /\s/.test(state.path) ? state.path : '',
    vault: state.vault.filter((vault) => /\s/.test(vault)),
    cat: state.cat.filter((cat) => /\s/.test(cat)),
  };
}

/** Arguments for POST /api/search. Client filters are applied after the answer. */
export function toSearchArgs(
  state: SearchState,
  extra: { limit?: number; cursor?: string } = {},
): SearchArgs | null {
  const query = state.q.trim();
  if (!query) return null;
  const notesAlone = state.scope.length === 1 && state.scope[0] === 'notes';
  const args: SearchArgs = {
    query,
    mode: state.mode,
    scope: [...state.scope],
    verbosity: 'detailed',
    limit: extra.limit ?? 20,
  };
  if (state.vault.length > 0) args.vault = [...state.vault];
  if (state.path) args.path = state.path;
  if (Object.keys(state.author).length > 0) args.author = { ...state.author };
  if (notesAlone && state.cat.length > 0) args.kind = [...state.cat];
  if (state.since) args.since = state.since;
  if (state.until) args.until = state.until;
  if (state.as_of) args.as_of = state.as_of;
  if (extra.cursor) args.cursor = extra.cursor;
  return args;
}

/** Palette live hits: notes only, eight of them, detailed (section 5). */
export function paletteSearchArgs(query: string): SearchArgs | null {
  const parsed = parseTypedQuery(query);
  const q = parsed.q.trim();
  if (!q) return null;
  const args: SearchArgs = {
    query: q,
    scope: ['notes'],
    limit: 8,
    verbosity: 'detailed',
  };
  if (parsed.vault.length > 0) args.vault = [...parsed.vault];
  if (parsed.path) args.path = parsed.path;
  if (Object.keys(parsed.author).length > 0) args.author = { ...parsed.author };
  if (parsed.cat.length > 0) args.kind = [...parsed.cat];
  if (parsed.as_of) args.as_of = parsed.as_of;
  return args;
}
