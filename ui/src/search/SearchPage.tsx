// Faceted search (design spec 8.2 and 13.3). The field carries data-search-field so /
// focuses it. Facets live in the URL. Up, Down and Enter move and open hits.

import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import {
  Link,
  NavigationType,
  useLocation,
  useNavigationType,
  useSearchParams,
} from 'react-router';

import type { Hit, Scope } from '../api/generated';
import { useNamesAmongAll, type RepositoryNames } from '../atlas/code/names';
import { atlasHref } from '../atlas/focus/request';
import { useReadySession } from '../app/session-context';
import { rememberNote } from '../command/recent';
import { Button } from '../components/Button';
import { AtlasIcon, SearchIcon } from '../components/icons';
import { Page } from '../components/Page';
import { ServerError } from '../components/RetryLater';
import { EmptyState, LoadingState } from '../components/states';
import { useMemoryRefresh } from '../live/useMemoryRefresh';
import { CodeReader } from './CodeReader';
import { HitRow } from './HitRow';
import {
  DEFAULT_SCOPES,
  MODES,
  PROVENANCES,
  SCOPES,
  draftBase,
  formatTypedQuery,
  hasClientFilter,
  hasSearch,
  parseSearchParams,
  parseTypedQuery,
  serializeSearchParams,
  type ProvenanceFilter,
  type SearchState,
} from './grammar';
import { isNoteLoc, isReadableHit } from './loc';
import { useFacetedSearch } from './useFacetedSearch';

const DEBOUNCE_MS = 120;

/** The history state of the page's own write of what is typed to the address. */
const OWN_WRITE = 'search: written as typed';

