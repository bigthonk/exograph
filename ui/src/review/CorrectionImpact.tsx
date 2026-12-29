import { Fragment, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router';

import { ApiError } from '../api/client';
import type { LinksArgs, LinksResult, NoteLoc } from '../api/generated';
import { useToolQuery } from '../api/hooks';
import { useApi, useReadySession } from '../app/session-context';
import { Button } from '../components/Button';
import { useKeyboard } from '../keyboard/context';
import { useMemoryRefresh } from '../live/useMemoryRefresh';
import { inspectHref, inspectLineHref, lineBody, rawLine, textPlace } from '../provenance';
import { DEPTH, dependents, LIMIT, MAX_PAGES, nextCursor, type Dependent } from './impact';
import { INDEX_POLL_MS, INDEX_WAIT_MS } from './indexed';

const LINK = 'font-medium text-accent underline underline-offset-2';

function Group({ title, rows, source }: { title: string; rows: Dependent[]; source: NoteLoc }) {
  if (!rows.length) return null;
  return (
    <div>
      <h3 className="mb-2 font-semibold">
        {title} ({rows.length})
      </h3>
      <ul className="flex flex-col gap-2">
        {rows.map((row) => (
          <li key={row.key} className="rounded-md border border-line p-3">
            <p>{row.text ? lineBody(row.text) || row.text : 'Line text unavailable.'}</p>
            <p className="mt-1 text-sm text-fg-muted">
              {row.path.map(({ from, relation }, i) => (
                <Fragment key={i}>
                  <Link
                    className={LINK}
                    to={inspectHref({ ...from, line: from.line_id, at: textPlace(from) })}
                  >
                    {from.note}
                  </Link>{' '}
                  {relation === 'src' ? 'cites' : relation}{' '}
                </Fragment>
              ))}
              <Link className={LINK} to={inspectLineHref(source)}>
                {source.note}
              </Link>
            </p>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Paths({
  source,
  corrected,
  recheck,
  onContinued,
}: {
  source: NoteLoc;
  corrected: string;
  recheck: (expired: boolean) => void;
  onContinued: () => void;
}) {
  const api = useApi();
  const { overlayOpen } = useKeyboard();
  const args: LinksArgs = {
    vault: source.vault,
    note: source.note,
    direction: 'in',
    kind: ['relation'],
    depth: DEPTH,
    limit: LIMIT,
    verbosity: 'detailed',
  };
  const { data, loading, error, reload } = useToolQuery('links', args);
  const [extra, setExtra] = useState<LinksResult[]>([]);
  const [pending, setPending] = useState<AbortController | null>(null);
  const [failed, setFailed] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const summary = useRef<HTMLParagraphElement>(null);
  const focusSummary = useRef(false);
  useLayoutEffect(() => {
    if (focusSummary.current) summary.current?.focus();
    focusSummary.current = false;
  }, [extra]);
  useEffect(() => () => pending?.abort(), [pending]);
  const cancel = useCallback(() => {
    pending?.abort();
    setPending(null);
    button.current?.focus();
  }, [pending]);
  // Tab can leave the results while a page loads. Escape still cancels
  // that request unless a dialog or another control owns the key.
  useEffect(() => {
    if (!pending || overlayOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.key !== 'Escape') return;
      event.preventDefault();
      cancel();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [pending, overlayOpen, cancel]);
  if (loading) return <p role="status">Checking incoming links…</p>;
  if (error || !data)
    return (
      <p role="alert">
        Incoming links unavailable. <Button onClick={reload}>Try again</Button>
      </p>
    );
  const pages = [data, ...extra];
  const { rows, incomplete, changed } = dependents(source, corrected, pages);
  const cursor = changed ? undefined : nextCursor(pages);
  const loadMore = async () => {
    if (!cursor || pending) return;
    const request = new AbortController();
    setPending(request);
    setFailed(false);
    try {
      const page = await api.call('links', { ...args, cursor }, { signal: request.signal });
      if (request.signal.aborted) return;
      focusSummary.current = button.current === document.activeElement;
      setExtra([...extra, page]);
      onContinued();
    } catch (failure) {
      if (request.signal.aborted) return;
      if (
        failure instanceof ApiError &&
        ['cursor_expired', 'not_found', 'refused', 'stale_checksum'].includes(failure.code)
      ) {
        recheck(true);
        return;
      }
      setFailed(true);
    } finally {
      if (!request.signal.aborted) setPending(null);
    }
  };
  return (
    <div className="flex flex-col gap-4">
      <div className="text-sm text-fg-muted">
        <p>
          Links can point to the whole note or to lines since replaced. A mention alone does not
          show reliance. No dependent records were changed.
        </p>
        <p ref={summary} tabIndex={-1} role="status">
          Pages checked in {source.vault}: {pages.length} of up to {MAX_PAGES}. Each page covers up
          to {LIMIT} incoming links within {DEPTH} hops. Records only served together are excluded.
        </p>
      </div>
      {incomplete ? (
        <div className="flex flex-col gap-2">
          <p role="status" className="text-sm text-warning">
            Incomplete results.{' '}
            {changed
              ? 'A note changed. Check again to start over.'
              : pending
                ? 'Checking more links… Press Escape to cancel.'
                : cursor
                  ? 'Load more links to look for other dependents. Open a note in a path to inspect it.'
                  : pages.at(-1)?.more && pages.length === MAX_PAGES
                    ? 'Page limit reached. More links remain unchecked.'
                    : 'Some paths were unavailable or reached the search limits.'}
          </p>
          {failed ? <p role="alert">The next page was unavailable. Try loading it again.</p> : null}
          <div className="flex flex-wrap gap-2">
            {cursor ? (
              <Button ref={button} onClick={pending ? cancel : () => void loadMore()}>
                {pending ? 'Cancel' : 'Load more links'}
              </Button>
            ) : null}
            {!pending ? <Button onClick={() => recheck(false)}>Check again</Button> : null}
          </div>
        </div>
      ) : null}
      {rows.length ? (
        <>
          <Group
            title="Direct"
            rows={rows.filter((row) => row.path.length === 1)}
            source={source}
          />
          <Group
            title="Indirect"
            rows={rows.filter((row) => row.path.length > 1)}
            source={source}
          />
        </>
      ) : incomplete ? null : (
        <p>No matching links found in the visible results.</p>
      )}
    </div>
  );
}

// A shared URL carries only the location and two ids. Re-establish both the
// person's access and the replacement relationship before following any links.
export function CorrectionImpact() {
  const session = useReadySession();
  return <VerifiedImpact key={JSON.stringify([session.mode, session.caller, session.vaults])} />;
}

function VerifiedImpact() {
  const [params, setParams] = useSearchParams();
  const session = useReadySession();
  const vault = params.get('vault');
  const note = params.get('note');
  const line = params.get('line');
  const correction = params.get('correction');
  const readable = vault && session.vaults.read.includes(vault) && note && line && correction;
  const [restarted, setRestarted] = useState(false);
  const { data, loading, reload, refresh } = useToolQuery(
    'read',
    readable ? { vault, note, verbosity: 'detailed', max_lines: 2000 } : null,
  );
  useMemoryRefresh(() => {
    if (!loading) setRestarted(false);
    refresh();
  });
  const sameNote = (loc: NoteLoc) => loc.vault === vault && loc.note === note && !loc.cut;
  const original = data?.lines?.find((l) => sameNote(l.loc) && l.loc.line_id === line);
  const changed = data?.lines?.find((l) => sameNote(l.loc) && l.loc.line_id === correction);
  const verified = original?.superseded_by?.some((by) => sameNote(by) && by.line_id === correction);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.focus();
  }, []);
  // The append can arrive before the index has its superseded_by pointer.
  const [attempt, setAttempt] = useState(0);
  const waiting = data && !verified && attempt * INDEX_POLL_MS < INDEX_WAIT_MS;
  useEffect(() => {
    if (loading || !waiting) return;
    const id = window.setTimeout(() => {
      setAttempt((n) => n + 1);
      reload();
    }, INDEX_POLL_MS);
    return () => {
      window.clearTimeout(id);
    };
  }, [loading, reload, waiting]);
  return (
    <section
      aria-labelledby="impact-title"
      className="mb-6 flex flex-col gap-4 rounded-lg border border-line bg-surface p-4 wrap-anywhere shadow-sm"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="impact-title" tabIndex={-1} ref={heading} className="text-lg font-semibold">
          What needs review?
        </h2>
        <Button
          variant="ghost"
          onClick={() => {
            const kind = params.get('kind');
            setParams(kind ? { kind } : {});
          }}
        >
          Close
        </Button>
      </div>
      {restarted ? (
        <p role="status">The previous links were unavailable. The check started over.</p>
      ) : null}
      {loading || waiting ? (
        <p role="status">Checking the correction…</p>
      ) : data && original && changed && verified && correction ? (
        <>
          <div className="grid gap-3 md:grid-cols-2">
            {(
              [
                ['Original', original],
                ['Corrected', changed],
              ] as const
            ).map(([label, entry]) => {
              const text = rawLine(data, entry);
              return (
                <div key={label} className="rounded-md bg-surface-2 p-3">
                  <Link className={LINK} to={inspectLineHref(entry.loc)}>
                    {label}
                  </Link>
                  <span className="ml-2 text-sm text-fg-muted">{entry.loc.note}</span>
                  <p className="mt-1">{text ? lineBody(text) || text : 'Line text unavailable.'}</p>
                </div>
              );
            })}
          </div>
          {data.cut || data.truncated || original.cut || changed.cut ? (
            <p role="status">The source note was shortened.</p>
          ) : null}
          <Paths
            key={original.loc.checksum}
            source={original.loc}
            corrected={correction}
            onContinued={() => setRestarted(false)}
            recheck={(expired) => {
              if (heading.current?.closest('section')?.contains(document.activeElement))
                heading.current.focus();
              setRestarted(expired);
              reload();
            }}
          />
        </>
      ) : (
        <p role="status">
          The correction could not be verified. The note may be unavailable, incomplete or still
          being indexed. {readable ? <Button onClick={reload}>Try again</Button> : null}
        </p>
      )}
    </section>
  );
}
