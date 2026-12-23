// The scrubber's comparison view (#417): one change of the selected note as a before
// and after pair, each side with its words, its author, its evidence and its three
// dates kept apart: when it applies, when it was said, and the day of its stamp. The
// scrubber's day says which side applies then, and whether that side's stamp is of that
// day or before. A stamp is shown as a stamp: it is what the line says about when it was
// written down, not proof of it. The pair and the open source live in the address
// (address.ts); the day is the scrubber's own, read and set through its props.

import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { Link } from 'react-router';

import type { NoteLoc, ReadResult } from '../api/generated';
import { useToolQuery, type ToolQuery } from '../api/hooks';
import { useReadySession } from '../app/session-context';
import { asOfDay } from '../atlas/day';
import { decisionText } from '../atlas/decisionText';
import { Button } from '../components/Button';
import { ServerError } from '../components/RetryLater';
import { LoadingState } from '../components/states';
import { useKeyboard } from '../keyboard/context';
import {
  AuthorChip,
  CategoryTag,
  DriftChip,
  Fact,
  Facts,
  LINK,
  ProvenanceChip,
  codeReaderHref,
  currentDay,
  describeAnchor,
  headline,
  inspectHref,
  inspectLineHref,
  lineKinds,
  noteTitle,
  parseLine,
  rawLine,
  textByLine,
} from '../provenance';
import { locatorText } from '../provenance/plain';
import { useComparisonAddress } from './address';
import {
  COMPARE_OPEN,
  barePath,
  changedWords,
  changesOf,
  compareValue,
  dayCount,
  effectText,
  hindsight,
  isDay,
  neverApplied,
  pickChange,
  rangeText,
  readCompare,
  recording,
  recordingText,
  stampText,
  type Side,
  type WordPart,
} from './model';

/** The most lines one `read` gives (its schema's `max_lines` maximum), as the atlas asks. */
const READ_MAX_LINES = 2000;
/** How much of a cited source is shown under its citation. */
const QUOTE_LINES = 40;

const PANEL_ID = 'timeline-comparison';
const TOGGLE_ID = 'timeline-compare-toggle';

function sameLine(a: NoteLoc, b: NoteLoc) {
  return a.vault === b.vault && a.note === b.note && a.line_id === b.line_id;
}

/**
 * The scrubber's button that opens and closes the comparison. A comparison is of a
 * note's lines, so with no note selected it says so and does nothing.
 */
export function CompareToggle() {
  const { at, set } = useComparisonAddress();
  const why = useId();
  const selected = at.vault !== null && at.note !== null;
  const open = selected && at.compare !== null;
  return (
    <>
      <Button
        id={TOGGLE_ID}
        variant={open ? 'primary' : 'secondary'}
        className="h-8 aria-disabled:cursor-not-allowed aria-disabled:border-line-control aria-disabled:bg-surface-2 aria-disabled:text-fg-subtle"
        aria-expanded={open}
        aria-controls={open ? PANEL_ID : undefined}
        aria-disabled={!selected || undefined}
        aria-describedby={selected ? undefined : why}
        onClick={() => {
          if (!selected) return;
          set(open ? { compare: null, source: null } : { compare: COMPARE_OPEN });
        }}
      >
        Compare
      </Button>
      {selected ? null : (
        <span id={why} className="sr-only">
          Select a note to compare how its lines changed.
        </span>
      )}
    </>
  );
}

export interface ComparisonProps {
  /** The scrubber's date; null is Now. */
  asOf: string | null;
  /** What the server resolved it to. */
  resolved: string | null;
  /** The scrubber's own way to another date. */
  onChange: (asOf: string | null) => void;
}

/**
 * The comparison, while `compare` is in the address: a sheet over what stands above the
 * scrubber, which stays in reach below it. The scrubber's own box is its anchor.
 */
