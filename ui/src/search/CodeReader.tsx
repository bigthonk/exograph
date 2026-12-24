// The code reader pane of the Search view (design spec 8.2 and 13.15).

import { Fragment, useLayoutEffect, type Ref } from 'react';
import { Link } from 'react-router';

import type { Hit, Lines, ReadArgs, ReadResult } from '../api/generated';
import { useToolQuery } from '../api/hooks';
import type { RepositoryNames } from '../atlas/code/names';
import { codeHref, placeOfLoc } from '../atlas/code/place';
import { Button } from '../components/Button';
import { ServerError } from '../components/RetryLater';
import { LoadingState } from '../components/states';
import { linesAround, type Around } from './around';
import { isCodeLoc, isCommitLoc } from './loc';

export function CodeReader({
  ref,
  loc,
  names,
  onLoaded,
  onClose,
}: {
  ref: Ref<HTMLElement>;
  loc: Hit['loc'];
  names: RepositoryNames;
  /** Called when what is shown is all there will be, or what failed is said. */
  onLoaded: () => void;
  onClose: () => void;
}) {
  const match = isCodeLoc(loc) ? loc.lines : undefined;
  // What is at the match comes first: its outline has the definitions the match is in. The
  // lines around it are a read of their own, so that the notes listed cite those lines.
  const read = useToolQuery('read', readerArgs(loc));
  const around =
    match && read.data && !read.data.cut ? linesAround(match, read.data.outline ?? []) : null;
  const wider = useToolQuery('read', around ? readerArgs(loc, around.lines) : null);
  // A span over the server's size limit comes back shortened, maybe before the match.
  const alone = !match
    ? null
    : read.data?.cut
      ? 'It is over the server’s size limit, so only a part of it is shown.'
      : wider.data?.cut
        ? 'The lines around it are over the server’s size limit.'
        : wider.error
          ? 'The lines around it could not be read.'
          : null;
  const shown = match && alone === null ? wider.data : read.data;
  const failed = read.error ? read : wider.error ? wider : null;
  const loading = !shown && !failed;
  const lines = shown ? (linesOf(shown) ?? match) : undefined;
  const cited = shown?.cited_by ?? [];
  useLayoutEffect(() => {
    if (!loading) onLoaded();
  }, [loading, onLoaded]);

  return (
    // The answer can grow well beyond its loading indicator. Leave room to scroll to its
    // start on opening. A short answer gives the room back and stays in view.
    <aside
      ref={ref}
      tabIndex={-1}
      id="code-reader"
      aria-label="Code reader"
      aria-busy={loading}
      className={`mt-6 scroll-mt-4 rounded-lg border border-line bg-surface p-4 shadow-sm ${loading ? 'min-h-dvh' : ''}`}
    >
      <div className="mb-3 flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="truncate text-lg text-fg">{readerTitle(loc)}</h2>
          <p className="text-sm text-fg-muted">
            {isCodeLoc(loc) || isCommitLoc(loc) ? (
              <span title={loc.repo}>{names.of(loc.repo)}</span>
            ) : null}
            {isCodeLoc(loc) || isCommitLoc(loc) ? ` · ${loc.commit}` : ''}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {isCodeLoc(loc) ? (
            <Link
              to={codeHref(placeOfLoc(loc))}
              className="rounded-sm text-md text-accent underline underline-offset-2 hover:text-accent-hover"
            >
              Show on the Atlas
            </Link>
          ) : null}
          <Button variant="ghost" onClick={onClose}>
            Close
          </Button>
        </div>
      </div>
      {loading ? <LoadingState label="Reading the span" /> : null}
      {failed?.error ? <ServerError error={failed.error} onRetry={failed.reload} /> : null}
      {shown && match && lines ? (
        <p className="mb-2 text-sm text-fg-muted">
          {alone === null && around ? (
            <>
              <Shown lines={lines} around={around} /> The match is on {spoken(match)}.
            </>
          ) : (
            `The match alone, ${spoken(match)}. ${alone ?? ''}`
          )}
        </p>
      ) : null}
      {shown ? (
        <pre className="overflow-x-auto rounded-md border border-line bg-surface-2 p-3 font-mono text-mono text-fg">
          {lines ? <NumberedLines text={shown.text} first={lines[0]} match={match} /> : shown.text}
        </pre>
      ) : null}
      {shown ? (
        <>
          <h3 className="mt-4 text-sm font-semibold text-fg-muted">Cited by</h3>
          {match && lines ? (
            <p className="mt-1 text-sm text-fg-muted">
              Notes that cite {lines[0] === lines[1] ? '' : 'any of '}
              {spoken(lines)}, or the whole file.
            </p>
          ) : null}
          {cited.length === 0 ? (
            <p className="mt-2 text-md text-fg-muted">This span has no citing notes.</p>
          ) : (
            <ul className="mt-2 flex flex-col gap-1">
              {cited.map((note) => (
                <li key={`${note.vault}:${note.note}:${note.line_id ?? ''}`}>
                  <Link
                    to={`/inspect?${new URLSearchParams({
                      vault: note.vault,
                      note: note.note,
                      ...(note.line_id ? { line: note.line_id } : {}),
                    }).toString()}`}
                    className="text-md text-accent hover:underline"
                  >
                    {note.note} · {note.vault}
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </>
      ) : null}
    </aside>
  );
}

/** Which lines are shown, and what they are of. */
function Shown({ lines, around }: { lines: Lines; around: Around }) {
  if (!around.definition) return <>{capital(spoken(lines))} of the file.</>;
  const { name, lines: all } = around.definition;
  const whole = lines[0] === all[0] && lines[1] === all[1];
  return (
    <>
      {capital(spoken(lines))}, {whole ? 'all of ' : 'part of '}
      <span className="font-mono text-mono break-all">{name}</span>
      {whole ? '.' : ` (${spoken(all)}).`}
    </>
  );
}

function NumberedLines({
  text,
  first,
  match,
}: {
  text: string;
  first: number;
  match: Lines | undefined;
}) {
  // A final newline ends the last line of the span.
  const lines = text.replace(/\n$/, '').split('\n');
  return lines.map((line, index) => {
    const number = first + index;
    const row = `${String(number).padStart(4, ' ')}  ${line}`;
    return (
      <Fragment key={number}>
        {index > 0 ? '\n' : null}
        {match && number >= match[0] && number <= match[1] ? (
          <mark className="inline-block min-w-full rounded-sm bg-mark-bg text-mark-fg">{row}</mark>
        ) : (
          row
        )}
      </Fragment>
    );
  });
}

function readerArgs(loc: Hit['loc'], lines?: Lines): ReadArgs | null {
  if (isCodeLoc(loc)) {
    // as_of pins the file to the hit. ref names a tracked ref and commit requests a diff.
    const args: ReadArgs = {
      repo: loc.repo,
      path: loc.path,
      as_of: loc.commit,
      verbosity: 'detailed',
    };
    const asked = lines ?? loc.lines;
    if (asked) args.lines = asked;
    return args;
  }
  if (isCommitLoc(loc)) {
    return { repo: loc.repo, commit: loc.commit, verbosity: 'detailed' };
  }
  return null;
}

function readerTitle(loc: Hit['loc']): string {
  if (isCodeLoc(loc)) return loc.path;
  if (isCommitLoc(loc)) return loc.commit;
  return 'Code';
}

function linesOf(answer: ReadResult): Lines | undefined {
  return isCodeLoc(answer.loc) ? answer.loc.lines : undefined;
}

function spoken([first, last]: Lines): string {
  return first === last ? `line ${String(first)}` : `lines ${String(first)}–${String(last)}`;
}

function capital(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}
