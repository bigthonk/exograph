// The scrubber's comparison view (#417): one change of the selected note as a before
// and after pair, each side with its words, its author, its evidence and its three
// dates kept apart: when it applies, its observation date, and the date of its stamp. The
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
import { Link, NavigationType, useLocation, useNavigationType } from 'react-router';

import { ApiError } from '../api/client';
import type { NoteLoc, ObsLine, ReadResult } from '../api/generated';
import { useToolQuery } from '../api/hooks';
import { useRetryAfter } from '../api/useRetryAfter';
import { useApi, useReadySession } from '../app/session-context';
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
  DIFF_TOKENS,
  DIFF_WORDS,
  changedWords,
  changesOf,
  compareValue,
  dayCount,
  effectText,
  hindsight,
  isDay,
  isPair,
  neverApplied,
  pickChange,
  rangeText,
  readCompare,
  recording,
  recordingText,
  replacedNames,
  replaces,
  stampedBy,
  stampText,
  unmarked,
  unnamedChanges,
  type Dates,
  type Side,
  type WordPart,
} from './model';
import { rest } from './rest';

/** The most lines one `read` gives (its schema's `max_lines` maximum), as the atlas asks. */
const READ_MAX_LINES = 2000;
/** How much of a cited source is shown under its citation. */
const QUOTE_LINES = 40;

const PANEL_ID = 'timeline-comparison';
const TOGGLE_ID = 'timeline-compare-toggle';

/** Whether the focused element is gone: the document then holds the focus itself. */
function focusLost() {
  return document.activeElement === null || document.activeElement === document.body;
}

/**
 * Whether the reader is in a form field. The sheet does not take the focus out of one:
 * leaving the scrubber's date field asks for the date typed there.
 */
function inField() {
  const at = document.activeElement;
  return at instanceof HTMLElement && at.matches('input, select, textarea');
}

function sameLine(a: NoteLoc, b: NoteLoc) {
  return a.vault === b.vault && a.note === b.note && a.line_id === b.line_id;
}

function sideOf(read: ReadResult, line: ObsLine): Side {
  const completeBy = line.cut
    ? read.superseded?.find((entry) => entry.line === line.loc.lines?.[0] && !entry.cut)?.by
    : undefined;
  return { line, raw: rawLine(read, line), completeBy };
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
  // When the comparison goes and takes the focus with it, as on the browser's Back, the
  // focus returns to the button that opens it (design/second-mind/SELECTION.md, section 3).
  const was = useRef(open);
  useEffect(() => {
    if (was.current && !open && focusLost()) document.getElementById(TOGGLE_ID)?.focus();
    was.current = open;
  }, [open]);
  return (
    <>
      <Button
        id={TOGGLE_ID}
        variant={open ? 'primary' : 'secondary'}
        className="min-h-8 aria-disabled:cursor-not-allowed aria-disabled:border-line-control aria-disabled:bg-surface-2 aria-disabled:text-fg-subtle"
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
  /** The timelapse lies over it: it keeps its place, and nothing in it can be reached. */
  resting?: boolean;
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
    const wake = rest(above);
    const measure = () => {
      setRoom(above.clientHeight || null);
    };
    measure();
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure);
    observer?.observe(above);
    return () => {
      observer?.disconnect();
      wake();
    };
  }, []);
  return { ref, room };
}

// ---- the open source ----

/** The note each citation's name stands for: its path, or null when asking failed. */
type Paths = ReadonlyMap<string, string | null>;
const NO_PATHS: Paths = new Map();

/**
 * The note each of `names` stands for, from the server: a `read` of a name answers with
 * the path of the note it names. Only that says which citation an open source belongs
 * to; a title rebuilt from a source's first lines does not. The answers are held for one
 * `scope`, a note as it was read, and only while a source is open: what a name stands
 * for can change with the vault, so nothing is carried to another note or another visit.
 */
function usePaths(vault: string, scope: string, names: readonly string[], wanted: boolean) {
  const api = useApi();
  const [held, setHeld] = useState({ scope, paths: NO_PATHS });
  const [round, setRound] = useState(0);
  const asked = useRef({ scope, names: new Set<string>() });
  // The order the answers were asked for in, by name: an answer asked for before one that
  // has already come for the same name is out of date, and is dropped.
  const clock = useRef(0);
  const newest = useRef(new Map<string, number>());
  const key = names.join('\n');
  useEffect(() => {
    if (!wanted || asked.current.scope !== scope) {
      asked.current = { scope, names: new Set() };
      newest.current = new Map();
      setHeld((was) =>
        was.scope === scope && was.paths.size === 0 ? was : { scope, paths: NO_PATHS },
      );
    }
    if (!wanted || key === '') return;
    const mine = asked.current;
    for (const name of key.split('\n')) {
      if (mine.names.has(name)) continue;
      mine.names.add(name);
      clock.current += 1;
      const turn = clock.current;
      const put = (path: string | null) => {
        if ((newest.current.get(name) ?? 0) > turn) return;
        if (path !== null) newest.current.set(name, turn);
        setHeld((was) => {
          // An answer for a scope that is over is dropped, and a failure never takes the
          // place of a path the server gave in the meantime.
          if (asked.current !== mine || was.scope !== scope) return was;
          if (path === null && typeof was.paths.get(name) === 'string') return was;
          return { scope, paths: new Map(was.paths).set(name, path) };
        });
      };
      api.call('read', { vault, note: name, max_lines: 1 }).then(
        ({ loc }) => {
          put('note' in loc && loc.vault === vault ? loc.note : null);
        },
        () => {
          put(null);
        },
      );
    }
  }, [api, vault, scope, key, wanted, round]);
  /** What the server answered for a name asked elsewhere, in this scope. */
  const learn = useCallback(
    (name: string, path: string) => {
      if (asked.current.scope === scope) asked.current.names.add(name);
      clock.current += 1;
      newest.current.set(name, clock.current);
      setHeld((was) => ({
        scope,
        paths: new Map(was.scope === scope ? was.paths : NO_PATHS).set(name, path),
      }));
    },
    [scope],
  );
  /** Asks again for the names that failed. */
  const retry = useCallback(() => {
    setHeld((was) => {
      const kept = new Map(was.paths);
      for (const [name, path] of was.paths) {
        if (path !== null) continue;
        kept.delete(name);
        asked.current.names.delete(name);
      }
      return { scope: was.scope, paths: kept };
    });
    setRound((n) => n + 1);
  }, []);
  return { paths: held.scope === scope ? held.paths : NO_PATHS, learn, retry };
}

