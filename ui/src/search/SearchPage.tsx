// Faceted search (design spec 8.2 and 13.3). The field carries data-search-field so /
// focuses it. Facets live in the URL. Up, Down and Enter move and open hits.

import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import {
  Link,
  NavigationType,
  useLocation,
  useNavigationType,
  useSearchParams,
} from 'react-router';

import type { CodeLoc, CommitLoc, Hit, Scope } from '../api/generated';
import { useNamesAmongAll, type RepositoryNames } from '../atlas/code/names';
import { atlasHref } from '../atlas/focus/request';
import { useApi, useReadySession } from '../app/session-context';
import { rememberNote } from '../command/recent';
import { Button } from '../components/Button';
import { AtlasIcon, SearchIcon } from '../components/icons';
import { Page } from '../components/Page';
import { ServerError } from '../components/RetryLater';
import { EmptyState, LoadingState } from '../components/states';
import { useLocalDay } from '../briefing/rediscovery/day';
import { useMemoryRefresh } from '../live/useMemoryRefresh';
import { CodeReader } from './CodeReader';
import { hitsDay } from './filters';
import { GroupNotes } from './GroupNotes';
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
import { findMark, markOf, memoryOf } from './memory';
import { indexOfOpened, locKey, readOpened, withOpened, type Opened } from './opened';
import { countOrigins, readGrouped, withGrouped, type HitGroup } from './origins';
import { useFacetedSearch } from './useFacetedSearch';
import { useOrigins } from './useOrigins';
import { usePlace, type Arrival } from './usePlace';

const DEBOUNCE_MS = 120;

/** The history state of the page's own write to the address: of what is typed and opened. */
const OWN_WRITE = 'search: written by the page';

const NONE_UNFOLDED: readonly string[] = [];

