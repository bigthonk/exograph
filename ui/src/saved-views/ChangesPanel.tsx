// What changed in one saved view since the person's checkpoint. It reads when it is opened
// and when "Check again" is pressed, and never by itself. Reading, opening an entry and
// closing leave the checkpoint alone: only its two buttons write it.

import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Link } from 'react-router';

import { ApiError } from '../api/client';
import { useReadySession, useSession } from '../app/session-context';
import { Button } from '../components/Button';
import { ServerError } from '../components/RetryLater';
import { driftText, rangeText } from '../provenance/plain';
import { inspectLineHref, linkTarget, parseLine, textParts } from '../provenance';
import { bookmarks, type Bookmark } from './bookmarks';
import {
  checkpointOf,
  loadCheckpoint,
  removeCheckpoint,
  saveCheckpoint,
  storedText,
  type Stored,
} from './checkpoint';
import { compare, notVisible, type Changed, type Changes } from './compare';
import {
  isWhole,
  MAX_ENTRIES,
  MAX_NOTES,
  readView,
  standingOn,
  type Entry,
  type Reading,
} from './reading';
import { sameReach, type Pin } from './reference';

/** A line to show on the map, at the date of the view it was found in. */
export interface Place extends Pin {
  line: string | null;
  asOf: string | null;
}

const ROWS = 10;
const some = (n: number, one: string, many = `${one}s`) =>
  `${n.toLocaleString()} ${n === 1 ? one : many}`;

function When({ at }: { at: number }) {
  const date = new Date(at);
  return (
    <time dateTime={date.toISOString()}>
      {date.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}
    </time>
  );
}

/** Between two pointers of a list, or after its last: no word but the list's "and". */
const NO_WORDS = /^[^\p{L}\p{N}]*(?:and\s+)?$/iu;

/**
 * A line's words without the ids of the lines it points at. A pointer is shown as the
 * title of the note it names, since the words around it may need it: "Block
 * [[Legacy API#^…]] deployments" does not block every deployment. Only the pointers a
 * `[supersedes]` line ends with are left out: they name the lines it replaces (contract
 * 4.4) and are no part of what it says.
 */
function textOf({ raw, title }: Entry): string {
  const { body, category } = parseLine(raw ?? '');
  const parts = textParts(body).map((part) => {
    const to = part.kind === 'link' ? linkTarget(part.target) : undefined;
    return to?.title && to.lineId
      ? { pointer: true, text: to.title }
      : { pointer: false, text: part.text };
  });
  let end = parts.length;
  if (category === 'supersedes' || category === 'superseded') {
    const words = parts.findLastIndex(({ pointer, text }) => !pointer && !NO_WORDS.test(text));
    const first = parts.findIndex(({ pointer }, i) => pointer && i > words);
    if (first >= 0) end = first;
  }
  return (
    parts
      .slice(0, end)
      .map(({ text }) => text)
      .join('')
      .trim() || title
  );
}

/** How a line stands on the reading's day, in a sentence that needs no other panel. */
function standingText({ line, raw }: Entry, day: string): string {
  const now = standingOn({ line, raw }, day);
  if (now.state === 'replaced, day unknown') {
    // Whether it held through its own dates is not known either.
    const own = line.valid ? ` Its own dates: ${rangeText(line.valid)}.` : '';
    return `A newer line is recorded as its replacement. From which day is not known here.${own}`;
  }
  if (now.state === 'replaced') return 'A newer line replaces it.';

  return now.state === 'undated' ? 'No newer line replaces it now.' : now.text;
}

function changedText({ entry, standing, code, uncompared }: Changed, day: string): string {
  const all = entry.line.anchors.every(({ drift }) => drift === 'none');
  return [
    standing ? standingText(entry, day) : '',
    code === 'none'
      ? `${all ? 'Its code' : 'Part of its code'} now matches the version cited.`
      : code
        ? driftText(code)
        : '',
    uncompared ? `${code ? 'Other code' : 'Code'} it cites could not be compared.` : '',
  ]
    .filter(Boolean)
    .join(' ');
}

interface Row {
  entry: Entry;
  says?: string;
}

