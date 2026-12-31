// While you were away: what the viewer's memory gained since the last recap they marked as
// seen, how much of it was read, and the way to each line's source. The replay is the
// player's (../player). Only "Mark as seen" moves the start of the next recap.
//
// A line that a later one replaced says so, with the words of the line that holds instead:
// the replacement may be many writes further down, or a person's, and then not listed at all.

import { useEffect, useId, useRef, useState, type ReactNode, type RefObject } from 'react';
import { Link } from 'react-router';

import { ApiError } from '../../api/client';
import type { ActivityLine, GraphEdge } from '../../api/generated';
import { decisionText } from '../../atlas/decisionText';
import { useLocalDay } from '../../briefing/rediscovery/day';
import { noteName } from '../../briefing/scope';
import { addDays, isDay } from '../../briefing/time';
import { Button } from '../../components/Button';
import { ErrorState, LoadingState } from '../../components/states';
import {
  AuthorChip,
  CategoryTag,
  LINK,
  LineText,
  ProvenanceChip,
  SupersededMark,
  currentDay,
  inspectHref,
  inspectLineHref,
  parseLine,
} from '../../provenance';
import { useTheme } from '../../theme/theme-context';
import { RecapPlayer } from '../player';
import type { RecapChange, RecapWindow, WriteChange } from '../window';
import {
  clearReminders,
  updateReminder,
  useClearFailed,
  useReminders,
  type Reminder,
} from './deferred';
import { queueOf } from './queue';
import { keyOf, type Ref } from './questions';
import { isCut, namedAuthor, type Reading } from './read';
import type { Fate, Successor } from './replaced';
import { forgetSeen, markSeen, useSeen, viewerOf } from './seen';
import type { Morning } from './useMorning';

/** The words around the dates are English, and so are these. */
const TIME = {
  month: 'short',
  day: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
} as const;
const DATE = new Intl.DateTimeFormat('en', TIME);
const DATE_OF_YEAR = new Intl.DateTimeFormat('en', { ...TIME, year: 'numeric' });
/** With its year when that is not this one: the last recap may be long ago. */
const when = (ms: number) =>
  (new Date(ms).getFullYear() === new Date().getFullYear() ? DATE : DATE_OF_YEAR).format(ms);

const plural = (n: number, one: string, many = `${one}s`) =>
  `${n.toLocaleString('en')} ${n === 1 ? one : many}`;

/** What stands in the way of a complete recap, and whether asking again can help. */
const GAPS: Record<
  Exclude<RecapWindow['coverage']['graph'], 'complete'>,
  { words: string; help: 'again' | 'further' | null }
> = {
  budget: { words: 'there is more than one reading takes', help: 'further' },
  cursor: { words: 'the memory changed while it was read', help: 'again' },
  unavailable: { words: 'the server stopped answering', help: 'again' },
  denied: { words: 'the server refused a vault, so your access may have changed', help: 'again' },
  cut: { words: 'the server shortened an answer', help: null },
  incomplete: { words: 'the server’s answers do not add up to a whole listing', help: null },
};

function gapsOf({ coverage }: RecapWindow) {
  return (
    [
      ['Agent writes', coverage.activity],
      ['Notes and connections', coverage.graph],
    ] as const
  ).flatMap(([part, state]) => (state === 'complete' ? [] : [{ part, ...GAPS[state] }]));
}

/** Why it may not be known of a line whether a later one replaced it. */
const UNCHECKED: Record<NonNullable<Reading['replaced']['gap']>, string> = {
  budget: 'that takes more notes than one reading reads',
  unavailable: 'the server did not give the whole record of each',
};

/** One sentence that says what the night brought, and never "nothing" when it is unsure. */
function verdict(window: RecapWindow): string {
  const { changes, late, candidate, coverage } = window;
  if (changes.length > 0) return '';
  const alsoLate = late.length > 0 ? ' Some earlier writes arrived late.' : '';
  if (candidate === null) return `Nothing new was found in what could be read.${alsoLate}`;
  if (coverage.baseline !== 'acknowledged') {
    return `No agent wrote anything in this time. New notes and connections cannot be told yet.${alsoLate}`;
  }
  return late.length > 0
    ? `Nothing new was written in this time.${alsoLate}`
    : 'Nothing changed while you were away.';
}

