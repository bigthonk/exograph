// The results of a search on the map (design spec 8.1, "Search notes on this map"): the
// search and its count above, the list of matches and what they connect to on the left, and the
// same drawn on the right. Which of them is chosen is in the address, so Back from a
// note returns to it; Clear goes back to the overview the search took the place of.

import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router';

import { useApi } from '../../app/session-context';
import { Button } from '../../components/Button';
import { Page } from '../../components/Page';
import { ServerError } from '../../components/RetryLater';
import { EmptyState, LoadingState } from '../../components/states';
import { useCharacterKeys } from '../../keyboard/useCharacterKeys';
import { useMemoryRefresh } from '../../live/useMemoryRefresh';
import { formatTypedQuery, type SearchState } from '../../search/grammar';
import { ResultsToolbar } from '../AtlasToolbar';
import { ZOOM_STEP } from '../camera';
import { FindCode } from '../code/FindCode';
import { repositoryNames, RepositoryNamesContext } from '../code/names';
import type { CodePlace } from '../code/place';
import { useRepositories } from '../code/repositories';
import { asOfDay } from '../day';
import type { AtlasStore, Overview } from '../data';
import { noteKey } from '../layout';
import { HOME, atlasSearch, readAtlasLocation, type AtlasLocation } from '../url';
import { useFillHeight } from '../useFillHeight';
import { FocusList } from './FocusList';
import { FocusMap, type FocusMapHandle } from './FocusMap';
import { memoryOf, overviewIn, runOf, type Place } from './memory';
import type { FocusNode } from './reader';
import { addressOf } from './request';
import { SearchBar } from './SearchBar';
import { useFocusedSearch } from './useFocusedSearch';
import { countLine } from './words';

/** The filters of the overview that a search cannot carry, as its entry remembers them. */
function namesIn(state: unknown, what: 'filtersLeft' | 'unsearched'): string[] {
  const names = (state as Record<string, unknown> | null)?.[what];
  return Array.isArray(names) ? names.filter((name) => typeof name === 'string') : [];
}