export default function SearchPage() {
  const session = useReadySession();
  const [params, setParams] = useSearchParams();
  const state = useMemo(() => parseSearchParams(params), [params]);
  const [draft, setDraft] = useState(() => formatTypedQuery(state));
  const [cursor, setCursor] = useState(0);
  const [reader, setReader] = useState<{ hit: Hit; fromField: boolean } | null>(null);
  const address = params.toString();
  const { key, state: entry } = useLocation() as { key: string; state: unknown };
  const navigation = useNavigationType();
  const [seen, setSeen] = useState({ key, address });
  const field = useRef<HTMLInputElement>(null);
  const listId = useId();
  const searching = hasSearch(state) && state.q.trim().length > 0;
  const search = useFacetedSearch(searching ? state : null);
  const hits = search.hits;
  const names = useNamesAmongAll(
    useMemo(
      () => repositoriesIn(hits, search.result, reader?.hit ?? null),
      [hits, search.result, reader],
    ),
    search.error !== undefined,
  );
  // A write made elsewhere while the results are open: the search is run again and the
  // hits stay until its answer. The field and what is typed in it are not touched.
  useMemoryRefresh(search.refresh);
  const selected = Math.min(cursor, Math.max(hits.length - 1, 0));
  // That answer may put a hit above the selected one: the selection stays on its hit,
  // so Enter opens what the person chose. A hit that is gone leaves the place selected.
  const [seenHits, setSeenHits] = useState({ hits, refreshes: search.refreshes });
  if (seenHits.hits !== hits || seenHits.refreshes !== search.refreshes) {
    setSeenHits({ hits, refreshes: search.refreshes });
    if (seenHits.refreshes !== search.refreshes) {
      const at = sameHit(seenHits.hits, Math.min(cursor, seenHits.hits.length - 1), hits);
      if (at >= 0 && at !== cursor) setCursor(at);
    }
  }

  // By its key a navigation is seen also when it leads to the address already shown: the
  // page's own write in between may never have been. An entry left and reached again
  // before a render is the one still shown, and keeps what was typed and selected there.
  if (key !== seen.key) {
    setSeen({ key, address });
    // The page's own debounced write must not rewrite the field under the caret. It is
    // known by the navigation itself, a replacement: Back to the entry it wrote is not one.
    if (navigation !== NavigationType.Replace || entry !== OWN_WRITE) {
      setDraft(formatTypedQuery(state));
      // Back leads to another entry of the history, even one with the same address.
      if (address !== seen.address || navigation === NavigationType.Pop) {
        setCursor(0);
        setReader(null);
      }
    }
  }

  useEffect(() => {
    if (state.q) return;
    // Page focuses the h1 after a route change; the field takes focus after that.
    const id = window.setTimeout(() => {
      field.current?.focus();
    }, 0);
    return () => {
      window.clearTimeout(id);
    };
  }, [state.q]);

  useEffect(() => {
    const handle = window.setTimeout(() => {
      const next = parseTypedQuery(draft, draftBase(state));
      const serialized = serializeSearchParams(next).toString();
      if (serialized !== params.toString()) {
        setParams(serialized, { replace: true, state: OWN_WRITE });
      }
    }, DEBOUNCE_MS);
    return () => {
      window.clearTimeout(handle);
    };
  }, [draft, params, setParams, state]);

  // Move on each opening, even of the same hit, but never steal focus when a read finishes.
  const focusReader = useCallback(
    (pane: HTMLElement | null) => {
      if (!pane || !reader) return;
      pane.focus({ preventScroll: true });
      pane.scrollIntoView({ block: 'start' });
      return () => {
        // Back can remove the reader without going through Close.
        if (pane.contains(document.activeElement)) field.current?.focus();
      };
    },
    [reader],
  );

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented) return;
      if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp' && event.key !== 'Enter') return;
      const target = event.target;
      const inField = target === field.current;
      const inList = target instanceof HTMLElement && target.closest(`#${CSS.escape(listId)}`);
      if (!inField && !inList) return;
      if (hits.length === 0) return;
      const draftSynced =
        serializeSearchParams(parseTypedQuery(draft, draftBase(state))).toString() ===
        params.toString();
      if (search.loading || !draftSynced) return;
      if (event.key === 'ArrowDown') {
        event.preventDefault();
        setCursor((selected + 1) % hits.length);
      } else if (event.key === 'ArrowUp') {
        event.preventDefault();
        setCursor((selected - 1 + hits.length) % hits.length);
      } else {
        const focused =
          target instanceof HTMLElement
            ? target.closest<HTMLElement>(`#${CSS.escape(listId)} a, #${CSS.escape(listId)} button`)
            : null;
        const focusedIndex = focused?.id.startsWith(`${listId}-`)
          ? Number(focused.id.slice(listId.length + 1))
          : selected;
        const hit = hits[Number.isFinite(focusedIndex) ? focusedIndex : selected];
        if (!hit) return;
        if (isNoteLoc(hit.loc) && (inField || focused !== null)) {
          event.preventDefault();
          const link = document.getElementById(`${listId}-${String(focusedIndex)}`);
          link?.click();
        } else if (isReadableHit(hit)) {
          event.preventDefault();
          setReader({ hit, fromField: inField });
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
    };
  }, [draft, hits, listId, params, search.loading, selected, state]);

  const write = (next: SearchState) => {
    setParams(serializeSearchParams(next), { replace: true });
  };

  const vaultsSearched = search.result?.vaults ?? session.vaults.read;
  const client = hasClientFilter(state);
  // The same search on the map: every matching note, not only the hits listed here. As
  // typed, which the address and the hits follow a moment later.
  const onAtlas = searching ? atlasHref(parseTypedQuery(draft, draftBase(state))) : null;

  return (
    <Page
      title="Search"
      description="Notes, code and history, faceted by provenance, author, vault, date and drift."
    >
      <form
        role="search"
        onSubmit={(event) => {
          event.preventDefault();
          const next = parseTypedQuery(draft, draftBase(state));
          write(next);
        }}
      >
        <label className="sr-only" htmlFor="search-q">
          Search notes, code and history
        </label>
        <div className="flex items-center gap-2 rounded-md border border-line-control bg-surface px-3">
          <SearchIcon className="shrink-0 text-fg-subtle" />
          <input
            ref={field}
            id="search-q"
            data-search-field=""
            value={draft}
            onChange={(event) => {
              setDraft(event.target.value);
            }}
            placeholder="Search notes, code and history"
            className="h-10 w-full bg-transparent text-md text-fg placeholder:text-fg-subtle"
            spellCheck={false}
            autoComplete="off"
          />
        </div>
      </form>

      <FacetBar
        state={parseTypedQuery(draft, draftBase(state))}
        vaults={session.vaults.read}
        onChange={write}
      />

      {search.restarted ? (
        <p role="status" className="mt-4 text-md text-fg-muted">
          The listing restarted from the first page.
        </p>
      ) : null}

      {search.error ? (
        <div className="mt-4">
          <ServerError error={search.error} onRetry={search.reload} />
          {search.error.code === 'not_indexed' ? (
            <p className="mt-2 text-md text-fg-muted">The index cannot answer yet.</p>
          ) : null}
        </div>
      ) : null}

      <Banners result={search.result} names={names} />

      <div className="mt-4 flex flex-wrap items-center justify-between gap-2">
        <div aria-live="polite">
          {searching && !search.loading && hits.length > 0
            ? `${String(hits.length)} ${hits.length === 1 ? 'hit' : 'hits'} in ${vaultsSearched.join(', ')}`
            : null}
        </div>
        {onAtlas === null ? null : 'href' in onAtlas ? (
          <p className="flex flex-wrap items-center gap-2 text-sm text-fg-muted">
            <Link
              to={onAtlas.href}
              className="inline-flex h-9 items-center gap-2 rounded-md border border-line-control bg-surface px-3 text-md font-medium text-fg hover:bg-surface-2"
            >
              <AtlasIcon size={16} />
              Show on Atlas
            </Link>
            {state.scope.length > 1 ? 'Maps the matching notes; code and history stay here.' : null}
          </p>
        ) : (
          <p className="text-sm text-fg-muted">Not on Atlas: {onAtlas.why}</p>
        )}
      </div>

      {!searching ? (
        <EmptyState title="Search notes, code and history.">
          Type a query. Facets such as vault: or prov:stated narrow it.
        </EmptyState>
      ) : null}

      {searching && search.loading ? (
        <div className="mt-4">
          <LoadingState label="Searching" />
        </div>
      ) : null}

      {searching && !search.loading && hits.length === 0 && !search.error ? (
        <EmptyState title={`No hits for ${state.q}.`}>
          Searched {vaultsSearched.join(', ') || 'no vault'}.
        </EmptyState>
      ) : null}

      {hits.length > 0 ? (
        <ul id={listId} aria-label="Search results" className="mt-3 flex flex-col gap-2">
          {hits.map((hit, index) => (
            <li key={hitKey(hit, index)}>
              <HitRow
                hit={hit}
                query={state.q}
                mode={state.mode}
                asOf={state.as_of}
                active={index === selected}
                id={`${listId}-${String(index)}`}
                names={names}
                onOpenCode={(opened) => {
                  setReader({ hit: opened, fromField: false });
                }}
                onOpenNote={(opened) => {
                  if (!isNoteLoc(opened.loc)) return;
                  rememberNote({
                    vault: opened.loc.vault,
                    note: opened.loc.note,
                    title:
                      opened.loc.note.split('/').pop()?.replace(/\.md$/i, '') ?? opened.loc.note,
                  });
                }}
              />
            </li>
          ))}
        </ul>
      ) : null}

      {client && search.scanned > 0 ? (
        <p className="mt-3 text-sm text-fg-muted">
          Filtered in this view from {search.scanned} hits.
        </p>
      ) : null}

      {search.result?.more ? (
        <div className="mt-4">
          <Button onClick={search.more} disabled={search.loading}>
            More
          </Button>
        </div>
      ) : null}

      {reader ? (
        <CodeReader
          key={JSON.stringify(reader.hit.loc)}
          ref={focusReader}
          hit={reader.hit}
          names={names}
          onClose={() => {
            setReader(null);
            // A refresh may have reused the original link for a different line.
            const loc = JSON.stringify(reader.hit.loc);
            const index = reader.fromField
              ? -1
              : hits.findIndex(
                  (hit) => hit.scope === reader.hit.scope && JSON.stringify(hit.loc) === loc,
                );
            const link = index < 0 ? null : document.getElementById(`${listId}-${String(index)}`);
            (link ?? field.current)?.focus();
          }}
        />
      ) : null}
    </Page>
  );
}

