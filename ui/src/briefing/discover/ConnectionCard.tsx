// The day's unexpected link: what was written lately, the older line it may bear on, why
// the two were put together and how sure that is. The way between them opens in the card.
// It writes nothing to a vault.

import { useId, useRef, useState } from 'react';
import { Link } from 'react-router';

import type { Loc } from '../../api/generated';
import { Button } from '../../components/Button';
import {
  AuthorChip,
  CategoryTag,
  LINK,
  LineText,
  ProvenanceChip,
  inspectHref,
} from '../../provenance';
import { ConnectionMap } from './ConnectionMap';
import type { Connection, Passage } from './connection';

function daysText(days: number): string {
  return `${days} ${days === 1 ? 'day' : 'days'}`;
}

function Side({ label, passage, asOf }: { label: string; passage: Passage; asOf?: string }) {
  const { vault, note, title, line, words, written, record } = passage;
  return (
    <div className="flex min-w-0 flex-col gap-2 border-l-2 border-line-control pl-3">
      <h3 className="text-sm text-fg-muted">
        {label}, written down <time dateTime={written}>{written}</time>
      </h3>
      <p className="text-lg text-fg">
        <LineText text={words} />
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <CategoryTag category={record.category} />
        <ProvenanceChip provenance={record.provenance} />
        <AuthorChip author={record.author} />
      </div>
      <p className="min-w-0 text-sm break-words text-fg-muted">
        <Link className={LINK} to={inspectHref({ vault, note, line, as_of: asOf })}>
          Inspect “{title}”
        </Link>{' '}
        · {vault} · {note}
      </p>
    </div>
  );
}

export interface ConnectionCardProps {
  connection: Connection;
  readable: readonly string[];
  /** The day of a view of an earlier day, for its links. */
  asOf?: string;
  onInspect: (loc: Loc) => void;
  onReview: () => void;
  onSnooze: () => void;
  onDismiss: () => void;
  onLeaveOut: (what: 'notes' | 'folders', path: string) => void;
}

export function ConnectionCard({
  connection,
  readable,
  asOf,
  onInspect,
  onReview,
  onSnooze,
  onDismiss,
  onLeaveOut,
}: ConnectionCardProps) {
  const { current, older, via, reason, uncertainty, daysApart } = connection;
  const titleId = useId();
  const [open, setOpen] = useState(false);
  const explore = useRef<HTMLButtonElement>(null);
  const slash = older.note.lastIndexOf('/');
  const folder = slash < 0 ? null : older.note.slice(0, slash);
  const on = asOf === undefined ? {} : { asOf };
  return (
    <section
      aria-labelledby={titleId}
      className="flex flex-col gap-4 rounded-lg border border-line bg-surface p-4 shadow-sm motion-safe:animate-fade-in"
    >
      <div className="flex flex-wrap items-center gap-2">
        <h2 id={titleId} className="text-lg text-fg">
          An older line that may matter now
        </h2>
        <span className="inline-flex min-h-6 items-center rounded-sm border border-line bg-surface-2 px-2 text-xs text-fg tabular-nums">
          {daysText(daysApart)} apart
        </span>
      </div>
      <Side label="Earlier" passage={older} {...on} />
      <Side label="Now" passage={current} {...on} />
      <dl className="grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-md">
        <dt className="text-fg-muted">Why now</dt>
        <dd className="min-w-0 break-words text-fg">{reason}</dd>
        <dt className="text-fg-muted">{via.cited ? 'Both cite' : 'By way of'}</dt>
        <dd className="min-w-0 break-words text-fg">
          <Link
            className={LINK}
            to={inspectHref({ vault: older.vault, note: via.note, as_of: asOf })}
          >
            {via.title}
          </Link>
        </dd>
        <dt className="text-fg-muted">How sure</dt>
        <dd className="min-w-0 break-words text-fg">
          {uncertainty} This is a suggestion: it is saved nowhere in the memory.
        </dd>
      </dl>
      <div className="flex flex-wrap items-center gap-2">
        <Button
          ref={explore}
          aria-expanded={open}
          onClick={() => {
            setOpen(!open);
          }}
        >
          Explore the connection
        </Button>
        <Button variant="ghost" onClick={onSnooze}>
          Snooze for a week
        </Button>
        <Button variant="ghost" onClick={onDismiss}>
          Dismiss
        </Button>
      </div>
      {open ? (
        <ConnectionMap
          connection={connection}
          readable={readable}
          returnFocus={explore}
          onInspect={onInspect}
          onReview={onReview}
          onDismiss={onDismiss}
          onExit={() => {
            setOpen(false);
          }}
        />
      ) : null}
      <details>
        <summary className="cursor-pointer text-md text-fg-muted">Leave out</summary>
        <div className="mt-3 flex flex-wrap gap-2">
          <Button
            onClick={() => {
              onLeaveOut('notes', older.note);
            }}
          >
            Leave out the note {older.title}
          </Button>
          {folder === null ? null : (
            <Button
              onClick={() => {
                onLeaveOut('folders', folder);
              }}
            >
              Leave out the folder {folder}
            </Button>
          )}
        </div>
      </details>
    </section>
  );
}