export function ComparisonPanel(props: ComparisonProps) {
  const { at } = useComparisonAddress();
  if (at.compare === null || at.vault === null || at.note === null) return null;
  return <OpenComparison key={at.vault} {...props} vault={at.vault} note={at.note} />;
}

/**
 * The sheet takes the place of what stands right above the scrubber (the map and its
 * panels): it is as tall, and while it is open that part takes no focus and no pointer,
 * so no control is reached under the sheet. The height is null until measured.
 */
function useCovered() {
  const ref = useRef<HTMLElement>(null);
  const [room, setRoom] = useState<number | null>(null);
  useLayoutEffect(() => {
    const above = ref.current?.parentElement?.previousElementSibling;
    if (!(above instanceof HTMLElement)) return;
    above.setAttribute('inert', '');
    const measure = () => {
      setRoom(above.clientHeight || null);
    };
    measure();
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure);
    observer?.observe(above);
    return () => {
      observer?.disconnect();
      above.removeAttribute('inert');
    };
  }, []);
  return { ref, room };
}

// ---- the open source ----

interface Quote {
  /** What the address names: a path, or a title as a line cites it. */
  source: string | null;
  read: ToolQuery<ReadResult>;
  /** The answer for `source`, and never for the source shown before it. */
  data: ReadResult | undefined;
  /** The note the answer is of. */
  path: string | undefined;
  title: string | undefined;
  /** The paths the server gave for the names citations were opened by, this visit. */
  paths: ReadonlyMap<string, string>;
}

/**
 * The text of the source the address names. A citation names its source by title or by
 * path; the answer says which note that is, and the address then holds its path
 * (design/second-mind/SELECTION.md, section 1), in the same history entry. `onPath`
 * hears the name asked for and the path answered.
 */
function useQuote(
  vault: string | null,
  source: string | null,
  paths: ReadonlyMap<string, string>,
  onPath: (asked: string, path: string) => void,
) {
  const read = useToolQuery(
    'read',
    vault !== null && source !== null ? { vault, note: source, max_lines: QUOTE_LINES } : null,
  );
  const loc = read.data && 'note' in read.data.loc ? read.data.loc : undefined;
  // While the same note is read again under its path, its text stays.
  const mine =
    loc !== undefined && loc.vault === vault && (!read.loading || loc.note === source)
      ? read.data
      : undefined;
  const path = mine ? loc?.note : undefined;
  useEffect(() => {
    if (path !== undefined && source !== null && path !== source) onPath(source, path);
  }, [path, source, onPath]);
  const title = useMemo(
    () => (mine && path !== undefined ? noteTitle(textByLine(mine), path) : undefined),
    [mine, path],
  );
  const quote: Quote = { source, read, data: mine, path, title, paths };
  return quote;
}

/**
 * Whether a citation names the open source: by the name in the address, by the path
 * the server gave for the citation's name, or by the title the source's beginning
 * gives. A source that no citation shown is known to name is still shown, under the
 * pair (`OpenSource`), so its text and a failure to read it are never out of sight.
 */
function cites(target: string, quote: Quote): boolean {
  const { source, path, title, paths } = quote;
  if (source === null) return false;
  if (target === source || barePath(target) === barePath(source)) return true;
  const known = paths.get(target);
  if (known !== undefined) return known === source || known === path;
  if (path !== undefined && barePath(target) === barePath(path)) return true;
  return title !== undefined && title.toLowerCase() === target.trim().toLowerCase();
}

/** A source's words, without its frontmatter. */
function sourceBody(read: ReadResult): string {
  const lines = [...textByLine(read).entries()].sort(([a], [b]) => a - b).map(([, text]) => text);
  const kinds = lineKinds(lines);
  return lines
    .filter((_, i) => kinds[i] !== 'front')
    .join('\n')
    .trim();
}

