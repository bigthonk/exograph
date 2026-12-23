// What the briefing covers, said every time. A briefing that left something unread is
// "Incomplete", with each gap named, and it is never worded as if nothing were found.
// Below it: what no briefing can tell with the API as it is, and what this browser keeps.

import type { ReactNode } from 'react';

import { Button } from '../components/Button';
import type { Digest } from './digest';
import { LIMITS, gapText } from './gaps';

export function Coverage({
  digest,
  stale,
  onReadAll,
  onReload,
  children,
}: {
  digest: Digest;
  /** The reading shown is an earlier one: reading again failed. */
  stale: boolean;
  onReadAll: () => void;
  onReload: () => void;
  /** What this browser keeps, and the control to forget it. */
  children?: ReactNode;
}) {
  const { gaps, notes } = digest;
  const complete = gaps.length === 0 && !stale;
  const unread = gaps.some((gap) => gap.kind === 'unread');
  return (
    <section aria-labelledby="briefing-coverage" className="mb-6">
      <h2 id="briefing-coverage" className="mb-2 text-lg text-fg">
        Coverage
      </h2>
      <div
        className={`rounded-lg border p-4 text-md ${
          complete ? 'border-line bg-surface text-fg' : 'border-warning bg-warning-soft text-fg'
        }`}
      >
        {complete ? (
          <>
            {/* Only the verdict is a live region: the list and the buttons are not read out again. */}
            {notes.listed === 0 ? (
              <p role="status" data-coverage="complete">
                <strong className="font-semibold">Nothing to read.</strong> The server lists no note
                in this project. If you expected some, check the vault and the folder: the name may
                be wrong, or the notes out of your reach.
              </p>
            ) : (
              <p role="status" data-coverage="complete">
                <strong className="font-semibold">Complete for what the server can tell.</strong>{' '}
                All {String(notes.listed)} {notes.listed === 1 ? 'note' : 'notes'} of the project
                were read, and both review queues to their end.
              </p>
            )}
            <div className="mt-3">
              <Button onClick={onReload}>Read again</Button>
            </div>
          </>
        ) : (
          <>
            <p role="status" data-coverage="incomplete">
              <strong className="font-semibold">Incomplete.</strong> {String(notes.read)} of{' '}
              {String(notes.listed)} listed {notes.listed === 1 ? 'note was' : 'notes were'} read to
              the end. Items may be missing from the groups marked below, and an empty group does
              not mean that nothing is there.
            </p>
            <ul className="mt-2 list-disc pl-5">
              {stale ? (
                <li>Reading the project again failed. What is shown is the earlier reading.</li>
              ) : null}
              {gaps.map((gap, i) => (
                <li key={i}>{gapText(gap)}</li>
              ))}
            </ul>
            <div className="mt-3 flex flex-wrap gap-2">
              {unread ? <Button onClick={onReadAll}>Read every note</Button> : null}
              <Button onClick={onReload}>Read again</Button>
            </div>
          </>
        )}
      </div>
      <details className="mt-3 text-md text-fg-muted">
        <summary className="cursor-pointer text-fg">What a briefing cannot tell</summary>
        <ul className="mt-2 list-disc space-y-1 pl-5">
          {LIMITS.map((limit) => (
            <li key={limit}>{limit}</li>
          ))}
        </ul>
      </details>
      {children}
    </section>
  );
}