export default function SearchPage() {
  const api = useApi();
  const session = useReadySession();
  const [params, setParams] = useSearchParams();
  const address = params.toString();
  // What is searched, apart from what is open in the reader: opening it searches nothing.
  const searched = serializeSearchParams(parseSearchParams(params)).toString();
  const state = useMemo(() => parseSearchParams(new URLSearchParams(searched)), [searched]);
  const opened = useMemo(() => readOpened(new URLSearchParams(address)), [address]);
  const reading = opened !== null;
  // Nor for how the hits are listed.
  const grouped = useMemo(() => readGrouped(new URLSearchParams(address)), [address]);
  /** The address of a search, with the hits listed as they are. */
  const addressOf = useCallback(
    (search: string, open: Opened | null) => withOpened(withGrouped(search, grouped), open),
    [grouped],
  );
  const [draft, setDraft] = useState(() => formatTypedQuery(state));
  const [cursor, setCursor] = useState(0);
  // Counts the results opened here; 0 for a reader that came with the address.
  const [openings, setOpenings] = useState(0);
  const { key, state: entry } = useLocation() as { key: string; state: unknown };
  const navigation = useNavigationType();
  const [seen, setSeen] = useState({ key, address, searched });
  const arrive = (): Arrival | null => {
    const place = memoryOf(api).placeOf(key);
    return place || opened ? { place } : null;
  };
  const [arrival, setArrival] = useState(arrive);
  const [landed, setLanded] = useState(arrival === null);
  // Whether the reader open was opened from the field, where Close leads back to.
  const [fromField, setFromField] = useState(arrival?.place?.fromField ?? false);
  // The groups whose hits are all listed.
  const [unfolded, setUnfolded] = useState(arrival?.place?.unfolded ?? NONE_UNFOLDED);
  // Counts the entries come to: each reads its own results, of the same search too.
  const [visit, setVisit] = useState(0);
  // Another search was typed, and the results shown are those of the one before.
  const [outdated, setOutdated] = useState(false);
  const field = useRef<HTMLInputElement>(null);
  const pane = useRef<HTMLElement>(null);
  const listId = useId();
  const searching = hasSearch(state) && state.q.trim().length > 0;
  const search = useFacetedSearch(searching ? state : null, arrival?.place?.pages || null, visit);
  const hits = search.hits;
  // Which lines still hold changes at midnight, with the results open.
  const localDay = useLocalDay();
  // The links between lines are those of today: they say nothing of a past day.
  const origins = useOrigins(hits, search.listing, grouped && state.as_of === '', localDay);
  const { groups } = origins;
  const day = hitsDay(hits, state.as_of);
  const keys = useMemo(() => hitKeys(hits), [hits]);
  const names = useNamesAmongAll(
    useMemo(
      () => [
        ...repositoriesIn(hits, search.result, opened?.loc ?? null),
        ...(groups ?? []).flatMap(({ origin }) =>
          (origin?.places ?? []).flatMap((place) => ('repo' in place ? place.repo : [])),
        ),
      ],
      [groups, hits, search.result, opened],
    ),
    search.error !== undefined,
  );
  // A write made elsewhere while the results are open: the search is run again and the
  // hits stay until its answer. The field and what is typed in it are not touched.
  useMemoryRefresh(search.refresh);
  const selected = Math.min(cursor, Math.max(hits.length - 1, 0));
  // That answer, or one asked for again, may put a hit above the selected one: the selection
  // stays on its hit, so Enter opens what the person chose. A hit that is gone leaves the
  // place selected.
  const [seenHits, setSeenHits] = useState(hits);
  if (seenHits !== hits) {
    setSeenHits(hits);
    const was = markOf(seenHits, Math.min(cursor, seenHits.length - 1));
    const at = was ? findMark(was, hits) : cursor;
    if (at !== cursor) setCursor(at);
  }

  // The selected result is never folded away: its group is listed whole. Which one is
  // selected among other hits is known only after the above.
  const around =
    seenHits === hits ? groups?.find((group) => group.hits.includes(selected)) : undefined;

  // By its key a navigation is seen also when it leads to the address already shown: the
  // page's own write in between may never have been. An entry left and reached again
  // before a render is the one still shown, and keeps what was typed and selected there.
  if (key !== seen.key) {
    setSeen({ key, address, searched });
    // The page's own write must not rewrite the field under the caret. It is known by the
    // navigation itself, a replacement: Back to the entry it wrote is not one.
    const own = navigation === NavigationType.Replace && entry === OWN_WRITE;
    if (!own) setDraft(formatTypedQuery(state));
    if (own) {
      // Another search was typed: it starts at its first result, and there is nothing of the
      // one before to go back to.
      if (searched !== seen.searched) {
        setCursor(0);
        setArrival(null);
        setLanded(true);
        setOutdated(true);
      }
    } else if (address !== seen.address || navigation !== NavigationType.Replace) {
      // Another entry of the history, even with the same address, is another visit.
      const next = arrive();
      setArrival(next);
      setLanded(next === null);
      setVisit(visit + 1);
      setCursor(0);
      setOpenings(0);
      setFromField(next?.place?.fromField ?? false);
      setUnfolded(next?.place?.unfolded ?? NONE_UNFOLDED);
      setOutdated(false);
    }
  } else if (outdated && !search.loading) {
    // Whatever was chosen in the results of the search before is not a choice among these.
    setOutdated(false);
    setCursor(0);
    setUnfolded(NONE_UNFOLDED);
  } else if (
    !landed &&
    !search.loading &&
    // The groups fold results away: it is gone back to among those that will be listed.
    !origins.pending &&
    !(search.error && arrival?.place?.selected)
  ) {
    // With no result to go back to, only a reader, a search that fails is not waited for.
    setLanded(true);
    const mark = arrival?.place?.selected;
    const at = mark ? findMark(mark, hits) : opened ? indexOfOpened(opened, hits) : 0;
    setCursor(Math.max(at, 0));
  } else if (around && around.hits[0] !== selected && !unfolded.includes(around.key)) {
    setUnfolded([...unfolded, around.key]);
  }

  // The hits listed, by their index, in the order they are listed in.
  const listed = useMemo(
    () => groups?.flatMap((group) => shownOf(group, unfolded)) ?? hits.map((_, index) => index),
    [groups, hits, unfolded],
  );

  // Not while there is only a part of what was left: that is what is kept, until the person
  // chooses something in this one.
  const again = search.loading && !outdated && hits.length > 0 && arrival?.place;
  const there =
    landed && (again || (!search.loading && (hits.length > 0 || !search.error || reading)));
  // What is still to be read counts as well: all of it while it is asked for again, and after
  // a failure unless there was a result to go back to, and the person chose another.
  const partial = again || (search.error && !arrival?.place?.selected);
  const pages = Math.max(search.pages, partial ? (arrival?.place?.pages ?? 0) : 0);
  const shown = useMemo(
    () => (there ? { pages, selected: markOf(hits, selected), fromField, unfolded } : null),
    [fromField, hits, pages, selected, there, unfolded],
  );
  const { readerLoaded, retried, wentOn } = usePlace({
    entry: key,
    arrival,
    landed,
    shown,
    row: `${listId}-${String(selected)}`,
    reading,
    pane,
  });

  useEffect(() => {
    // The reader has the focus, or gets it with the results.
    if (state.q || reading) return;
    // Page focuses the h1 after a route change; the field takes focus after that.
    const id = window.setTimeout(() => {
      field.current?.focus();
    }, 0);
    return () => {
      window.clearTimeout(id);
    };
  }, [reading, state.q]);

  useEffect(() => {
    const handle = window.setTimeout(() => {
      const next = parseTypedQuery(draft, draftBase(state));
      const serialized = addressOf(serializeSearchParams(next).toString(), opened);
      if (serialized !== address) {
        setParams(serialized, { replace: true, state: OWN_WRITE });
      }
    }, DEBOUNCE_MS);
    return () => {
      window.clearTimeout(handle);
    };
  }, [address, addressOf, draft, opened, setParams, state]);

  /** The person selects a result: of a part of the results, too, if there is no more. */
  const choose = useCallback(
    (index: number) => {
      setCursor(index);
      setLanded(true);
      wentOn();
    },
    [wentOn],
  );

  const openCode = useCallback(
    (hit: Hit, index: number, inField: boolean) => {
      if (!isReadableHit(hit)) return;
      choose(index);
      setOpenings((n) => n + 1);
      setFromField(inField);
      const next = addressOf(searched, { loc: hit.loc, scope: hit.scope });
      if (next !== address) setParams(next, { replace: true, state: OWN_WRITE });
    },
    [address, addressOf, choose, searched, setParams],
  );

  // Move on each opening, even of the same hit, but never steal focus when a read finishes.
  // A reader that came with the address is gone to with the results (usePlace).
  const focusReader = useCallback(
    (element: HTMLElement | null) => {
      if (!element) return;
      pane.current = element;
      if (openings > 0) {
        element.focus({ preventScroll: true });
        element.scrollIntoView({ block: 'start' });
      }
      return () => {
        pane.current = null;
        // Back can remove the reader without going through Close.
        if (element.contains(document.activeElement)) field.current?.focus();
      };
    },
    [openings],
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
        serializeSearchParams(parseTypedQuery(draft, draftBase(state))).toString() === searched;
      if (search.loading || !draftSynced) return;
      const focused =
        target instanceof HTMLElement
          ? target.closest<HTMLElement>(`#${CSS.escape(listId)} a, #${CSS.escape(listId)} button`)
          : null;
      const focusedIndex = focused?.id.startsWith(`${listId}-`)
        ? Number(focused.id.slice(listId.length + 1))
        : selected;
      // In the list the keys go by the result that has the focus, and take it along.
      const index = Number.isFinite(focusedIndex) ? focusedIndex : selected;
      const move = (by: number) => {
        const to = listed[(listed.indexOf(index) + by + listed.length) % listed.length] ?? index;
        choose(to);
        if (inList) document.getElementById(`${listId}-${String(to)}`)?.focus();
      };
      if (event.key === 'ArrowDown') {
        event.preventDefault();
        move(1);
      } else if (event.key === 'ArrowUp') {
        event.preventDefault();
        move(-1);
      } else {
        // The links and buttons under a result do what they say.
        if (focused && !focused.id.startsWith(`${listId}-`)) return;
        const hit = hits[index];
        if (!hit) return;
        if (isNoteLoc(hit.loc) && (inField || focused !== null)) {
          event.preventDefault();
          const link = document.getElementById(`${listId}-${String(focusedIndex)}`);
          link?.click();
        } else if (isReadableHit(hit)) {
          event.preventDefault();
          openCode(hit, index, inField);
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
    };
  }, [choose, draft, hits, listId, listed, openCode, search.loading, searched, selected, state]);

  const write = (next: SearchState) => {
    const written = serializeSearchParams(next).toString();
    // Another search closes the reader.
    setParams(addressOf(written, written === searched ? opened : null), { replace: true });
  };

  /** Lists the hits by origin, or by rank again. Nothing is searched. */
  const regroup = () => {
    setParams(withOpened(withGrouped(searched, !grouped), opened), {
      replace: true,
      state: OWN_WRITE,
    });
  };
  const toggle = (group: HitGroup) => {
    if (!unfolded.includes(group.key)) {
      setUnfolded([...unfolded, group.key]);
      return;
    }
    setUnfolded(unfolded.filter((key) => key !== group.key));
    if (group.hits.includes(selected)) choose(group.hits[0] ?? 0);
  };
  const goTo = (index: number) => {
    // Its group is unfolded for it, before it can have the focus.
    flushSync(() => {
      choose(index);
    });
    document.getElementById(`${listId}-${String(index)}`)?.focus();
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
        <div className="flex items-center gap-2 rounded-md border border-line-control bg-surface px-3 has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-focus">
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
            className="min-h-10 w-full bg-transparent py-1 text-md text-fg outline-none placeholder:text-fg-subtle"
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
          <ServerError
            error={search.error}
            onRetry={() => {
              retried();
              search.reload();
            }}
          />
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
          {searching && !search.loading && groups && hits.length > 0 ? (
            <p className="text-sm text-fg-muted">{originCount(groups)}</p>
          ) : null}
        </div>
        {onAtlas === null ? null : (
          <div className="flex flex-wrap items-center gap-2 text-sm text-fg-muted">
            <button
              type="button"
              aria-pressed={grouped}
              onClick={regroup}
              className={`min-h-9 rounded-md border px-3 py-1 text-md font-medium ${
                grouped
                  ? 'border-accent bg-accent-soft text-accent-soft-fg'
                  : 'border-line-control bg-surface text-fg hover:bg-surface-2'
              }`}
            >
              Group by origin
            </button>
            {'href' in onAtlas ? (
              <>
                <Link
                  to={onAtlas.href}
                  className="inline-flex min-h-9 items-center gap-2 rounded-md border border-line-control bg-surface px-3 py-1 text-md font-medium text-fg hover:bg-surface-2"
                >
                  <AtlasIcon size={16} />
                  Show on Atlas
                </Link>
                {state.scope.length > 1 ? (
                  <p>Maps the matching notes; code and history stay here.</p>
                ) : null}
              </>
            ) : (
              <p>Not on Atlas: {onAtlas.why}</p>
            )}
          </div>
        )}
      </div>

      {searching && grouped ? (
        <p className="mt-1 text-sm text-fg-muted">
          {state.as_of === ''
            ? 'One origin can hold different claims, and separate origins are not proved independent.'
            : 'Not grouped for a past day: the links between lines are those of today.'}
        </p>
      ) : null}

      {origins.error ? (
        <div className="mt-3">
          <p className="mb-2 text-md text-fg-muted">
            Some origins could not be read. None is looked up again until you try again.
          </p>
          <ServerError error={origins.error} onRetry={origins.retry} />
        </div>
      ) : null}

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
          {(groups ?? [null]).flatMap((group) =>
            (group ? shownOf(group, unfolded) : listed).map((index) => {
              const hit = hits[index];
              return hit ? (
                <li
                  key={keys[index]}
                  className={group && index !== group.hits[0] ? 'ms-6' : undefined}
                  // The result that has the focus is the one selected. Gone to while the rest is
                  // asked for again, or its origins are, it is chosen over the one to go back to.
                  onFocus={() => {
                    if (search.loading || origins.pending) choose(index);
                    else setCursor(index);
                  }}
                >
                  <HitRow
                    hit={hit}
                    query={state.q}
                    mode={state.mode}
                    asOf={state.as_of}
                    day={day}
                    active={index === selected}
                    id={`${listId}-${String(index)}`}
                    names={names}
                    rank={group ? index + 1 : undefined}
                    onOpenCode={(code) => {
                      openCode(code, index, false);
                    }}
                    onOpenNote={({ loc }) => {
                      if (!isNoteLoc(loc)) return;
                      choose(index);
                      rememberNote({
                        vault: loc.vault,
                        note: loc.note,
                        title: loc.note.split('/').pop()?.replace(/\.md$/i, '') ?? loc.note,
                      });
                    }}
                  />
                  {group && index === group.hits[0] ? (
                    <GroupNotes
                      group={group}
                      hits={hits}
                      names={names}
                      open={unfolded.includes(group.key)}
                      onToggle={() => {
                        toggle(group);
                      }}
                      onGoTo={goTo}
                    />
                  ) : null}
                </li>
              ) : null;
            }),
          )}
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

      {opened ? (
        <CodeReader
          key={locKey(opened.loc)}
          ref={focusReader}
          loc={opened.loc}
          names={names}
          onLoaded={readerLoaded}
          onClose={() => {
            // A refresh may have reused the original link for a different line.
            const index = fromField ? -1 : indexOfOpened(opened, hits);
            const link = index < 0 ? null : document.getElementById(`${listId}-${String(index)}`);
            (link ?? field.current)?.focus();
            setParams(addressOf(searched, null), { replace: true, state: OWN_WRITE });
          }}
        />
      ) : null}
    </Page>
  );
}