function QuoteText({
  quote,
  vault,
  at,
  asOf,
}: {
  quote: Quote;
  vault: string;
  at: string | undefined;
  asOf: string | null;
}) {
  const { read, data, path, title } = quote;
  if (!data) {
    return read.error && !read.loading ? (
      <ServerError error={read.error} onRetry={read.reload} />
    ) : (
      <p role="status" className="text-fg-muted">
        Reading the source…
      </p>
    );
  }
  return (
    <div className="flex flex-col gap-2">
      <p className="text-sm text-fg-muted">
        {title}
        {at ? ` · ${locatorText(at)}` : ''}
      </p>
      <blockquote className="font-mono text-mono break-words whitespace-pre-wrap text-fg">
        {sourceBody(data)}
      </blockquote>
      {data.truncated ? (
        <p className="text-sm text-fg-muted">
          Only the beginning of this source is shown. The cited passage may come later.
        </p>
      ) : null}
      <p>
        <Link
          className={LINK}
          to={inspectHref({ vault, note: path ?? '', as_of: asOf ?? undefined })}
        >
          Open the full source in the Inspector
        </Link>
      </p>
    </div>
  );
}

// ---- one side ----

function Words({ parts }: { parts: readonly WordPart[] }) {
  return (
    <>
      {parts.map((part, i) =>
        part.changed ? (
          <mark key={i} className="rounded-sm bg-mark-bg text-mark-fg">
            {part.text}
          </mark>
        ) : (
          <span key={i}>{part.text}</span>
        ),
      )}
    </>
  );
}

/** A known date, or in its place the words that say it is not known. */
function Unknown({ children }: { children: ReactNode }) {
  return <span className="text-fg-muted italic">{children}</span>;
}

function StampFact({ side }: { side: Side }) {
  const fact = recording(side.line);
  switch (fact.kind) {
    case 'unknown':
      return <Unknown>None: when the line was written down is unknown</Unknown>;
    case 'stamped':
      return <span className="tabular-nums">{fact.written}</span>;
    case 'same':
      return <span className="tabular-nums">{fact.written}, the day it took effect</span>;
    case 'ahead':
      return (
        <span className="tabular-nums">
          {fact.written},{' '}
          {fact.days === undefined
            ? 'before it took effect'
            : `${dayCount(fact.days)} before it took effect`}
        </span>
      );
    case 'late':
      return (
        <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="tabular-nums">
            {fact.written},{' '}
            {fact.days === undefined
              ? 'after it took effect'
              : `${dayCount(fact.days)} after it took effect`}
          </span>
          <span className="rounded-sm border border-warning bg-warning-soft px-2 text-sm font-medium text-warning">
            Backdated
          </span>
        </span>
      );
  }
}

interface SideProps {
  /** "Before" or "After"; a line shown alone has none. */
  label?: string;
  role: 'earlier line' | 'replacement' | 'line';
  side: Side;
  /** The line's words, marked where the other side differs. */
  words: readonly WordPart[];
  /** The scrubber's day; null is Now. */
  day: string | null;
  today: string;
  asOf: string | null;
  viewer: string;
  quote: Quote;
  /** Opens the source a citation names, or closes it with null; `from` is the citation. */
  onSource: (target: string | null, from: HTMLElement) => void;
}

