// The code of one repository, on the Atlas's canvas (design spec 8.1): its directories,
// files and symbols as tiles, one level at a time, with the details of the place beside
// them. It covers the map, which stays as it was left underneath. Everything here comes
// from the code index, so it is the same whether or not a note points at the code.

import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Link as RouterLink } from 'react-router';

import type { ApiClient, ApiError } from '../../api/client';
import type { MapChild, SymbolInfo } from '../../api/generated';
import { useToolQuery } from '../../api/hooks';
import { useApi } from '../../app/session-context';
import { Button } from '../../components/Button';
import { ServerError } from '../../components/RetryLater';
import { EmptyState, LoadingState } from '../../components/states';
import { usePagedList, type FetchPage } from '../../components/usePagedList';
import { useMemoryRefresh } from '../../live/useMemoryRefresh';
import { anchorsOf, definitionsOf, notesOfSymbol, notesUnder, type Anchor } from './anchors';
import { FileDetails, PlaceDetails, SymbolDetails, type Links } from './CodeDetails';
import { KindIcon } from './icons';
import { useRepositoryNames } from './names';
import {
  baseName,
  childTowards,
  crumbsOf,
  placeKey,
  placeOfDefinition,
  type CodePlace,
} from './place';
import { RepositoryId } from './RepositoryId';
import { Restarted } from './Restarted';
import { Structure } from './Structure';
import { Tiles, type More, type Tile } from './Tiles';

/** What `map` may answer with at first, in tokens (four bytes each), and at most. */
const MAP_BUDGET = 8000;
const MAP_BUDGET_MAX = 20000;
const OUTLINE_PAGE = 100;
/** Anchors read for one level, to mark its tiles with and to list beside them. */
const LINKS = 200;

type Open = (place: CodePlace) => void;

function bytesText(bytes: number): string {
  if (bytes < 1000) return `${String(bytes)} bytes`;
  const [n, unit] = bytes < 1_000_000 ? [bytes / 1000, 'KB'] : [bytes / 1_000_000, 'MB'];
  return `${n < 10 ? n.toFixed(1) : String(Math.round(n))} ${unit}`;
}

function filesText(files: number): string {
  return `${files.toLocaleString()} ${files === 1 ? 'file' : 'files'}`;
}

/** The key of the tile that shows a place in the level it is in. */
function tileKey(place: CodePlace): string {
  return place.symbol === null ? (place.path ?? '') : symbolKey(place.symbol, place.at);
}

function symbolKey(symbol: string, line: number | null): string {
  return `${symbol}@${String(line ?? '')}`;
}

/** The key among `tiles` that shows `place`, also when it does not say its line. */
function tileOf(tiles: readonly Tile[], place: CodePlace): string | null {
  const key = tileKey(place);
  if (tiles.some((t) => t.key === key)) return key;
  if (place.symbol === null) return null;
  return tiles.find((t) => t.key.startsWith(symbolKey(place.symbol ?? '', null)))?.key ?? null;
}

/** The place shown, and the place under it that was shown before, when going up. */
interface Trail {
  place: CodePlace;
  from: CodePlace | null;
}

