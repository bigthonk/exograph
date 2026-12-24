// A search shown on the map, as the address holds it: the words in `q`, and every facet
// in `facets`, spelled as Search's own address spells them. Search and the atlas ask the
// same question of the server, so both give the same notes. The map shows notes: the
// scope is notes alone, and the day is the atlas's own `as_of`.

import type { ProvenanceFilter, SearchState } from '../../search/grammar';
import {
  EMPTY_STATE,
  draftBase,
  parseSearchParams,
  parseTypedQuery,
  serializeSearchParams,
} from '../../search/grammar';
import { asOfDay } from '../day';
import type { Filters } from '../model';
import { HOME, atlasSearch, type AtlasLocation } from '../url';

/** The search an address asks for; null for the overview. */
export function requestOf(loc: Pick<AtlasLocation, 'q' | 'facets' | 'asOf'>): SearchState | null {
  if (!loc.q) return null;
  return {
    ...parseSearchParams(new URLSearchParams(loc.facets ?? '')),
    q: loc.q,
    scope: ['notes'],
    as_of: loc.asOf ?? '',
  };
}

/** `q` and `facets` for a search. */
export function addressOf(state: SearchState): Pick<AtlasLocation, 'q' | 'facets'> {
  const facets = serializeSearchParams({
    ...state,
    q: '',
    as_of: '',
    // The default, which the address leaves out.
    scope: EMPTY_STATE.scope,
  }).toString();
  return { q: state.q.trim() || null, facets: facets || null };
}

/** Why the atlas cannot show a search, in words for the person; null when it can. */
export function refusal(state: SearchState): string | null {
  if (state.q.trim() === '') return 'Type the words to look for.';
  if (state.as_of !== '' && asOfDay(state.as_of) === null)
    return 'The map can go back to a date, not to a commit or a branch. Use a date such as 2026-03-01.';
  return null;
}

/**
 * Where "Show on Atlas" leads from a search, or why it cannot. A category applies only
 * when Search asks for notes alone (spec 8.2), so another scope's is not carried over.
 */
export function atlasHref(state: SearchState): { href: string } | { why: string } {
  if (!state.scope.includes('notes')) return { why: 'Atlas maps notes. Add notes to the scope.' };
  const why = refusal(state);
  if (why !== null) return { why };
  const notesAlone = state.scope.length === 1;
  const asked = notesAlone ? state : { ...state, cat: [] };
  const search = atlasSearch({ ...HOME, ...addressOf(asked), asOf: state.as_of || null });
  return { href: `/atlas${search}` };
}

/** What is typed in the atlas's field, over the facets the field cannot spell. */
export function typedRequest(text: string, over: SearchState): SearchState {
  const typed = parseTypedQuery(text, { ...draftBase(over), as_of: '' });
  return { ...typed, scope: ['notes'], as_of: typed.as_of || over.as_of };
}

/**
 * The map's filters as facets, so a search from the overview keeps to the notes the
 * filters show, and says so in its field. `left` names the filters no facet can say;
 * `hidden` says that they show no vault at all, which no list of vaults can say.
 */
export function facetsOf(
  filters: Filters,
  focusedVault: string | null,
  readable: readonly string[],
): { state: SearchState; left: string[]; hidden: boolean } {
  const state: SearchState = { ...EMPTY_STATE, scope: ['notes'], author: {} };
  const visible = readable.filter((id) => !filters.hiddenVaults.has(id));
  if (visible.length < readable.length) state.vault = visible;
  const folderHidden = focusedVault !== null && filters.hiddenVaults.has(focusedVault);
  if (filters.folder !== null && focusedVault !== null && !folderHidden) {
    state.vault = [focusedVault];
    // The vault's top has no folder to name: one segment, which only a note there has.
    state.path = filters.folder === '' ? '*.md' : filters.folder;
  }
  // Search has no facet for lines without a tag, nor for two author kinds at once.
  const left: string[] = [];
  if (filters.prov.has('none')) left.push('no provenance tag');
  else state.prov = [...filters.prov].filter((p): p is ProvenanceFilter => p !== 'none');
  const [kind, other] = [...filters.kinds];
  if (other !== undefined) left.push('human or AI author');
  else if (kind !== undefined) state.author = { kind };
  state.cat = [...filters.categories].sort();
  state.drift = filters.drifted;
  state.superseded = filters.superseded;
  return { state, left, hidden: visible.length === 0 && readable.length > 0 };
}
