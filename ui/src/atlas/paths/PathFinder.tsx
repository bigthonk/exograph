import { memo, useMemo, useState } from 'react';
import { Link } from 'react-router';

import { Button } from '../../components/Button';
import { inspectHref } from '../../provenance';
import type { AtlasSnapshot } from '../data';
import type { PlacedNote } from '../layout';
import type { Filters, Scene, SceneEdge } from '../model';
import { findPath, MAX_HOPS, pathGraph } from './path';

interface Props {
  start: PlacedNote;
  scene: Scene;
  snapshot: AtlasSnapshot;
  filters: Filters;
  evidence: readonly SceneEdge[] | undefined;
  evidencePartial: boolean;
  checkingLine: boolean;
  line: string | null;
}

export function PathFinder(props: Props) {
  const [open, setOpen] = useState(false);
  return (
    <section
      aria-label="Connections"
      className="flex shrink-0 flex-col gap-2 text-sm text-fg-muted"
    >
      <Button aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? 'Close path finder' : 'Find a path'}
      </Button>
      {open && <Connections {...props} />}
    </section>
  );
}

const Connections = memo(function Connections({
  start,
  scene,
  snapshot,
  filters,
  evidence,
  evidencePartial,
  checkingLine,
  line,
}: Props) {
  const [destination, setDestination] = useState('');
  const vault = start.note.vault;
  const graph = useMemo(
    () => pathGraph(scene, snapshot, filters, vault, evidence),
    [scene, snapshot, filters, vault, evidence],
  );
  const { records } = graph;
  const available = records.has(start.key);
  const listing = snapshot.vaults.get(vault);
  const loading = listing?.refreshing || listing?.status === 'loading';
  const chosen = available && records.has(destination) ? destination : '';
  const result = chosen ? findPath(graph, start.key, chosen) : null;
  const partialReadSet = snapshot.asOf === null && evidencePartial;
  const incomplete = graph.incomplete || graph.limited || result?.truncated || partialReadSet;
  const steps = result?.steps;

  return (
    <>
      <label className="flex flex-col gap-1 text-fg">
        Destination
        <select
          className="min-h-9 min-w-0 rounded-md border border-line-control bg-surface-2 px-2 py-1"
          value={chosen}
          onChange={(event) => setDestination(event.target.value)}
        >
          <option value="">
            {available
              ? 'Choose a note or source'
              : loading
                ? 'Updating the map…'
                : 'Start unavailable'}
          </option>
          {available &&
            [...records].map(
              ([key, item]) =>
                key !== start.key && (
                  <option key={key} value={key}>
                    {item.title} · {item.vault} / {item.path}
                  </option>
                ),
            )}
        </select>
      </label>
      <p>
        Up to {MAX_HOPS} links between visible notes and sources. A citation names evidence.
        References and shared sources do not prove cause. Excludes replacements, endorsements and
        code links.
      </p>
      {(line || !partialReadSet) && (
        <p>
          {snapshot.asOf !== null
            ? 'Only relations and citations are available on past dates.'
            : line
              ? 'Includes records served to the selected line’s writer. A search hit alone counts, even if never used.'
              : 'Select an observation to include records served to its writer, even across vaults.'}
        </p>
      )}
      <div role="status" className="flex flex-col gap-1">
        {!available && (
          <p>
            {loading
              ? 'Loading the starting note for this date.'
              : 'Choose a visible note with a current listing for this date.'}
          </p>
        )}
        {available && destination && !chosen && (
          <p>
            Destination is no longer visible. Its vault may still be loading. Check the filters and
            date.
          </p>
        )}
        {graph.incomplete && (
          <p>
            Coverage is incomplete.{' '}
            {graph.unlisted
              ? `No current listing for ${graph.unlisted} ${graph.unlisted === 1 ? 'vault' : 'vaults'}. Check the tree for unopened, loading or failed listings. Select vaults with zero notes before choosing a start.`
              : 'Check for missing sources or partial listings.'}
          </p>
        )}
        {graph.limited && <p>Search limit reached. Some sources or links were skipped.</p>}
        {partialReadSet && (
          <p>
            {line
              ? 'The selected line’s served records may be incomplete.'
              : checkingLine
                ? 'Checking the requested observation…'
                : 'Cannot confirm the requested observation. Choose another line or press Escape to clear the selection.'}
          </p>
        )}
        {result?.truncated && <p>Search stopped at {MAX_HOPS} links.</p>}
        {available && records.size === 1 && <p>No other visible records loaded.</p>}
        {result &&
          (steps ? (
            <p>
              Found a path with {steps.length} {steps.length === 1 ? 'link' : 'links'}.
            </p>
          ) : (
            <p>
              {incomplete
                ? 'No path found so far. A connection may be missing.'
                : 'No path among visible notes and sources with these filters.'}
            </p>
          ))}
      </div>
      {steps && (
        <ol
          aria-label="Connection path"
          className="list-decimal space-y-3 pl-5 text-fg [overflow-wrap:anywhere]"
        >
          {[null, ...steps].map((step) => {
            const key = step?.key ?? start.key;
            const record = records.get(key);
            if (!record) return null;
            return (
              <li key={key}>
                {step && (
                  <p className="text-fg-muted">
                    {step.kind === 'citation'
                      ? 'Citation'
                      : step.kind === 'served'
                        ? 'Served to writer'
                        : step.name === 'mentions'
                          ? 'Reference'
                          : 'Relation'}
                    {step.kind !== 'served' && (
                      <>
                        {' '}
                        · <strong>{step.name}</strong>
                      </>
                    )}
                    <br />
                    {step.kind === 'served'
                      ? step.reverse
                        ? 'The previous record was returned to this record’s writer.'
                        : 'This record was returned to the previous record’s writer.'
                      : step.reverse
                        ? 'From this record to the previous one'
                        : 'From the previous record to this one'}
                  </p>
                )}
                <Link
                  className="text-accent underline"
                  to={inspectHref({
                    vault: record.vault,
                    note: record.path,
                    as_of: snapshot.asOf ?? undefined,
                    line: step ? undefined : (line ?? undefined),
                  })}
                >
                  {record.title}{' '}
                  <span className="block text-xs">
                    {record.vault} / {record.path}
                  </span>
                </Link>
              </li>
            );
          })}
        </ol>
      )}
    </>
  );
});
