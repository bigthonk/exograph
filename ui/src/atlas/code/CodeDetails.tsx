// The details beside the code view (design spec 8.1): where the place is, its text, what
// refers to it in the code, and, apart from those, the notes that link to it. What the
// notes lack is said here and never stands in the way of the code. Of a symbol, each
// linked line also says whether a newer line has replaced it (README.md).

import { useCallback, useId, useMemo, useRef, useState, type ReactNode, type Ref } from 'react';
import { Link as RouterLink } from 'react-router';

import type { ApiClient } from '../../api/client';
import type { CodeLoc, Drift, Link, NoteLoc, SymbolEdge, SymbolInfo } from '../../api/generated';
import { useToolQuery, type ToolQuery } from '../../api/hooks';
import { useApi } from '../../app/session-context';
import { usePagedList, type FetchPage } from '../../components/usePagedList';
import { Button } from '../../components/Button';
import { ServerError } from '../../components/RetryLater';
import { LoadingState } from '../../components/states';
import { useMemoryRefresh } from '../../live/useMemoryRefresh';
import {
  anchorFor,
  AuthorChip,
  codeReaderHref,
  DriftChip,
  inspectHref,
  LineText,
  parseLine,
  shortOid,
  SupersededMark,
  textParts,
} from '../../provenance';
import {
  anchorsOf,
  definitionsOf,
  lineKey,
  linesOfSymbol,
  openAnchors,
  type LinkedLine,
} from './anchors';
import { CodeText } from './CodeText';
import { placeOfLoc, type CodePlace } from './place';
import { RepositoryId } from './RepositoryId';
import { Restarted } from './Restarted';
import { codeText, lineIn, lineRead, readInPart, standingOf } from './standing';

/** Lines of text the panel shows; the code reader has the rest. */
const TEXT_LINES = 120;
const REFERENCES = 30;
const NOTES = 8;
/** Linked lines whose note is read at once, one call each; the others wait to be asked. */
const CHECKED = NOTES;
/** Lines that replace one line, read at once. */
const REPLACEMENTS = 3;

const LINK_TEXT =
  'rounded-sm text-accent underline underline-offset-2 hover:text-accent-hover break-words';

function Section({ title, children }: { title: string; children: ReactNode }) {
  const id = useId();
  return (
    <section aria-labelledby={id} className="flex flex-col gap-2">
      <h4 id={id} className="text-xs text-fg-subtle uppercase">
        {title}
      </h4>
      {children}
    </section>
  );
}

function noteName(note: string): string {
  return (note.split('/').pop() ?? note).replace(/\.md$/, '');
}

/** What a line says, without the anchors: the place they name is the one shown. */
function wording(raw: string): string {
  return textParts(parseLine(raw).body)
    .filter((part) => part.kind !== 'anchor')
    .map((part) => part.text)
    .join('')
    .trim();
}

/** When a linked line is asked whether a newer one replaces it: at once, or on request. */
type Check = 'now' | 'on request';

const UNKNOWN = 'Whether a newer line replaces this one is not known.';

/** A small button inside a line's row. */
function RowButton({ onClick, children }: { onClick: () => void; children: ReactNode }) {
  return (
    <Button className="h-7 self-start px-2 text-sm" onClick={onClick}>
      {children}
    </Button>
  );
}

/**
 * For a block whose button goes away when it is pressed: the focus moves to the block, and
 * from then on what the block comes to say is read out. Before anyone asked, it is not:
 * eight rows that load together would all speak at once.
 */
function useAnswerInPlace<T extends HTMLElement>() {
  const box = useRef<T>(null);
  const [asked, setAsked] = useState(false);
  const stay = useCallback(() => {
    setAsked(true);
    box.current?.focus();
  }, []);
  return [box, asked ? ('polite' as const) : undefined, stay] as const;
}

/**
 * A line that replaces a linked one. It is named and linked only once it was read as the
 * caller: of one that cannot be read, nothing is shown but that it is recorded.
 */
