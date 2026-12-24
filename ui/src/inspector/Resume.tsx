import { useEffect, useId, useMemo, useState, type Ref } from 'react';

import type { ApiError } from '../api/client';
import { useRetryAfter } from '../api/useRetryAfter';

import { Button } from '../components/Button';
import type { NoteView } from '../provenance';
import { bytes, handoff } from './resume-draft';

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
        {open !== undefined ? <Editor {...props} ready={ready} onEdited={setEdited} /> : null}
      </div>
    </div>
  );
}

function Editor({
  note,
  day,
  historical,
  ready,
  onEdited,
}: Props & { onEdited: (edited: boolean) => void }) {
  const [limit, setLimit] = useState('4096');
  const [filter, setFilter] = useState('');
  const [edit, setEdit] = useState<string>();
  const edited = edit !== undefined;
  useEffect(() => {
    onEdited(edited);
  }, [onEdited, edited]);
  const [status, setStatus] = useState('');
  const budget = Number(limit);
  const valid = Number.isInteger(budget) && budget >= 256 && budget <= 65536;
  const { markdown, report } = useMemo(
    () =>
      ready
        ? handoff(note, day, filter, valid ? budget : 0, historical)
        : { markdown: '', report: '' },
    [note, day, filter, valid, budget, ready, historical],
  );
  const text = edit ?? markdown;
  const size = bytes(text);

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setStatus('Markdown copied.');
    } catch {
      setStatus('Clipboard unavailable. Select the Markdown and copy it by hand.');
    }
  }

  if (!ready) return null;
  return (
    <section aria-label="Resume project" className="mt-4 space-y-3 text-sm text-fg-muted">
      <p>
        Review the draft before sharing. Only this note’s observations as of {day} are considered.
        Cited files may have changed. Source contents and session history stay out. Copy edits
        before leaving Inspector, changing dates or updating the note. A new revision clears the
        draft.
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
              setStatus('');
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
              setStatus('');
            }}
          />
        </label>
      </div>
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
              setEdit(event.target.value);
              setStatus('');
            }}
          />
        </label>
      ) : valid ? (
        <p>No eligible observations in this selection or budget.</p>
      ) : null}
      <div className="flex flex-wrap items-center gap-3">
        <Button
          variant="primary"
          disabled={!valid || size > budget || !text.trim()}
          onClick={() => void copy()}
        >
          Copy Markdown
        </Button>
        {edit !== undefined ? (
          <Button
            onClick={() => {
              setEdit(undefined);
              setStatus('');
            }}
          >
            Reset draft
          </Button>
        ) : null}
        <span>
          {size} / {limit} bytes {valid && size > budget ? '· Over budget' : ''}
        </span>
      </div>
      <p role="status">{status}</p>
    </section>
  );
}
