// The code reader pane of the Search view (design spec 8.2 and 13.15).

import type { Ref } from 'react';
import { Link } from 'react-router';

import type { Hit, Loc, ReadArgs } from '../api/generated';
import { useToolQuery } from '../api/hooks';
import type { RepositoryNames } from '../atlas/code/names';
import { codeHref, placeOfLoc } from '../atlas/code/place';
import { Button } from '../components/Button';
import { ServerError } from '../components/RetryLater';
import { LoadingState } from '../components/states';
import { isCodeLoc, isCommitLoc } from './loc';

export function CodeReader({
  ref,
  hit,
  names,
  onClose,
}: {
  ref: Ref<HTMLElement>;
  hit: Hit;
  names: RepositoryNames;
  onClose: () => void;
}) {
  const loc = hit.loc;
  const args = readerArgs(loc);
  const read = useToolQuery('read', args);
  const cited = read.data?.cited_by ?? [];
  // A diff can grow well beyond its loading indicator. Leave room to scroll to
  // its start on opening, without a second jump when the answer arrives.
  const singleLine = isCodeLoc(loc) && loc.lines && loc.lines[0] === loc.lines[1];
  const reserveSpace = !singleLine && read.loading && !read.data;

  return (
    <aside
      ref={ref}
      tabIndex={-1}
      id="code-reader"
      aria-label="Code reader"
      className={`mt-6 scroll-mt-4 rounded-lg border border-line bg-surface p-4 shadow-sm ${reserveSpace ? 'min-h-dvh' : ''}`}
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
      {read.loading && !read.data ? <LoadingState label="Reading the span" /> : null}
      {read.error ? <ServerError error={read.error} onRetry={read.reload} /> : null}
      {read.data ? (
        <pre className="overflow-x-auto rounded-md border border-line bg-surface-2 p-3 font-mono text-mono text-fg">
          {numberedSpan(read.data.text, spanStart(read.data.loc, loc))}
        </pre>
      ) : null}
      {read.data ? (
        <>
          <h3 className="mt-4 text-sm font-semibold text-fg-muted">Cited by</h3>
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

function readerArgs(loc: Hit['loc']): ReadArgs | null {
  if (isCodeLoc(loc)) {
    // as_of pins the file to the hit. ref names a tracked ref and commit requests a diff.
    const args: ReadArgs = {
      repo: loc.repo,
      path: loc.path,
      as_of: loc.commit,
      verbosity: 'detailed',
    };
    if (loc.lines) args.lines = loc.lines;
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

function spanStart(answer: Loc, requested: Hit['loc']): number | undefined {
  if (isCodeLoc(answer) && answer.lines) return answer.lines[0];
  if (isCodeLoc(requested)) return requested.lines?.[0];
  return undefined;
}

function numberedSpan(text: string, start: number | undefined): string {
  if (start === undefined) return text;
  // A final newline ends the last line of the span.
  return text
    .replace(/\n$/, '')
    .split('\n')
    .map((line, index) => `${String(start + index).padStart(4, ' ')}  ${line}`)
    .join('\n');
}