function Replacement({ loc }: { loc: NoteLoc }) {
  const args = lineRead(loc);
  const read = useToolQuery('read', args);
  useMemoryRefresh(read.refresh);
  const found = read.data ? lineIn(read.data, loc) : undefined;
  const record = found && read.data ? standingOf(found.line, found.raw, read.data) : undefined;
  const [box, live, stay] = useAnswerInPlace<HTMLLIElement>();
  const again = () => {
    read.reload();
    stay();
  };
  return (
    <li ref={box} tabIndex={-1} aria-live={live} className="flex flex-col gap-1">
      {args === null ? (
        <span>
          A line that replaces it is recorded, but the server shortened where it is, so it cannot be
          read from here.
        </span>
      ) : read.error?.code === 'not_found' ? (
        <>
          <span>
            A line that replaces it is recorded, but it cannot be read here now. It may have moved,
            or it may be outside what you can read.
          </span>
          <RowButton onClick={again}>Try again</RowButton>
        </>
      ) : read.error ? (
        <>
          <span>A line that replaces it is recorded, but reading it failed.</span>
          <ServerError error={read.error} onRetry={again} />
        </>
      ) : !read.data ? (
        <span>Reading the line that replaces it…</span>
      ) : !found || !record ? (
        <span>
          A line that replaces it is recorded, but it is not{' '}
          {readInPart(read.data)
            ? 'in the part of its note that was read'
            : 'where the index placed it'}
          .
        </span>
      ) : (
        <>
          <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <RouterLink
              to={inspectHref({ vault: loc.vault, note: loc.note, line: loc.line_id })}
              className={LINK_TEXT}
            >
              {noteName(loc.note)}
              {/* The line it replaces is often in the same note, under the same name. */}
              <span className="sr-only">: the line that replaces it</span>
            </RouterLink>
            <span>{loc.vault}</span>
            {record.replaced ? <SupersededMark /> : null}
          </span>
          {found.raw === undefined ? null : (
            <span className="line-clamp-3 text-md text-fg">
              <LineText text={wording(found.raw)} />
            </span>
          )}
          <span>
            {record.text}
            {record.by.length > 0
              ? ' A newer line replaces this one too: open it to follow the chain.'
              : null}
          </span>
        </>
      )}
    </li>
  );
}

/**
 * Whether a newer line replaces the linked line at `loc`, and what the comparison of the
 * code allows one to say. What could not be read is said to be unknown, never to be none.
 */
function Standing({
  loc,
  drift,
  check,
}: {
  loc: NoteLoc;
  /** The drift of the anchor into the repository shown, when `links` gave that anchor. */
  drift: Drift['drift'] | undefined;
  check: Check;
}) {
  const [wanted, setWanted] = useState(check === 'now');
  const args = lineRead(loc);
  const read = useToolQuery('read', wanted ? args : null);
  useMemoryRefresh(read.refresh);
  const found = read.data ? lineIn(read.data, loc) : undefined;
  const record = found && read.data ? standingOf(found.line, found.raw, read.data) : undefined;
  const code = codeText(drift, record?.replaced ?? false);
  const label = useId();
  const [box, live, stay] = useAnswerInPlace<HTMLDivElement>();
  const again = () => {
    read.reload();
    stay();
  };
  return (
    <div
      ref={box}
      tabIndex={-1}
      aria-live={live}
      className="flex flex-col gap-1 text-sm text-fg-muted"
      data-standing={record?.state}
    >
      {args === null ? (
        <span>
          The server did not say in full where this line is, so its note was not read. {UNKNOWN}
        </span>
      ) : !wanted ? (
        <>
          <span>Not checked for a replacement yet.</span>
          <RowButton
            onClick={() => {
              setWanted(true);
              stay();
            }}
          >
            Check this line
          </RowButton>
        </>
      ) : read.error?.code === 'not_found' ? (
        <>
          <span>
            Its note cannot be read here now: it may have moved, or it may be outside what you can
            read. {UNKNOWN}
          </span>
          <RowButton onClick={again}>Try again</RowButton>
        </>
      ) : read.error ? (
        <>
          <span>Its note could not be read. {UNKNOWN}</span>
          <ServerError error={read.error} onRetry={again} />
        </>
      ) : !read.data ? (
        <span>Checking for a replacement…</span>
      ) : !record ? (
        <span>
          The line is not{' '}
          {readInPart(read.data)
            ? 'in the part of its note that was read'
            : 'where the index placed it in its note'}
          . {UNKNOWN}
        </span>
      ) : (
        <>
          <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
            {record.replaced ? <SupersededMark /> : null}
            <span>{record.text}</span>
          </span>
          {record.by.length > 0 ? (
            <div className="flex flex-col gap-1 border-l-2 border-line pl-3">
              <span id={label} className="text-xs text-fg-subtle uppercase">
                Replacement
              </span>
              <ul role="list" aria-labelledby={label} className="flex flex-col gap-2">
                {record.by.slice(0, REPLACEMENTS).map((by) => (
                  <Replacement key={lineKey(by)} loc={by} />
                ))}
              </ul>
              {record.by.length > REPLACEMENTS ? (
                <span>
                  And {String(record.by.length - REPLACEMENTS)} more: the Inspector lists every line
                  that replaces it.
                </span>
              ) : null}
              {record.shortened ? (
                <span>
                  The server shortened this line’s record, so others that replace it may be missing
                  here.
                </span>
              ) : null}
            </div>
          ) : (
            <span>
              {record.shortened
                ? 'The server shortened this line’s record, so a line that replaces it may be missing here.'
                : 'No newer line replaces it, among the notes you can read.'}
            </span>
          )}
        </>
      )}
      {code === null ? null : <span>{code}</span>}
    </div>
  );
}