function Entries({
  label,
  why,
  rows,
  reading,
  onSelect,
}: {
  label: string;
  why?: string;
  rows: Row[];
  reading: Reading;
  onSelect: (place: Place) => void;
}) {
  const [all, setAll] = useState(false);
  if (rows.length === 0) return null;
  const { asOf } = reading;
  return (
    <div>
      <p className="font-semibold">
        {label} ({rows.length.toLocaleString()})
      </p>
      {why ? <p className="text-fg-muted">{why}</p> : null}
      <ul aria-label={label} className="flex flex-col gap-2 pt-1">
        {(all ? rows : rows.slice(0, ROWS)).map(({ entry, says }) => {
          const { line, lineKey, vault, note, title } = entry;
          const newer = line.superseded_by ?? [];
          return (
            <li key={lineKey} className="border-l-2 border-line pl-2">
              <button
                type="button"
                className="line-clamp-4 text-left break-words text-accent hover:underline"
                onClick={() => {
                  onSelect({ vault, path: note, line: line.loc.line_id ?? null, asOf });
                }}
              >
                {textOf(entry)}
              </button>
              <p className="break-words text-fg-muted">
                {title}
                {says ? `. ${says}` : ''}
              </p>
              <p className="flex flex-wrap gap-x-3">
                <Link
                  className="text-accent underline"
                  aria-label={`Evidence for ${textOf(entry)}`}
                  to={inspectLineHref(line.loc, asOf ?? undefined)}
                >
                  Evidence
                </Link>
                {newer.map((loc, i) => (
                  <Link
                    key={`${loc.note} ${loc.line_id ?? ''}`}
                    className="text-accent underline"
                    aria-label={`Newer line${newer.length > 1 ? ` ${i + 1}` : ''} for ${textOf(entry)}`}
                    to={inspectLineHref(loc, asOf ?? undefined)}
                  >
                    Newer line{newer.length > 1 ? ` ${i + 1}` : ''}
                  </Link>
                ))}
              </p>
            </li>
          );
        })}
      </ul>
      {rows.length > ROWS ? (
        <Button
          variant="ghost"
          aria-expanded={all}
          onClick={() => {
            setAll(!all);
          }}
        >
          {all ? 'Show fewer' : `Show all ${rows.length.toLocaleString()}`}
        </Button>
      ) : null}
    </div>
  );
}

/** The one sentence that is read out: what the check found, and never more than it read. */
function Summary({
  reading,
  stored,
  changes,
}: {
  reading: Reading;
  stored: Stored;
  changes: Changes | null;
}) {
  const shown = reading.entries.filter((entry) => !entry.out).length;
  const holds = `${some(shown, 'entry', 'entries')} in ${some(
    new Set(reading.entries.flatMap((entry) => (entry.out ? [] : entry.noteKey))).size,
    'note',
  )}`;
  if (!changes || !stored.checkpoint) {
    return (
      <>
        {stored.unusable
          ? 'The checkpoint stored here cannot be read, so nothing was compared.'
          : 'No checkpoint yet.'}{' '}
        {isWhole(reading) ? `This view holds ${holds}.` : `Read so far: ${holds}.`}
      </>
    );
  }
  const since = <When at={stored.checkpoint.at} />;
  if (!changes.known && !changes.found && !changes.gone.lines && !changes.edited.length) {
    return (
      <>
        None of the entries of your checkpoint of {since} could be compared, so nothing here is
        called new.
      </>
    );
  }
  if (!changes.known) {
    return (
      <>
        None of the entries of your checkpoint of {since} were recognised. They may have been edited
        or removed, your access may have changed, or this address may now serve another root. So
        nothing here is called new.
      </>
    );
  }
  const parts = [
    changes.fresh.length ? `${changes.fresh.length.toLocaleString()} new` : '',
    changes.opened.length ? `${changes.opened.length.toLocaleString()} visible since then` : '',
    changes.changed.length ? `${changes.changed.length.toLocaleString()} changed` : '',
    changes.codeless.length
      ? `${changes.codeless.length.toLocaleString()} with code that could not be compared`
      : '',
    notVisible(changes) ? `${notVisible(changes).toLocaleString()} no longer visible` : '',
    changes.unchecked ? `${changes.unchecked.toLocaleString()} not checked` : '',
  ].filter(Boolean);
  if (parts.length > 0)
    return (
      <>
        Since your checkpoint of {since}: {parts.join(', ')}.
      </>
    );
  return isWhole(reading) ? (
    <>
      Nothing changed since your checkpoint of {since}. Checked {holds}.
    </>
  ) : (
    <>No change in what was read since your checkpoint of {since}, and not everything was read.</>
  );
}

