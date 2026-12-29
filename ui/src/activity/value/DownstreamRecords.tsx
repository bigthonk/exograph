// Grouped downstream decision breakdown drill-down: links each distinct downstream
// observation (or unclassified destination) to its underlying cross-session citations.

import type { DownstreamBreakdown, DownstreamGroup } from './types';
import { CITED, LISTED, Parted, PlaceLink, type WordsOf } from './ValueRecords';
import { UNCLASSIFIED_REASONS, citationCountText, timeText } from './words';

function needsReplacedBadge(
  replaced: boolean | undefined,
  place: DownstreamGroup['place'],
  wordsOf?: WordsOf,
): boolean {
  if (!replaced) return false;
  const words = wordsOf?.(place);
  return !words || !words.includes('Replaced line');
}

function Groups({
  title,
  groups,
  showCategory,
  wordsOf,
}: {
  title: string;
  groups: readonly DownstreamGroup[];
  showCategory?: boolean;
  wordsOf?: WordsOf | undefined;
}) {
  if (groups.length === 0) return null;
  return (
    <div className="mt-4">
      <h4 className="text-md font-medium text-fg">
        {title} ({groups.length})
      </h4>
      <Parted
        items={groups}
        size={LISTED}
        what={title}
        className="mt-2 space-y-3"
        keyOf={(group) => group.key}
      >
        {(group) => (
          <>
            <p className="min-w-0 text-md text-fg">
              <PlaceLink place={group.place} wordsOf={wordsOf} />
              {showCategory && group.category ? (
                <span className="ml-2 inline-flex h-6 items-center rounded-sm border border-line bg-surface-2 px-2 font-mono text-xs text-fg-muted">
                  [{group.category}]
                </span>
              ) : null}
              <span className="ml-2 text-sm text-fg-muted tabular-nums">
                ({citationCountText(group.citations.length)})
              </span>
              {needsReplacedBadge(group.replaced, group.place, wordsOf) ? (
                <span className="ml-2 inline-flex h-6 items-center rounded-sm border border-warning bg-warning-soft px-2 text-xs text-fg">
                  Replaced line
                </span>
              ) : null}
            </p>
            {group.write_id !== undefined || group.t !== undefined ? (
              <p className="text-xs text-fg-muted">
                {group.write_id === undefined ? null : (
                  <>
                    Write <code>{group.write_id}</code>
                  </>
                )}
                {group.write_id !== undefined && group.t !== undefined ? ', ' : null}
                {group.t === undefined ? null : <time dateTime={group.t}>{timeText(group.t)}</time>}
              </p>
            ) : null}
            {group.unclassifiedReason ? (
              <p className="text-sm text-fg-muted">
                {UNCLASSIFIED_REASONS[group.unclassifiedReason]}
              </p>
            ) : null}
            <Parted
              items={group.citations}
              size={CITED}
              what={`the citations of ${(() => {
                const label = wordsOf?.(group.place);
                const where = group.place.line_id
                  ? `${group.place.note}, line ${group.place.line_id}`
                  : group.place.note;
                return label ? `${label}, ${where}` : where;
              })()}`}
              className="mt-1 list-disc space-y-1 pl-5 text-sm break-words text-fg-muted"
              keyOf={(citation) =>
                `${citation.relation}\u0000${citation.target.vault}\u0000${citation.target.note}\u0000${citation.target.line_id ?? ''}`
              }
            >
              {(citation) => (
                <>
                  Cites (<code>{citation.relation}</code>):{' '}
                  <PlaceLink place={citation.target} wordsOf={wordsOf} />
                  {needsReplacedBadge(citation.replaced, citation.target, wordsOf) ? (
                    <span className="ml-2 inline-flex h-6 items-center rounded-sm border border-warning bg-warning-soft px-2 text-xs text-fg">
                      Replaced line
                    </span>
                  ) : null}
                  {citation.write_id === undefined ? null : (
                    <>
                      , write <code>{citation.write_id}</code>
                    </>
                  )}
                  {citation.t === undefined ? null : (
                    <>
                      , <time dateTime={citation.t}>{timeText(citation.t)}</time>
                    </>
                  )}
                </>
              )}
            </Parted>
          </>
        )}
      </Parted>
    </div>
  );
}

export function DownstreamRecords({
  breakdown,
  wordsOf,
}: {
  breakdown: DownstreamBreakdown;
  wordsOf?: WordsOf | undefined;
}) {
  if (breakdown.citations === 0) {
    return <p className="text-sm text-fg-muted">There is no downstream citation record to show.</p>;
  }
  return (
    <>
      <Groups
        title="Distinct downstream decisions"
        groups={breakdown.decisions}
        wordsOf={wordsOf}
      />
      <Groups
        title="Non-decision lines"
        groups={breakdown.nonDecisions}
        showCategory
        wordsOf={wordsOf}
      />
      <Groups title="Unclassified destinations" groups={breakdown.unclassified} wordsOf={wordsOf} />
    </>
  );
}