/** The hits of a group that are listed. */
function shownOf(group: HitGroup, unfolded: readonly string[]): readonly number[] {
  return unfolded.includes(group.key) ? group.hits : group.hits.slice(0, 1);
}

/** What the grouped view found. The hits it knows no origin of are not left out of it. */
function originCount(groups: readonly HitGroup[]): string {
  const states = groups.flatMap(({ hits, origin }) => hits.map(() => origin?.state ?? null));
  const count = (wanted: string) => states.filter((state) => state === wanted).length;
  const some = (n: number, what: string) => (n > 0 ? `, ${String(n)} ${what}` : '');
  if (states.includes(null)) return 'Looking up their recorded origins…';
  const origins = countOrigins(groups);
  return `${String(origins)} recorded ${origins === 1 ? 'origin' : 'origins'} among ${String(count('traced'))} of them${some(count('none'), 'that cite nothing')}${some(count('gap') + count('failed'), 'not fully known')}${some(count('apart'), 'of code, history or whole notes')}`;
}

/** One key for each hit: equal lines of a note have one id, and are told apart by order. */
function hitKeys(hits: readonly Hit[]): string[] {
  const seen = new Map<string, number>();
  return hits.map((hit, index) => {
    const key = hitKey(hit, index);
    const nth = seen.get(key) ?? 0;
    seen.set(key, nth + 1);
    return nth === 0 ? key : `${key} ${String(nth)}`;
  });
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
        className="min-h-10 rounded-md border border-line-control bg-surface px-2 py-1 text-md text-fg"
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
        className="min-h-10 rounded-md border border-line-control bg-surface px-2 py-1 text-md text-fg"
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
function repositoriesIn(
  hits: readonly Hit[],
  result: Answered,
  reader: CodeLoc | CommitLoc | null,
): string[] {
  return [
    ...hits.flatMap((hit) => (isReadableHit(hit) ? hit.loc.repo : [])),
    ...(reader ? [reader.repo] : []),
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
