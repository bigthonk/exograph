// The code reader (design spec 8.2, wireframe 13.15): a verbatim span of code at a
// commit, with line numbers, and the notes whose code anchors point into it (`read` at
// `detailed`, `cited_by`). Search shows it as a panel for a code hit; the inspector
// opens it for a `code://` anchor in a line's evidence. Code is visible to every caller
// of a root (contract); the citing lines are only those the caller may read.

import { useId, useState } from 'react';
import { Link as RouterLink } from 'react-router';

import type { CodeLoc, Lines, NoteLoc, ReadResult } from '../api/generated';
import { useToolQuery } from '../api/hooks';
import { Button } from '../components/Button';
import { ServerError } from '../components/RetryLater';
import { LoadingState } from '../components/states';
import { AuthorChip, ProvenanceChip } from './chips';
import { CodeGlyph } from './glyphs';
import { describeAnchor, inspectHref, shortOid } from './model';
import { noteTitle, rawLine, textByLine } from './note';
import { LineText } from './LineRow';
import { parseLine } from './model';

function isCodeLoc(loc: ReadResult['loc']): loc is CodeLoc {
  return 'path' in loc && 'repo' in loc;
}

/** How many citing lines the reader loads the provenance of, one read each. */
const CITED_DETAIL = 12;

/**
 * One citing line: its note, named by its title as the server names it, its vault, and
 * the line's provenance and author. The note is read from its first line (for its
 * title, and the line when it is there), then the line's own span if it is further on.
 * A failed read shows the server's error.
 */
function CitingLine({ loc, asOf }: { loc: NoteLoc; asOf: string | undefined }) {
  const head = useToolQuery('read', { note: loc.note, vault: loc.vault, verbosity: 'detailed' });
  const inHead = head.data?.lines?.find((l) => l.loc.line_id === loc.line_id);
  const needSpan = head.data !== undefined && !inHead && head.data.truncated && !!loc.lines;
  const span = useToolQuery(
    'read',
    needSpan && loc.lines
      ? { note: loc.note, vault: loc.vault, lines: loc.lines, verbosity: 'detailed' }
      : null,
  );
  const line = inHead ?? span.data?.lines?.find((l) => l.loc.line_id === loc.line_id);
  const source = inHead ? head.data : span.data;
  const raw = source && line ? rawLine(source, line) : undefined;
  const name = head.data
    ? noteTitle(textByLine(head.data), loc.note)
    : (loc.note.split('/').pop() ?? loc.note).replace(/\.md$/, '');
  const failed = head.error ? head : span.error ? span : undefined;
  const settled = head.data !== undefined && (!needSpan || span.data !== undefined);
  return (
    <li className="flex flex-col gap-1 py-2">
      <span className="flex flex-wrap items-center gap-2">
        <RouterLink
          to={inspectHref({ vault: loc.vault, note: loc.note, line: loc.line_id, as_of: asOf })}
          className="rounded-sm text-accent underline underline-offset-2 hover:text-accent-hover"
        >
          {name}
        </RouterLink>
        <span className="text-sm text-fg-muted">{loc.vault}</span>
        {line ? <ProvenanceChip provenance={line.provenance} /> : null}
        {line ? <AuthorChip author={line.author} /> : null}
      </span>
      {raw ? (
        <span className="line-clamp-2">
          <LineText text={parseLine(raw).body} />
        </span>
      ) : null}
      {failed?.error ? (
        <ServerError error={failed.error} onRetry={failed.reload} />
      ) : settled && !line ? (
        <span className="text-sm text-fg-muted">
          This line is not in what was read of the note.
        </span>
      ) : null}
    </li>
  );
}

