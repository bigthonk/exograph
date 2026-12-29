import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type Ref } from 'react';

import type { ApiError } from '../api/client';
import { useRetryAfter } from '../api/useRetryAfter';
import { useSession } from '../app/session-context';

import { Button } from '../components/Button';
import { lineBody, parseLine, type NoteView } from '../provenance';
import { bytes, handoff, reread, review } from './resume-draft';

const input = 'rounded-md border border-line-control bg-surface px-2 py-1 text-md text-fg';

interface Props {
  note: NoteView;
  day: string;
  historical: boolean;
  ready: boolean;
}

/**
 * The note may have changed since it was read, and was not read again because the draft
 * is in use. `read` reads it now; a note that did change clears the draft.
 */
export interface MayHaveChanged {
  read: () => void;
  /** That reading is on its way. */
  reading: boolean;
  /** Why the reading the person asked for failed, if it did. */
  failed: ApiError | undefined;
}

export function Resume({
  onUse,
  changed,
  buttonRef,
  ...props
}: Props & {
  changed?: MayHaveChanged | undefined;
  /** The Resume button, for the focus when the notice and its button go. */
  buttonRef?: Ref<HTMLButtonElement> | undefined;
  /**
   * Whether the draft is in use: unfolded, or edited. A new revision of the note clears
   * it, so the inspector reads no new revision by itself meanwhile.
   */
  onUse?: (inUse: boolean) => void;
}) {
  const { note } = props;
  // A handoff is made of observations: a note without one has nothing to put in it.
  const nothing = props.ready && !note.rows.some((row) => row.kind === 'observation');
  const ready = props.ready && !nothing;
  // Defer generation until first use, then keep edits when folded.
  const [open, setOpen] = useState<boolean>();
  const [edited, setEdited] = useState(false);
  const inUse = open === true || edited;
  useEffect(() => {
    onUse?.(inUse);
  }, [onUse, inUse]);
  // A draft that goes away with its note is no longer in use.
  useEffect(() => () => onUse?.(false), [onUse]);
  const id = useId();
  // A reading the person asked for that the server put off: not asked again before then.
  const { wait } = useRetryAfter(changed?.failed);
  const notNow = changed !== undefined && (changed.reading || wait > 0);
  return (
    <div className="border-b border-line p-4">
      <div className="flex flex-wrap items-center gap-3">
        <Button
          ref={buttonRef}
          aria-expanded={ready && !!open}
          aria-controls={id}
          aria-disabled={!ready || undefined}
          aria-describedby={`${id}-reason`}
          onClick={() => {
            if (ready) setOpen(!open);
          }}
        >
          Resume
        </Button>
        <span id={`${id}-reason`} className="text-sm text-fg-muted">
          {ready
            ? 'Create a handoff from this note'
            : nothing
              ? 'This note has no observations to make a handoff from.'
              : 'Resume needs a complete, consistent read of this note.'}
        </span>
      </div>
      <div
        className={changed ? 'mt-3 flex flex-wrap items-center gap-3 text-sm text-fg' : undefined}
      >
        {/* Mounted from the start, so that the words are read out when they arrive. */}
        <span role="status">
          {changed === undefined
            ? null
            : changed.failed
              ? `This note may have changed since it was read, and reading it again failed: ${changed.failed.message}`
              : 'This note may have changed since it was read. Reading it again clears the draft if it has.'}
        </span>
        {changed ? (
          <>
            <Button
              aria-disabled={notNow || undefined}
              aria-busy={changed.reading || undefined}
              aria-describedby={wait > 0 ? `${id}-wait` : undefined}
              onClick={() => {
                if (!notNow) changed.read();
              }}
              className={
                notNow
                  ? 'cursor-not-allowed border-line-control bg-surface-2 text-fg-subtle hover:bg-surface-2'
                  : ''
              }
            >
              Read again
            </Button>
            {wait > 0 ? (
              <>
                <span id={`${id}-wait`} className="sr-only">
                  The server asked for time before the next reading.
                </span>
                {/* The count changes each second, so it is shown but not read out. */}
                <span aria-hidden="true" className="text-fg-muted tabular-nums">
                  You can read again in {wait === 1 ? '1 second' : `${String(wait)} seconds`}.
                </span>
              </>
            ) : null}
          </>
        ) : null}
      </div>
      <div id={id} hidden={!open || !ready}>
        {open !== undefined ? (
          <Editor {...props} ready={ready} active={open && !notNow} onEdited={setEdited} />
        ) : null}
      </div>
    </div>
  );
}