function SideCard({
  label,
  role,
  side,
  words,
  day,
  today,
  asOf,
  viewer,
  quote,
  onSource,
}: SideProps) {
  const heading = useId();
  const { line, raw } = side;
  const effective = raw === undefined ? undefined : parseLine(raw).effective;
  const nothing =
    line.sources.length === 0 && line.anchors.length === 0 && line.unsourced === undefined;
  const replaced = (line.superseded_by?.length ?? 0) > 0;
  return (
    <article
      aria-labelledby={heading}
      className="flex min-w-0 flex-col gap-3 rounded-md border border-line bg-surface p-3"
    >
      <h4 id={heading} className="text-xs text-fg-subtle uppercase">
        {label ? `${label} · the ${role}` : `The selected ${role}`}
      </h4>
      <p className="text-md font-medium text-fg">
        <Words parts={words} />
      </p>
      <div className="flex flex-wrap items-center gap-1">
        <CategoryTag category={line.category} />
        <AuthorChip author={line.author} />
        <ProvenanceChip provenance={line.provenance} />
      </div>
      <p className="text-fg-muted">{headline(line, viewer)}.</p>
      <Facts>
        <Fact term="Applies">
          {line.valid ? (
            <span className="tabular-nums">
              {rangeText(line.valid, replaced)}
              {raw === undefined || effective
                ? ''
                : ' (counted from the day it was said: it names no effective date)'}
            </span>
          ) : (
            <Unknown>Unknown: the line has no effective date and no date it was said</Unknown>
          )}
        </Fact>
        <Fact term="Said">
          {line.date ? (
            <span className="tabular-nums">{line.date}</span>
          ) : (
            <Unknown>Unknown: no date on the line</Unknown>
          )}
        </Fact>
        <Fact term="Stamp">
          <StampFact side={side} />
        </Fact>
        <Fact term={day === null ? 'Now' : `On ${day}`}>
          <span className="flex flex-col">
            <span>{effectText(line, day, today)}</span>
            {day === null ? null : <span>{stampText(line, day)}</span>}
          </span>
        </Fact>
      </Facts>
      <div className="flex flex-col gap-2">
        <h5 className="text-xs text-fg-subtle uppercase">Evidence</h5>
        {line.cut ? (
          <p className="text-fg-muted">
            The server cut some details of this line, so what it cites may not all be listed.
          </p>
        ) : nothing ? (
          <p className="text-fg-muted">This line cites no source and no code.</p>
        ) : null}
        {line.sources.length > 0 ? (
          <ul className="flex flex-col gap-2" aria-label={`Sources of the ${role}`}>
            {line.sources.map((source, i) => {
              const open = source.resolved && cites(source.target, quote);
              return (
                <li key={`${source.target}-${String(i)}`}>
                  <span className="text-fg-muted">Cites </span>
                  {source.resolved ? (
                    <button
                      type="button"
                      aria-expanded={open}
                      data-source={source.target}
                      className={`min-h-6 text-left ${LINK}`}
                      onClick={(event) => {
                        onSource(open ? null : source.target, event.currentTarget);
                      }}
                    >
                      {source.target}
                    </button>
                  ) : (
                    <span>
                      {source.target}{' '}
                      <span className="font-medium text-warning">Source unavailable</span>
                    </span>
                  )}
                  {source.at ? (
                    <span className="text-fg-muted"> · {locatorText(source.at)}</span>
                  ) : null}
                  {open ? (
                    <div className="mt-2 border-l-2 border-edge-citation pl-3">
                      <QuoteText quote={quote} vault={line.loc.vault} at={source.at} asOf={asOf} />
                    </div>
                  ) : null}
                </li>
              );
            })}
          </ul>
        ) : null}
        {line.unsourced !== undefined ? (
          <p>
            <span className="text-fg-muted">Marked as the owner’s own call: </span>
            {line.unsourced}
          </p>
        ) : null}
        {line.anchors.map((a, i) => {
          const ref = describeAnchor(a.anchor);
          return (
            <p key={`${a.anchor}-${String(i)}`} className="flex flex-wrap items-center gap-1">
              <span className="text-fg-muted">Anchors to</span>
              <Link
                className={`${LINK} break-all`}
                title={a.anchor}
                to={codeReaderHref(a.anchor, asOf ?? undefined)}
              >
                {ref
                  ? `${ref.place}${ref.fragment ? `#${ref.fragment}` : ''}@${ref.commit.slice(0, 12)}`
                  : a.anchor}
              </Link>
              <DriftChip drift={a.drift} compact />
            </p>
          );
        })}
      </div>
      <p>
        <Link className={LINK} to={inspectLineHref(line.loc, asOf ?? undefined)}>
          Open this line in the Inspector
        </Link>
      </p>
    </article>
  );
}

