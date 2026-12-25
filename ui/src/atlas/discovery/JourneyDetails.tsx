// The journey in words: the two ideas, why they were put together, how sure that is,
// every step with its evidence, and what the person can do. It is whole at any moment and
// needs no map and no motion.

import { useId, type ReactNode, type Ref } from 'react';

import { Button } from '../../components/Button';
import { DriftChip, ProvenanceChip } from '../../provenance';
import { DASH, lineColour } from './line';
import {
  hasChanged,
  type CheckedEvidence,
  type EvidenceState,
  type Leg,
  type Route,
} from './route';
import type { DatedNote, JourneyActions, Suggestion } from './types';
import {
  DOUBT_TEXT,
  EVIDENCE_TEXT,
  STATUS_WORD,
  dateText,
  headline,
  legText,
  linkText,
  locatorText,
  summary,
  uncertaintyText,
} from './words';

const LINK_BUTTON =
  'min-h-6 rounded-sm px-1 text-accent underline underline-offset-2 hover:text-accent-hover';

function LineSample({ leg }: { leg: Leg }) {
  return (
    <svg
      width={32}
      height={12}
      aria-hidden="true"
      focusable="false"
      className={`shrink-0 ${lineColour(leg)}`}
    >
      <line
        x1={2}
        x2={30}
        y1={6}
        y2={6}
        stroke="currentColor"
        strokeWidth={2.5}
        strokeLinecap="round"
        strokeDasharray={DASH[leg.status]}
      />
    </svg>
  );
}

function StateNote({ state }: { state: EvidenceState }) {
  return (
    <span className={state === 'changed' ? 'font-medium text-warning' : 'text-fg-muted'}>
      {EVIDENCE_TEXT[state]}
    </span>
  );
}

function Evidence({
  items,
  onInspect,
}: {
  items: readonly CheckedEvidence[];
  onInspect: JourneyActions['onInspect'];
}) {
  if (items.length === 0) return null;
  return (
    <ul className="flex flex-col gap-2">
      {items.map((item, i) => (
        <li key={i} className="flex flex-col gap-1 border-l-2 border-line-control pl-2">
          {item.quote ? <q className="text-fg">{item.quote}</q> : null}
          <span className="text-fg-muted">
            {item.title} · <span className="font-mono text-mono">{locatorText(item)}</span>
          </span>
          <span className="flex flex-wrap items-center gap-2">
            {item.drift ? <DriftChip drift={item.drift} compact /> : null}
            {item.drift && item.state !== 'changed' ? null : <StateNote state={item.state} />}
            <button
              type="button"
              aria-label={`Inspect evidence: ${item.title}`}
              className={LINK_BUTTON}
              onClick={() => {
                onInspect(item.loc);
              }}
            >
              Inspect
            </button>
          </span>
        </li>
      ))}
    </ul>
  );
}

function Idea({
  label,
  idea,
  state,
  onInspect,
}: {
  label: string;
  idea: DatedNote;
  state: EvidenceState;
  onInspect: JourneyActions['onInspect'];
}) {
  return (
    <div className="flex flex-col gap-1 rounded-md border border-line p-2">
      <dt className="text-xs text-fg-subtle">{label}</dt>
      <dd className="flex flex-col gap-1">
        <span className="font-medium text-fg">{idea.title}</span>
        {idea.text ? <span className="text-fg">{idea.text}</span> : null}
        <span className="flex flex-wrap items-center gap-x-2 text-fg-muted">
          {dateText(idea)} · <StateNote state={state} />
          <button
            type="button"
            aria-label={`Inspect note: ${idea.title}`}
            className={LINK_BUTTON}
            onClick={() => {
              onInspect(idea.loc);
            }}
          >
            Inspect
          </button>
        </span>
      </dd>
    </div>
  );
}

export interface DetailsProps extends JourneyActions {
  suggestion: Suggestion;
  route: Route;
  /** The leg the map shows, and the way to another. Left out where there is no map. */
  current?: number;
  onLeg?: (index: number) => void;
  legRef?: Ref<HTMLLIElement>;
  /** The titles of the places the map does not draw. */
  offMap?: readonly string[];
}