/**
 * What a hit is a hit of, the same before and after its note or file changed: a line by
 * its id, code by its file and symbol or lines, a commit by its id.
 */
function hitPlace(hit: Hit): string {
  const loc = hit.loc;
  if (isNoteLoc(loc)) {
    return JSON.stringify(['note', loc.vault, loc.note, loc.line_id ?? loc.lines ?? null]);
  }
  if ('path' in loc) {
    return JSON.stringify(['code', loc.repo, loc.path, loc.symbol ?? loc.lines ?? null]);
  }
  return JSON.stringify(['commit', loc.repo, loc.commit]);
}

/**
 * Where the hit at `index` of `before` is in `after`, or -1 if it is gone. Several hits
 * can share a place (two in one symbol): the one whose location is unchanged, or else
 * the one that comes as far down among the hits of that place.
 */
function sameHit(before: readonly Hit[], index: number, after: readonly Hit[]): number {
  const was = before[index];
  if (!was) return -1;
  const place = hitPlace(was);
  const there = after.flatMap((hit, at) => (hitPlace(hit) === place ? [at] : []));
  const exact = JSON.stringify(was.loc);
  const unchanged = there.filter((at) => JSON.stringify(after[at]?.loc) === exact);
  if (unchanged.length === 1) return unchanged[0] ?? -1;
  const nth = before.slice(0, index).filter((hit) => hitPlace(hit) === place).length;
  return there[Math.min(nth, there.length - 1)] ?? -1;
}

