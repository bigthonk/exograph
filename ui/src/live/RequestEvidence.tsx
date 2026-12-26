import { useEffect, useRef } from 'react';

import type { LiveEvent, Place } from './types';
import type { LiveTrace } from './useLiveTrace';

const MAX_PLACES = 50; // Event.touched in api-v1
const MAX_LATER = 20;

function location(place: Place): string | undefined {
  if (place.kind === 'note' && place.vault && place.note) {
    return `${place.vault} · ${place.note}${place.line_id ? ` · line ${place.line_id}` : ''}`;
  }
  if (!place.repo || !['code', 'repo', 'commit'].includes(place.kind)) return undefined;
  return [place.repo, place.path, place.symbol, place.commit && `commit ${place.commit}`]
    .filter(Boolean)
    .join(' · ');
}

function counts({ counts }: LiveEvent) {
  const parts = [];
  if (counts?.hits !== undefined)
    parts.push(`${String(counts.hits)} visible ${counts.hits === 1 ? 'hit' : 'hits'}`);
  if (counts?.edges !== undefined)
    parts.push(`${String(counts.edges)} visible ${counts.edges === 1 ? 'edge' : 'edges'}`);
  if (counts?.lines !== undefined)
    parts.push(`${String(counts.lines)} visible ${counts.lines === 1 ? 'line' : 'lines'}`);
  return parts.join(' · ') || 'Count unavailable';
}

function written(event: LiveEvent) {
  const write = event.write;
  if (!write) return undefined;
  const ids = write.line_ids.slice(0, MAX_PLACES).join(', ');
  return `${write.vault} · ${write.note} · ${ids || 'Line IDs unavailable'}${write.line_ids.length > MAX_PLACES ? ' …' : ''}`;
}

// Match whole notes or files. A later read may cover a different span, and
// a new line in the same note need not supersede any of the returned lines.
function comparable(place: Place): boolean {
  return place.kind === 'note'
    ? !!place.vault && !!place.note
    : place.kind === 'code' && !!place.repo && !!place.path;
}

function sameTarget(a: Place, b: Place): boolean {
  if (a.kind !== b.kind) return false;
  return a.kind === 'note'
    ? a.vault === b.vault && a.note === b.note
    : a.repo === b.repo && a.path === b.path;
}

function targetOf(event: LiveEvent): Place | undefined {
  if (event.write) return { kind: 'note', vault: event.write.vault, note: event.write.note };
  return event.subject;
}

function laterCalls(request: LiveEvent, visible: readonly LiveEvent[], places: Place[]) {
  return visible
    .filter((event) => {
      if (event.session !== request.session || event.seq <= request.seq || !event.ok) return false;
      if (event.tool !== 'read' && !(event.tool === 'note_append' && event.write)) return false;
      const target = targetOf(event);
      return target && places.some((place) => sameTarget(place, target));
    })
    .sort((a, b) => a.seq - b.seq);
}

export function RequestEvidence({ event, trace }: { event: LiveEvent; trace: LiveTrace }) {
  const panel = useRef<HTMLElement>(null);
  useEffect(() => {
    const row = panel.current?.closest('li');
    if (row && typeof row.scrollIntoView === 'function') row.scrollIntoView({ block: 'start' });
  }, []);
  const touched = event.touched?.slice(0, MAX_PLACES) ?? [];
  const target = targetOf(event);
  const places = target ? [target, ...touched] : touched;
  const scopes = new Set<string>();
  for (const p of places) {
    if (p.kind === 'note' && p.vault) scopes.add(`vault ${p.vault}`);
    if (p.repo) scopes.add(`repository ${p.repo}`);
  }
  const targets = places.filter(comparable);
  const later = event.ok && targets.length ? laterCalls(event, trace.visible, targets) : [];
  const omittedWrites = later.slice(MAX_LATER).filter((call) => call.write).length;
  const recordedCounts = Object.values(event.counts ?? {});
  const emptyResult = recordedCounts.length > 0 && recordedCounts.every((n) => n === 0);
  const subject = !event.write && event.subject && location(event.subject);

  return (
    <section
      ref={panel}
      aria-label="Request evidence"
      className="mx-3 mb-2 space-y-2 rounded-md border border-line bg-surface-2 p-3 text-sm text-fg wrap-anywhere"
    >
      <h3>
        <span className="font-semibold">
          #{event.seq} {event.tool}
        </span>{' '}
        · {event.t} · {event.transport ?? 'Transport unknown'}
      </h3>
      {trace.status === 'lost' || trace.status === 'connecting' ? (
        <p>Disconnected. New calls may be missing.</p>
      ) : trace.reconnected ? (
        <p>Reconnected. Calls may be missing.</p>
      ) : null}
      {trace.gap ? <p>Gap in trace. Some steps may be missing.</p> : null}
      {trace.limited ? <p>History limit reached. Older steps may be missing.</p> : null}
      {!event.ok ? (
        <p>Request failed. No result to inspect.</p>
      ) : (
        <>
          <p>
            <span className="font-semibold">Observed scope</span> ·{' '}
            {[...scopes].join(', ') || 'Unknown'}. Full filters unavailable.
          </p>
          {subject ? <p>Target · {subject}</p> : null}
          <div>
            <p className="font-semibold">Result · {counts(event)}</p>
            {event.write ? <p>Written · {written(event)}</p> : null}
            {touched.map((place, index) => (
              <p key={index}>
                {place.rank ? `Rank ${String(place.rank)} · ` : ''}
                {location(place) ?? 'Identifier unavailable'}
              </p>
            ))}
            {!touched.length &&
            !event.write &&
            !emptyResult &&
            !(event.tool === 'read' && subject) ? (
              <p>Returned identifiers unavailable.</p>
            ) : null}
            <p className="text-fg-muted">
              Locations may be incomplete. The trace has no note checksums.
              {places.some((p) => p.kind === 'code')
                ? ' File edits and code revisions are unavailable.'
                : null}
            </p>
          </div>
          <div>
            <h4 className="font-semibold">Later reads and writes in this session</h4>
            {later.slice(0, MAX_LATER).map((next) => (
              <p key={next.seq}>
                #{next.seq} {next.tool} · {next.t} ·{' '}
                {written(next) ?? (next.subject && location(next.subject))}
              </p>
            ))}
            {later.length > MAX_LATER ? (
              <p>
                Showing the first {MAX_LATER} of {later.length} calls. {omittedWrites}{' '}
                {omittedWrites === 1 ? 'write' : 'writes'} omitted.
              </p>
            ) : null}
            {later.length ? (
              <p>
                Same note or file. The trace cannot confirm a correction or which lines were read.
              </p>
            ) : targets.length ? (
              <p>
                No later successful read or write observed for the same note or file in the visible
                steps.
              </p>
            ) : (
              <p>No note or file to compare with later calls.</p>
            )}
          </div>
        </>
      )}
      <p className="text-fg-muted">
        Use unknown. A hit alone does not show a read or what informed the answer.
      </p>
    </section>
  );
}