export function FocusView({
  loc,
  state,
  store,
  overview,
  fieldFirst,
}: {
  loc: AtlasLocation;
  state: SearchState;
  store: AtlasStore;
  overview: Overview | null;
  /** The search was typed on the overview: its field keeps the focus. */
  fieldFirst: boolean;
}) {
  const api = useApi();
  const navigate = useNavigate();
  const location = useLocation();
  const day = loc.asOf === null ? null : asOfDay(loc.asOf);
  const badDate = loc.asOf !== null && day === null;
  const field = useRef<HTMLInputElement>(null);
  const map = useRef<FocusMapHandle>(null);
  const [scale, setScale] = useState(1);
  const { ref: frame, height } = useFillHeight(false);

  const run = runOf(location);
  // What is chosen in the results: another entry of the same search.
  const go = useCallback(
    (patch: Partial<AtlasLocation>) => {
      const search = atlasSearch({
        ...readAtlasLocation(new URLSearchParams(location.search)),
        ...patch,
      });
      if (search === location.search) return;
      const kept = location.state as Record<string, unknown> | null;
      void navigate({ pathname: '/atlas', search }, { state: { ...kept, run } });
    },
    [navigate, location.search, location.state, run],
  );
  const left = namesIn(location.state, 'filtersLeft');
  const unsearched = namesIn(location.state, 'unsearched');
  const overviewEntry = overviewIn(location.state);
  // Another search, or the same made again: it opens as a search does.
  const ask = (patch: Partial<AtlasLocation>, sameFolder: boolean) => {
    const search = atlasSearch({
      ...loc,
      vault: null,
      note: null,
      source: null,
      code: null,
      ...patch,
    });
    void navigate(
      { pathname: '/atlas', search },
      {
        replace: search === location.search,
        state: {
          filtersLeft: left,
          unsearched: sameFolder ? unsearched : [],
          ...(overviewEntry === null ? {} : { overview: overviewEntry }),
        },
      },
    );
  };
  // The overview as it was, on the day now shown, if it is one.
  const toOverview = (over: Partial<AtlasLocation>) => {
    const was = memoryOf(api).overviewOf(overviewEntry)?.search ?? '';
    const back = readAtlasLocation(new URLSearchParams(was));
    const asOf = badDate ? null : loc.asOf;
    void navigate(
      { pathname: '/atlas', search: atlasSearch({ ...back, asOf, ...over }) },
      { state: { overview: overviewEntry } },
    );
  };
  const clear = () => {
    toOverview({});
  };

  // The overview is read again too, so Clear does not put back an old one.
  useMemoryRefresh(() => {
    void store.refresh();
  });
  useEffect(() => {
    if (fieldFirst) field.current?.focus();
  }, [fieldFirst]);

  // The map's keys, while its toolbar or the list has the focus (spec 6).
  const keysHere = () => document.activeElement?.closest('[data-atlas-keys]') != null;
  const zoomIn = () => {
    if (keysHere()) map.current?.zoomBy(ZOOM_STEP);
  };
  useCharacterKeys({
    '+': zoomIn,
    '=': zoomIn,
    '-': () => {
      if (keysHere()) map.current?.zoomBy(1 / ZOOM_STEP);
    },
    '0': () => {
      if (keysHere()) map.current?.fit();
    },
  });

  return (
    <Page
      title="Atlas"
      wide
      description="The notes that match your search, and what connects them."
      actions={
        <ResultsToolbar
          zoom={scale}
          onPan={(dx, dy) => map.current?.pan(-dx, -dy)}
          onZoom={(factor) => map.current?.zoomBy(factor)}
          onFit={() => map.current?.fit()}
        />
      }
    >
      <div
        ref={frame}
        style={height ? { height } : undefined}
        className="flex min-h-[420px] flex-col overflow-x-hidden overflow-y-auto rounded-lg max-md:mb-10 max-md:h-auto! border border-line bg-surface shadow-sm"
      >
        <SearchBar
          state={state}
          field={field}
          onSearch={(next) => {
            const sameFolder = next.path === state.path && next.vault.join() === state.vault.join();
            ask({ ...HOME, ...addressOf(next), asOf: next.as_of || null }, sameFolder);
          }}
          onClear={clear}
        />
        <DateBar
          asOf={loc.asOf}
          day={day}
          onChange={(asOf) => {
            ask({ asOf }, true);
          }}
        />
        {unsearched.length > 0 ? (
          <p className="border-b border-line bg-warning-soft px-4 py-2 text-sm text-fg">
            {`Your folder filter keeps this search to one folder, so ${unsearched.join(', ')} ${unsearched.length === 1 ? 'was' : 'were'} not searched.`}
          </p>
        ) : null}
        {left.length > 0 ? (
          <p className="border-b border-line bg-warning-soft px-4 py-2 text-sm text-fg">
            {`Your map ${left.length === 1 ? 'filter' : 'filters'} “${left.join('”, “')}” cannot narrow a search, so these results may hold notes the overview hides.`}
          </p>
        ) : null}
        {badDate ? (
          <div className="p-4">
            <ServerError
              error={
                new Error(`“${loc.asOf ?? ''}” is not a date. Pick a date, or go back to now.`)
              }
            />
          </div>
        ) : (
          <Results
            // A new search starts at its top, and an old one's answer has no place in it.
            key={run}
            run={run}
            loc={loc}
            state={state}
            day={day}
            overview={overview}
            map={map}
            onScale={setScale}
            go={go}
            clear={clear}
            openCode={toOverview}
          />
        )}
      </div>
    </Page>
  );
}

function selectionOf(loc: AtlasLocation): string | null {
  if (loc.code) return loc.code;
  const path = loc.note ?? loc.source;
  return loc.vault !== null && path !== null ? noteKey(loc.vault, path) : null;
}