// ---- the panel ----

/**
 * Days the pair itself names, to move the scrubber to: none later than today, and no
 * start of a line that never applied.
 */
function jumps(before: Side, after: Side | undefined, today: string) {
  const start = (side: Side | undefined) =>
    side && !neverApplied(side.line.valid) ? side.line.valid?.from : undefined;
  const named: Array<[string | undefined, string]> = [
    [start(before), 'start of the earlier line'],
    [start(after), 'start of the replacement'],
    [after?.line.written, 'stamp of the replacement'],
  ];
  const days = new Map<string, string[]>();
  for (const [day, what] of named) {
    if (!isDay(day) || day > today) continue;
    days.set(day, [...(days.get(day) ?? []), what]);
  }
  return [...days.entries()].sort(([a], [b]) => (a < b ? -1 : 1));
}

const CAVEAT =
  'These dates are read from the lines as the vault holds them today. A stamp is the day a line says it was written down: it does not prove when the vault first held the line, and a line without one is given no date from anywhere else. This is not the note as it stood on an earlier day: a line edited or removed since does not appear.';

/** The open source when no citation shown is known to name it: its text, or why not. */
function OpenSource({ quote, vault, asOf }: { quote: Quote; vault: string; asOf: string | null }) {
  const heading = useId();
  return (
    <section
      aria-labelledby={heading}
      className="flex flex-col gap-2 rounded-md border border-line bg-surface p-3"
    >
      <h4 id={heading} className="text-xs text-fg-subtle uppercase">
        Open source
      </h4>
      <QuoteText quote={quote} vault={vault} at={undefined} asOf={asOf} />
    </section>
  );
}