function NoteLine({
  loc,
  link,
  check,
}: {
  loc: NoteLoc;
  link: Link | null;
  /** Given for a line linked to a symbol: whether it still stands is said under it. */
  check?: Check | undefined;
}) {
  return (
    <li className="flex flex-col gap-1 py-2">
      <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <RouterLink
          to={inspectHref({ vault: loc.vault, note: loc.note, line: loc.line_id })}
          className={LINK_TEXT}
        >
          {noteName(loc.note)}
        </RouterLink>
        <span className="text-sm text-fg-muted">{loc.vault}</span>
        {link?.by ? <AuthorChip author={link.by} /> : null}
        {link?.drift ? <DriftChip drift={link.drift.drift} /> : null}
      </span>
      {link?.text ? (
        <span className="line-clamp-3">
          <LineText text={wording(link.text)} />
        </span>
      ) : null}
      {check === undefined ? null : <Standing loc={loc} drift={link?.drift?.drift} check={check} />}
    </li>
  );
}

function NoteLines({ lines, standing }: { lines: readonly LinkedLine[]; standing: boolean }) {
  const [all, setAll] = useState(false);
  const shown = all ? lines : lines.slice(0, NOTES);
  return (
    <>
      {standing ? (
        <p className="text-sm text-fg-muted">
          These lines refer to this code. A link does not show that the code does what a line says,
          now or when it was written.
        </p>
      ) : null}
      <ul role="list" className="flex flex-col divide-y divide-line">
        {shown.map(({ loc, anchor }, i) => (
          <NoteLine
            key={lineKey(loc)}
            loc={loc}
            link={anchor?.link ?? null}
            check={standing ? (i < CHECKED ? 'now' : 'on request') : undefined}
          />
        ))}
      </ul>
      {shown.length < lines.length ? (
        <Button
          className="self-start"
          onClick={() => {
            setAll(true);
          }}
        >
          Show all {lines.length}
        </Button>
      ) : null}
    </>
  );
}

type Unsure = 'loading' | 'failed' | 'cut';

const UNSURE = {
  failed: 'Other notes link to this file. Whether they are about these lines could not be read.',
  cut: 'Other notes link to lines of this file that have moved, perhaps to those not shown here.',
};

/** The notes that link here, in a section that also says when there are none. */
export function LinkedNotes({
  links,
  lines,
  unsure = null,
  standing = false,
}: {
  links: ToolQuery<{ more: boolean; edges?: Link[] }>;
  lines: readonly LinkedLine[];
  /** Why it is not known whether some links to the file are to the symbol shown. */
  unsure?: Unsure | null;
  /** Say of each line whether a newer one replaces it: of a symbol's lines. */
  standing?: boolean;
}) {
  const waiting = links.loading || unsure === 'loading';
  return (
    <Section title="Linked notes">
      {links.error ? <ServerError error={links.error} onRetry={links.reload} /> : null}
      {lines.length > 0 ? (
        <NoteLines lines={lines} standing={standing} />
      ) : links.error ? null : waiting ? (
        <LoadingState label="Loading the linked notes" lines={2} />
      ) : unsure !== null ? null : (
        <p className="text-md text-fg-muted">
          {links.data?.more
            ? 'No linked notes in the part the server listed.'
            : 'No linked notes yet.'}
        </p>
      )}
      {unsure === 'failed' || unsure === 'cut' ? (
        <p className="text-sm text-fg-muted">{UNSURE[unsure]}</p>
      ) : null}
      {links.data?.more ? (
        <p className="text-sm text-fg-muted">
          More notes link to this code than the server listed at once. Open a file or a symbol to
          narrow them down.
        </p>
      ) : null}
    </Section>
  );
}