function Results({
  run,
  loc,
  state,
  day,
  overview,
  map,
  onScale,
  go,
  clear,
  openCode,
}: {
  run: string;
  loc: AtlasLocation;
  state: SearchState;
  day: string | null;
  overview: Overview | null;
  map: React.RefObject<FocusMapHandle | null>;
  onScale: (scale: number) => void;
  go: (patch: Partial<AtlasLocation>) => void;
  clear: () => void;
  openCode: (place: CodePlace) => void;
}) {
  const api = useApi();
  // Back from a note, or from another search: the results are where they were left.
  const [returning] = useState(() => memoryOf(api).focusOf(run) !== null);
  const [start] = useState(() => memoryOf(api).placeOf(run));
  const search = useFocusedSearch(state, day, run);
  const { answer, error } = search;
  const onPlace = useCallback(
    (place: Partial<Place>) => {
      memoryOf(api).keepPlace(run, place);
    },
    [api, run],
  );

  const wanted = selectionOf(loc);
  const selected = answer?.nodes.some((n) => n.key === wanted) ? wanted : null;
  const select = useCallback(
    (key: string | null) => {
      const node: FocusNode | undefined = answer?.nodes.find((n) => n.key === key);
      go({
        vault: node?.vault ?? null,
        note: node && node.kind !== 'source' && node.kind !== 'code' ? node.path : null,
        source: node?.kind === 'source' ? node.path : null,
        code: node?.anchor ?? null,
      });
    },
    [answer, go],
  );
  // Escape lets go of what is chosen, as on the overview.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented || selected === null) return;
      if (document.querySelector('[aria-modal="true"]')) return;
      event.preventDefault();
      select(null);
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
    };
  }, [selected, select]);

  const scope = useMemo(() => {
    const searched = answer?.vaults.length ? answer.vaults : state.vault;
    const matched = answer?.matchVaults ?? [];
    if (matched.length === 0 || answer?.moreMatches) return searched.join(', ');
    // A vault with nothing written in it, such as a new person's own, says nothing here,
    // unless a match is in it: the overview's count is without the notes in sources/.
    const written = new Map((overview?.vaults ?? []).map((v) => [v.id, v.notes]));
    const named = searched.filter((id) => written.get(id) !== 0 || matched.includes(id));
    return (named.length > 0 ? named : searched).join(', ');
  }, [answer, state.vault, overview]);

  const hits = answer?.nodes.filter((n) => n.kind === 'match').length ?? 0;
  const status = search.loading
    ? 'Searching the memory…'
    : answer
      ? `${countLine(answer)} for “${state.q}”${scope ? ` in ${scope}` : ''}`
      : '';
  return (
    <>
      <div className="flex min-h-9 flex-wrap items-center gap-x-4 border-b border-line px-4 py-2 text-sm text-fg">
        <p role="status" className="font-medium">
          {status}
        </p>
        {search.growing ? <p className="text-fg-muted">Reading more…</p> : null}
      </div>
      {answer?.partialMatch && hits > 0 ? (
        <Notice>No note holds every word. These hold the most of them.</Notice>
      ) : null}
      {answer?.notices.map((text) => (
        <Notice key={text}>{text}</Notice>
      ))}
      {answer?.failed ? (
        <div className="border-b border-line p-3">
          <p className="mb-2 text-sm text-fg">
            {`Some connections of ${answer.failed.titles.slice(0, 5).join(', ')}${
              answer.failed.titles.length > 5
                ? ` and ${String(answer.failed.titles.length - 5)} more`
                : ''
            } could not be read.`}
          </p>
          <ServerError error={answer.failed.error} onRetry={search.retry} />
        </div>
      ) : null}
      {error ? (
        <div className="p-4">
          <ServerError error={error} onRetry={search.retry} />
        </div>
      ) : null}
      {search.loading ? (
        <div className="p-6">
          <LoadingState label="Searching" lines={4} />
        </div>
      ) : null}
      {answer && hits === 0 ? (
        <div className="min-h-0 flex-1 overflow-y-auto">
          <EmptyState
            title={
              answer.moreMatches
                ? `No matches for “${state.q}” so far.`
                : `No notes match “${state.q}”.`
            }
            action={<Button onClick={clear}>Clear search</Button>}
          >
            {`Searched ${scope || 'every vault you can read'}${day === null ? '' : `, as it was on ${day}`}. ${
              answer.moreMatches
                ? 'The filters left out every match read so far, and there are more to read.'
                : `This field searches notes only; code is looked for below.${adviceFor(state)}`
            }`}
            {answer.moreMatches ? (
              <button
                type="button"
                onClick={search.showMoreMatches}
                className="ml-2 text-accent underline underline-offset-2"
              >
                Look further
              </button>
            ) : null}
          </EmptyState>
          {answer.moreMatches ? null : (
            <CodeBelow
              // As it is now: the form may have come and gone as the memory changed.
              offer={memoryOf(api).placeOf(run).code ?? state.q}
              pastDate={day !== null}
              overview={overview}
              onAsk={(code) => {
                onPlace({ code });
              }}
              onOpen={openCode}
            />
          )}
        </div>
      ) : null}
      {answer && hits > 0 ? (
        <div className="flex min-h-72 flex-1 max-md:flex-col-reverse">
          <FocusList
            answer={answer}
            state={state}
            asOf={loc.asOf}
            day={day}
            selected={selected}
            growing={search.growing}
            returning={returning}
            start={start}
            onPlace={onPlace}
            onSelect={select}
            onMore={search.showMoreOf}
            onMoreMatches={search.showMoreMatches}
          />
          <div className="relative min-h-0 min-w-0 flex-1 max-md:h-84 max-md:flex-none">
            <FocusMap
              ref={map}
              answer={answer}
              selected={selected}
              onSelect={select}
              onMore={search.showMoreOf}
              onScale={onScale}
              start={start}
              onPlace={onPlace}
            />
          </div>
        </div>
      ) : null}
    </>
  );
}

