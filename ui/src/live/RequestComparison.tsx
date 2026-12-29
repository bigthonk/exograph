import { useLayoutEffect, useRef } from 'react';

import { counts, location, MAX_PLACES, observedScope, targetOf, written } from './evidence';
import { agentName } from './format';
import { TraceWarnings } from './RequestEvidence';
import type { LiveEvent, Place } from './types';
import type { LiveTrace } from './useLiveTrace';

const MAX_WRITES = 20;

function Summary({ event, label }: { event: LiveEvent; label: string | undefined }) {
  const target = targetOf(event);
  const places = event.touched?.slice(0, MAX_PLACES) ?? [];
  return (
    <div className="min-w-0 rounded-md bg-surface-2 p-2">
      <h4 className="font-semibold">
        #{event.seq} {event.tool}
      </h4>
      <p>{label ?? agentName(event)}</p>
      <p>{event.t}</p>
      {event.ok ? (
        <>
          <p>Observed scope · {observedScope(target ? [target, ...places] : places)}</p>
          {event.write ? (
            <p>Written · {written(event)}</p>
          ) : target ? (
            <p>Target · {location(target) ?? 'Unknown'}</p>
          ) : null}
          <p className="font-medium">{counts(event)}</p>
          {event.tool === 'search' &&
          event.counts?.hits !== undefined &&
          event.counts.hits > places.length ? (
            <p>
              Only {places.length} {places.length === 1 ? 'location' : 'locations'} listed.
            </p>
          ) : null}
        </>
      ) : (
        <p>Request failed. Result unavailable.</p>
      )}
    </div>
  );
}

function queryComparison(a: LiveEvent, b: LiveEvent) {
  if (a.tool !== 'search' || b.tool !== 'search') return null;
  if (!a.ok || !b.ok || !a.args_summary || !b.args_summary) return 'Query comparison unavailable.';
  return a.args_summary === b.args_summary
    ? 'Query summaries match. They may be shortened.'
    : 'Query summaries differ.';
}

// Match the visible identifiers, never a rendered label, rank or just a line ID.
// Keep repeated occurrences distinct and preserve order for unranked places.
function placeKey(p: Place) {
  return JSON.stringify([p.kind, p.vault, p.note, p.line_id, p.repo, p.path, p.symbol, p.commit]);
}

function positions(event: LiveEvent) {
  const places = event.ok ? (event.touched?.slice(0, MAX_PLACES) ?? []) : [];
  const seen = new Map<string, number>();
  const entries = new Map<string, { label: string | undefined; order: string }>();
  places.forEach((place, index) => {
    const label = location(place);
    // An unidentified place cannot establish a match across requests.
    const key = label ? placeKey(place) : String(event.seq);
    const nth = seen.get(key) ?? 0;
    seen.set(key, nth + 1);
    entries.set(`${key}:${String(nth)}`, {
      label,
      order: place.rank === undefined ? `Item ${String(index + 1)}` : `Rank ${String(place.rank)}`,
    });
  });
  return entries;
}

function absent(event: LiveEvent) {
  if (!event.ok) return 'Unknown';
  const counts = Object.values(event.counts ?? {});
  if (!event.touched?.length && (!counts.length || counts.some((n) => n !== 0))) return 'Unknown';
  return 'Not listed';
}

function Results({ a, b }: { a: LiveEvent; b: LiveEvent }) {
  const left = positions(a);
  const right = positions(b);
  const keys = new Set([...left.keys(), ...right.keys()]);
  if (!keys.size) return null;
  return (
    <table className="w-full table-fixed text-left">
      <thead>
        <tr>
          <th className="w-1/2">Visible location</th>
          <th>#{a.seq}</th>
          <th>#{b.seq}</th>
        </tr>
      </thead>
      <tbody>
        {[...keys].map((key) => {
          const first = left.get(key);
          const second = right.get(key);
          const label = first?.label ?? second?.label;
          return (
            <tr key={key} className="border-t border-line">
              <th scope="row" className="py-1 pr-2 font-normal">
                {label ?? 'Identifier unavailable'}
              </th>
              <td>{first?.order ?? (label ? absent(a) : 'Unknown')}</td>
              <td>{second?.order ?? (label ? absent(b) : 'Unknown')}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

export function RequestComparison({
  a,
  b,
  trace,
  labels,
}: {
  a: LiveEvent;
  b: LiveEvent;
  trace: LiveTrace;
  labels: ReadonlyMap<string, string>;
}) {
  const panel = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    panel.current?.focus({ preventScroll: true });
    if (typeof panel.current?.scrollIntoView === 'function') {
      panel.current.scrollIntoView({ block: 'start' });
    }
  }, []);
  const writes = trace.listed
    .filter(
      (call) =>
        call.seq > a.seq &&
        call.seq < b.seq &&
        call.ok &&
        (call.write || call.tool === 'note_append'),
    )
    .sort((x, y) => x.seq - y.seq);

  return (
    <section
      ref={panel}
      tabIndex={0}
      aria-label="Request comparison"
      className="space-y-2 rounded-md p-2 text-sm text-fg wrap-anywhere"
    >
      <h3 className="font-semibold">Observed in recording order</h3>
      <TraceWarnings trace={trace} />
      <div className="grid grid-cols-2 gap-2">
        <Summary event={a} label={labels.get(a.session)} />
        <Summary event={b} label={labels.get(b.session)} />
      </div>
      <p>{queryComparison(a, b)} Full filters unavailable. Scope reflects visible places only.</p>
      <Results a={a} b={b} />
      <p className="text-fg-muted">
        Location lists may be incomplete. Skipped results and reasons are unavailable. Line IDs
        identify observations. Note checksums and file revisions are unavailable.
      </p>
      <h4 className="font-semibold">Intervening writes · all visible sessions</h4>
      {writes.slice(0, MAX_WRITES).map((call) => (
        <p key={call.seq}>
          #{call.seq} · {agentName(call)} · {written(call) ?? 'Write details unavailable'}
        </p>
      ))}
      {!writes.length ? <p>No visible writes recorded between these requests.</p> : null}
      {writes.length > MAX_WRITES ? (
        <p>
          Showing the first {MAX_WRITES} of {writes.length} writes.
        </p>
      ) : null}
      <p className="text-fg-muted">
        A write or change in rank could matter. The trace cannot establish index timing, which
        results were used or why a decision changed.
      </p>
    </section>
  );
}