/** What is not visible any more and cannot be shown, and what was not read, with the reason. */
function Reasons({
  reading,
  changes,
  onSelect,
}: {
  reading: Reading;
  changes: Changes | null;
  onSelect: (place: Place) => void;
}) {
  const { absent, shut, chosen, gaps } = reading;
  const reasons: ReactNode[] = [];
  if (changes) {
    // Without a match the summary leaves open what became of them.
    for (const { note, lines } of changes.known ? changes.edited : [])
      reasons.push(
        <>
          <button
            type="button"
            className="text-left break-words text-accent hover:underline"
            onClick={() => {
              onSelect({ vault: note.vault, path: note.path, line: null, asOf: reading.asOf });
            }}
          >
            {note.title}
          </button>
          {`: ${some(lines, 'entry was', 'entries were')} edited or removed. The new words of an edited entry are another entry, unless the note had the same ones already.`}
        </>,
      );
    if (changes.known && changes.gone.lines)
      reasons.push(
        `${some(changes.gone.lines, 'entry', 'entries')} of ${some(changes.gone.notes, 'note')} no longer listed. ${changes.gone.notes === 1 ? 'It' : 'They'} may have been removed, renamed or moved, or the server may leave ${changes.gone.notes === 1 ? 'it' : 'them'} out, for example as too large.`,
      );
    if (changes.closed)
      reasons.push(
        `${some(changes.closed, 'entry is', 'entries are')} in a vault you cannot open now. That does not mean ${changes.closed === 1 ? 'it was' : 'they were'} removed.`,
      );
    if (changes.blind)
      reasons.push(
        `${some(changes.blind, 'entry cites', 'entries cite')} code that is not available here, so whether that code changed is not known.`,
      );
    if (changes.known && changes.byWords)
      reasons.push(
        'No write is recorded for the entries of the checkpoint, so they were recognised by their note and words alone. If this address may serve another root now, do not rely on this comparison.',
      );
    if (changes.unchecked)
      reasons.push(
        `${some(changes.unchecked, 'entry was', 'entries were')} not checked, because this reading did not reach ${changes.unchecked === 1 ? 'it' : 'them'}.`,
      );
  }
  if (absent)
    reasons.push(
      `${some(absent, 'note')} of this view ${absent === 1 ? 'is' : 'are'} not listed any more.`,
    );
  if (shut)
    reasons.push(
      chosen
        ? `${some(shut, 'note')} of this view ${shut === 1 ? 'is' : 'are'} in a vault you cannot open now.`
        : 'This view is of a vault you cannot open now.',
    );
  if (gaps.listing) reasons.push('The list of notes could not be read to its end.');
  if (gaps.reach) reasons.push('The server shortened the list of vaults you can read.');
  if (gaps.entries)
    reasons.push(`This view holds more than ${MAX_ENTRIES.toLocaleString()} entries.`);
  if (gaps.notes)
    reasons.push(`${some(gaps.notes, 'note was', 'notes were')} not read, or not to the end.`);
  if (reasons.length === 0) return null;
  return (
    <ul
      aria-label="Limits of this check"
      className="flex list-disc flex-col gap-1 pl-4 text-fg-muted"
    >
      {reasons.map((reason, i) => (
        <li key={i}>{reason}</li>
      ))}
    </ul>
  );
}

interface Result {
  turn: number;
  reading?: Reading;
  stored?: Stored;
  error?: Error;
  /** After an error: what is stored, which can be removed without a reading. */
  held?: string | null;
}

function heldText(id: string): string | null {
  try {
    return storedText(id);
  } catch {
    return null;
  }
}

