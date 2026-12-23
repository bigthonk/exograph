import { useEffect, useId, useMemo, useState } from 'react';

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

export function Resume({
  onUse,
  changed,
  ...props
}: Props & {
  /**
   * The note may have changed since it was read, and was not read again because the
   * draft is in use. The call reads it now; a note that did change clears the draft.
   */
  changed?: (() => void) | undefined;
  /**
   * Whether the draft is in use: unfolded, or edited. A new revision of the note clears
   * it, so the inspector reads no new revision by itself meanwhile.
   */
  onUse?: (inUse: boolean) => void;
}) {
  const { ready } = props;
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
  return (
    <div className="border-b border-line p-4">
      <div className="flex flex-wrap items-center gap-3">
        <Button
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
            : 'Resume needs a complete, consistent read of this note.'}
        </span>
      </div>
      <div
        className={changed ? 'mt-3 flex flex-wrap items-center gap-3 text-sm text-fg' : undefined}
      >
        {/* Mounted from the start, so that the words are read out when they arrive. */}
        <span role="status">
          {changed
            ? 'This note may have changed since it was read. Reading it again clears the draft if it has.'
            : null}
        </span>
        {changed ? <Button onClick={changed}>Read again</Button> : null}
      </div>
      <div id={id} hidden={!open || !ready}>
        {open !== undefined ? <Editor {...props} onEdited={setEdited} /> : null}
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