/** An answer to the read of a source, with the name it was asked by. */
interface Answer {
  asked: string;
  data?: ReadResult;
  error?: ApiError | Error;
}

interface Quote {
  /** What the address names: a path, or a title as a line cites it. */
  source: string | null;
  /** The source's text, of this opening: never what an earlier opening was answered. */
  data: ReadResult | undefined;
  /** Why the read of `source` failed. */
  error: ApiError | Error | undefined;
  loading: boolean;
  reload: () => void;
  /** The note the answer is of. */
  path: string | undefined;
  /** The source's title, for show: its first lines may not hold it. */
  title: string | undefined;
  paths: Paths;
}

function pathOf(read: ReadResult | undefined, vault: string | null): string | undefined {
  return read && 'note' in read.loc && read.loc.vault === vault ? read.loc.note : undefined;
}

/**
 * The text of the source the address names. A citation names its source by title or by
 * path; the answer says which note that is, and the address then holds its path
 * (design/second-mind/SELECTION.md, section 1), in the same history entry. `onPath`
 * hears the name asked for and the path answered.
 *
 * An answer is kept only while the address names the same source, by the name it was
 * asked by or by the path it gave: once the address names another source, or none, it is
 * let go, so a later opening of the same name is never shown what an earlier one got.
 * What a name stands for can change with the vault.
 */
function useQuote(
  vault: string | null,
  source: string | null,
  /** Whether a citation on show has `source` as its name: only then is it rewritten. */
  named: boolean,
  paths: Paths,
  onPath: (asked: string, path: string) => void,
) {
  const api = useApi();
  const [got, setGot] = useState<Answer | null>(null);
  const [round, setRound] = useState(0);
  const keeps = (answer: Answer | null): answer is Answer =>
    answer !== null &&
    source !== null &&
    (answer.asked === source || pathOf(answer.data, vault) === source);
  // Let go at once, while rendering, so that no later render can take it up again.
  if (got !== null && !keeps(got)) setGot(null);
  useEffect(() => {
    if (vault === null || source === null) return;
    const controller = new AbortController();
    api
      .call('read', { vault, note: source, max_lines: QUOTE_LINES }, { signal: controller.signal })
      .then(
        (data) => {
          if (!controller.signal.aborted) setGot({ asked: source, data });
        },
        (error: unknown) => {
          if (!controller.signal.aborted) setGot({ asked: source, error: error as ApiError });
        },
      );
    return () => {
      controller.abort();
    };
  }, [api, vault, source, round]);
  const reload = useCallback(() => {
    setRound((n) => n + 1);
  }, []);

  // What is held counts only for the source the address names now.
  const mine = keeps(got) ? got : null;
  const settled = mine !== null && mine.asked === source;
  const data = pathOf(mine?.data, vault) === undefined ? undefined : mine?.data;
  const path = pathOf(data, vault);
  // A source that no citation on show names leaves the address as it is until the next
  // action (design/second-mind/SELECTION.md, section 1).
  useEffect(() => {
    if (named && path !== undefined && source !== null && path !== source) onPath(source, path);
  }, [named, path, source, onPath]);
  const title = useMemo(
    () => (data && path !== undefined ? noteTitle(textByLine(data), path) : undefined),
    [data, path],
  );
  const quote: Quote = {
    source,
    data,
    error: settled ? mine.error : undefined,
    loading: source !== null && !settled,
    reload,
    path,
    title,
    paths,
  };
  return quote;
}

/**
 * Whether a citation names the open source: it is the name in the address, as right after
 * it was opened, or the server gave the open source's path for it. Nothing else counts,
 * so a source's text is never put under a citation that does not name it.
 */
function cites(target: string, quote: Quote): boolean {
  const { source, path, paths } = quote;
  if (source === null) return false;
  if (target === source) return true;
  const known = paths.get(target);
  return typeof known === 'string' && (known === source || known === path);
}

/** Limit concurrent span reads for each list of replacements or endorsements. */
const ELSEWHERE_AT_ONCE = 4;

/** A replacement or endorsement read from its own span, or why it is missing. */
interface Fetched {
  side?: Side;
  incomplete?: boolean;
  error?: ApiError | Error;
}
const NONE_FETCHED: ReadonlyMap<string, Fetched> = new Map();

function locKey(loc: NoteLoc) {
  return `${loc.note}\n${loc.line_id ?? ''}`;
}

/**
 * The replacements that are in other notes of the vault, each read from its own span of
 * its note. All of a note's are read when the comparison opens, and not one by one as
 * they are shown, so that what the sheet says of the note (its changes, and the server's
 * day its stamps give) does not depend on which change was looked at first. Held for one
 * `scope`, the note as it was read.
 */