export default function ChangesPanel({
  bookmark,
  onSelect,
}: {
  bookmark: Bookmark;
  onSelect: (place: Place) => void;
}) {
  const { api, retry } = useSession();
  const session = useReadySession();
  const [turn, setTurn] = useState(0);
  const [result, setResult] = useState<Result | null>(null);
  const [said, setSaid] = useState<{ text: string; failed?: boolean } | null>(null);
  const again = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLElement>(null);
  const { id, fragment } = bookmark;

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    const check = async () => {
      const reach = async () => {
        const same = sameReach(await api.session({ signal }), session);
        signal.throwIfAborted();
        // As when a view is opened: the whole shell starts again with the access of now.
        if (!same) retry();
        return same;
      };
      if (!(await reach())) return;
      let stored: Stored | undefined;
      const reading = await readView(
        fragment,
        api,
        session,
        (reader) => {
          stored = loadCheckpoint(id, reader);
          return stored.checkpoint;
        },
        signal,
      );
      // Access that ended while the notes were read would look like notes that are gone.
      if (!(await reach())) return;
      if (stored) setResult({ turn, reading, stored });
    };
    check().catch((failure: unknown) => {
      if (signal.aborted) return;
      setResult({
        turn,
        held: heldText(id),
        error:
          failure instanceof ApiError
            ? failure
            : new Error('This view could not be checked. Check the browser profile and server.'),
      });
    });
    return () => {
      controller.abort();
    };
  }, [api, session, retry, fragment, id, turn]);

  const current = result?.turn === turn ? result : null;
  const { reading, stored, error, held } = current ?? {};
  const kept = stored ? stored.text : (held ?? null);
  const changes = reading && stored?.checkpoint ? compare(stored.checkpoint, reading) : null;
  const checkAgain = () => {
    setSaid(null);
    setTurn(turn + 1);
  };

  function setCheckpoint() {
    if (!reading || !stored) return;
    try {
      if (!bookmarks(session).some((item) => item.id === id)) {
        setSaid({ text: 'This view was removed in another tab.', failed: true });
      } else if (storedText(id) !== stored.text) {
        setSaid({
          text: 'The checkpoint was changed in another tab. Check again before you move it.',
          failed: true,
        });
      } else {
        setResult({ turn, reading, stored: saveCheckpoint(id, checkpointOf(reading)) });
        setSaid({ text: 'Checkpoint set.' });
      }
    } catch {
      setSaid({ text: 'The browser did not store the checkpoint.', failed: true });
    }
  }
  function reset() {
    if (!current) return;
    try {
      const text = storedText(id);
      if (text !== null && text !== kept) {
        setSaid({
          text: 'The checkpoint was changed in another tab. Check again before you remove it.',
          failed: true,
        });
        return;
      }
      removeCheckpoint(id);
      setResult({
        ...current,
        held: null,
        ...(reading ? { stored: { text: null, checkpoint: null, unusable: false } } : {}),
      });
      setSaid({ text: 'Checkpoint removed.' });
      if (again.current) again.current.focus();
      else panel.current?.focus({ focusVisible: false });
    } catch {
      setSaid({ text: 'The browser did not remove the checkpoint.', failed: true });
    }
  }

  const list = (label: string, rows: Row[], why?: string) =>
    reading ? (
      <Entries
        label={label}
        rows={rows}
        reading={reading}
        onSelect={onSelect}
        {...(why ? { why } : {})}
      />
    ) : null;
  return (
    <section
      ref={panel}
      tabIndex={-1}
      aria-label={`Changes in ${bookmark.name}`}
      className="flex flex-col gap-3 border-l-2 border-accent py-2 pl-2"
    >
      <p role="status">
        {reading && stored ? (
          <Summary reading={reading} stored={stored} changes={changes} />
        ) : error ? null : (
          'Checking this view…'
        )}
      </p>
      {error instanceof ApiError && error.status !== 400 && error.status !== 403 ? (
        <ServerError
          error={error}
          onRetry={() => {
            // The button that was pressed goes away with the error.
            panel.current?.focus({ focusVisible: false });
            checkAgain();
          }}
        />
      ) : error ? (
        <ServerError error={error} />
      ) : null}
      {reading && changes ? (
        <>
          {list(
            changes.known ? 'New in this view' : 'In this view now',
            changes.fresh.map((entry) => ({ entry })),
          )}
          {list(
            'Visible since then',
            changes.opened.map((entry) => ({ entry })),
            'Their vault was not open to you at the checkpoint, so they may be older.',
          )}
          {list(
            'Changed',
            changes.changed.map((one) => ({
              entry: one.entry,
              says: changedText(one, reading.day),
            })),
          )}
          {list(
            'Code not compared',
            changes.codeless.map((entry) => ({ entry })),
            'Code they cite is not available here now, or was not at the checkpoint. Whether it changed is not known.',
          )}
          {list(
            'No longer in this view',
            changes.left.map((entry) => ({
              entry,
              says:
                entry.out === 'date'
                  ? `Still in its note, but it does not hold on ${reading.day}. ${standingText(entry, reading.day)}`
                  : 'Still in its note, but the filters of this view leave it out.',
            })),
          )}
        </>
      ) : null}
      {reading ? <Reasons reading={reading} changes={changes} onSelect={onSelect} /> : null}
      {reading && stored ? (
        isWhole(reading) && reading.entries.some((entry) => !entry.out) ? (
          <Button onClick={setCheckpoint}>
            {stored.checkpoint ? 'Move checkpoint here' : 'Set checkpoint'}
          </Button>
        ) : (
          <p>
            {isWhole(reading)
              ? reading.vaults.size === 0
                ? 'A checkpoint cannot be set while you can open none of this view.'
                : 'This view holds no entry now, so no checkpoint can be set.'
              : `A checkpoint needs the whole view, up to ${MAX_NOTES} notes and ${MAX_ENTRIES.toLocaleString()} entries. Check again, or pin the notes you follow and save them as a view of their own.`}
          </p>
        )
      ) : null}
      {kept !== null ? <Button onClick={reset}>Remove checkpoint</Button> : null}
      {error ? null : (
        <Button
          ref={again}
          variant="ghost"
          aria-disabled={!current || undefined}
          onClick={() => {
            if (current) checkAgain();
          }}
        >
          Check again
        </Button>
      )}
      {said ? <p role={said.failed ? 'alert' : 'status'}>{said.text}</p> : null}
    </section>
  );
}