/** The panel's heading and what stands under it when nothing of a suggestion may be shown. */
export function JourneyHeading({
  id,
  route,
  ref,
}: {
  id: string;
  route: Route | null;
  ref?: Ref<HTMLHeadingElement>;
}) {
  return (
    <>
      <h2 id={id} ref={ref} tabIndex={-1} className="text-lg text-fg">
        {route ? headline(route) : 'Suggestion unavailable'}
      </h2>
      {route ? null : (
        <p className="text-fg-muted">
          This suggestion can no longer be shown from what you can read.
        </p>
      )}
    </>
  );
}

export function JourneyDetails({
  suggestion,
  route,
  current,
  onLeg,
  legRef,
  offMap = [],
  onInspect,
}: Omit<DetailsProps, 'onDismiss' | 'onReview'>) {
  const legsId = useId();
  return (
    <div className="flex flex-col gap-3 text-sm wrap-anywhere">
      <dl className="flex flex-col gap-2">
        <Idea label="From" idea={route.from} state={route.fromState} onInspect={onInspect} />
        <Idea label="To" idea={route.to} state={route.toState} onInspect={onInspect} />
      </dl>
      <p className="text-fg">{suggestion.explanation}</p>
      <p className="text-fg-muted">{uncertaintyText(suggestion)}</p>
      {hasChanged(route) ? (
        <p className="rounded-md bg-warning-soft p-2 text-warning">
          Something this suggestion was made from has changed since. Look for “Changed since”.
        </p>
      ) : null}
      <Evidence items={route.evidence} onInspect={onInspect} />
      <h3 id={legsId} className="text-md font-medium text-fg">
        Step by step
      </h3>
      <p className="text-fg-muted">{summary(route)}</p>
      {offMap.length > 0 ? (
        <p className="text-fg-muted">
          Not on the map: {offMap.map((title) => `“${title}”`).join(', ')}.
        </p>
      ) : null}
      {route.legs.length > 0 ? (
        <ol aria-labelledby={legsId} className="flex flex-col gap-2">
          {route.legs.map((leg, i) => {
            const heading: ReactNode = (
              <>
                <span className="flex items-center gap-2 font-medium">
                  <LineSample leg={leg} />
                  {i + 1}. {STATUS_WORD[leg.status]}
                </span>
                {leg.links.length > 0 ? null : <span>{legText(leg)}. This step is a guess.</span>}
              </>
            );
            return (
              <li
                key={leg.id}
                ref={i === current ? legRef : undefined}
                aria-current={i === current ? 'step' : undefined}
                data-leg={leg.status}
                className="flex flex-col gap-2 rounded-md border border-line p-2 aria-[current=step]:border-accent aria-[current=step]:bg-accent-soft"
              >
                <div className="flex flex-col gap-1 text-fg">{heading}</div>
                {leg.links.map((link, j) => (
                  <div key={j} className="flex flex-col gap-1">
                    <p className="text-fg">{linkText(link)}</p>
                    <span>
                      <ProvenanceChip provenance={link.provenance} />
                    </span>
                    {link.doubts.map((doubt) => (
                      <p key={doubt} className="text-warning">
                        {DOUBT_TEXT[doubt]}
                      </p>
                    ))}
                    <Evidence items={link.evidence} onInspect={onInspect} />
                  </div>
                ))}
                {onLeg ? (
                  <button
                    type="button"
                    className={`${LINK_BUTTON} self-start`}
                    onClick={() => {
                      onLeg(i);
                    }}
                  >
                    Show step {i + 1} on the map
                  </button>
                ) : null}
              </li>
            );
          })}
        </ol>
      ) : null}
    </div>
  );
}

export function JourneyChoices({
  suggestion,
  onReview,
  onDismiss,
}: Pick<DetailsProps, 'suggestion' | 'onReview' | 'onDismiss'>) {
  return (
    <div className="flex flex-col gap-2 text-sm">
      <div className="flex flex-wrap gap-2">
        <Button
          variant="primary"
          onClick={() => {
            onReview(suggestion);
          }}
        >
          Review suggestion
        </Button>
        <Button
          onClick={() => {
            onDismiss(suggestion.id);
          }}
        >
          Dismiss
        </Button>
      </div>
      <p className="text-fg-muted">Looking at a journey saves nothing to the memory.</p>
    </div>
  );
}