/** The span, in a table of line numbers and text, so a screen reader can move by row. */
function Span({ text, first, caption }: { text: string; first: number; caption: string }) {
  const lines = text.split('\n');
  if (lines.length > 1 && lines[lines.length - 1] === '') lines.pop();
  return (
    <div className="overflow-x-auto rounded-md border border-line bg-surface-2">
      <table className="w-full border-collapse font-mono text-mono">
        <caption className="sr-only">{caption}</caption>
        <tbody>
          {lines.map((line, i) => (
            <tr key={i}>
              <th
                scope="row"
                className="w-px border-r border-line px-3 text-right align-top font-normal text-fg-subtle tabular-nums select-none"
              >
                {first + i}
              </th>
              <td className="px-3 whitespace-pre text-fg">{line || ' '}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/**
 * Reads `anchor` (a `code://` anchor) and shows its span and the lines that cite it.
 * `onClose`, when given, adds a Close button (Search's panel).
 */
export function CodeReader(props: {
  anchor: string;
  onClose?: () => void;
  /** The day the inspector shows, kept on the links to citing lines. */
  asOf?: string | undefined;
}) {
  // A new anchor is a new reader: nothing of the last span shows while the next loads.
  return <Reader key={props.anchor} {...props} />;
}

function Reader({
  anchor,
  onClose,
  asOf,
}: {
  anchor: string;
  onClose?: (() => void) | undefined;
  asOf?: string | undefined;
}) {
  const headingId = useId();
  const [lines, setLines] = useState<Lines | undefined>(undefined);
  const query = useToolQuery('read', {
    anchor,
    ...(lines ? { lines } : {}),
    verbosity: 'detailed',
  });
  const place = describeAnchor(anchor);
  const read = query.data;
  const loc = read && isCodeLoc(read.loc) ? read.loc : undefined;
  const first = loc?.lines?.[0] ?? 1;
  const citedBy = read?.cited_by ?? [];

  return (
    <section
      aria-labelledby={headingId}
      className="flex min-w-0 flex-col gap-4 rounded-lg border border-line bg-surface p-4 shadow-sm"
    >
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 id={headingId} className="flex items-center gap-2 text-lg text-fg">
            <CodeGlyph size={14} className="text-edge-anchor" />
            <span className="min-w-0 break-all font-mono">
              {loc ? loc.path : (place?.place ?? anchor)}
            </span>
          </h2>
          <p className="mt-1 flex flex-wrap gap-x-4 text-sm text-fg-muted">
            {loc ? <span>{loc.repo}</span> : null}
            <span>
              commit{' '}
              <span className="font-mono text-mono" title={loc?.commit ?? place?.commit}>
                {shortOid(loc?.commit ?? place?.commit ?? '')}
              </span>
            </span>
            {loc?.symbol ? <span className="font-mono text-mono">{loc.symbol}</span> : null}
            {loc?.lines ? (
              <span className="tabular-nums">
                lines {loc.lines[0]}–{loc.lines[1]}
              </span>
            ) : null}
          </p>
        </div>
        {onClose ? (
          <Button variant="ghost" onClick={onClose}>
            Close
          </Button>
        ) : null}
      </header>

      {query.error ? (
        <ServerError error={query.error} onRetry={query.reload} />
      ) : !read ? (
        <LoadingState label="Reading the span" lines={6} />
      ) : (
        <>
          <Span
            text={read.text}
            first={first}
            caption={`${loc?.path ?? anchor}, from line ${String(first)}`}
          />
          {read.cut ? (
            <p className="text-sm text-fg-muted">
              The server shortened this span to its size limit.
            </p>
          ) : null}
          {read.truncated && read.next ? (
            <div>
              <Button
                variant="secondary"
                onClick={() => {
                  setLines(read.next);
                }}
              >
                Read lines {read.next[0]}–{read.next[1]}
              </Button>
            </div>
          ) : null}
          <div>
            <h3 className="mb-1 text-sm font-medium tracking-wide text-fg-muted uppercase">
              Cited by
            </h3>
            {citedBy.length === 0 ? (
              <p className="text-md text-fg-muted">This span has no citing notes.</p>
            ) : (
              <ul className="flex flex-col divide-y divide-line">
                {citedBy.slice(0, CITED_DETAIL).map((cited, i) => (
                  <CitingLine
                    key={`${cited.vault}/${cited.note}#${cited.line_id ?? String(i)}`}
                    loc={cited}
                    asOf={asOf}
                  />
                ))}
                {citedBy.slice(CITED_DETAIL).map((cited, i) => (
                  <li key={`more-${String(i)}`} className="py-2">
                    <RouterLink
                      to={inspectHref({
                        vault: cited.vault,
                        note: cited.note,
                        line: cited.line_id,
                        as_of: asOf,
                      })}
                      className="rounded-sm text-accent underline underline-offset-2 hover:text-accent-hover"
                    >
                      {cited.note}
                    </RouterLink>{' '}
                    <span className="text-sm text-fg-muted">{cited.vault}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </>
      )}
    </section>
  );
}