function Tile({ label, count, about }: { label: string; count: number | null; about?: string }) {
  return (
    <div className="min-w-0 rounded-md border border-line bg-surface-2 p-3">
      <dt className="text-sm text-fg-muted">{label}</dt>
      <dd className="mt-1 text-2xl text-fg tabular-nums">
        {count === null ? 'Unknown' : count.toLocaleString('en')}
      </dd>
      {about ? <dd className="text-sm text-fg-muted">{about}</dd> : null}
    </div>
  );
}

const FEW = 5;
const STEP = 50;

/** The first few of a list, and more of it as the person asks. */
function Rows<T>({
  title,
  about,
  items,
  keyOf,
  children,
}: {
  title: string;
  about?: string;
  items: readonly T[];
  keyOf: (item: T) => string;
  children: (item: T) => ReactNode;
}) {
  const heading = useId();
  const [shown, setShown] = useState(FEW);
  const list = useRef<HTMLUListElement>(null);
  // The first row that "Show more" brought takes the focus: the button may be gone.
  const [brought, setBrought] = useState<number | null>(null);
  useEffect(() => {
    if (brought !== null) (list.current?.children[brought] as HTMLElement | undefined)?.focus();
  }, [brought]);
  if (items.length === 0) return null;
  const left = items.length - shown;
  return (
    <section aria-labelledby={heading} className="mt-6">
      <h3 id={heading} className="text-md font-semibold text-fg">
        {title}{' '}
        <span className="text-fg-muted tabular-nums">{items.length.toLocaleString('en')}</span>
      </h3>
      {about ? <p className="mt-1 text-sm text-fg-muted">{about}</p> : null}
      <ul ref={list} aria-labelledby={heading} className="mt-3 flex flex-col gap-3">
        {items.slice(0, shown).map((item) => (
          <li key={keyOf(item)} tabIndex={-1} className="min-w-0">
            {children(item)}
          </li>
        ))}
      </ul>
      {left > 0 ? (
        <Button
          className="mt-3"
          aria-label={`Show ${String(Math.min(left, STEP))} more: ${title}`}
          onClick={() => {
            setBrought(shown);
            setShown(shown + STEP);
          }}
        >
          Show {Math.min(left, STEP)} more
        </Button>
      ) : null}
    </section>
  );
}

/** The way to a line's evidence, or to the note a change is in. */
function Source({
  of,
  vault,
  note,
  line,
  at,
}: {
  of: string;
  vault: string;
  note: string;
  line?: string;
  at?: string | undefined;
}) {
  const href = inspectHref({ vault, note, line, at });
  return (
    <Link
      className={`${LINK} text-sm`}
      to={line === undefined ? href : `${href}#evidence`}
      aria-label={`Inspect source: ${of}`}
    >
      Inspect source
    </Link>
  );
}

/** Replacements named under one line. A line has more only where writers disagree. */
const NAMED = 3;

/** What holds instead of a line, or will: the words of the replacement, and the way to it. */
function Replacement({
  fate,
  write,
  titleOf,
}: {
  fate: Extract<Fate, { by: Successor[] }>;
  /** The write of the line replaced. */
  write: WriteChange;
  titleOf: Reading['titleOf'];
}) {
  const rest = fate.by.length - NAMED;
  /** The start of the sentence that the replacement ends. */
  const label = (by: Successor & { from?: string | undefined }) => {
    const { vault, note } = by.loc;
    const same = vault === write.vault && note === write.note;
    const where = same ? '' : ` in ${titleOf(by.loc) ?? noteName(note)}`;
    return fate.state === 'replaced'
      ? `Replaced${where} by`
      : `Will be replaced${where}${by.from ? ` from ${by.from}` : ' on a later day'} by`;
  };
  return (
    <span className="flex min-w-0 basis-full flex-col gap-1 border-s-2 border-line ps-3 text-sm text-fg-muted">
      {fate.by.slice(0, NAMED).map((by) => {
        const { loc, record } = by;
        const words = record?.raw === undefined ? null : decisionText(record);
        return (
          <span
            key={JSON.stringify([loc.vault, loc.note, loc.line_id])}
            className="flex min-w-0 flex-wrap items-center gap-2"
          >
            <span>
              {label(by)}
              {words === null ? ' a line that was not read' : ''}
            </span>
            {record ? <ProvenanceChip provenance={record.line.provenance} /> : null}
            <Link
              className={LINK}
              to={inspectLineHref(loc)}
              aria-label={`Open replacement${words === null ? '' : `: ${words}`}`}
            >
              Open replacement
            </Link>
            {words === null ? null : (
              <span className="min-w-0 basis-full">
                <LineText text={words} />
              </span>
            )}
          </span>
        );
      })}
      {rest > 0 ? <span>And {plural(rest, 'more line')}: see the source.</span> : null}
    </span>
  );
}