type Citations = ReturnType<typeof handoff>['citations'];

function observations(note: NoteView) {
  return note.rows.filter((row) => row.kind === 'observation');
}

function repeatedLines(note: NoteView, day: string, filter: string, historical: boolean) {
  const counts = new Map<string, number>();
  const lines = observations(note).flatMap(({ number, raw, line }) => {
    if (!raw || !line.loc.line_id) return [];
    const body = lineBody(raw);
    counts.set(body, (counts.get(body) ?? 0) + 1);
    return [{ number, body, line }];
  });
  const repeats = lines.filter(({ body }) => body && (counts.get(body) ?? 0) > 1);
  if (!repeats.length) return [];
  // A pick can narrow a draft that would otherwise exceed the budget. Never
  // offer an expired or ineligible line just because it has the same words.
  const { citations } = handoff(note, day, filter, Infinity, historical);
  const eligible = new Set(citations.map(({ number }) => number));
  return repeats.filter(({ number }) => eligible.has(number));
}

// Only the chosen eligible row has both the text and the ID needed for a citation.
// Keep IDs for the dispute and replacement walk. A question also needs
// the words of decisions that cite it, even when they won't be copied.
function singleLine(
  note: NoteView,
  number: number,
  day: string,
  filter: string,
  budget: number,
  historical: boolean,
) {
  const selected = note.rows.find((row) => row.number === number);
  const question = selected?.kind === 'observation' && selected.line.category === 'question';
  const rows = note.rows.map((row) => {
    if (row.kind !== 'observation' || row === selected) return row;
    // Only the original words distinguish an explicit end from an
    // inferred one. Keep expired objections out of the current set.
    if (row.raw && row.line.superseded_by?.length) {
      const end = parseLine(row.raw).effective?.to;
      if (end && end <= day) return row;
    }
    if (question && row.line.category === 'decision') {
      const { vault, note, checksum } = row.line.loc;
      return { ...row, line: { ...row.line, loc: { vault, note, checksum } } };
    }
    return { ...row, raw: undefined };
  });
  // The context rows were deliberately left out. Account for the shorter
  // omission label in the budget and change only the generated report.
  const other = 'other or incomplete';
  const omitted = 'not selected';
  const limit = budget + bytes(other) - bytes(omitted);
  const { markdown, report, citations } = handoff(
    { ...note, rows },
    day,
    filter,
    limit,
    historical,
  );
  const summary = report.replace(other, omitted);
  return {
    markdown: markdown ? markdown.slice(0, -report.length) + summary : '',
    report: summary,
    citations,
  };
}

// A pointer names every copy (contract 4.4), but the attribution in the
// draft belongs to one row. Never let review's ID fallback choose a twin.
function checkOccurrences(source: NoteView, fresh: NoteView, citations: Citations) {
  const before = observations(source);
  const after = observations(fresh);
  const shared: string[] = [];
  for (const { id, number } of citations) {
    const old = before.find((row) => row.number === number);
    const now = after.find((row) => row.number === number);
    if (!old?.raw || (!now?.raw && source.checksum === fresh.checksum))
      throw new Error('Incomplete citation');
    if (
      !now ||
      now.line.loc.line_id !== id ||
      now.raw !== old.raw ||
      now.line.write_id !== old.line.write_id ||
      now.line.provenance !== old.line.provenance ||
      now.line.author.id !== old.line.author.id ||
      now.line.author.kind !== old.line.author.kind ||
      now.line.author.origin !== old.line.author.origin ||
      now.line.author.actor !== old.line.author.actor ||
      JSON.stringify(now.line.author.chain) !== JSON.stringify(old.line.author.chain)
    )
      return undefined;
    const twin = (row: typeof old) => row.number !== number && row.line.loc.line_id === id;
    if (before.some(twin) || after.some(twin)) {
      // A single write can contain several identical lines. A changed
      // revision cannot disambiguate those by position alone.
      const ambiguous = (row: typeof old) => twin(row) && row.line.write_id === old.line.write_id;
      if (
        before.some(ambiguous) !== after.some(ambiguous) ||
        (source.checksum !== fresh.checksum && (!old.line.write_id || before.some(ambiguous)))
      )
        return undefined;
      shared.push(`L${number} #^${id}`);
    }
  }
  return shared;
}