/** Lines whose author was served this code before writing them: evidence, not a link. */
function ReadBefore({ place, symbol }: { place: CodePlace; symbol: CodeLoc | null }) {
  const evidence = useToolQuery('links', {
    repo: place.repo,
    ...(place.path === null ? {} : { path: place.path }),
    kind: ['evidence'],
    limit: 50,
    verbosity: 'detailed',
  });
  useMemoryRefresh(evidence.refresh);
  const [read, earlier] = useMemo(() => {
    let other = false;
    const seen = new Map<string, LinkedLine & { anchor: null; link: Link }>();
    for (const link of evidence.data?.edges ?? []) {
      if (!('note' in link.from) || !('path' in link.to)) continue;
      // Of a symbol: only what was served of its own lines, which can be told while the
      // file is as it was then.
      const at = link.to.lines;
      if (symbol?.lines && at) {
        if (link.to.commit !== symbol.commit) {
          other = true;
          continue;
        }
        if (at[1] < symbol.lines[0] || at[0] > symbol.lines[1]) continue;
      }
      seen.set(lineKey(link.from), { loc: link.from, anchor: null, link });
    }
    return [[...seen.values()], other] as const;
  }, [evidence.data, symbol]);
  // What could not be read, or was not listed, is not the same as none.
  const unlisted = symbol !== null && evidence.data?.more === true;
  if (read.length === 0 && !evidence.error && !unlisted && !earlier) return null;
  return (
    <Section title="Read before writing">
      {evidence.error ? <ServerError error={evidence.error} onRetry={evidence.reload} /> : null}
      {read.length > 0 ? (
        <p className="text-sm text-fg-muted">
          Lines written in a session that had read this code. They do not link to it.
        </p>
      ) : unlisted ? (
        <p className="text-sm text-fg-muted">
          None in the part of this file’s evidence the server listed.
        </p>
      ) : null}
      {earlier ? (
        <p className="text-sm text-fg-muted">
          Other sessions had read this file at another commit, where these lines may have been
          elsewhere.
        </p>
      ) : null}
      <ul role="list" className="flex flex-col divide-y divide-line empty:hidden">
        {read.slice(0, NOTES).map(({ loc, link }) => (
          <NoteLine key={lineKey(loc)} loc={loc} link={link} />
        ))}
      </ul>
      {read.length > NOTES || (read.length > 0 && evidence.data?.more) ? (
        <p className="text-sm text-fg-muted">
          {evidence.data?.more ? 'And more' : `And ${String(read.length - NOTES)} more`} lines.
        </p>
      ) : null}
    </Section>
  );
}

function references(api: ApiClient): FetchPage<CodePlace & { symbol: string }, SymbolEdge> {
  return async (place, page, signal) => {
    const answer = await api.call(
      'symbol',
      {
        op: 'references',
        name: place.symbol,
        repo: [place.repo],
        ...(place.path === null ? {} : { path: place.path }),
        limit: REFERENCES,
        verbosity: 'detailed',
        ...page,
      },
      { signal },
    );
    return { items: answer.edges ?? [], more: answer.more, cursor: answer.cursor, cut: answer.cut };
  };
}

const KIND_WORD: Record<SymbolEdge['kind'], string> = {
  call: 'Called',
  import: 'Imported',
  type: 'Used as a type',
};