function Write({
  write,
  reading,
  day,
  only,
}: {
  write: WriteChange;
  reading: Reading;
  day: string;
  only?: ActivityLine;
}) {
  const row = reading.rowOf(write);
  const author = namedAuthor(row);
  const title = reading.titleOf(write) ?? noteName(write.note);
  return (
    <article
      aria-label={`${author?.actor ?? 'An agent'} wrote to ${title}`}
      className="rounded-md border border-line p-3"
    >
      <p className="flex flex-wrap items-center gap-2 text-sm text-fg-muted">
        <time dateTime={new Date(write.at).toISOString()} className="tabular-nums">
          {when(write.at)}
        </time>
        {author ? <AuthorChip author={author} /> : 'Author unavailable'}
        <span className="min-w-0 break-words">
          in <span className="font-medium text-fg">{title}</span>
          {write.on === 'new' ? ', a new note' : ''} ({write.vault})
        </span>
      </p>
      {row?.lines.length ? (
        <ul className="mt-2 flex flex-col gap-2">
          {(only ? [only] : row.lines).map((line) => {
            const words = parseLine(line.text).body || line.text;
            const fate = reading.replaced.of(write.vault, write.note, line.line_id, day);
            return (
              <li key={line.line_id} className="flex min-w-0 flex-wrap items-center gap-2">
                <CategoryTag category={line.category} />
                <ProvenanceChip provenance={line.provenance} />
                {fate.state === 'replaced' ? (
                  <SupersededMark {...(fate.count === undefined ? {} : { count: fate.count })} />
                ) : null}
                {fate.state === 'unchecked' ? (
                  <span className="text-sm text-fg-muted">Not checked for a replacement</span>
                ) : null}
                <Source of={words} vault={write.vault} note={write.note} line={line.line_id} />
                <span className="min-w-0 basis-full">
                  <LineText text={words} struck={fate.state === 'replaced'} />
                </span>
                {'by' in fate ? (
                  <Replacement fate={fate} write={write} titleOf={reading.titleOf} />
                ) : null}
              </li>
            );
          })}
        </ul>
      ) : (
        <p className="mt-2 text-sm text-fg-muted">
          The note no longer holds what this write added.{' '}
          <Source of={title} vault={write.vault} note={write.note} />
        </p>
      )}
    </article>
  );
}

function Reports({ reading }: { reading: Reading }) {
  const day = currentDay(reading.replaced.written);
  const partial =
    reading.window.counts.observations === null ||
    reading.window.late.some((write) => !write.lineIds.length);
  return (
    <div className="mt-4 flex flex-col gap-3">
      <p className="text-sm text-fg-muted">
        Only reports in this reading, including late arrivals. Each visible run ID counts once per
        claim and vault. Unknown means the evidence could not be verified.
      </p>
      {partial ? (
        <p className="text-md text-fg">
          Activity is incomplete. Other reports and outcomes may be missing.
        </p>
      ) : null}
      {reading.reports.claims.map(({ key, vault, name, runs, conflicts, unknown, count }) => {
        function original({ write, line, key }: (typeof unknown)[number]) {
          return (
            <div key={key} className="mt-2">
              {write.at <= reading.window.since ? <span>Arrived late</span> : null}
              <Write write={write} only={line} reading={reading} day={day} />
            </div>
          );
        }
        return (
          <section key={key} className="rounded-md border border-line p-3">
            <h3 className="text-md font-semibold text-fg">
              {name} ({vault})
            </h3>
            <p className="mt-1 text-md text-fg">
              {partial ? 'Partial count · ' : ''}
              {plural(count, 'report')} · {plural(runs.size, 'distinct visible run')} ·{' '}
              {unknown.length} with unknown origin
            </p>
            {[...runs.values()].map(({ receipt: { row: receipt, at }, entries }) => {
              const different = [...new Set(entries.map((e) => e.message.result))].filter(
                (result) => result !== receipt.result,
              );
              const changed = new Set(
                entries.filter(
                  ({ write, line }) =>
                    reading.replaced.of(write.vault, write.note, line.line_id, day).state !==
                    'stands',
                ),
              );
              return (
                <div key={receipt.run} className="mt-3">
                  <details>
                    <summary className="cursor-pointer font-medium text-fg">
                      {receipt.run} · {receipt.result} · {plural(entries.length, 'report')}
                      {different.length ? ' · Also reported ' + different.join(', ') : ''}
                    </summary>
                    <p className="mt-2 text-sm text-fg-muted">
                      {receipt.test} ·{' '}
                      <Source of={receipt.run} vault={vault} note="sources/runs.md" at={at} />
                    </p>
                    {entries.filter((entry) => !changed.has(entry)).map(original)}
                  </details>
                  {[...changed].map(original)}
                </div>
              );
            })}
            {[...conflicts].map(([run, results]) => (
              <p key={run} className="mt-3 font-medium text-fg">
                Conflicting receipts for {run} · {results.join(', ')}
              </p>
            ))}
            {unknown.map((entry) => (
              <div key={entry.key} className="mt-3">
                <p className="font-medium">
                  Unknown origin · {entry.message.report} reported {entry.message.result}
                </p>
                {original(entry)}
              </div>
            ))}
          </section>
        );
      })}
    </div>
  );
}

