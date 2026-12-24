// The text of a note as its file has it, with line numbers (design spec 8.3): what there
// is to read in a source, or in a note with no observation lines.

import { memo, useEffect, useId, useRef } from 'react';

import { textLineId } from './ids';

/** The line a link leads to, and what can be said of it. */
export interface Match {
  number: number;
  /** The note is not the version the link was made from: that line may be another now. */
  moved: boolean;
}

const Line = memo(function Line({
  number,
  text,
  match,
}: {
  number: number;
  text: string;
  match: boolean;
}) {
  const row = (
    <>
      <span className={`w-12 shrink-0 text-right select-none ${match ? '' : 'text-fg-muted'}`}>
        {number}
      </span>{' '}
      <span className="min-w-0 flex-1 break-words whitespace-pre-wrap">{text}</span>
    </>
  );
  return match ? (
    <mark
      id={textLineId(number)}
      className="flex scroll-mt-4 gap-3 rounded-sm bg-mark-bg text-mark-fg"
    >
      {row}
    </mark>
  ) : (
    <div className="flex gap-3">{row}</div>
  );
});

export function NoteText({
  text,
  match,
  reading,
  partial,
  pastDate,
}: {
  text: ReadonlyMap<number, string>;
  match: Match | undefined;
  /** More of the note is on its way. */
  reading: boolean;
  /** The server shortened an answer, so lines or words are missing here. */
  partial: boolean;
  /** The page shows a past day, which the text does not follow. */
  pastDate: boolean;
}) {
  const id = useId();
  const marked = match && !match.moved && text.has(match.number) ? match.number : undefined;
  // Brought into view once, when it is there: not again when the note is read again.
  const shown = useRef<number | undefined>(undefined);
  useEffect(() => {
    if (marked === undefined || shown.current === marked) return;
    shown.current = marked;
    const line = document.getElementById(textLineId(marked));
    // A paragraph on one line can be taller than the window: it is read from its start.
    const tall = (line?.offsetHeight ?? 0) > window.innerHeight / 2;
    line?.scrollIntoView({ block: tall ? 'start' : 'center' });
  }, [marked]);
  const said = [
    !match
      ? null
      : match.moved
        ? 'The note has changed since the search that led here, so the match is not marked.'
        : marked === undefined
          ? `The match is on line ${String(match.number)}, which is ${reading ? 'still being read' : 'not shown here'}.`
          : `The match is on line ${String(match.number)}.`,
    partial ? 'Part of the text is over the server’s size limit and is left out.' : null,
    pastDate ? 'This is the text as it is now, not as it was on the day shown.' : null,
  ].filter((words) => words !== null);
  return (
    <section aria-labelledby={id}>
      <h3 id={id} className="px-1 text-sm font-semibold text-fg-muted">
        Text of the note
      </h3>
      {said.length > 0 ? <p className="mt-1 px-1 text-sm text-fg-muted">{said.join(' ')}</p> : null}
      <div className="mt-2 rounded-md border border-line bg-surface-2 py-3 pr-3 font-mono text-mono text-fg">
        {[...text].map(([number, words]) => (
          <Line key={number} number={number} text={words} match={number === marked} />
        ))}
      </div>
    </section>
  );
}