function useElsewhere(vault: string, scope: string, locs: readonly NoteLoc[]) {
  const api = useApi();
  const [held, setHeld] = useState({ scope, got: NONE_FETCHED });
  const [round, setRound] = useState(0);
  // What was asked for one reading of the note, what is still to ask, and how many
  // requests are out: shared by every run of the effect, so asking again adds no lane.
  const asked = useRef({
    scope,
    keys: new Set<string>(),
    stop: new AbortController(),
    queue: [] as (() => Promise<void>)[],
    out: 0,
  });
  const wanted = JSON.stringify(locs.map((l) => [l.note, l.line_id ?? '', l.lines ?? null]));
  useEffect(() => {
    if (asked.current.scope !== scope || asked.current.stop.signal.aborted) {
      // What was asked for another reading of the note is asked no further.
      asked.current.stop.abort();
      asked.current = { scope, keys: new Set(), stop: new AbortController(), queue: [], out: 0 };
      setHeld((was) => (was.scope === scope ? was : { scope, got: NONE_FETCHED }));
    }
    const mine = asked.current;
    const { signal } = mine.stop;
    for (const [note, id, span] of JSON.parse(wanted) as [
      string,
      string,
      [number, number] | null,
    ][]) {
      const key = `${note}\n${id}`;
      if (mine.keys.has(key)) continue;
      mine.keys.add(key);
      const put = (fetched: Fetched) => {
        if (signal.aborted) return;
        setHeld((was) =>
          asked.current !== mine || was.scope !== scope
            ? was
            : { scope, got: new Map(was.got).set(key, fetched) },
        );
      };
      mine.queue.push(() =>
        api
          .call(
            'read',
            { vault, note, verbosity: 'detailed', ...(span ? { lines: span } : {}) },
            { signal },
          )
          .then(
            (answer) => {
              const line = answer.lines?.find(
                (l) => l.loc.vault === vault && l.loc.note === note && l.loc.line_id === id,
              );
              const matches =
                line &&
                'note' in answer.loc &&
                answer.loc.vault === vault &&
                answer.loc.note === note &&
                answer.loc.checksum === line.loc.checksum;
              put({
                ...(matches ? { side: sideOf(answer, line) } : {}),
                incomplete: !!answer.cut || answer.truncated,
              });
            },
            (error: unknown) => {
              put({ error: error as ApiError });
            },
          ),
      );
    }
    // A few at a time: a note may name many, and the Atlas has reads of its own to make.
    const pump = (): void => {
      while (!signal.aborted && mine.out < ELSEWHERE_AT_ONCE) {
        const job = mine.queue.shift();
        if (!job) return;
        mine.out += 1;
        void job().then(() => {
          mine.out -= 1;
          pump();
        });
      }
    };
    pump();
  }, [api, vault, scope, wanted, round]);
  // Closing the comparison stops what is still on its way.
  useEffect(
    () => () => {
      asked.current.stop.abort();
    },
    [],
  );
  /** Reads one of them again. */
  const retry = useCallback((loc: NoteLoc) => {
    const key = locKey(loc);
    asked.current.keys.delete(key);
    setHeld((was) => {
      const got = new Map(was.got);
      got.delete(key);
      return { scope: was.scope, got };
    });
    setRound((n) => n + 1);
  }, []);
  return { got: held.scope === scope ? held.got : NONE_FETCHED, retry };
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
  const { data, path, title } = quote;
  if (!data) {
    return quote.error ? (
      <ServerError error={quote.error} onRetry={quote.reload} />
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

function StampFact({ dates }: { dates: Dates }) {
  const fact = recording(dates);
  switch (fact.kind) {
    case 'unknown':
      return <Unknown>None: when the line was written down is unknown</Unknown>;
    case 'stamped':
      return <span className="tabular-nums">{fact.written}</span>;
    case 'same':
      return <span className="tabular-nums">{fact.written}, the day its range starts</span>;
    case 'ahead':
      return (
        <span className="tabular-nums">
          {fact.written},{' '}
          {fact.days === undefined
            ? 'before its range starts'
            : `${dayCount(fact.days)} before its range starts`}
        </span>
      );
    case 'late':
      return (
        <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="tabular-nums">
            {fact.written},{' '}
            {fact.days === undefined
              ? 'after its range starts'
              : `${dayCount(fact.days)} after its range starts`}
          </span>
          <span className="rounded-sm border border-warning bg-warning-soft px-2 text-sm font-medium text-warning">
            Backdated
          </span>
        </span>
      );
  }
}

interface SideProps {
  endorsements: Endorsements;
  /** "Before" or "After"; a line shown alone has none. */
  label?: string;
  role: 'earlier line' | 'replacement' | 'line';
  incomplete?: boolean;
  side: Side;
  dates: Dates;
  /** The line's words, marked where the other side differs. */
  words: readonly WordPart[];
  /** The scrubber's day; null is Now. */
  day: string | null;
  today: string;
  asOf: string | null;
  viewer: string;
  /** The selected note: a side from another note says which. */
  home: string;
  quote: Quote;
  /** Opens the source a citation names, or closes it with null; `cite` says which citation. */
  onSource: (target: string | null, cite: string) => void;
}

function Citations({
  line,
  role,
  asOf,
  inline,
}: {
  line: ObsLine;
  role: string;
  asOf: string | null;
  inline?: Pick<SideProps, 'quote' | 'onSource'>;
}) {
  const nothing =
    line.sources.length === 0 && line.anchors.length === 0 && line.unsourced === undefined;
  return (
    <>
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
            const key = `${source.target}-${String(i)}`;
            // Even a resolved citation can have a shortened target. It could now
            // name a different note, so never offer a lookup of the fragment.
            if (source.cut) {
              return (
                <li key={key} className="text-fg-muted">
                  Citation shortened by the server. Its exact location is unknown.
                  {source.at ? ` Locator as returned · ${locatorText(source.at)}` : ''}
                </li>
              );
            }
            const open = inline && source.resolved && cites(source.target, inline.quote);
            return (
              <li key={key}>
                <span className="text-fg-muted">Cites </span>
                {source.resolved ? (
                  inline ? (
                    <button
                      type="button"
                      aria-expanded={open}
                      data-source={source.target}
                      data-cite={`${role}:${String(i)}`}
                      className={`min-h-6 text-left ${LINK}`}
                      onClick={() => {
                        inline.onSource(open ? null : source.target, `${role}:${String(i)}`);
                      }}
                    >
                      {source.target}
                    </button>
                  ) : (
                    <Link
                      className={LINK}
                      to={inspectHref({
                        vault: line.loc.vault,
                        note: source.target,
                        as_of: asOf ?? undefined,
                      })}
                    >
                      {source.target}
                      {source.at ? ` · ${locatorText(source.at)}` : ''}
                    </Link>
                  )
                ) : (
                  <span>
                    {source.target}{' '}
                    <span className="font-medium text-warning">Source unavailable</span>
                  </span>
                )}
                {source.at && (inline || !source.resolved) ? (
                  <span className="text-fg-muted"> · {locatorText(source.at)}</span>
                ) : null}
                {open ? (
                  <div className="mt-2 border-l-2 border-edge-citation pl-3">
                    <QuoteText
                      quote={inline.quote}
                      vault={line.loc.vault}
                      at={source.at}
                      asOf={asOf}
                    />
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
    </>
  );
}

/** One set of verified references feeds both the card and the pair's ordering. */
function useEndorsements(vault: string, side: Side | undefined, cutoff: string | null) {
  const target = side?.line.loc;
  const line_id = target?.line_id;
  const links = useToolQuery(
    'links',
    target && !target.cut && target.vault === vault && line_id && cutoff
      ? {
          vault,
          note: target.note,
          line_id,
          direction: 'in',
          kind: ['relation'],
          limit: 20,
        }
      : null,
  );
  const page = links.loading ? undefined : links.data;
  let partial = page?.more || page?.cut;
  const locations: NoteLoc[] = [];
  for (const edge of page?.edges ?? []) {
    if (edge.cut) partial = true;
    if (edge.kind !== 'relation' || edge.name !== 'endorses') continue;
    const { from, to } = edge;
    if (
      !target ||
      edge.cut ||
      !('note' in to) ||
      !sameLine(to, target) ||
      to.checksum !== target.checksum ||
      !('note' in from) ||
      from.vault !== vault ||
      !from.line_id ||
      !from.lines ||
      from.cut ||
      to.cut
    ) {
      partial = true;
      continue;
    }
    if (!locations.some((known) => sameLine(known, from))) locations.push(from);
  }
  // Reset the span reads when returning to Now, even if we later reopen the same day.
  const reviews = useElsewhere(
    vault,
    page && target ? `${locKey(target)}\n${target.checksum}` : '',
    locations,
  );
  const items: Side[] = [];
  let pending = links.loading;
  const missing = (error: unknown) => error instanceof ApiError && error.status === 404;
  let unavailable =
    (cutoff !== null && (!line_id || target.cut || target.vault !== vault)) || missing(links.error);
  let failed = links.error && !missing(links.error);
  let failure: Error | undefined = links.error;
  const delay = (error: Error) => (error instanceof ApiError ? (error.retryAfter ?? 0) : 0);
  for (const loc of locations) {
    const result = reviews.got.get(locKey(loc));
    if (!result) {
      pending = true;
      continue;
    }
    if (result.incomplete || result.side?.line.cut) partial = true;
    if (result.error && (!failure || delay(result.error) > delay(failure))) failure = result.error;
    const review = result.side;
    if (
      !review ||
      review.line.loc.cut ||
      review.line.loc.checksum !== loc.checksum ||
      review.line.loc.lines?.[0] !== loc.lines?.[0] ||
      !review.line.pointers.some(
        (p) => !p.cut && p.type === 'endorses' && p.resolved && p.line_id === line_id,
      )
    ) {
      if (!result.error || missing(result.error)) unavailable = true;
      else failed = true;
      continue;
    }
    items.push(review);
  }
  // The order of incoming edges is not a chronology.
  items.sort((a, b) => locKey(a.line.loc).localeCompare(locKey(b.line.loc)));
  return { items, pending, partial, unavailable, failed, failure, reload: links.reload };
}

type Endorsements = ReturnType<typeof useEndorsements>;

/** Group exact stamps only. A review can point at both sides, but is still one event. */
function sameDayOrder(
  before: ObsLine,
  after: ObsLine | undefined,
  earlier: Endorsements,
  later: Endorsements | undefined,
  cutoff: string | null,
  asOf: string | null,
  replacement?: NoteLoc,
) {
  const votes = new Map<string, { line: ObsLine; original: boolean; replacement: boolean }>();
  for (const { line } of earlier.items) {
    votes.set(locKey(line.loc), { line, original: true, replacement: false });
  }
  for (const { line } of later?.items ?? []) {
    const key = locKey(line.loc);
    votes.set(key, { line, original: votes.has(key), replacement: true });
  }
  const stamps = [
    before.written,
    after?.written,
    ...Array.from(votes.values(), (v) => v.line.written),
  ];
  const link = (line: ObsLine, label: string) => (
    <Link className={LINK} to={inspectLineHref(line.loc, asOf ?? undefined)}>
      {label}
    </Link>
  );
  const original = () => link(before, replacement ? 'the earlier line' : 'the selected line');
  const pairIncomplete =
    before.loc.cut ||
    !before.loc.line_id ||
    after?.loc.cut ||
    replacement?.cut ||
    replacement?.checksum !== after?.loc.checksum;
  const incomplete = (list: Endorsements) => list.partial || list.failed || list.unavailable;
  // A complete vote can rule out another target even if its incoming list failed.
  // A matching id alone cannot confirm it: ids are scoped to the named note.
  function unverified(line: ObsLine, target: NoteLoc) {
    return (
      line.cut ||
      line.pointers.some((p) => p.type === 'endorses' && (p.cut || p.line_id === target.line_id))
    );
  }
  return [...new Set(stamps.filter(isDay))].sort().map((stamp) => {
    if (stamps.filter((s) => s === stamp).length < 2) return null;
    const title = `Same-day order · ${stamp}`;
    const reviews = [...votes.values()]
      .filter((v) => v.line.written === stamp)
      .sort((a, b) => locKey(a.line.loc).localeCompare(locKey(b.line.loc)));
    // A shortened decision reference affects the supersession, never a separately
    // verified vote. Keep the latter even when all three stamps coincide.
    const showPair =
      after &&
      before.written === stamp &&
      (after.written === stamp || reviews.some((v) => v.replacement));
    const warning =
      showPair && pairIncomplete ? (
        <p key={stamp}>
          Same-day order cannot be checked for the two decision lines on {stamp} because a reference
          is incomplete or has changed.
        </p>
      ) : null;
    if (warning && !reviews.length) return warning;
    return (
      <div
        key={stamp}
        role="group"
        aria-label={title}
        className="flex flex-col gap-1 rounded-md border border-line bg-surface p-3"
      >
        <h4 className="font-medium">{title}</h4>
        {cutoff ? <p>{stamp <= cutoff ? `Stamped by ${cutoff}` : 'Stamped later'}</p> : null}
        <p className="text-fg-muted">
          References put the cited line first. Stamps and display order cannot tell us who saw what
          or when.
        </p>
        {earlier.pending || later?.pending ? (
          <p role="status">Still checking endorsement references…</p>
        ) : null}
        {before.cut || after?.cut || incomplete(earlier) || (later && incomplete(later)) ? (
          <p>Some references may be missing. See Evidence on the cards for details.</p>
        ) : null}
        {warning}
        {showPair && !pairIncomplete ? (
          <p>
            {link(after, 'The replacement')} supersedes {original()}.
          </p>
        ) : null}
        {reviews.map(({ line, original: citesBefore, replacement: citesAfter }) => (
          <p key={locKey(line.loc)}>
            {link(line, `Endorsement in ${line.loc.note} · line ${line.loc.lines?.[0] ?? ''}`)}{' '}
            endorses {citesBefore ? original() : null}
            {citesBefore && citesAfter ? ' and ' : null}
            {citesAfter && after ? link(after, 'the replacement') : null}.
            {!citesBefore && unverified(line, before.loc)
              ? ' Whether it also endorses the earlier line is unverified.'
              : null}
            {replacement && !citesAfter && unverified(line, replacement) ? (
              <>
                {' '}
                Whether it also endorses the replacement is unverified.
                {after?.written === stamp ? ' Their order is unknown.' : null}
              </>
            ) : replacement && !citesAfter ? (
              <>
                {' '}
                {after?.written === stamp
                  ? 'Order relative to the replacement is unknown from this reference. '
                  : null}
                This vote does not establish approval of the replacement.
              </>
            ) : null}
          </p>
        ))}
        {reviews.length > 1 ? <p>Order among these endorsements is unknown.</p> : null}
      </div>
    );
  });
}

/** Compare the lines carrying citations, never the source title, meeting date or validity. */
function EvidenceByDay({
  side,
  endorsements,
  day,
  asOf,
  children,
}: {
  side: Side;
  endorsements: Endorsements;
  day: string | null;
  asOf: string | null;
  children: ReactNode;
}) {
  const { line } = side;
  const { pending, partial, unavailable, failed, failure, reload } = endorsements;
  const heading = useRef<HTMLHeadingElement>(null);
  const cutoff = day !== null && isDay(day) ? day : null;
  const groups = { by: [] as Side[], after: [] as Side[], unknown: [] as Side[] };
  const labels = {
    by: `Stamped by ${cutoff ?? ''}`,
    after: 'Stamped later',
    unknown: 'Timing unknown',
  };
  function groupOf(item: ObsLine) {
    const when = cutoff ? stampedBy(item, cutoff) : 'unknown';
    return when === 'unclear' ? 'unknown' : when;
  }
  const direct = line.sources.length > 0 || line.anchors.length > 0 || line.unsourced !== undefined;
  if (direct) groups[groupOf(line)].push(side);
  for (const review of endorsements.items) groups[groupOf(review.line)].push(review);
  const { wait } = useRetryAfter(failure);

  return (
    <>
      <h5 ref={heading} tabIndex={-1} className="text-xs text-fg-subtle uppercase">
        Evidence
      </h5>
      {!direct ? children : null}
      {(['by', 'after', 'unknown'] as const).map((group) => {
        const items = groups[group];
        if (!items.length) return null;
        const title = cutoff ? labels[group] : undefined;
        // Keep the citation button mounted through date changes so Escape and Back
        // can return focus to the very button that opened the quote.
        return (
          <div
            key={items.includes(side) ? 'direct' : group}
            role={title ? 'group' : undefined}
            aria-label={title}
            className="flex flex-col gap-2"
          >
            {title ? <h6 className="font-medium">{title}</h6> : null}
            {items.map((item) =>
              item === side ? (
                <div key="direct" className="flex flex-col gap-2">
                  {children}
                </div>
              ) : (
                <Endorsement key={locKey(item.line.loc)} side={item} asOf={asOf} />
              ),
            )}
          </div>
        );
      })}
      {pending ? <p role="status">Checking endorsements…</p> : null}
      {partial ? (
        <p className="text-fg-muted">
          Only part of the list or its supporting details could be read.
        </p>
      ) : null}
      {unavailable ? (
        <p className="text-fg-muted">Supporting lines may be unavailable or have changed.</p>
      ) : null}
      {failed ? <p className="text-fg-muted">The request for supporting lines failed.</p> : null}
      {failure ? (
        <Button
          className="h-auto min-h-8 self-start text-sm"
          aria-disabled={pending || wait > 0 || undefined}
          onClick={() => {
            if (pending || wait > 0) return;
            // Recheck the relation as well as the span. Neither the note nor
            // the viewer's access needs to have stayed the same.
            heading.current?.focus();
            reload();
          }}
        >
          Retry endorsements{wait > 0 ? ` in ${wait}s` : ''}
        </Button>
      ) : null}
    </>
  );
}

function Endorsement({ side, asOf }: { side: Side; asOf: string | null }) {
  const { line, raw } = side;
  const { loc } = line;
  return (
    <div className="flex flex-col gap-1 border-l-2 border-edge-citation pl-3">
      <p>Endorsement · {decisionText(side)}</p>
      <p className="text-fg-muted tabular-nums">
        Stamp {line.written ?? 'unknown'} · Applies{' '}
        {rangeText({ ...line, raw }) ?? 'on unknown dates'}
      </p>
      <Link className={LINK} to={inspectLineHref(loc, asOf ?? undefined)}>
        {loc.note} · line {loc.lines?.[0]}
      </Link>
      <Citations
        line={line}
        role={`endorsement in ${loc.note} on line ${loc.lines?.[0] ?? ''}`}
        asOf={asOf}
      />
    </div>
  );
}

function SideCard({
  endorsements,
  label,
  role,
  incomplete,
  side,
  dates,
  words,
  day,
  today,
  asOf,
  viewer,
  home,
  quote,
  onSource,
}: SideProps) {
  const heading = useId();
  const { line, raw } = side;
  const effective = raw === undefined ? undefined : parseLine(raw).effective;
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
      {line.loc.note === home ? null : (
        <p className="text-fg-muted">
          In another note: <span className="break-all text-fg">{line.loc.note}</span>
        </p>
      )}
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
              {rangeText(dates)}
              {raw === undefined || effective
                ? ''
                : ' (counted from the observation date: it names no effective date)'}
            </span>
          ) : (
            <Unknown>Unknown: the line has no effective date and no observation date</Unknown>
          )}
        </Fact>
        <Fact term="Observed">
          {line.date ? (
            <span className="tabular-nums">{line.date}</span>
          ) : (
            <Unknown>Unknown: no observation date on the line</Unknown>
          )}
        </Fact>
        <Fact term="Stamp">
          <StampFact dates={dates} />
        </Fact>
        <Fact term={day === null ? 'Now' : `On ${day}`}>
          <span className="flex flex-col">
            <span>{effectText(dates, day, today)}</span>
            {day === null ? null : <span>{stampText(line, day)}</span>}
          </span>
        </Fact>
      </Facts>
      <div className="flex flex-col gap-2">
        <EvidenceByDay
          endorsements={endorsements}
          key={locKey(line.loc)}
          side={side}
          day={day}
          asOf={asOf}
        >
          <Citations line={line} role={role} asOf={asOf} inline={{ quote, onSource }} />
        </EvidenceByDay>
        {incomplete ? (
          <p className="text-fg-muted">
            The replacement was only partly read. Some evidence may be missing.
          </p>
        ) : null}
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
function jumps(before: Dates, after: Dates | undefined, today: string) {
  const start = (dates: Dates | undefined) =>
    dates && !neverApplied(dates) ? dates.valid?.from : undefined;
  const named: Array<[string | undefined, string]> = [
    [start(before), 'start of the earlier line'],
    [start(after), 'start of the replacement'],
    [after?.written, 'stamp of the replacement'],
  ];
  const days = new Map<string, string[]>();
  for (const [day, what] of named) {
    if (!isDay(day) || day > today) continue;
    days.set(day, [...(days.get(day) ?? []), what]);
  }
  return [...days.entries()].sort(([a], [b]) => (a < b ? -1 : 1));
}

const CAVEAT =
  'These dates are read from the lines as the vault holds them today. A stamp is the date a line says it was written down: it does not prove when the vault first held the line, and a line without one is given no date from anywhere else. This is not the note as it stood on an earlier day: a line edited since is shown as it reads today, and a line removed since does not appear.';

function OpenComparison({
  asOf,
  resolved,
  onChange,
  resting = false,
  vault,
  note,
}: ComparisonProps & { vault: string; note: string }) {
  const { at, decision, from, set, mark } = useComparisonAddress();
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
    () => (data ? (data.lines ?? []).map((line) => sideOf(data, line)) : []),
    [data],
  );
  const changes = useMemo(() => changesOf(lines), [lines]);
  const compared = readCompare(at.compare);
  // The line in view: the one `compare` names alone, else the selected one, else the
  // first line of the decision in view (the selection contract's `decision`, which the
  // atlas itself does not read).
  const only = compared !== null && !isPair(compared) ? compared.only : null;
  const focus = only ?? at.line ?? decision;
  const index = pickChange(changes, compared, focus);
  const change = changes[index];
  const checksum = data && 'checksum' in data.loc ? data.loc.checksum : '';
  const scope = `${note}\n${checksum}`;

  // Replacements that are in other notes, read from there: all of the note's at once.
  const away = useMemo(
    () =>
      changes.map((c) => c.after).filter((loc) => !lines.some((l) => sameLine(l.line.loc, loc))),
    [changes, lines],
  );
  const elsewhere = useElsewhere(vault, scope, away);
  const here = change ? lines.find((l) => sameLine(l.line.loc, change.after)) : undefined;
  const fetched = change && !here ? elsewhere.got.get(locKey(change.after)) : undefined;
  const after = here ?? fetched?.side;
  function datesOf({ line, raw, completeBy }: Side): Dates {
    const startOf = (loc: NoteLoc) => {
      if (loc.vault !== vault || !loc.line_id) return undefined;
      const found =
        lines.find((side) => sameLine(side.line.loc, loc)) ?? elsewhere.got.get(locKey(loc))?.side;
      if (!found) return undefined;
      // The byte cap can shorten a list on the replacement, but keeps its dates.
      return found.line.valid?.from ?? found.line.written ?? null;
    };
    // Only the dates can ignore the cut. The evidence may still be incomplete.
    const { cut, ...rest } = line;
    if (cut && completeBy) return { ...rest, superseded_by: completeBy, raw, startOf };
    return { ...line, raw, startOf };
  }

  // A pair the address names that is not among the changes: said, not replaced by another.
  const stale = data !== undefined && isPair(compared) && !change;
  const selected = focus === null ? undefined : lines.find((l) => l.line.loc.line_id === focus);
  const alone = change || stale ? undefined : selected;

  // The decision in view is named in `compare` by its line id, in the same history
  // entry and before the note is read, so that the address says what is compared. A
  // line named alone stands for its change, or for itself when it is part of none. The
  // atlas keeps both `compare` and `decision` on a change of day.
  const byDecision = at.line === null && decision !== null && at.compare === COMPARE_OPEN;
  useEffect(() => {
    if (byDecision) set({ compare: decision }, 'replace');
  }, [byDecision, decision, set]);

  // Which note each citation on show names, asked of the server while a source is open:
  // that alone says which citation holds the open source.
  const names = useMemo(() => {
    const sides = [change?.before, change ? after : alone];
    const targets = sides.flatMap((side) => side?.line.sources ?? []);
    return [...new Set(targets.filter((s) => s.resolved && !s.cut).map((s) => s.target))];
  }, [change, after, alone]);
  const unasked = names.filter((name) => name !== at.source);
  const { paths, learn, retry } = usePaths(vault, scope, unasked, at.source !== null);
  const onPath = useCallback(
    (asked: string, path: string) => {
      learn(asked, path);
      set({ source: path }, 'replace');
    },
    [learn, set],
  );
  const quote = useQuote(
    vault,
    at.source,
    at.source !== null && names.includes(at.source),
    paths,
    onPath,
  );
  const cited = names.some((name) => cites(name, quote));
  // Not yet known whether a citation names the open source, or it could not be asked.
  // The server is still asked which note some citation on show names.
  const asking = at.source !== null && unasked.some((name) => !paths.has(name));
  const finding = !cited && asking;
  const unfound =
    at.source !== null && !cited && !finding && unasked.some((name) => paths.get(name) === null);
  // A source in the address that no citation on show names is not shown, and says
  // nothing (design/second-mind/SELECTION.md, section 4).
  const openSource = cited || finding || unfound;

  // Opening a source names both sides too, so the address alone restores what is shown.
  // Which citation it was opened from goes with the history entry, for the focus.
  const onSource = (target: string | null, cite: string) => {
    const named = change ? compareValue(change) : at.compare;
    set({ compare: named, source: target }, 'push', target === null ? undefined : cite);
  };

  // Which notes the selected line's own pointers name as holding the line it replaces,
  // asked of the server as the citations are: a name is not matched to a title here.
  const replaced = useMemo(
    () => (alone && !alone.line.cut ? replacedNames(alone.line) : []),
    [alone],
  );
  const pointed = usePaths(vault, `${scope}\npointers`, replaced, replaced.length > 0);

  const stated = asOf === null ? null : (resolved ?? asOf);
  const day = stated === null ? null : (asOfDay(stated) ?? stated.slice(0, 10));
  const cutoff = day !== null && isDay(day) ? day : null;
  const earlier = useEndorsements(vault, change?.before ?? alone, cutoff);
  const later = useEndorsements(vault, after, cutoff);
  // Today as the server stamps it, from the note's lines and from every replacement of
  // its lines that is in another note: the same for each of the note's changes.
  const today = currentDay([
    ...lines.map((l) => l.line.written),
    ...[...elsewhere.got.values()].map((f) => f.side?.line.written),
  ]);
  const title = data ? noteTitle(textByLine(data), note) : null;
  const heading = useId();
  const { ref, room } = useCovered();

  // Opened from the scrubber's button, the sheet takes the focus at its heading: it
  // stands before the button, so Tab would otherwise pass it by. Opened from the address,
  // it leaves the focus where it is.
  const top = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    if (document.activeElement?.id === TOGGLE_ID) top.current?.focus();
  }, []);

  // Which citation the open source was opened from is the history entry's to say. An
  // entry the atlas wrote with the same source open (a change of day) says nothing, so
  // it is given what the entry before it said.
  const openedFrom = useRef<{ source: string; citation: string } | null>(null);
  useEffect(() => {
    if (at.source === null) openedFrom.current = null;
    else if (from !== null) openedFrom.current = { source: at.source, citation: from };
    else if (openedFrom.current?.source === at.source) mark(openedFrom.current.citation);
  }, [at.source, from, mark]);

  // The citation that holds the open source for the focus: the one it was opened from,
  // if it is open now; else the first that is.
  const openCitation = useCallback(() => {
    const open = [
      ...(ref.current?.querySelectorAll<HTMLElement>('button[data-source][aria-expanded="true"]') ??
        []),
    ];
    const kept = openedFrom.current?.source === at.source ? openedFrom.current.citation : null;
    const want = from ?? kept;
    return open.find((button) => button.dataset['cite'] === want) ?? open[0] ?? null;
  }, [ref, from, at.source]);

  // Escape steps back one level wherever the focus is, as the atlas's own does: the open
  // source first, then the comparison. It is heard before the atlas hears it (on
  // `window`), so the note stays selected; an open dialog takes it first.
  useEffect(() => {
    if (overlayOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      event.preventDefault();
      // The focus goes back to what opened the thing closed, unless the reader is in a
      // field of the scrubber, which stays in reach.
      const stay = inField();
      if (openSource) {
        const to = openCitation() ?? top.current;
        set({ source: null });
        if (!stay) to?.focus();
      } else {
        set({ compare: null, source: null });
        if (!stay) document.getElementById(TOGGLE_ID)?.focus();
      }
    };
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
    };
  }, [overlayOpen, openSource, set, openCitation]);

  // When the browser's Back closes the open source or puts another in its place, or the
  // source goes and takes the focus with it, the focus returns to its citation
  // (design/second-mind/SELECTION.md, section 3). An action of the sheet itself places
  // the focus where it belongs, and is left alone.
  //
  // `back` is a step through the history that the focus has not followed yet. It is set
  // by the step itself, not by the kind of the last navigation, which stays what it was
  // long after (and is a step back on a page just loaded). It is kept while the server
  // is still asked which citations hold the source, since the one the entry was opened
  // from may be among them, and let go by the reader's next action: another step, or
  // moving the focus.
  const entry = useLocation().key;
  const kind = useNavigationType();
  const seen = useRef(entry);
  const back = useRef(false);
  const lastOpen = useRef<HTMLElement | null>(null);
  // The sheet's own placing of the focus is not the reader's.
  const placing = useRef(false);
  useEffect(() => {
    const onFocus = () => {
      if (!placing.current) back.current = false;
    };
    document.addEventListener('focusin', onFocus);
    return () => {
      document.removeEventListener('focusin', onFocus);
    };
  }, []);
  useEffect(() => {
    const place = (to: HTMLElement | null) => {
      if (inField()) return;
      placing.current = true;
      to?.focus();
      placing.current = false;
    };
    if (seen.current !== entry) {
      seen.current = entry;
      if (kind === NavigationType.Pop) back.current = true;
      else if (kind === NavigationType.Push) back.current = false;
    }
    if (openSource) {
      const now = openCitation();
      if (now === null) {
        // Not known yet which citation holds it: what is owed stays owed. Known not to
        // be found: there is no citation to go to, and a lost focus goes to the heading.
        if (finding) return;
        if (lastOpen.current && focusLost()) place(top.current);
        lastOpen.current = null;
        back.current = false;
        return;
      }
      // A step through the history left this source open (another took its place, as
      // on Back between two, or the citation the entry was opened from is known only
      // now), or another source took the place of one that went with the focus.
      const lost = focusLost();
      const other = now !== lastOpen.current;
      if (back.current ? other || lost : other && lost && lastOpen.current !== null) place(now);
      lastOpen.current = now;
      if (!asking) back.current = false;
      return;
    }
    const to = lastOpen.current;
    const move = back.current || focusLost();
    lastOpen.current = null;
    back.current = false;
    if (to && move) place(to.isConnected ? to : top.current);
  });

  // The note as the server names it: the address may name it another way.
  const home = data && 'note' in data.loc ? data.loc.note : note;
  const shared = { day, today, asOf, viewer: session.caller.actor, home, quote, onSource };
  const part = data?.truncated ? 'the part of this note that was read' : 'this note';
  let body: ReactNode;
  if (read.error && !read.loading) {
    body = <ServerError error={read.error} onRetry={read.reload} />;
  } else if (!data) {
    body = <LoadingState label="Reading the note’s lines" lines={3} />;
  } else if (change) {
    const beforeText = decisionText(change.before);
    // Words are compared only where both lines' text was read: a placeholder is no text.
    const both = change.before.raw !== undefined && after?.raw !== undefined;
    const words =
      after && both
        ? changedWords(beforeText, decisionText(after))
        : unmarked(beforeText, after ? decisionText(after) : undefined);
    const beforeDates = datesOf(change.before);
    const afterDates = after && datesOf(after);
    const sides = [
      { role: 'earlier line' as const, line: beforeDates },
      ...(afterDates ? [{ role: 'replacement' as const, line: afterDates }] : []),
    ];
    const notice = day === null ? null : hindsight(day, sides);
    const days = jumps(beforeDates, afterDates, today);
    body = (
      <>
        <div className="flex flex-col gap-2 text-md text-fg">
          {afterDates ? <p>{recordingText('replacement', afterDates)}</p> : null}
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
        {after && !words.marked ? (
          <p className="text-fg-muted">
            {both
              ? `The words that differ are not marked: a line is longer than ${String(DIFF_WORDS)} words, or than ${String(DIFF_TOKENS)} words and marks of punctuation.`
              : 'The words that differ are not marked: the text of a line was not read.'}
          </p>
        ) : null}
        {sameDayOrder(change.before.line, after?.line, earlier, later, cutoff, asOf, change.after)}
        <div className="grid items-start gap-3 md:grid-cols-2">
          <SideCard
            endorsements={earlier}
            label="Before"
            role="earlier line"
            side={change.before}
            dates={beforeDates}
            words={words.before}
            {...shared}
          />
          {after && afterDates ? (
            <SideCard
              endorsements={later}
              label="After"
              role="replacement"
              incomplete={!!fetched?.incomplete}
              side={after}
              dates={afterDates}
              words={words.after}
              {...shared}
            />
          ) : (
            <div className="flex flex-col gap-2 rounded-md border border-line bg-surface p-3">
              <h4 className="text-xs text-fg-subtle uppercase">After · the replacement</h4>
              {fetched?.error ? (
                <ServerError
                  error={fetched.error}
                  onRetry={() => {
                    elsewhere.retry(change.after);
                  }}
                />
              ) : !fetched ? (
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
    const unnamed = unnamedChanges(lines);
    // What the selected line's own pointers say it replaces, when its details are whole.
    const says =
      alone && !alone.line.cut
        ? replaces(alone.line, lines, home, (name) => pointed.paths.get(name))
        : null;
    const pointers = says
      ? says.here +
        says.unread +
        says.elsewhere.length +
        says.unsure.length +
        says.pending +
        says.unresolved
      : 0;
    let none: string;
    if (stale) {
      none =
        'The pair this address names is not among the changes read from this note: one of its lines may have been edited or removed since.';
    } else if (focus !== null && !selected) {
      none = `The selected line is not among the lines read from ${part}, so nothing is said here about what replaced it.`;
    } else if (alone?.line.cut) {
      none =
        'The server cut some details of the selected line, so whether a line replaced it, and what it replaces, are not known here.';
    } else if (alone && (alone.line.superseded_by?.length ?? 0) > 0) {
      none =
        'The selected line is marked as replaced, but its replacement cannot be named here, so there is no pair to show.';
    } else if (alone) {
      none =
        pointers === 0
          ? 'Nothing has replaced the selected line, and it names no line that it replaces.'
          : 'Nothing has replaced the selected line.';
    } else if (unnamed > 0) {
      none = `${unnamed === 1 ? 'A line' : `${String(unnamed)} lines`} of ${part} ${unnamed === 1 ? 'is' : 'are'} marked as replaced, but the replacement cannot be named here, so there is no pair to show.`;
    } else if (lines.some((l) => l.line.cut)) {
      none = `No replaced line was found in ${part}, but the server cut some details of its lines, so one may be missing.`;
    } else {
      none = `No line of ${part} has been replaced, so there is no before and after to compare.`;
    }
    body = (
      <>
        <p className="text-md text-fg">{none}</p>
        {says && says.here > 0 ? (
          <p className="text-md text-fg">
            It names a line of this note as the one it replaces, but that line is not marked as
            replaced by it in what was read, so there is no pair to show.
          </p>
        ) : null}
        {says && says.unread > 0 ? (
          <p className="text-md text-fg">
            It names a line of this note as the one it replaces, and that line is not among the
            lines read.
          </p>
        ) : null}
        {says && says.elsewhere.length > 0 ? (
          <p className="text-md text-fg">
            It replaces a line of {says.elsewhere.map((name) => `“${name}”`).join(' and ')}, which
            is not this note: select that note to see the two side by side.
          </p>
        ) : null}
        {says && says.unsure.length > 0 ? (
          <p className="flex flex-wrap items-center gap-2 text-md text-fg">
            <span>
              It replaces a line of {says.unsure.map((name) => `“${name}”`).join(' and ')}. The
              server could not be asked which note that is, so whether it is this note is not known
              here.
            </span>
            <Button
              className="min-h-7 text-sm"
              onClick={() => {
                // The button goes with the answer: the heading takes the focus.
                pointed.retry();
                top.current?.focus();
              }}
            >
              Try again
            </Button>
          </p>
        ) : null}
        {says && says.pending > 0 ? (
          <p role="status" className="text-md text-fg-muted">
            Finding which note it names as holding the line it replaces…
          </p>
        ) : null}
        {says && says.unresolved > 0 ? (
          <p className="text-md text-fg">
            It names a line to replace that the server could not find.
          </p>
        ) : null}
        {changes.length > 0 ? (
          <p>
            <Button
              className="min-h-8 text-sm"
              onClick={() => {
                // The button goes with what it replaces: the heading takes the focus.
                set({ compare: compareValue(changes[0] ?? null), source: null });
                top.current?.focus();
              }}
            >
              {changes.length === 1
                ? 'Show the change this note records'
                : `Show the ${String(changes.length)} changes this note records`}
            </Button>
          </p>
        ) : null}
        {alone ? sameDayOrder(alone.line, undefined, earlier, undefined, cutoff, asOf) : null}
        {alone ? (
          <SideCard
            endorsements={earlier}
            role="line"
            side={alone}
            dates={datesOf(alone)}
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
      inert={resting}
      ref={ref}
      id={PANEL_ID}
      aria-labelledby={heading}
      style={room === null ? undefined : { height: room }}
      className="absolute inset-x-0 bottom-full z-30 flex h-[60vh] flex-col gap-3 overflow-y-auto border-t border-line bg-surface-2 p-4 text-sm wrap-anywhere text-fg"
    >
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <h3 id={heading} ref={top} tabIndex={-1} className="text-md font-semibold text-fg">
          Before and after{title ? ` · ${title}` : ''}
        </h3>
        {change && changes.length > 1 ? (
          <div className="flex items-center gap-2">
            <Button
              variant="ghost"
              className="min-h-7 text-sm aria-disabled:cursor-not-allowed aria-disabled:text-fg-subtle aria-disabled:hover:bg-transparent"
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
              className="min-h-7 text-sm aria-disabled:cursor-not-allowed aria-disabled:text-fg-subtle aria-disabled:hover:bg-transparent"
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
          className="ml-auto min-h-7 text-sm"
          onClick={() => {
            set({ compare: null, source: null });
            document.getElementById(TOGGLE_ID)?.focus();
          }}
        >
          Close
        </Button>
      </div>
      {day !== null && isDay(day) && (change || alone) ? (
        <p className="text-fg-muted">
          Evidence follows the stamp on the citing line or endorsement. Only records you can read
          now appear here. A missing citation cannot tell us what someone knew or how carefully they
          decided.
        </p>
      ) : change || alone ? (
        <p className="text-fg-muted">
          Choose a day on the scrubber to check endorsements alongside each line’s own citations.
        </p>
      ) : null}
      {body}
      {data && finding ? (
        <p role="status" className="text-fg-muted">
          Finding which citation names the open source…
        </p>
      ) : null}
      {data && unfound ? (
        <p role="alert" className="flex flex-wrap items-center gap-2">
          <span>
            A cited source could not be read, so it is not known which citation names the open
            source.
          </span>
          <Button
            className="min-h-7 text-sm"
            onClick={() => {
              // The button goes with the answer: the heading takes the focus.
              retry();
              top.current?.focus();
            }}
          >
            Try again
          </Button>
        </p>
      ) : null}
      {data?.cut ? (
        <p className="text-fg-muted">
          The server shortened this note. Some evidence may be missing.
        </p>
      ) : null}
      {data?.truncated ? (
        <p className="text-fg-muted">
          This note is longer than one read: a change whose earlier line is further down than what
          was read is not listed.
        </p>
      ) : null}
      {data && (change || alone) ? <p className="text-fg-muted">{CAVEAT}</p> : null}
    </section>
  );
}