function Editor({
  note,
  day,
  historical,
  ready,
  active,
  onEdited,
}: Props & { active: boolean; onEdited: (edited: boolean) => void }) {
  const { api, state } = useSession();
  const [limit, setLimit] = useState('4096');
  const [filter, setFilter] = useState('');
  const [occurrence, setOccurrence] = useState('');
  const repeats = useMemo(
    () => (ready ? repeatedLines(note, day, filter, historical) : []),
    [ready, note, day, filter, historical],
  );
  const [edit, setEdit] = useState<{
    text: string;
    source: NoteView;
    citations: Citations;
  }>();
  const edited = edit !== undefined;
  useEffect(() => {
    onEdited(edited);
  }, [onEdited, edited]);
  const budget = Number(limit);
  const valid = Number.isInteger(budget) && budget >= 256 && budget <= 65536;
  const { markdown, report, citations } = useMemo(() => {
    if (!ready) return { markdown: '', report: '', citations: [] };
    const limit = valid ? budget : 0;
    return occurrence
      ? singleLine(note, Number(occurrence), day, filter, limit, historical)
      : handoff(note, day, filter, limit, historical);
  }, [note, day, filter, valid, budget, ready, historical, occurrence]);
  const text = edit?.text ?? markdown;
  const size = bytes(text);
  const enabled =
    active && ready && state.status === 'ready' && valid && size <= budget && !!text.trim();
  // A check and its confirmation belong to this exact draft and reader.
  const draft = useMemo(
    () => ({ api, state, enabled, note, day, historical, edit, citations, limit }),
    [api, state, enabled, note, day, historical, edit, citations, limit],
  );
  const [result, setResult] = useState<{
    draft: typeof draft;
    checking?: boolean;
    warning?: ReturnType<typeof review>;
    message?: string;
  }>();
  if (result && result.draft !== draft) setResult(undefined);
  const [failure, setFailure] = useState<unknown>();
  const { wait } = useRetryAfter(failure);
  const pending = useRef<AbortController | null>(null);
  useLayoutEffect(() => () => pending.current?.abort(), [draft]);

  async function copy() {
    if (!enabled || result?.checking || wait) return;
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    const { signal } = controller;
    const warning = result?.warning;
    setResult({ draft, checking: true, ...(warning && { warning }) });
    try {
      const original = edit?.citations ?? citations;
      const { fresh, incoming } = await reread(api, state.session, note, original, day, signal);
      signal.throwIfAborted();
      const source = edit?.source ?? note;
      const shared = checkOccurrences(source, fresh, original);
      if (!shared) {
        setResult({
          draft,
          message:
            'A cited occurrence is missing, changed or ambiguous. Nothing copied. Save any edits, reload the note and select again.',
        });
        return;
      }
      const checked = review(source, fresh, day, historical, original, incoming);
      if (shared.length && incoming.length)
        checked.changes.unshift(
          `Selected ${shared.join(', ')}. A correction to a shared ID applies to every copy, even when shown at the first line.`,
        );
      if (
        warning
          ? warning.key !== checked.key
          : fresh.checksum !== source.checksum || checked.changes.length
      ) {
        setResult({ draft, warning: checked });
        return;
      }
    } catch (error) {
      if (signal.aborted) return;
      setFailure(error);
      setResult({
        draft,
        message:
          'Could not verify this note, its corrections or your access. Nothing copied. Retry, or save any edits before resetting the draft to narrow the selection.',
      });
      return;
    }
    try {
      await navigator.clipboard.writeText(text);
      if (!signal.aborted) setResult({ draft, message: 'Markdown copied.' });
    } catch {
      if (!signal.aborted)
        setResult({
          draft,
          message: 'Clipboard unavailable. Select the Markdown and copy it by hand.',
        });
    }
  }

  if (!ready) return null;
  return (
    <section aria-label="Resume project" className="mt-4 space-y-3 text-sm text-fg-muted">
      <p>
        Review the draft before sharing. Only this note’s observations as of {day} are considered.
        Cited files may have changed. Source contents and session history stay out. Copy edits
        before leaving Inspector, changing dates or using Read again to load a new revision.
      </p>
      <p>
        Copy Markdown checks the original citations for visible corrections and withdrawals in this
        vault, even after edits. It cannot verify free-form edits. Review any warning and choose
        Confirm copy to check again and copy the displayed text. Incomplete checks stop the copy.
      </p>
      <div className="flex flex-wrap gap-3">
        <label className="flex min-w-0 flex-1 flex-col gap-1">
          Limit to text (optional)
          <input
            className={`${input} min-w-0`}
            value={filter}
            disabled={edit !== undefined}
            onChange={(event) => {
              setFilter(event.target.value);
            }}
          />
        </label>
        <label className="flex flex-col gap-1">
          Budget in bytes
          <input
            className={`${input} w-28`}
            type="number"
            min={256}
            max={65536}
            value={limit}
            onChange={(event) => {
              setLimit(event.target.value);
            }}
          />
        </label>
      </div>
      {repeats.length || occurrence ? (
        <div className="space-y-1">
          <label className="flex flex-col gap-1">
            Repeated observation
            <select
              className={`${input} w-full`}
              value={occurrence}
              disabled={edited}
              onChange={(event) => setOccurrence(event.target.value)}
            >
              <option value="">All eligible observations</option>
              {occurrence && !repeats.some(({ number }) => number === Number(occurrence)) ? (
                <option value={occurrence} disabled>
                  L{occurrence} · outside this filter
                </option>
              ) : null}
              {repeats.map(({ number, body, line }) => (
                <option key={number} value={number}>
                  L{number} · {line.author.actor} · {line.provenance ?? 'no provenance'}
                  {line.written && ` · ${line.written}`}
                  {line.write_id && ` · ${line.write_id}`} · {body}
                </option>
              ))}
            </select>
          </label>
          <p>
            Choose one matching line to draft just that occurrence. Clear the text filter to see all
            choices for this date. The byte budget still applies. Objections and replacements affect
            the label but their wording stays out. Identical lines can share corrections. If a line
            moves or its write is unclear, reload the note and choose again.
          </p>
        </div>
      ) : null}
      {valid ? (
        <p>
          {edit === undefined
            ? report
            : 'Edited draft. Reset to regenerate with this budget or change the filter.'}
        </p>
      ) : (
        <p role="alert">Choose a whole number from 256 to 65536 bytes.</p>
      )}
      {text || edit !== undefined ? (
        <label className="flex flex-col gap-1">
          Handoff Markdown
          <textarea
            className={`${input} w-full font-mono text-mono`}
            rows={12}
            value={text}
            onChange={(event) => {
              setEdit({
                text: event.target.value,
                source: edit?.source ?? note,
                citations: edit?.citations ?? citations,
              });
            }}
          />
        </label>
      ) : valid ? (
        <p>No eligible observations in this selection or budget.</p>
      ) : null}
      {result?.warning ? (
        <div role="alert" className="wrap-anywhere text-fg">
          Review the note or its corrections. Nothing copied. Check the draft before confirming.
          {result.warning.changes.length ? (
            <ul>
              {result.warning.changes.map((change, index) => (
                <li key={index}>{change}</li>
              ))}
            </ul>
          ) : (
            ' No changes found in the cited statements.'
          )}
        </div>
      ) : null}
      <div className="flex flex-wrap items-center gap-3">
        <Button
          variant="primary"
          disabled={!enabled || result?.checking || wait > 0}
          onClick={() => void copy()}
        >
          {result?.warning ? 'Confirm copy' : 'Copy Markdown'}
        </Button>
        {edit !== undefined ? (
          <Button
            onClick={() => {
              setEdit(undefined);
            }}
          >
            Reset draft
          </Button>
        ) : null}
        <span>
          {size} / {limit} bytes {valid && size > budget ? '· Over budget' : ''}
        </span>
      </div>
      <p role="status">{result?.checking ? 'Checking this note…' : result?.message}</p>
      {wait > 0 ? <p>Try again in {wait} seconds.</p> : null}
    </section>
  );
}