function hitKey(hit: Hit, index: number): string {
  if (isNoteLoc(hit.loc)) return `${hit.loc.vault}:${hit.loc.note}:${hit.loc.line_id ?? index}`;
  if ('path' in hit.loc) return `${hit.loc.repo}:${hit.loc.path}:${String(index)}`;
  if ('commit' in hit.loc) return `${hit.scope}:${hit.loc.repo}:${hit.loc.commit}`;
  return String(index);
}

function FacetBar({
  state,
  vaults,
  onChange,
}: {
  state: SearchState;
  vaults: readonly string[];
  onChange: (next: SearchState) => void;
}) {
  const toggleScope = (scope: Scope) => {
    const has = state.scope.includes(scope);
    const next = has ? state.scope.filter((item) => item !== scope) : [...state.scope, scope];
    onChange({ ...state, scope: next.length > 0 ? next : [...DEFAULT_SCOPES] });
  };
  const toggleProv = (prov: ProvenanceFilter) => {
    const has = state.prov.includes(prov);
    onChange({
      ...state,
      prov: has ? state.prov.filter((item) => item !== prov) : [...state.prov, prov],
    });
  };
  return (
    <div className="mt-4 flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-fg-subtle uppercase">Scope</span>
        {SCOPES.map((scope) => (
          <Chip
            key={scope}
            pressed={state.scope.includes(scope)}
            onClick={() => {
              toggleScope(scope);
            }}
          >
            {scope}
          </Chip>
        ))}
        <span className="text-xs text-fg-subtle uppercase">Mode</span>
        {MODES.map((mode) => (
          <Chip
            key={mode}
            pressed={state.mode === mode}
            onClick={() => {
              onChange({ ...state, mode });
            }}
          >
            {mode}
          </Chip>
        ))}
        <span className="text-xs text-fg-subtle uppercase">Provenance</span>
        {PROVENANCES.map((prov) => (
          <Chip
            key={prov}
            pressed={state.prov.includes(prov)}
            onClick={() => {
              toggleProv(prov);
            }}
          >
            {prov}
          </Chip>
        ))}
        <Chip
          pressed={state.drift}
          onClick={() => {
            onChange({ ...state, drift: !state.drift });
          }}
        >
          drift
        </Chip>
        <Chip
          pressed={state.defect}
          onClick={() => {
            onChange({ ...state, defect: !state.defect });
          }}
        >
          defect
        </Chip>
        <Chip
          pressed={state.superseded}
          onClick={() => {
            onChange({ ...state, superseded: !state.superseded });
          }}
        >
          superseded
        </Chip>
        <Chip
          pressed={state.anchored}
          onClick={() => {
            onChange({ ...state, anchored: !state.anchored });
          }}
        >
          anchored
        </Chip>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-fg-subtle uppercase">Vault</span>
        {vaults.map((vault) => (
          <Chip
            key={vault}
            pressed={state.vault.includes(vault)}
            onClick={() => {
              const has = state.vault.includes(vault);
              onChange({
                ...state,
                vault: has ? state.vault.filter((item) => item !== vault) : [...state.vault, vault],
              });
            }}
          >
            {vault}
          </Chip>
        ))}
      </div>
      <details className="rounded-md border border-line bg-surface p-3">
        <summary className="cursor-pointer text-sm text-fg-muted">
          Author, path, category and dates
        </summary>
        <div className="mt-3 grid gap-3 sm:grid-cols-3">
          <TextField
            label="Author id"
            value={state.author.id ?? ''}
            onChange={(id) => {
              const author = { ...state.author };
              if (id) author.id = id;
              else delete author.id;
              onChange({ ...state, author });
            }}
          />
          <TextField
            label="Agent"
            value={state.author.agent ?? ''}
            onChange={(agent) => {
              const author = { ...state.author };
              if (agent) author.agent = agent;
              else delete author.agent;
              onChange({ ...state, author });
            }}
          />
          <TextField
            label="For"
            value={state.author.principal ?? ''}
            onChange={(principal) => {
              const author = { ...state.author };
              if (principal) author.principal = principal;
              else delete author.principal;
              onChange({ ...state, author });
            }}
          />
          <TextField
            label="Model"
            value={state.author.model ?? ''}
            onChange={(model) => {
              const author = { ...state.author };
              if (model) author.model = model;
              else delete author.model;
              onChange({ ...state, author });
            }}
          />
          <TextField
            label="Path"
            value={state.path}
            onChange={(path) => {
              onChange({ ...state, path });
            }}
          />
          <CategoryField
            value={state.cat}
            onChange={(cat) => {
              onChange({ ...state, cat });
            }}
          />
          <TextField
            label="Since"
            value={state.since}
            onChange={(since) => {
              onChange({ ...state, since });
            }}
          />
          <TextField
            label="Until"
            value={state.until}
            onChange={(until) => {
              onChange({ ...state, until });
            }}
          />
          <TextField
            label="As of"
            value={state.as_of}
            onChange={(as_of) => {
              onChange({ ...state, as_of });
            }}
          />
        </div>
        {state.cat.length > 0 && !(state.scope.length === 1 && state.scope[0] === 'notes') ? (
          <p className="mt-3 text-sm text-fg-muted">Category applies when scope is notes alone.</p>
        ) : null}
      </details>
    </div>
  );
}

