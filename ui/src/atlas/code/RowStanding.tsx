// Whether a linked note line still stands: the part of a row of the symbol panel that reads
// the line's note and says what its record shows (README.md). The panel fetches this file
// when a symbol with linked lines is first shown (CodeDetails.tsx), so nothing here weighs
// on the map.

import { useContext, useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react';
import { Link as RouterLink } from 'react-router';

import type { NoteLoc } from '../../api/generated';
import { Button } from '../../components/Button';
import { ServerError } from '../../components/RetryLater';
import { useMemoryRefresh } from '../../live/useMemoryRefresh';
import { currentDay, inspectHref, LineText, SupersededMark } from '../../provenance';
import type { Compared } from './anchors';
import { codeText, LINK_TEXT, ListDay, noteName, UNKNOWN, wording, type Check } from './row';
import { lineRead, rowView, writtenIn, type ReplacementView } from './standing';
import { useRowReading } from './useRowReading';

/** A small button inside a line's row. */
function RowButton({ onClick, children }: { onClick: () => void; children: ReactNode }) {
  return (
    <Button className="min-h-7 self-start px-2 text-sm" onClick={onClick}>
      {children}
    </Button>
  );
}

const RECORDED = 'A line that replaces it is recorded, but';

/** "42 seconds", "1 minute 5 seconds", as the wait of a failure that is shown counts. */
function waitText(seconds: number): string {
  const unit = (n: number, one: string) => `${String(n)} ${one}${n === 1 ? '' : 's'}`;
  const minutes = Math.floor(seconds / 60);
  const rest = seconds % 60;
  if (minutes === 0) return unit(rest, 'second');
  return rest === 0
    ? unit(minutes, 'minute')
    : `${unit(minutes, 'minute')} ${unit(rest, 'second')}`;
}

function secondsTo(until: number): number {
  return Math.max(0, Math.ceil((until - Date.now()) / 1000));
}

/**
 * A line that replaces a linked one and was not asked for, since the server had asked for
 * time. The row says only that, and how long the wait still is: the answer that asked for
 * the time was to another read, maybe of another vault or sign-in, and none of its words
 * are kept (`Held`). Try again does nothing until the wait is over. The count changes each
 * second, so it is shown and not read out.
 */
function HeldBack({ until, onAgain }: { until: number; onAgain: () => void }) {
  const [left, setLeft] = useState(() => secondsTo(until));
  const waiting = left > 0;
  useEffect(() => {
    if (!waiting) return;
    const timer = setInterval(() => {
      setLeft(secondsTo(until));
    }, 1000);
    return () => {
      clearInterval(timer);
    };
  }, [until, waiting]);
  const why = useId();
  return (
    <li className="flex flex-col gap-1" data-held="">
      <span id={why}>
        {RECORDED} it was not asked for: the server asked for time before more is read.
      </span>
      <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <Button
          className={`min-h-7 px-2 text-sm ${
            waiting
              ? 'cursor-not-allowed border-line-control bg-surface-2 text-fg-subtle hover:bg-surface-2'
              : ''
          }`}
          aria-disabled={waiting || undefined}
          aria-describedby={waiting ? why : undefined}
          onClick={() => {
            if (!waiting) onAgain();
          }}
        >
          Try again
        </Button>
        <span aria-hidden="true" className="tabular-nums">
          {waiting ? `You can try again in ${waitText(left)}.` : 'You can try again now.'}
        </span>
      </span>
      {/* Said once, when the wait is over. */}
      <span role="status" className="sr-only">
        {waiting ? '' : 'You can try again now.'}
      </span>
    </li>
  );
}

/**
 * A line that replaces a linked one. It is named and linked only once it was read as the
 * caller: of one that cannot be read, nothing is shown but that it is recorded.
 */
function Replacement({ view, onAgain }: { view: ReplacementView; onAgain: () => void }) {
  if (view.kind === 'unasked') {
    return <li>{RECORDED} the server shortened where it is, so it cannot be read from here.</li>;
  }
  // A later wait is another count.
  if (view.kind === 'held')
    return <HeldBack key={view.until} until={view.until} onAgain={onAgain} />;
  if (view.kind === 'failed') {
    return view.error.code === 'not_found' ? (
      <li className="flex flex-col gap-1">
        <span>
          {RECORDED} it cannot be read here now. It may have moved, or it may be outside what you
          can read.
        </span>
        <RowButton onClick={onAgain}>Try again</RowButton>
      </li>
    ) : (
      <li className="flex flex-col gap-1">
        <span>{RECORDED} it could not be read now.</span>
        <ServerError error={view.error} onRetry={onAgain} />
      </li>
    );
  }
  if (view.kind === 'absent') {
    return (
      <li>
        {RECORDED} it is not{' '}
        {view.inPart ? 'in the part of its note that was read' : 'where the index placed it'}.
      </li>
    );
  }
  const { loc, raw, standing } = view;
  return (
    <li className="flex flex-col gap-1">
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
        {standing.replaced ? <SupersededMark /> : null}
      </span>
      {raw === undefined ? null : (
        <span className="line-clamp-3 text-md text-fg">
          <LineText text={wording(raw)} />
        </span>
      )}
      <span>
        {standing.text ??
          'The server shortened this line’s record, so whether it was replaced too is not known.'}
        {standing.by.length > 0
          ? ' A newer line replaces this one too: open it to follow the chain.'
          : null}
      </span>
    </li>
  );
}

/**
 * Whether a newer line replaces the linked line at `loc`, and what the comparison of the
 * code allows one to say. What could not be read is said to be unknown, never to be none.
 */
export function RowStanding({
  loc,
  compared,
  check,
}: {
  loc: NoteLoc;
  /** How the code compares, by the line's anchors into the repository shown. */
  compared: Compared;
  check: Check;
}) {
  const [asked, setAsked] = useState(false);
  // By the row's place now: a row that moves up into the first ones is read.
  const wanted = check === 'now' || asked;
  const row = useRowReading(loc, wanted);
  useMemoryRefresh(row.refresh);
  const list = useContext(ListDay);
  const written = useMemo(() => (row.reading ? writtenIn(row.reading) : []), [row.reading]);
  // Each reading tells the list: of the days the server wrote, and that the clock may have
  // moved on. The day comes back for every row alike.
  const { saw } = list;
  useEffect(() => {
    if (row.reading) saw(written);
  }, [saw, row.reading, written]);
  const view = row.reading ? rowView(row.reading, loc, list.day ?? currentDay(written)) : undefined;
  const standing = view?.kind === 'line' ? view.standing : undefined;
  const code = codeText(compared, standing?.replaced ?? false);
  const label = useId();
  // A button here goes away when it is pressed: the focus moves to the block, and from
  // then on what the block comes to say is read out. Before anyone asked, it is not: eight
  // rows that load together would all speak at once.
  const box = useRef<HTMLDivElement>(null);
  const [spoken, setSpoken] = useState(false);
  const stay = () => {
    setSpoken(true);
    box.current?.focus();
  };
  const again = () => {
    row.reload();
    stay();
  };
  return (
    <div
      ref={box}
      tabIndex={-1}
      aria-live={spoken ? 'polite' : undefined}
      className="flex flex-col gap-1 text-sm text-fg-muted"
      data-standing={standing?.state}
    >
      {lineRead(loc) === null ? (
        <span>
          The server did not say in full where this line is, so its note was not read. {UNKNOWN}
        </span>
      ) : !wanted ? (
        <>
          <span>Not checked for a replacement yet.</span>
          <RowButton
            onClick={() => {
              setAsked(true);
              stay();
            }}
          >
            Check this line
          </RowButton>
        </>
      ) : view === undefined ? (
        <span>Checking for a replacement…</span>
      ) : view.kind === 'failed' ? (
        view.error.code === 'not_found' ? (
          <>
            <span>
              Its note cannot be read here now: it may have moved, or it may be outside what you can
              read. {UNKNOWN}
            </span>
            <RowButton onClick={again}>Try again</RowButton>
          </>
        ) : (
          <>
            <span>Its note could not be read. {UNKNOWN}</span>
            <ServerError error={view.error} onRetry={again} />
          </>
        )
      ) : view.kind === 'absent' ? (
        <span>
          The line is not{' '}
          {view.inPart
            ? 'in the part of its note that was read'
            : 'where the index placed it in its note'}
          . {UNKNOWN}
        </span>
      ) : (
        <>
          <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
            {view.standing.replaced ? <SupersededMark /> : null}
            <span>
              {view.standing.text ??
                `The server shortened this line’s record, so a line that replaces it may be missing here. ${UNKNOWN}`}
            </span>
          </span>
          {view.standing.by.length > 0 ? (
            <div className="flex flex-col gap-1 border-l-2 border-line pl-3">
              <span id={label} className="text-xs text-fg-subtle uppercase">
                Replacement
              </span>
              <ul role="list" aria-labelledby={label} className="flex flex-col gap-2">
                {view.by.map((by, i) => (
                  <Replacement key={i} view={by} onAgain={again} />
                ))}
              </ul>
              {view.more > 0 ? (
                <span>
                  And {String(view.more)} more: the Inspector lists every line that replaces it.
                </span>
              ) : null}
              {view.standing.shortened && view.standing.text !== null ? (
                <span>
                  The server shortened this line’s record, so others that replace it may be missing
                  here.
                </span>
              ) : null}
            </div>
          ) : view.standing.text === null ? null : (
            <span>No newer line replaces it, among the notes you can read.</span>
          )}
        </>
      )}
      {code === null ? null : <span>{code}</span>}
    </div>
  );
}