const LINK_WORDS: Record<GraphEdge['kind'], string> = {
  relation: 'relation',
  citation: 'cites a source',
  anchor: 'points to code',
};

function Defer({
  today,
  loading,
  save,
}: {
  today: string;
  loading: boolean;
  save: (until: string) => void;
}) {
  const [until, setUntil] = useState('');
  return (
    <span className="flex flex-wrap items-center gap-2">
      <label>
        Defer until{' '}
        <input
          type="date"
          value={until}
          min={addDays(today, 1)}
          max="9999-12-31"
          className="rounded-md border border-line-control bg-surface px-2 py-1 text-fg"
          onChange={(event) => setUntil(event.target.value)}
        />
      </label>
      <Button disabled={loading || !isDay(until) || until <= today} onClick={() => save(until)}>
        Defer
      </Button>
    </span>
  );
}

function Questions({
  reading,
  queue,
  viewer,
  today,
  loading,
}: {
  reading: Reading;
  queue: ReturnType<typeof queueOf>;
  viewer: string;
  today: string;
  loading: boolean;
}) {
  const { groups, incomplete, deferred, notices, revisions } = queue;
  const [failed, setFailed] = useState(false);
  const status = useRef<HTMLParagraphElement>(null);
  const change = (ref: Ref, save?: { until: string; revision: string }) => {
    setFailed(!updateReminder(viewer, ref, save));
    status.current?.focus();
  };
  return (
    <>
      <p role="status" ref={status} tabIndex={-1} className="mt-3 text-md text-fg-muted">
        {loading
          ? 'Checking questions and deferrals…'
          : incomplete
            ? 'The list may be incomplete. Some records or citations could not be checked.'
            : groups.length === 0 && deferred.length
              ? 'No other open questions or disagreements. Review your deferrals below.'
              : groups.length === 0
                ? 'No open questions or disagreements in the agent writes in this recap.'
                : 'Open questions and disagreements in this recap, grouped by the decisions they cite.'}
      </p>
      {failed ? (
        <p role="alert">This browser could not save the change. Your deferrals are unchanged.</p>
      ) : null}
      {groups.length || deferred.length ? (
        <p className="mt-2 text-sm text-fg-muted">
          Deferrals are yours in this browser. A question comes back on the chosen local day or when
          its evidence changes.
        </p>
      ) : null}
      <Rows title="What still needs a decision" items={groups} keyOf={(group) => group.key}>
        {({ vault, note, decision, items }) => {
          const title = reading.titleOf({ vault, note }) ?? noteName(note);
          const heading = decision?.words ?? `No verified decision link · ${title}`;
          return (
            <article aria-label={heading} className="rounded-md border border-line p-3">
              <h4 className="text-md font-semibold text-fg">{heading}</h4>
              <p className="text-sm text-fg-muted">
                {title} ({vault}){' '}
                {decision ? (
                  <>
                    {decision.replaced ? 'Superseded. ' : ''}
                    {decision.support}{' '}
                    <Source of={heading} vault={vault} note={note} line={decision.line} />
                  </>
                ) : null}
              </p>
              <ul className="mt-2 flex flex-col gap-3">
                {[...items].map(([key, item]) => {
                  const words = parseLine(item.activity.text).body || item.activity.text;
                  const revision = revisions.get(key);
                  return (
                    <li
                      key={key}
                      className="flex flex-wrap items-center gap-2 text-sm text-fg-muted"
                    >
                      <span className="font-medium text-fg">{item.reason}</span>
                      {notices.has(key) ? <strong>{notices.get(key)}</strong> : null}
                      {item.late ? <span>Arrived late</span> : null}
                      <ProvenanceChip provenance={item.activity.provenance} />
                      {item.support}
                      <Source of={words} vault={item.vault} note={item.note} line={item.line} />
                      <span className="basis-full">
                        <LineText text={words} />
                      </span>
                      {revision ? (
                        <Defer
                          key={revision}
                          today={today}
                          loading={loading}
                          save={(until) => change(item, { until, revision })}
                        />
                      ) : !notices.has(key) ? (
                        <span>Cannot defer until the evidence can be checked.</span>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            </article>
          );
        }}
      </Rows>
      <Rows title="Your deferrals" items={deferred} keyOf={({ key }) => key}>
        {({ key, reminder, words, open }) => (
          <article className="rounded-md border border-line p-3">
            <p className="text-sm text-fg-muted">
              {notices.has(key)
                ? `Originally deferred until ${reminder.until}`
                : `Deferred until ${reminder.until}`}
            </p>
            {words !== undefined ? (
              <>
                <LineText text={parseLine(words).body || words} />
                <p className="text-sm text-fg-muted">
                  {reading.titleOf(reminder) ?? noteName(reminder.note)} ({reminder.vault}){' '}
                  <Source
                    of={words}
                    vault={reminder.vault}
                    note={reminder.note}
                    line={reminder.line}
                  />
                </p>
              </>
            ) : null}
            {!open ? <p>{notices.get(key)}</p> : null}
            <Button className="mt-2" onClick={() => change(reminder)}>
              Undo defer
            </Button>
          </article>
        )}
      </Rows>
    </>
  );
}

function Changes({ reading }: { reading: Reading }) {
  const { window, titleOf, replaced } = reading;
  // A replacement counts from the day it starts, also when that comes while the page is open.
  useLocalDay();
  const day = currentDay(replaced.written);
  const of = <K extends RecapChange['kind']>(kind: K) =>
    window.changes.filter(
      (change): change is Extract<RecapChange, { kind: K }> => change.kind === kind,
    );
  const write = (change: WriteChange) => <Write write={change} reading={reading} day={day} />;
  return (
    <>
      <Rows title="Agent writes" items={of('write')} keyOf={(change) => change.id}>
        {write}
      </Rows>
      <Rows
        title="Arrived late"
        about="Written before this recap starts and not in the last one. They are not in the counts or the replay."
        items={window.late}
        keyOf={(change) => change.id}
      >
        {write}
      </Rows>
      <Rows
        title="New notes"
        about="In your vaults now, and not when you last marked a recap as seen."
        items={of('note')}
        keyOf={(change) => change.id}
      >
        {(change) => {
          const title = titleOf(change) ?? noteName(change.note);
          return (
            <p className="flex flex-wrap items-baseline gap-x-2 text-md text-fg">
              <span className="min-w-0 break-words">{title}</span>
              <span className="text-sm text-fg-muted">{change.vault}</span>
              <Source of={title} vault={change.vault} note={change.note} />
            </p>
          );
        }}
      </Rows>
      <Rows title="New connections" items={of('link')} keyOf={(change) => change.id}>
        {({ edge, vault, note }) => {
          const from = titleOf(edge.from) ?? noteName(note);
          const to = titleOf(edge.to) ?? edge.to.repo ?? noteName(edge.to.note ?? '');
          return (
            <p className="flex flex-wrap items-baseline gap-x-2 text-md text-fg">
              <span className="min-w-0 break-words">
                {from} → {to}
              </span>
              <span className="text-sm text-fg-muted">{edge.name ?? LINK_WORDS[edge.kind]}</span>
              <Source of={`${from} to ${to}`} vault={vault} note={note} />
            </p>
          );
        }}
      </Rows>
    </>
  );
}

/** Presses one of the player's own buttons: it plays when asked, and takes no order otherwise. */
function press(box: RefObject<HTMLElement | null>, name: 'Play' | 'Restart') {
  [...(box.current?.querySelectorAll('button') ?? [])]
    .find((button) => button.textContent === name)
    ?.click();
}

/**
 * Moves the page at once, and no further than it takes to see the picture and the player's
 * buttons, or the picture alone in a window too low for both.
 */
function bringIntoView(box: RefObject<HTMLElement | null>) {
  for (const part of ['[data-recap-playback]', 'canvas'])
    box.current?.querySelector(part)?.scrollIntoView({ block: 'nearest', behavior: 'instant' });
}

/** The player, playing from the start. With motion reduced it opens on the outcome and waits. */
function Replay({ play }: { play: NonNullable<Reading['play']> }) {
  const { reducedMotion } = useTheme();
  const [still] = useState(reducedMotion);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    bringIntoView(box);
    if (!still) press(box, 'Play');
  }, [still]);
  return (
    <div ref={box} data-recap-replay>
      <RecapPlayer changes={play.changes} graph={play.graph} title="Your brain, growing" />
    </div>
  );
}

function Recap({
  morning,
  reading,
  saved,
}: {
  morning: Morning;
  reading: Reading;
  saved: Reminder[] | null;
}) {
  const { window, play } = reading;
  const { counts, coverage, candidate } = window;
  const { session } = morning;
  const viewer = viewerOf(session);
  const seen = useSeen(viewer);
  const [view, setView] = useState<'all' | 'questions' | 'reports'>('all');
  const unresolved = view === 'questions';
  const grouped = view === 'reports' && reading.reports.claims.length > 0;
  const marked = candidate !== null && seen.until !== null && seen.until >= candidate.at;
  // A replay is of one reading: the next one starts with none open.
  const [openedFor, setOpenedFor] = useState<Reading | null>(null);
  const open = openedFor === reading;
  const [refusedFor, setRefusedFor] = useState<Reading | null>(null);
  // Only the last press counts, and none once the person said Skip.
  const presses = useRef(0);
  const watch = useRef<HTMLButtonElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const said = useRef<HTMLParagraphElement>(null);
  const gaps = gapsOf(window);
  const unchecked = reading.replaced.gap;
  const today = useLocalDay();
  const available = (saved ?? []).filter(
    ({ vault }) => session.vaults.read.includes(vault) && !reading.deniedVaults.has(vault),
  );
  // Another tab can add a reminder that our last reading did not yet know to check.
  const known = new Set([...reading.checkedReminders, ...reading.questions.map(keyOf)]);
  const checked = available.filter((ref) => morning.error || known.has(keyOf(ref)));
  const queue = queueOf(
    reading,
    checked,
    today,
    !session.vaults.read.length ||
      !candidate ||
      counts.observations === null ||
      window.late.some((write) => write.lineIds.length === 0) ||
      coverage.baseline === 'scope-changed' ||
      !!morning.error ||
      !saved,
  );
  const furtherHelps = gaps.some(({ help }) => help === 'further');
  const receiptsLimited = grouped && reading.reports.limited;
  // This button goes away once everything was read.
  const further = (
    <Button
      className="mt-2"
      onClick={() => {
        said.current?.focus();
        morning.readFurther();
      }}
    >
      Read further
    </Button>
  );
  const says = queue.notices.size || checked.length !== available.length ? '' : verdict(window);
  const first = coverage.baseline === 'first-visit';
  return (
    <>
      <p className="mt-1 text-md text-fg-muted" data-recap-window>
        {first
          ? `The 24 hours up to ${when(window.until)}. This browser remembers no recap you marked as seen.`
          : `From ${when(window.since)}, the last recap you marked as seen, to ${when(window.until)}.`}
      </p>
      {says ? <p className="mt-3 text-lg text-fg">{says}</p> : null}
      {/* Leave at least 128px for “Unknown” after gaps and padding. The type uses px too. */}
      <dl className="mt-4 grid grid-cols-1 gap-3 @min-[320px]:grid-cols-2 @min-[672px]:grid-cols-4">
        <Tile label="New notes" count={counts.newNotes} />
        <Tile
          label="Observations"
          count={counts.observations}
          {...(counts.appended
            ? { about: `${plural(counts.appended, 'line')} on earlier notes` }
            : {})}
        />
        <Tile label="New connections" count={counts.newLinks} />
        <Tile label="Contributors" count={counts.contributors} />
      </dl>
      <div
        className="mt-3 text-md text-fg-muted"
        data-recap-coverage={gaps.length ? 'partial' : 'complete'}
      >
        {gaps.length === 0 ? (
          <p>
            {session.vaults.read.length === 0
              ? 'There is no vault you can read.'
              : `Complete: every agent write and every note of the ${plural(session.vaults.read.length, 'vault')} you can read.`}
          </p>
        ) : (
          <div className="rounded-md border border-warning bg-warning-soft px-3 py-2 text-fg">
            <p>Incomplete. What could not be counted says “Unknown”.</p>
            <ul className="mt-1 list-disc ps-5">
              {gaps.map(({ part, words }) => (
                <li key={part}>
                  {part}: {words}.
                </li>
              ))}
            </ul>
            {furtherHelps ? further : null}
          </div>
        )}
        {unchecked ? (
          <div className="mt-2 rounded-md border border-warning bg-warning-soft px-3 py-2 text-fg">
            <p>
              Not every line below was checked for a later one that replaces it:{' '}
              {UNCHECKED[unchecked]}. The counts are not affected.
            </p>
            {unchecked === 'budget' && !furtherHelps ? further : null}
          </div>
        ) : null}
        {counts.observations === null && coverage.activity === 'complete' ? (
          <p className="mt-1">
            Observations are unknown: lines of at least one write have been edited or removed since,
            and nothing says how many.
          </p>
        ) : null}
        {first ? (
          <p className="mt-1">
            New notes and connections are known once there is a recap to compare with. Mark this one
            as seen to start.
          </p>
        ) : coverage.baseline === 'scope-changed' ? (
          <p className="mt-1">
            The vaults you can read have changed since then, so new notes and connections cannot be
            told this time. The next recap can.
          </p>
        ) : null}
      </div>

      <div className="mt-4 flex flex-wrap items-center gap-2">
        {play ? (
          <Button
            ref={watch}
            variant="primary"
            onClick={() => {
              // What it plays has to be the viewer's to see now, not when it was read. When
              // the access changed, this reading leaves the page with the answer.
              const turn = ++presses.current;
              setRefusedFor(null);
              void morning.checkAccess().then((same) => {
                if (turn !== presses.current) return;
                if (!same) setRefusedFor(reading);
                else if (open) {
                  bringIntoView(box);
                  press(box, 'Restart');
                } else setOpenedFor(reading);
              });
            }}
          >
            {open ? 'Replay' : 'Watch your brain grow'}
          </Button>
        ) : null}
        {play && open ? (
          <Button
            onClick={() => {
              presses.current++;
              setRefusedFor(null);
              setOpenedFor(null);
              watch.current?.focus();
            }}
          >
            Skip the replay
          </Button>
        ) : null}
        {candidate && !marked && !unresolved && !grouped ? (
          <Button
            onClick={() => {
              // This button goes away: the sentence that takes its place has the focus.
              said.current?.focus();
              markSeen(viewer, candidate);
            }}
          >
            Mark as seen
          </Button>
        ) : null}
        <Button variant="ghost" onClick={morning.reload}>
          Read the recap again
        </Button>
      </div>
      <p ref={said} tabIndex={-1} role="status" className="mt-2 text-md text-fg-muted">
        {marked && seen.until !== null
          ? `Marked as seen. The next recap starts at ${when(seen.until)}.${
              seen.kept
                ? ''
                : ' This browser refused to store it, so that holds only for this page.'
            }`
          : candidate
            ? 'Not marked as seen yet: leaving, or reading it again, loses nothing.'
            : 'It cannot be marked as seen, because not everything was read. The next recap starts at the same time as this one.'}
      </p>

      {refusedFor === reading ? (
        <p role="alert" className="mt-2 text-md text-fg">
          The replay did not start: the server did not say what you can read now. Try again.
        </p>
      ) : null}
      {play && open ? (
        <div ref={box} className="mt-4">
          <Replay play={play} />
        </div>
      ) : null}
      <Button
        className="mt-4"
        aria-pressed={unresolved}
        variant={unresolved ? 'primary' : 'secondary'}
        onClick={() => setView(unresolved ? 'all' : 'questions')}
      >
        Unresolved only
      </Button>
      {reading.reports.claims.length ? (
        <Button
          className="ms-2 mt-4"
          aria-pressed={grouped}
          variant={grouped ? 'primary' : 'secondary'}
          onClick={() => setView(grouped ? 'all' : 'reports')}
        >
          Group by receipt
        </Button>
      ) : null}
      {receiptsLimited ? (
        <p className="mt-2 text-sm text-fg-muted">
          Some receipt sources were beyond the reading limit.
        </p>
      ) : null}
      {!unresolved && queue.notices.size ? (
        <p role="status" className="mt-2 text-md text-fg">
          Deferred items need attention. Choose Unresolved only to review them.
        </p>
      ) : null}
      {reading.evidence.limited ? (
        <p className="mt-2 text-sm text-fg-muted">
          The recap reached its limit on checking question links.
        </p>
      ) : null}
      {(receiptsLimited || reading.evidence.limited) && !furtherHelps && unchecked !== 'budget'
        ? further
        : null}
      {unresolved ? (
        <Questions
          reading={reading}
          queue={queue}
          viewer={viewer}
          today={today}
          loading={morning.loading || checked.length !== available.length}
        />
      ) : grouped ? (
        <Reports reading={reading} />
      ) : (
        <Changes reading={reading} />
      )}
      <details className="mt-6 text-md text-fg-muted">
        <summary className="cursor-pointer text-fg">
          What the recap counts, and what it keeps
        </summary>
        <p className="mt-2">
          Observations and contributors come from what agents wrote. Lines a person wrote by hand,
          lines edited or removed since, and renames are not among them. Two people who use the same
          agent count as one contributor. New notes and connections are the difference between two
          listings of your vaults, so nothing says when they were made or by whom: in the replay
          they appear with the first agent write to their note, or last.
        </p>
        <p className="mt-2">
          Marking a recap as seen keeps, in this browser only and for {session.caller.actor}: the
          time, and the paths, links and write ids to compare with next time. No note text and no
          token.
        </p>
        {seen.until !== null ? (
          <Button
            className="mt-2"
            onClick={() => {
              said.current?.focus();
              forgetSeen(viewer);
            }}
          >
            Forget the last recap
          </Button>
        ) : null}
      </details>
    </>
  );
}

function Failure({
  error,
  cut,
  onRetry,
  onForget,
}: {
  error: Error;
  /** The server shortened what it said of the viewer. */
  cut: boolean;
  onRetry: () => void;
  onForget: () => void;
}) {
  if (error instanceof ApiError) return <ErrorState error={error} onRetry={onRetry} />;
  return (
    <div
      role="alert"
      className="rounded-lg border border-danger bg-danger-soft p-4 text-md text-fg"
    >
      <p>
        {error instanceof RangeError
          ? 'This browser’s clock is behind the last recap you marked as seen. Check the clock, then try again. If the clock was ahead when you marked it, forget that recap.'
          : cut
            ? 'The server shortened its answer on what you can read, so no recap can cover all of it.'
            : 'What you can read changed while the recap was read, so this reading was dropped.'}
      </p>
      <div className="mt-2 flex flex-wrap gap-2">
        <Button onClick={onRetry}>Try again</Button>
        {error instanceof RangeError ? (
          <Button onClick={onForget}>Forget the last recap</Button>
        ) : null}
      </div>
    </div>
  );
}

export function MorningRecap({ morning }: { morning: Morning }) {
  const heading = useId();
  const viewer = viewerOf(morning.session);
  const saved = useReminders(viewer);
  const clearFailed = useClearFailed(viewer);
  const { reading, error, loading, reload } = morning;
  const title = useRef<HTMLHeadingElement>(null);
  // The failure goes away with its buttons, so the focus goes to the heading above it.
  const retry = () => {
    title.current?.focus();
    reload();
  };
  return (
    <section
      aria-labelledby={heading}
      data-morning-recap
      className="@container mb-8 rounded-lg border border-line bg-surface p-4 shadow-sm wrap-anywhere"
    >
      <h2 ref={title} id={heading} tabIndex={-1} className="text-lg text-fg">
        While you were away
      </h2>
      {!saved || clearFailed ? (
        <p role="alert">
          {clearFailed
            ? 'This browser could not clear your deferrals.'
            : 'This browser could not read your deferrals.'}{' '}
          <Button onClick={() => clearReminders(viewer)}>Clear deferrals</Button>
        </p>
      ) : null}
      {error ? (
        <div className="mt-3">
          <Failure
            error={error}
            cut={isCut(morning.session)}
            onRetry={retry}
            onForget={() => {
              forgetSeen(viewerOf(morning.session));
              retry();
            }}
          />
        </div>
      ) : null}
      {reading ? (
        <>
          {loading ? (
            <p role="status" className="mt-1 text-md text-fg-muted">
              Reading the recap again…
            </p>
          ) : null}
          <Recap morning={morning} reading={reading} saved={saved} />
        </>
      ) : loading ? (
        <div className="mt-3">
          <LoadingState label="Reading what changed while you were away" lines={3} />
        </div>
      ) : null}
    </section>
  );
}
