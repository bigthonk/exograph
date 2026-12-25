import { EvidenceList } from './EvidenceList';
import type { Measure, TopicDepth } from './types';

function MeasureItem({ name, measure }: { name: string; measure: Measure }) {
  return (
    <div className="min-w-0">
      <dt className="text-sm font-medium text-fg-muted">{name}</dt>
      <dd className="mt-1">
        <p className="text-md text-fg">{measure.summary}</p>
        <p className="mt-1 text-sm text-fg-muted">{measure.explanation}</p>
        {measure.evidence.length > 0 ? (
          <details className="mt-1 text-sm">
            <summary className="cursor-pointer text-accent">
              Lines behind this<span className="sr-only">: {name}</span> (
              {String(measure.evidence.length)})
            </summary>
            <EvidenceList evidence={measure.evidence} />
          </details>
        ) : null}
      </dd>
    </div>
  );
}

/** What each topic rests on, over how long, and what is open. No total and no ranking. */
export function TopicDepthList({ topics }: { topics: readonly TopicDepth[] }) {
  return (
    <ul className="flex flex-col gap-4">
      {topics.map((topic) => (
        <li key={topic.id} className="rounded-lg border border-line bg-surface p-4">
          <h4 className="text-md font-medium break-words text-fg">{topic.label}</h4>
          <dl className="mt-2 grid grid-cols-1 gap-4 md:grid-cols-3">
            <MeasureItem name="What it rests on" measure={topic.breadth} />
            <MeasureItem name="Over how long" measure={topic.continuity} />
            <MeasureItem name="Still open" measure={topic.questions} />
          </dl>
        </li>
      ))}
    </ul>
  );
}