/** References the index resolved from code to the definition: structure, not notes. */
function References({
  place,
  definition,
  onOpen,
}: {
  place: CodePlace & { symbol: string };
  definition: SymbolInfo;
  onOpen: (place: CodePlace) => void;
}) {
  const api = useApi();
  const fetch = useMemo(() => references(api), [api]);
  const list = usePagedList({ ...place, at: null }, fetch, { pageSize: REFERENCES });
  useMemoryRefresh(list.refreshQuietly);
  const { loc } = definition;
  // `name` matches the tail of a qualified name too: only those to this definition.
  const mine = list.items.filter(
    ({ to }) =>
      to.symbol === loc.symbol && to.path === loc.path && to.lines?.[0] === loc.lines?.[0],
  );
  return (
    <Section title="References in the code">
      {list.error ? (
        <ServerError
          error={list.error}
          onRetry={list.items.length > 0 ? list.loadMore : list.reload}
        />
      ) : null}
      {list.loading ? <LoadingState label="Loading the references" lines={2} /> : null}
      {list.restarted && !list.loading ? <Restarted /> : null}
      {mine.length > 0 ? (
        <ul role="list" className="flex flex-col divide-y divide-line">
          {mine.map((edge, i) => (
            <li
              // One line can refer to it twice.
              key={JSON.stringify([edge.from, edge.kind, i])}
              className="flex flex-col gap-1 py-2 text-sm text-fg-muted"
            >
              <span>
                {KIND_WORD[edge.kind]} in{' '}
                <button
                  type="button"
                  onClick={() => {
                    onOpen(placeOfLoc(edge.from));
                  }}
                  className={`${LINK_TEXT} text-left font-mono text-mono`}
                >
                  {edge.from.symbol ?? edge.from.path}
                </button>
              </span>
              <span className="break-all">
                {edge.from.symbol ? edge.from.path : 'outside any symbol'}
                {edge.from.lines ? `, line ${String(edge.from.lines[0])}` : ''}
              </span>
              {edge.text ? (
                <span className="line-clamp-2 font-mono text-mono break-words text-fg">
                  {edge.text.trim()}
                </span>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      {!list.loading && !list.error && mine.length === 0 && !list.more ? (
        <p className="text-md text-fg-muted">The index resolved no reference to it.</p>
      ) : null}
      {!list.loading && mine.length === 0 && list.more ? (
        <p className="text-md text-fg-muted">
          None in the part listed: those are to other symbols whose name ends the same.
        </p>
      ) : null}
      {list.more ? (
        <Button className="self-start" onClick={list.loadMore} aria-disabled={list.loadingMore}>
          {list.loadingMore ? 'Loading more…' : 'Show more references'}
        </Button>
      ) : null}
      {mine.length > 0 && !list.more ? (
        <p className="text-sm text-fg-muted">
          These are the references the index could resolve; there may be others.
        </p>
      ) : null}
    </Section>
  );
}

function Panel({
  title,
  kind,
  heading,
  children,
}: {
  title: string;
  kind: string;
  heading?: Ref<HTMLHeadingElement>;
  children: ReactNode;
}) {
  return (
    <>
      <header className="border-b border-line p-4">
        <h3
          id="atlas-code-details"
          ref={heading}
          tabIndex={-1}
          className="font-mono text-lg break-all text-fg"
        >
          {title}
        </h3>
        <p className="mt-1 text-sm text-fg-muted">{kind}</p>
      </header>
      <div className="flex flex-col gap-6 p-4">{children}</div>
    </>
  );
}

function Text({ loc, text, truncated }: { loc: CodeLoc; text: string; truncated: boolean }) {
  const first = loc.lines?.[0] ?? 1;
  return (
    <>
      <CodeText text={text} first={first} caption={`${loc.path}, from line ${String(first)}`} />
      <p className="text-sm text-fg-muted">
        {truncated ? 'Only the first lines are shown. ' : null}
        <RouterLink to={codeReaderHref(anchorFor(loc))} className={LINK_TEXT}>
          Open in the code reader
        </RouterLink>
      </p>
    </>
  );
}

export type Links = ToolQuery<{ more: boolean; edges?: Link[] }>;

/** A repository or a directory: what it holds is on the canvas, so its links are here. */
export function PlaceDetails({
  title,
  kind,
  repository,
  links,
}: {
  title: string;
  kind: string;
  /** The id of the repository, when the place is one. */
  repository: string | null;
  links: Links;
}) {
  const lines = useAnchoredLines(links);
  return (
    <Panel title={title} kind={kind}>
      {repository === null ? null : <RepositoryId id={repository} />}
      <LinkedNotes links={links} lines={lines} />
    </Panel>
  );
}

function useAnchoredLines(links: Links): LinkedLine[] {
  const edges = links.data?.edges;
  return useMemo(() => {
    const lines = new Map<string, LinkedLine>();
    for (const anchor of anchorsOf(edges)) {
      const key = lineKey(anchor.from);
      if (!lines.has(key)) lines.set(key, { loc: anchor.from, anchor });
    }
    return [...lines.values()];
  }, [edges]);
}

/** A file: its text, and the notes that link to it or into it. */
export function FileDetails({
  place,
  links,
}: {
  place: CodePlace & { path: string };
  links: Links;
}) {
  const read = useToolQuery('read', {
    repo: place.repo,
    path: place.path,
    max_lines: TEXT_LINES,
    verbosity: 'detailed',
  });
  useMemoryRefresh(read.refresh);
  const lines = useAnchoredLines(links);
  const loc = read.data && 'path' in read.data.loc ? read.data.loc : null;
  return (
    <Panel title={place.path} kind={loc ? `File at commit ${shortOid(loc.commit)}` : 'File'}>
      <LinkedNotes links={links} lines={lines} />
      <Section title="Text">
        {read.error ? (
          <ServerError error={read.error} onRetry={read.reload} />
        ) : read.data && loc ? (
          <Text loc={loc} text={read.data.text} truncated={read.data.truncated} />
        ) : (
          <LoadingState label="Reading the file" lines={4} />
        )}
      </Section>
      <ReadBefore place={place} symbol={null} />
    </Panel>
  );
}

/** A symbol: where it is defined, its text, its references, and its notes. */
export function SymbolDetails({
  place,
  definitions,
  links,
  heading,
  onOpen,
}: {
  place: CodePlace & { path: string; symbol: string };
  definitions: ToolQuery<{ symbols?: SymbolInfo[] }>;
  links: Links;
  heading: Ref<HTMLHeadingElement>;
  onOpen: (place: CodePlace) => void;
}) {
  const all = definitionsOf(definitions.data?.symbols, place);
  const definition = all.find((s) => s.loc.lines?.[0] === place.at) ?? all[0];
  const missing =
    !definitions.loading &&
    !definition &&
    (!definitions.error || definitions.error.code === 'not_found');
  return (
    <Panel
      title={place.symbol}
      kind={definition ? `${definition.kind}, defined in ${place.path}` : `Symbol in ${place.path}`}
      heading={heading}
    >
      {missing ? (
        <p className="text-md text-fg-muted">
          The index has no symbol of this name in this file. It may have been renamed or removed.
        </p>
      ) : definitions.error ? (
        <ServerError error={definitions.error} onRetry={definitions.reload} />
      ) : definition ? (
        <Definition
          key={JSON.stringify(definition.loc.lines)}
          place={place}
          definition={definition}
          others={all.length - 1}
          links={links}
          onOpen={onOpen}
        />
      ) : (
        <LoadingState label="Loading the symbol" lines={4} />
      )}
    </Panel>
  );
}

function Definition({
  place,
  definition,
  others,
  links,
  onOpen,
}: {
  place: CodePlace & { path: string; symbol: string };
  definition: SymbolInfo;
  others: number;
  links: Links;
  onOpen: (place: CodePlace) => void;
}) {
  const span = definition.loc.lines;
  const read = useToolQuery('read', {
    repo: place.repo,
    path: place.path,
    ...(span ? { lines: span } : {}),
    max_lines: TEXT_LINES,
    verbosity: 'detailed',
  });
  useMemoryRefresh(read.refresh);
  const loc = read.data && 'path' in read.data.loc ? read.data.loc : null;
  const citedBy = read.data?.cited_by;
  const edges = links.data?.edges;
  // Only anchors into this repository: another can hold the same path and name.
  const anchors = useMemo(() => anchorsOf(edges, place.repo), [edges, place.repo]);
  const lines = useMemo(
    () => linesOfSymbol(anchors, definition.loc, citedBy ?? []),
    [anchors, definition.loc, citedBy],
  );
  // `read` says of the lines it gave which notes cite them: the only word on an anchor to
  // the whole file, or to lines that moved.
  const open = useMemo(() => openAnchors(anchors, lines), [anchors, lines]);
  const unsure = !open
    ? null
    : read.error
      ? 'failed'
      : !read.data
        ? 'loading'
        : read.data.truncated
          ? 'cut'
          : null;
  return (
    <>
      <Section title="Definition">
        <p className="text-sm text-fg-muted">
          <span className="font-mono text-mono break-all">{place.path}</span>
          {span
            ? span[0] === span[1]
              ? `, line ${String(span[0])}`
              : `, lines ${String(span[0])}–${String(span[1])}`
            : ''}{' '}
          at commit <span className="font-mono text-mono">{shortOid(definition.loc.commit)}</span>
        </p>
        {read.error ? (
          <ServerError error={read.error} onRetry={read.reload} />
        ) : read.data && loc ? (
          <Text loc={loc} text={read.data.text} truncated={read.data.truncated} />
        ) : (
          <LoadingState label="Reading the definition" lines={4} />
        )}
        {others > 0 ? (
          <p className="text-sm text-fg-muted">
            {others === 1
              ? 'Another definition in this file has the same name.'
              : `${String(others)} other definitions in this file have the same name.`}
          </p>
        ) : null}
      </Section>
      <LinkedNotes links={links} lines={lines} unsure={unsure} standing />
      <References place={place} definition={definition} onOpen={onOpen} />
      <ReadBefore place={place} symbol={definition.loc} />
    </>
  );
}