function Chip({
  pressed,
  onClick,
  children,
}: {
  pressed: boolean;
  onClick: () => void;
  children: string;
}) {
  return (
    <button
      type="button"
      aria-pressed={pressed}
      onClick={onClick}
      className={`min-h-8 rounded-sm border px-2 py-1 text-sm ${
        pressed
          ? 'border-accent bg-accent-soft text-accent-soft-fg'
          : 'border-line-control bg-surface text-fg-muted hover:bg-surface-2'
      }`}
    >
      {children}
    </button>
  );
}

function parseCategories(text: string): string[] {
  return text
    .split(',')
    .map((part) => part.trim())
    .filter(Boolean);
}

function CategoryField({
  value,
  onChange,
}: {
  value: string[];
  onChange: (cat: string[]) => void;
}) {
  const joined = value.join(',');
  const [text, setText] = useState(joined);
  const [seen, setSeen] = useState(joined);
  if (joined !== seen) {
    setSeen(joined);
    if (parseCategories(text).join(',') !== joined) setText(joined);
  }
  const id = useId();
  return (
    <label className="flex flex-col gap-1 text-sm text-fg-muted" htmlFor={id}>
      Category
      <input
        id={id}
        value={text}
        onChange={(event) => {
          setText(event.target.value);
          onChange(parseCategories(event.target.value));
        }}
        className="h-10 rounded-md border border-line-control bg-surface px-2 text-md text-fg"
      />
    </label>
  );
}

