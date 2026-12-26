import { Fragment, useEffect, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router';

import type { NoteLoc } from '../api/generated';
import { useToolQuery } from '../api/hooks';
import { useReadySession } from '../app/session-context';
import { Button } from '../components/Button';
import { inspectHref, inspectLineHref, lineBody, rawLine, textPlace } from '../provenance';
import { DEPTH, dependents, LIMIT, type Dependent } from './impact';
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
}: {
  source: NoteLoc;
  corrected: string;
  recheck: () => void;
}) {
  const { data, loading, error, reload } = useToolQuery('links', {
    vault: source.vault,
    note: source.note,
    direction: 'in',
    kind: ['relation'],
    depth: DEPTH,
    limit: LIMIT,
    verbosity: 'detailed',
  });
  if (loading) return <p role="status">Checking incoming links…</p>;
  if (error || !data)
    return (
      <p role="alert">
        Incoming links unavailable. <Button onClick={reload}>Try again</Button>
      </p>
    );
  const { rows, incomplete } = dependents(source, corrected, data);
  return (
    <>
      <div className="text-sm text-fg-muted">
        <p>
          Links can point to the whole note or to lines since replaced. A mention alone does not
          show reliance. No dependent records were changed.
        </p>
        <p>
          Checked up to {DEPTH} hops and {LIMIT} incoming links in {source.vault}. Records only
          served together are excluded.
        </p>
      </div>
      {incomplete ? (
        <p role="status" className="text-sm text-warning">
          Incomplete results. Some paths were unavailable or reached the search limits.{' '}
          <Button onClick={recheck}>Check again</Button>
        </p>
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
      ) : (
        <p>No matching links found in the visible results.</p>
      )}
    </>
  );
}

// A shared URL carries only the location and two ids. Re-establish both the
// person's access and the replacement relationship before following any links.
export function CorrectionImpact() {
  const [params, setParams] = useSearchParams();
  const session = useReadySession();
  const vault = params.get('vault');
  const note = params.get('note');
  const line = params.get('line');
  const correction = params.get('correction');
  const readable = vault && session.vaults.read.includes(vault) && note && line && correction;
  const { data, loading, reload } = useToolQuery(
    'read',
    readable ? { vault, note, verbosity: 'detailed', max_lines: 2000 } : null,
  );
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
          <Paths source={original.loc} corrected={correction} recheck={reload} />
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