/** Find code where no note matches. It calls the repositories what the overview does. */
function CodeBelow({
  offer,
  pastDate,
  overview,
  onAsk,
  onOpen,
}: {
  offer: string;
  pastDate: boolean;
  overview: Overview | null;
  onAsk: (text: string) => void;
  onOpen: (place: CodePlace) => void;
}) {
  const { list } = useRepositories(true);
  const names = useMemo(
    () => repositoryNames([...(overview?.reefs ?? []), ...list.map((r) => r.id)]),
    [overview, list],
  );
  return (
    <section aria-label="In the code" className="mx-auto -mt-4 max-w-md px-3 pb-8">
      <RepositoryNamesContext value={names}>
        <FindCode place={null} offer={offer} onAsk={onAsk} onOpen={onOpen} />
      </RepositoryNamesContext>
      {pastDate ? (
        <p className="px-3 pt-2 text-sm text-fg-muted">
          Code is found as it is now. The date applies to the notes.
        </p>
      ) : null}
    </section>
  );
}

/** What else to try for notes, of what the search has: words to drop, filters to remove. */
function adviceFor(state: SearchState): string {
  const words = state.q.trim().split(/\s+/).length > 1;
  const filters = formatTypedQuery({ ...state, q: '', as_of: '' }) !== '';
  if (words && filters) return ' Try fewer words, or remove a filter from the field.';
  if (words) return ' Try fewer words.';
  return filters ? ' Try removing a filter from the field.' : '';
}

function Notice({ children }: { children: string }) {
  return (
    <p className="border-b border-line bg-warning-soft px-4 py-2 text-sm text-fg">{children}</p>
  );
}

/** The day the results are of, and the way to another: named, so it is not a filter. */
function DateBar({
  asOf,
  day,
  onChange,
}: {
  asOf: string | null;
  day: string | null;
  onChange: (asOf: string | null) => void;
}) {
  const id = useId();
  return (
    <div
      className={`flex flex-wrap items-center gap-2 border-b px-4 py-1 text-sm ${
        asOf === null ? 'border-line' : 'border-warning bg-warning-soft'
      }`}
    >
      <label htmlFor={id} className="text-fg-muted">
        As of
      </label>
      <input
        id={id}
        type="date"
        value={day ?? ''}
        onChange={(event) => {
          if (event.target.value) onChange(event.target.value);
        }}
        className="min-h-8 rounded-md border border-line-control bg-surface px-2 py-1 text-sm text-fg"
      />
      {asOf === null ? (
        <span className="text-fg-muted">Now. Pick a date to search the memory as it was.</span>
      ) : (
        <>
          <Button
            className="min-h-8"
            onClick={() => {
              onChange(null);
            }}
          >
            Now
          </Button>
          <span className="text-fg">
            {`Lines and connections that held on ${day ?? asOf}. Titles are today’s.`}
          </span>
        </>
      )}
    </div>
  );
}