export function CodeView({
  place,
  arrived,
  pastDate,
  onOpen,
  onClose,
}: {
  place: CodePlace;
  /** The page opened here, so its own heading has the focus. */
  arrived: boolean;
  /** The Atlas shows a past day, which the code does not follow. */
  pastDate: boolean;
  onOpen: Open;
  /** Back to the map. */
  onClose: () => void;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  const container = containerOf(place);
  const [trail, setTrail] = useState<Trail>({ place, from: null });
  if (placeKey(trail.place) !== placeKey(place)) {
    setTrail({ place, from: place.symbol === null ? childTowards(place, trail.place) : null });
  }
  // The level the heading was given the focus for: a symbol opened from its own file's
  // tiles leaves the focus on its tile.
  const level = placeKey(container);
  const announced = useRef(arrived ? level : null);
  useEffect(() => {
    if (announced.current === level) return;
    announced.current = level;
    heading.current?.focus();
  }, [level]);

  const repository = useRepositoryNames().of(place.repo);
  const crumbs = crumbsOf(place, repository);
  return (
    <section
      aria-label={`Code of ${repository}`}
      data-atlas-code=""
      className="absolute inset-0 z-10 flex flex-col bg-bg"
    >
      <header className="border-b border-line bg-surface px-4 py-2">
        <nav aria-label="Code path">
          <ol role="list" className="flex flex-wrap items-center gap-1 text-md">
            <li>
              <button type="button" onClick={onClose} className={CRUMB}>
                Atlas map
              </button>
            </li>
            {crumbs.map((crumb, i) => (
              <li key={placeKey(crumb.place)} className="flex min-w-0 items-center gap-1">
                <span aria-hidden="true" className="text-fg-subtle">
                  ›
                </span>
                {i === crumbs.length - 1 ? (
                  <h2
                    ref={heading}
                    tabIndex={-1}
                    aria-current="location"
                    title={crumb.place.path === null ? crumb.place.repo : undefined}
                    className="px-1 text-md font-semibold break-all text-fg"
                  >
                    {crumb.text}
                  </h2>
                ) : (
                  <button
                    type="button"
                    title={crumb.place.path === null ? crumb.place.repo : undefined}
                    onClick={() => {
                      onOpen(crumb.place);
                    }}
                    className={CRUMB}
                  >
                    {crumb.text}
                  </button>
                )}
              </li>
            ))}
          </ol>
        </nav>
      </header>
      {pastDate ? (
        <p className="border-b border-line bg-warning-soft px-4 py-2 text-sm text-fg">
          Code and its links are shown as they are now. The date applies to the notes on the map.
        </p>
      ) : null}
      <Level
        key={level}
        container={container}
        place={place}
        from={trail.from}
        onOpen={onOpen}
        onClose={onClose}
      />
    </section>
  );
}

const CRUMB =
  'rounded-md px-1 text-left break-all text-accent underline underline-offset-2 hover:text-accent-hover';

/** The repository, directory or file a place is in: what the canvas shows. */
function containerOf(place: CodePlace): CodePlace {
  return { ...place, symbol: null, at: null };
}

interface LevelProps {
  container: CodePlace;
  place: CodePlace;
  from: CodePlace | null;
  onOpen: Open;
  onClose: () => void;
}

function Level(props: LevelProps) {
  const { container, place, from, onClose } = props;
  // A symbol is in a file. Of a path alone, `map` says whether it is a directory: it
  // refuses a file, naming its argument.
  const [startedInFile] = useState(place.symbol !== null);
  const node = container.path === null ? container.repo : `${container.repo}/${container.path}`;
  const map = useToolQuery('map', startedInFile ? null : { node, budget_tokens: MAP_BUDGET });
  // The rest of a long directory is a question of its own: what is shown stays while it is
  // on its way, and when it fails.
  const [wantsRest, setWantsRest] = useState(false);
  // So is the child to go back to, when the first answer was cut before it.
  if (
    !wantsRest &&
    from !== null &&
    map.data?.truncated === true &&
    !map.data.children.some((child) => child.node === `${from.repo}/${from.path ?? ''}`)
  ) {
    setWantsRest(true);
  }
  const rest = useToolQuery('map', wantsRest ? { node, budget_tokens: MAP_BUDGET_MAX } : null);
  const links: Links = useToolQuery('links', {
    repo: container.repo,
    ...(container.path === null ? {} : { path: container.path }),
    kind: ['anchor'],
    limit: LINKS,
    verbosity: 'detailed',
  });
  useMemoryRefresh(() => {
    map.refresh();
    rest.refresh();
    links.refresh();
  });
  const anchors = useMemo(() => anchorsOf(links.data?.edges), [links.data]);
  const refused = map.error?.code === 'invalid_argument' && map.error.field === 'node';
  if (container.path !== null && (startedInFile || refused)) {
    return <FileLevel {...props} path={container.path} links={links} anchors={anchors} />;
  }
  if (map.error) {
    return (
      <Failure
        repository={container.repo}
        error={map.error}
        onRetry={map.reload}
        onClose={onClose}
      />
    );
  }
  if (!map.data) return <Waiting />;
  const answer = rest.data ?? map.data;
  return (
    <DirectoryLevel
      {...props}
      items={answer.children}
      links={links}
      anchors={anchors}
      notice={rest.error ? <ServerError error={rest.error} onRetry={rest.reload} /> : null}
      more={
        map.data.truncated && !rest.data && !rest.error
          ? {
              label: 'Load more',
              loading: rest.loading,
              load: () => {
                setWantsRest(true);
              },
            }
          : null
      }
      cut={answer.truncated && rest.data !== undefined}
    />
  );
}

function DirectoryLevel({
  container,
  from,
  items,
  links,
  anchors,
  notice,
  more,
  cut,
  onOpen,
}: LevelProps & {
  items: readonly MapChild[];
  links: Links;
  anchors: readonly Anchor[];
  notice: ReactNode;
  more: More | null;
  /** The server has told of all it will at once, and there is more. */
  cut: boolean;
}) {
  const tiles = useMemo(() => {
    const at = container.repo.length + 1;
    return items
      .flatMap((child): Tile[] => {
        if (child.kind !== 'dir' && child.kind !== 'file') return [];
        const path = child.node.slice(at);
        return [
          {
            key: path,
            kind: child.kind,
            name: baseName(path),
            detail:
              child.kind === 'dir'
                ? `${filesText(child.files)}, ${bytesText(child.bytes)}`
                : bytesText(child.bytes),
            notes: notesUnder(anchors, path),
          },
        ];
      })
      .sort((a, b) => (a.kind === b.kind ? 0 : a.kind === 'dir' ? -1 : 1));
  }, [items, anchors, container.repo]);
  const repository = useRepositoryNames().of(container.repo);
  const files = items.reduce((n, child) => n + child.files, 0);
  const what = container.path === null ? 'Repository' : 'Directory';
  return (
    <Frame
      notice={notice}
      canvas={
        tiles.length === 0 ? (
          <EmptyState icon={<KindIcon kind="repo" />} title="No files here">
            {container.path === null
              ? 'This repository is indexed, and it holds no files.'
              : 'This directory holds no indexed files.'}
          </EmptyState>
        ) : (
          <div className="flex flex-col">
            {/* Keep the roving file list first in the keyboard order. */}
            <div id="directory-list">
              <Tiles
                tiles={tiles}
                label={`In ${container.path ?? repository}`}
                selected={null}
                notesCut={links.data?.more === true}
                focusOn={from === null ? null : tileOf(tiles, from)}
                onOpen={(path) => {
                  onOpen({ ...container, path });
                }}
                more={more}
                after={
                  cut ? (
                    <p className="text-sm text-fg-muted">
                      The server lists no more of this directory at once. Find code opens the other
                      files that have text by path.
                    </p>
                  ) : null
                }
              />
            </div>
            <div id="code-graph" className="order-first">
              <Structure
                key={container.path ?? container.repo}
                items={items}
                repo={container.repo}
                anchors={anchors}
                partial={links.data?.more === true}
                open={(path) => onOpen({ ...container, path })}
              />
            </div>
          </div>
        )
      }
      details={
        <PlaceDetails
          title={container.path ?? repository}
          repository={container.path === null ? container.repo : null}
          kind={more || cut ? what : `${what}, ${filesText(files)}`}
          links={links}
        />
      }
    />
  );
}

function outline(api: ApiClient): FetchPage<{ repo: string; path: string }, SymbolInfo> {
  return async ({ repo, path }, page, signal) => {
    const answer = await api.call(
      'symbol',
      { op: 'outline', repo: [repo], path, limit: OUTLINE_PAGE, verbosity: 'detailed', ...page },
      { signal },
    );
    return {
      items: answer.symbols ?? [],
      more: answer.more,
      cursor: answer.cursor,
      cut: answer.cut,
    };
  };
}

function symbolTile(symbol: SymbolInfo, anchors: readonly Anchor[]): Tile {
  const name = symbol.loc.symbol ?? symbol.name;
  const refs = symbol.refs ?? 0;
  return {
    key: symbolKey(name, symbol.loc.lines?.[0] ?? null),
    kind: 'symbol',
    name,
    detail:
      refs === 0
        ? symbol.kind
        : `${symbol.kind}, ${refs.toLocaleString()} ${refs === 1 ? 'reference' : 'references'}`,
    code: symbol.signature,
    notes: notesOfSymbol(anchors, symbol.loc),
  };
}

function FileLevel({
  container,
  place,
  from,
  path,
  links,
  anchors,
  onOpen,
  onClose,
}: LevelProps & { path: string; links: Links; anchors: readonly Anchor[] }) {
  const api = useApi();
  const fetch = useMemo(() => outline(api), [api]);
  const list = usePagedList({ repo: container.repo, path }, fetch, { pageSize: OUTLINE_PAGE });
  // The symbol shown or, on the way up from one, the tile to go back to.
  const named = place.symbol === null ? from : place;
  const name = named?.symbol ?? null;
  const definitions = useToolQuery(
    'symbol',
    name === null
      ? null
      : {
          op: 'definitions',
          name,
          repo: [place.repo],
          path,
          limit: 50,
          verbosity: 'detailed',
        },
  );
  useMemoryRefresh(() => {
    list.refreshQuietly();
    definitions.refresh();
  });
  const shown = list.items;
  const found = definitions.data?.symbols;
  // That symbol has its tile even when the outline has not come to it.
  const symbols = useMemo(() => {
    const placeOf = (s: SymbolInfo) => placeKey(placeOfDefinition(s.loc));
    const listed = new Set(shown.map(placeOf));
    const own = named === null ? [] : definitionsOf(found, named);
    const all = [...own.filter((s) => !listed.has(placeOf(s))), ...shown];
    // Two of one name on one line are one place.
    return [...new Map(all.map((s) => [placeOf(s), s])).values()];
  }, [shown, found, named]);
  const tiles = useMemo(() => symbols.map((s) => symbolTile(s, anchors)), [symbols, anchors]);

  const details = useRef<HTMLHeadingElement>(null);
  const symbol = place.symbol;
  useEffect(() => {
    const heading = details.current;
    if (symbol === null || heading === null) return;
    const panel = heading.closest('aside');
    if (panel) panel.scrollTop = 0;
    // Where the details are under the tiles, or what had the focus is gone with the last
    // symbol's details, the focus goes to the details, which also brings them in view.
    const under = panel !== null && panel.offsetTop > 0;
    if (under || document.activeElement === document.body) heading.focus();
  }, [symbol, place.at]);

  if (list.error && list.items.length === 0) {
    return (
      <Failure
        repository={container.repo}
        error={list.error}
        onRetry={list.reload}
        onClose={onClose}
      />
    );
  }
  if (list.loading && list.items.length === 0) return <Waiting />;
  return (
    <Frame
      // Trying a page again goes on from the last one: the place in the listing is kept.
      notice={
        list.error ? (
          <ServerError error={list.error} onRetry={list.loadMore} />
        ) : list.restarted && !list.loading ? (
          <Restarted />
        ) : null
      }
      canvas={
        tiles.length === 0 ? (
          <EmptyState icon={<KindIcon kind="file" />} title="No symbols in this file">
            The index found no function, type or other definition in it. Its text is in the details.
          </EmptyState>
        ) : (
          <Tiles
            tiles={tiles}
            label={`Symbols in ${path}`}
            selected={symbol === null ? null : tileOf(tiles, place)}
            notesCut={links.data?.more === true}
            focusOn={from === null ? null : tileOf(tiles, from)}
            onOpen={(key) => {
              const chosen = symbols[tiles.findIndex((t) => t.key === key)];
              if (chosen) onOpen(placeOfDefinition(chosen.loc));
            }}
            more={
              list.more
                ? {
                    label: 'Load more symbols',
                    loading: list.loadingMore || list.loading,
                    load: list.loadMore,
                  }
                : null
            }
          />
        )
      }
      details={
        symbol === null ? (
          <FileDetails place={{ ...container, path }} links={links} />
        ) : (
          <SymbolDetails
            place={{ ...place, path, symbol }}
            definitions={definitions}
            links={links}
            heading={details}
            onOpen={onOpen}
          />
        )
      }
      status={symbol === null ? '' : `Details of ${symbol} are shown.`}
    />
  );
}

/** The tiles, and the details beside them, or under them where there is less room. */
function Frame({
  notice,
  canvas,
  details,
  status = '',
}: {
  /** Said over the tiles, however many of them are drawn. */
  notice?: ReactNode;
  canvas: ReactNode;
  details: ReactNode;
  status?: string;
}) {
  // A notice that goes, with its Try again, leaves the focus where the listing is.
  const listing = useRef<HTMLDivElement>(null);
  const noticed = Boolean(notice);
  const had = useRef(noticed);
  useEffect(() => {
    if (had.current && !noticed && document.activeElement === document.body) {
      listing.current?.focus({ preventScroll: true });
    }
    had.current = noticed;
  }, [noticed]);
  return (
    <div className="relative flex min-h-0 flex-1 min-[1101px]:has-[[data-expanded=true]]:[&>aside]:hidden max-[1100px]:flex-col max-[1100px]:overflow-y-auto">
      <div
        ref={listing}
        tabIndex={-1}
        data-code-panel=""
        className="min-w-0 flex-1 overflow-y-auto max-[1100px]:flex-none max-[1100px]:overflow-visible"
      >
        {notice ? <div className="px-4 pt-4">{notice}</div> : null}
        {canvas}
      </div>
      <aside
        aria-labelledby="atlas-code-details"
        className="w-96 shrink-0 overflow-y-auto border-l border-line bg-surface max-[1100px]:w-full max-[1100px]:overflow-visible max-[1100px]:border-t max-[1100px]:border-l-0"
      >
        {details}
      </aside>
      <p role="status" className="sr-only">
        {status}
      </p>
    </div>
  );
}

function Waiting() {
  return (
    <div className="p-4">
      <LoadingState label="Loading the code" lines={5} />
    </div>
  );
}

/** Why there is no code to show, and of which repository. */
function Failure({ repository, ...why }: { repository: string } & Parameters<typeof Why>[0]) {
  return (
    <div className="overflow-y-auto">
      <Why {...why} />
      <div className="px-4 pb-4 text-center">
        <RepositoryId id={repository} />
      </div>
    </div>
  );
}

/** Told apart: not there, not indexed yet, or a failure. */
function Why({
  error,
  onRetry,
  onClose,
}: {
  error: ApiError;
  onRetry: () => void;
  onClose: () => void;
}) {
  if (error.code === 'not_found') {
    return (
      <EmptyState
        icon={<KindIcon kind="repo" />}
        title="Not in the code index"
        action={<Button onClick={onClose}>Back to the map</Button>}
      >
        No repository, directory or file of this name is indexed. It may have been renamed or
        removed.
      </EmptyState>
    );
  }
  if (error.code === 'not_indexed') {
    return (
      <EmptyState
        icon={<KindIcon kind="repo" />}
        title="Not indexed yet"
        action={<Button onClick={onRetry}>Try again</Button>}
      >
        This repository is configured, and its code shows here once the server has indexed it.{' '}
        <RouterLink
          to="/status"
          className="rounded-sm text-accent underline underline-offset-2 hover:text-accent-hover"
        >
          Status
        </RouterLink>{' '}
        says how far that is.
      </EmptyState>
    );
  }
  return (
    <div className="p-4">
      <ServerError error={error} onRetry={onRetry} />
    </div>
  );
}