function OpenComparison({
  asOf,
  resolved,
  onChange,
  vault,
  note,
}: ComparisonProps & { vault: string; note: string }) {
  const { at, set } = useComparisonAddress();
  const session = useReadySession();
  const { overlayOpen } = useKeyboard();
  const read = useToolQuery('read', {
    note,
    vault,
    verbosity: 'detailed',
    max_lines: READ_MAX_LINES,
  });
  // While the next note's answer is on its way the hook still holds the last one.
  const data = read.loading ? undefined : read.data;
  const lines = useMemo<Side[]>(
    () => (data ? (data.lines ?? []).map((line) => ({ line, raw: rawLine(data, line) })) : []),
    [data],
  );
  const changes = useMemo(() => changesOf(lines), [lines]);
  const index = pickChange(changes, readCompare(at.compare), at.line);
  const change = changes[index];

  // The replacement, from this read when it holds it; else its own span of its note.
  const here = change ? lines.find((l) => sameLine(l.line.loc, change.after)) : undefined;
  const elsewhere = useToolQuery(
    'read',
    change && !here && data
      ? {
          vault: change.after.vault,
          note: change.after.note,
          verbosity: 'detailed',
          ...(change.after.lines ? { lines: change.after.lines } : {}),
        }
      : null,
  );
  const after = useMemo<Side | undefined>(() => {
    if (here || !change) return here;
    const answer = elsewhere.loading ? undefined : elsewhere.data;
    const line = answer?.lines?.find((l) => sameLine(l.loc, change.after));
    return answer && line ? { line, raw: rawLine(answer, line) } : undefined;
  }, [here, change, elsewhere.loading, elsewhere.data]);

  // The path the server gave for each name a citation was opened by, so the citation
  // still counts as open once the address holds the path.
  const [paths, setPaths] = useState<ReadonlyMap<string, string>>(new Map());
  const onPath = useCallback(
    (asked: string, path: string) => {
      setPaths((known) => (known.get(asked) === path ? known : new Map(known).set(asked, path)));
      set({ source: path }, 'replace');
    },
    [set],
  );
  const quote = useQuote(vault, at.source, paths, onPath);
  // The citation a source was opened from, to give the focus back to.
  const opener = useRef<HTMLElement | null>(null);
  // Opening a source names both sides too, so the address alone restores what is shown.
  const onSource = (target: string | null, from: HTMLElement) => {
    opener.current = target === null ? null : from;
    set({ compare: change ? compareValue(change) : at.compare, source: target });
  };

  const stated = asOf === null ? null : (resolved ?? asOf);
  const day = stated === null ? null : (asOfDay(stated) ?? stated.slice(0, 10));
  const today = currentDay(lines.map((l) => l.line.written));
  const alone = change ? undefined : lines.find((l) => l.line.loc.line_id === at.line);
  const title = data ? noteTitle(textByLine(data), note) : null;
  const heading = useId();
  const { ref, room } = useCovered();

  // Escape steps back one level wherever the focus is, as the atlas's own does: the open
  // source first, then the comparison. It is heard before the atlas hears it (on
  // `window`), so the note stays selected; an open dialog takes it first.
  const openSource = at.source !== null;
  useEffect(() => {
    if (overlayOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      event.preventDefault();
      if (openSource) {
        const from = opener.current?.isConnected ? opener.current : null;
        const opened =
          from ??
          ref.current?.querySelector<HTMLElement>('button[data-source][aria-expanded="true"]');
        opener.current = null;
        set({ source: null });
        opened?.focus();
      } else {
        set({ compare: null, source: null });
        document.getElementById(TOGGLE_ID)?.focus();
      }
    };
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
    };
  }, [overlayOpen, openSource, set, ref]);

  const shared = { day, today, asOf, viewer: session.caller.actor, quote, onSource };
  // Whether a citation on show holds the open source; if none does, it is shown below.
  const shown = [change?.before, change ? after : alone].flatMap(
    (side) => side?.line.sources ?? [],
  );
  const cited = shown.some((source) => source.resolved && cites(source.target, quote));
  const part = data?.truncated ? 'the part of this note that was read' : 'this note';
  let body: ReactNode;
  if (read.error && !read.loading) {
    body = <ServerError error={read.error} onRetry={read.reload} />;
  } else if (!data) {
    body = <LoadingState label="Reading the note’s lines" lines={3} />;
  } else if (change) {
    const beforeText = decisionText(change.before);
    const words = after
      ? changedWords(beforeText, decisionText(after))
      : { before: [{ text: beforeText, changed: false }], after: [] };
    const sides = [
      { role: 'earlier line' as const, line: change.before.line },
      ...(after ? [{ role: 'replacement' as const, line: after.line }] : []),
    ];
    const notice = day === null ? null : hindsight(day, sides);
    const days = jumps(change.before, after, today);
    body = (
      <>
        <div className="flex flex-col gap-2 text-md text-fg">
          {after ? <p>{recordingText('replacement', after.line)}</p> : null}
          {notice ? (
            <p className="rounded-md border border-warning bg-warning-soft px-3 py-2">{notice}</p>
          ) : null}
        </div>
        {/* The scrubber's own Now, below, leads back from any of these. */}
        <div role="group" aria-label="View the map as of" className="flex flex-wrap gap-2">
          {days.map(([jump, what]) => (
            <Button
              key={jump}
              className="h-auto min-h-8 py-1 text-left text-sm"
              aria-pressed={day === jump}
              onClick={() => {
                onChange(jump);
              }}
            >
              <span className="whitespace-nowrap tabular-nums">{jump}</span>{' '}
              <span className="font-normal text-fg-muted">{what.join(' and ')}</span>
            </Button>
          ))}
        </div>
        <div className="grid items-start gap-3 md:grid-cols-2">
          <SideCard
            label="Before"
            role="earlier line"
            side={change.before}
            words={words.before}
            {...shared}
          />
          {after ? (
            <SideCard
              label="After"
              role="replacement"
              side={after}
              words={words.after}
              {...shared}
            />
          ) : (
            <div className="flex flex-col gap-2 rounded-md border border-line bg-surface p-3">
              <h4 className="text-xs text-fg-subtle uppercase">After · the replacement</h4>
              {elsewhere.error && !elsewhere.loading ? (
                <ServerError error={elsewhere.error} onRetry={elsewhere.reload} />
              ) : elsewhere.loading ? (
                <p role="status" className="text-fg-muted">
                  Reading the replacement…
                </p>
              ) : (
                <p>
                  The replacement could not be read here, so its dates are not shown.{' '}
                  <Link className={LINK} to={inspectLineHref(change.after, asOf ?? undefined)}>
                    Find it in the Inspector
                  </Link>
                </p>
              )}
            </div>
          )}
        </div>
      </>
    );
  } else {
    body = (
      <>
        <p className="text-md text-fg">
          {changes.length === 0
            ? `No line of ${part} has been replaced, so there is no before and after to compare.`
            : `Nothing has replaced the selected line, and it replaces no line of ${part}.`}
        </p>
        {changes.length > 0 ? (
          <p>
            <Button
              className="h-8 text-sm"
              onClick={() => {
                set({ compare: compareValue(changes[0] ?? null), source: null });
              }}
            >
              {changes.length === 1
                ? 'Show the change this note records'
                : `Show the ${String(changes.length)} changes this note records`}
            </Button>
          </p>
        ) : null}
        {alone ? (
          <SideCard
            role="line"
            side={alone}
            words={[{ text: decisionText(alone), changed: false }]}
            {...shared}
          />
        ) : null}
      </>
    );
  }

  const step = (to: number) => {
    const next = changes[to];
    if (next) set({ compare: compareValue(next), source: null });
  };
  return (
    <section
      ref={ref}
      id={PANEL_ID}
      aria-labelledby={heading}
      style={room === null ? undefined : { height: room }}
      className="absolute inset-x-0 bottom-full z-30 flex h-[60vh] flex-col gap-3 overflow-y-auto border-t border-line bg-surface-2 p-4 text-sm wrap-anywhere text-fg"
    >
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <h3 id={heading} className="text-md font-semibold text-fg">
          Before and after{title ? ` · ${title}` : ''}
        </h3>
        {change && changes.length > 1 ? (
          <div className="flex items-center gap-2">
            <Button
              variant="ghost"
              className="h-7 text-sm aria-disabled:cursor-not-allowed aria-disabled:text-fg-subtle aria-disabled:hover:bg-transparent"
              aria-disabled={index === 0 || undefined}
              onClick={() => {
                step(index - 1);
              }}
            >
              Previous change
            </Button>
            <span className="text-fg-muted tabular-nums">
              Change {index + 1} of {changes.length}
            </span>
            <Button
              variant="ghost"
              className="h-7 text-sm aria-disabled:cursor-not-allowed aria-disabled:text-fg-subtle aria-disabled:hover:bg-transparent"
              aria-disabled={index === changes.length - 1 || undefined}
              onClick={() => {
                step(index + 1);
              }}
            >
              Next change
            </Button>
          </div>
        ) : null}
        <Button
          variant="ghost"
          className="ml-auto h-7 text-sm"
          onClick={() => {
            set({ compare: null, source: null });
            document.getElementById(TOGGLE_ID)?.focus();
          }}
        >
          Close
        </Button>
      </div>
      {body}
      {data && at.source !== null && !cited ? (
        <OpenSource quote={quote} vault={vault} asOf={asOf} />
      ) : null}
      {data?.truncated ? (
        <p className="text-fg-muted">
          This note is longer than one read, so only its beginning was compared: a change further
          down is not listed.
        </p>
      ) : null}
      {data && (change || alone) ? <p className="text-fg-muted">{CAVEAT}</p> : null}
    </section>
  );
}