function TextField({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
}) {
  const id = useId();
  return (
    <label className="flex flex-col gap-1 text-sm text-fg-muted" htmlFor={id}>
      {label}
      <input
        id={id}
        value={value}
        onChange={(event) => {
          onChange(event.target.value);
        }}
        className="h-10 rounded-md border border-line-control bg-surface px-2 text-md text-fg"
      />
    </label>
  );
}

type Answered =
  | {
      skipped?: { scope: string; filter: string }[];
      unindexed?: { repos?: string[]; notes?: true };
      partial?: { repo?: string; vault?: string; note?: string }[];
      cut?: true;
      match?: 'partial';
      resolved?: { input: string; commit: string; repo: string }[];
    }
  | undefined;

/** The repositories the page names: those of the hits, the banners and the code reader. */
function repositoriesIn(hits: readonly Hit[], result: Answered, reader: Hit | null): string[] {
  return [
    ...(reader ? [...hits, reader] : hits).flatMap((hit) =>
      isReadableHit(hit) ? hit.loc.repo : [],
    ),
    ...(result?.unindexed?.repos ?? []),
    ...(result?.partial ?? []).flatMap((part) => part.repo ?? []),
    ...(result?.resolved ?? []).map((resolved) => resolved.repo),
  ];
}

function Banners({ result, names }: { result: Answered; names: RepositoryNames }) {
  if (!result) return null;
  // One that names a repository has its id in the tooltip.
  const lines: { text: string; title?: string }[] = [];
  const say = (text: string) => lines.push({ text });
  const about = (repos: string[], text: string) => lines.push({ text, title: repos.join(', ') });
  for (const skip of result.skipped ?? []) {
    say(`Skipped ${skip.scope}: ${skip.filter}`);
  }
  if (result.unindexed?.notes) say('Notes are not indexed yet.');
  if (result.unindexed?.repos?.length) {
    const { repos } = result.unindexed;
    about(repos, `Unindexed repositories: ${repos.map(names.of).join(', ')}`);
  }
  for (const part of result.partial ?? []) {
    if (part.repo) about([part.repo], `Partial scan of ${names.of(part.repo)}`);
    else say(`Partial scan of ${part.vault ?? part.note ?? 'a source'}`);
  }
  if (result.cut) say('The answer was cut to the size cap.');
  if (result.match === 'partial') say('Partial match: not every word was found.');
  for (const resolved of result.resolved ?? []) {
    about(
      [resolved.repo],
      `${resolved.input} resolved to ${resolved.commit} in ${names.of(resolved.repo)}`,
    );
  }
  if (lines.length === 0) return null;
  return (
    <div
      role="status"
      className="mt-4 rounded-md border border-line bg-surface-2 p-3 text-md text-fg"
    >
      {lines.map(({ text, title }, i) => (
        <p key={`${String(i)} ${text}`} title={title}>
          {text}
        </p>
      ))}
    </div>
  );
}
