// Whether memory helped, value by value: each number with what it counts and out of what,
// how much of the window the records cover, and the records themselves one step away.
// Nothing adds the values up, and nothing here moves.

import { useId, useMemo, useState } from 'react';

import { Button } from '../../components/Button';
import { DownstreamRecords } from './DownstreamRecords';
import { ValueRecords, type WordsOf } from './ValueRecords';
import { measureValue } from './measure';
import { placeKey } from './records';
import type { DownstreamBreakdown, Reason, Value, ValueInput, ValueReport } from './types';
import { WORDS, citationCountText, reasonText, timeText } from './words';

const STATE_WORDS = {
  complete: 'Complete',
  partial: 'Incomplete',
  unavailable: 'Unavailable',
  estimate: 'Estimate',
} as const;

function Figure({ value }: { value: Value }) {
  if (
    value.state === 'unavailable' ||
    value.reasons.some((reason) => reason.kind === 'outside' && reason.feed === 'calls')
  ) {
    return <p className="text-lg text-fg-muted">Not known</p>;
  }
  if (value.state === 'estimate') {
    const { low, high, basis } = value;
    return (
      <p className="text-lg text-fg tabular-nums">
        {low === high ? `About ${String(low)}` : `About ${String(low)} to ${String(high)}`}
        <span className="text-md text-fg-muted">
          {basis === 'confirmed' ? ', confirmed by people' : ', from a checked comparison'}
        </span>
      </p>
    );
  }
  const words = WORDS[value.id];
  if (value.of === 0) {
    return (
      <p className="text-md text-fg">
        {value.state === 'complete' ? 'None in this window' : 'None found so far'}
        <span className="text-fg-muted">: no {words.of}.</span>
      </p>
    );
  }
  return (
    <p className="text-fg">
      <span className="text-2xl tabular-nums">{value.count}</span>{' '}
      <span className="text-md text-fg-muted">
        of {value.of} {words.of}
        {value.state === 'partial' ? ', as far as the records go' : ''}
      </span>
    </p>
  );
}

function Reasons({ reasons }: { reasons: readonly Reason[] }) {
  if (reasons.length === 0) return null;
  const texts = [...new Set(reasons.map((reason) => reasonText(reason)))];
  return (
    <ul className="list-disc space-y-1 pl-5 text-sm text-fg-muted">
      {texts.map((text) => (
        <li key={text}>{text}</li>
      ))}
    </ul>
  );
}

function BreakdownSummary({
  breakdown,
  state,
}: {
  breakdown: DownstreamBreakdown;
  state: 'complete' | 'partial';
}) {
  const headingId = useId();
  const unresolvedCitations = breakdown.unresolved.reduce((sum, g) => sum + g.citations.length, 0);
  return (
    <section
      aria-labelledby={headingId}
      className="rounded-md border border-line bg-surface-2 p-3 text-sm"
    >
      <h4 id={headingId} className="font-medium text-fg">
        Downstream breakdown
      </h4>
      {breakdown.citations === 0 ? (
        <p className="mt-1 text-fg-muted">
          {state === 'complete'
            ? 'None in this window: 0 cross-session citations and 0 distinct downstream decisions.'
            : 'None found so far: no cross-session citations in the checked visible records.'}
        </p>
      ) : (
        <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-4">
          <div>
            <dt className="text-fg-muted">Cross-session citations</dt>
            <dd className="text-lg font-medium text-fg tabular-nums">{breakdown.citations}</dd>
          </div>
          <div>
            <dt className="text-fg-muted">Distinct downstream decisions</dt>
            <dd className="text-lg font-medium text-fg tabular-nums">
              {breakdown.decisions.length}
              {breakdown.decisionCitations > 0 ? (
                <span className="ml-1 text-xs font-normal text-fg-muted">
                  ({citationCountText(breakdown.decisionCitations)})
                </span>
              ) : null}
            </dd>
          </div>
          <div>
            <dt className="text-fg-muted">Non-decision lines</dt>
            <dd className="text-lg font-medium text-fg tabular-nums">
              {breakdown.nonDecisions.length}
              {breakdown.nonDecisionCitations > 0 ? (
                <span className="ml-1 text-xs font-normal text-fg-muted">
                  ({citationCountText(breakdown.nonDecisionCitations)})
                </span>
              ) : null}
            </dd>
          </div>
          <div>
            <dt className="text-fg-muted">Unclassified destinations</dt>
            <dd className="text-lg font-medium text-fg tabular-nums">
              {breakdown.unclassified.length}
              {breakdown.unclassifiedCitations > 0 ? (
                <span className="ml-1 text-xs font-normal text-fg-muted">
                  ({citationCountText(breakdown.unclassifiedCitations)})
                </span>
              ) : null}
            </dd>
          </div>
        </dl>
      )}
      {breakdown.unresolved.length > 0 ? (
        <p className="mt-2 text-xs text-fg-muted">
          Not settled by the records: {citationCountText(unresolvedCitations)} across{' '}
          {breakdown.unresolved.length}{' '}
          {breakdown.unresolved.length === 1 ? 'destination' : 'destinations'} (unresolved citations
          are excluded from confirmed counts).
        </p>
      ) : null}
      <p className="mt-2 text-xs text-fg-muted">
        Keyed by visible observation identity. Only lines with exact category <code>decision</code>{' '}
        count as decisions. A recorded decision line does not show that the decision was executed.
        {state === 'partial' ? ' Counts cover only the checked visible records.' : ''}
      </p>
    </section>
  );
}

function ValueCard({
  value,
  wordsOf,
  replaced,
}: {
  value: Value;
  wordsOf?: WordsOf | undefined;
  replaced?: ReadonlySet<string> | undefined;
}) {
  const [open, setOpen] = useState(false);
  const [breakdownOpen, setBreakdownOpen] = useState(false);
  const id = useId();
  const words = WORDS[value.id];
  const breakdown =
    value.state === 'complete' || value.state === 'partial' ? value.breakdown : undefined;
  return (
    <article
      aria-labelledby={`${id}-title`}
      data-value={value.id}
      data-state={value.state}
      className="flex min-w-0 flex-col gap-3 rounded-lg border border-line bg-surface p-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id={`${id}-title`} className="text-lg text-fg">
          {words.title}
        </h3>
        <span
          className={`inline-flex min-h-6 items-center rounded-sm border px-2 text-xs ${
            value.state === 'partial'
              ? 'border-warning bg-warning-soft text-fg'
              : 'border-line bg-surface-2 text-fg'
          }`}
        >
          {STATE_WORDS[value.state]}
        </span>
      </div>
      <Figure value={value} />
      {breakdown && (value.state === 'complete' || value.state === 'partial') ? (
        <BreakdownSummary breakdown={breakdown} state={value.state} />
      ) : null}
      <p className="text-sm text-fg-muted">
        {words.counts} {words.limit}
      </p>
      <Reasons reasons={value.reasons} />
      {value.state === 'unavailable' ? null : (
        <>
          <div className="flex flex-wrap gap-2">
            <Button
              aria-expanded={open}
              aria-controls={`${id}-records`}
              aria-label={`${open ? 'Hide' : 'Show'} the records: ${words.title}`}
              onClick={() => {
                setOpen(!open);
              }}
            >
              {open ? 'Hide the records' : 'Show the records'}
            </Button>
            {breakdown ? (
              <Button
                aria-expanded={breakdownOpen}
                aria-controls={`${id}-breakdown`}
                aria-label={`${breakdownOpen ? 'Hide' : 'Show'} downstream breakdown: ${words.title}`}
                onClick={() => {
                  setBreakdownOpen(!breakdownOpen);
                }}
              >
                {breakdownOpen ? 'Hide downstream breakdown' : 'Show downstream breakdown'}
              </Button>
            ) : null}
          </div>
          <div id={`${id}-records`} hidden={!open}>
            {open ? <ValueRecords value={value} wordsOf={wordsOf} replaced={replaced} /> : null}
          </div>
          {breakdown ? (
            <div id={`${id}-breakdown`} hidden={!breakdownOpen}>
              {breakdownOpen ? <DownstreamRecords breakdown={breakdown} wordsOf={wordsOf} /> : null}
            </div>
          ) : null}
        </>
      )}
    </article>
  );
}

/** A report already measured. */
export function ValueView({
  report,
  wordsOf,
  replaced,
}: {
  report: ValueReport;
  /** The words of a line, or the title of a note, when the caller has read them. */
  wordsOf?: WordsOf;
  /** Keys (`placeKey`) of lines with a visible replacement. */
  replaced?: ReadonlySet<string>;
}) {
  const id = useId();
  const { since, until } = report.window;
  return (
    <section aria-labelledby={id}>
      <h2 id={id} className="text-lg text-fg">
        What memory was used for
      </h2>
      <p className="mt-1 text-md text-fg-muted">
        After <time dateTime={since}>{timeText(since)}</time>, up to{' '}
        <time dateTime={until}>{timeText(until)}</time>. Only vaults you can read are counted. Each
        number has its own rule, and they do not add up to a score.
      </p>
      <div className="mt-4 grid items-start gap-4 lg:grid-cols-2">
        {report.values.map((value) => (
          <ValueCard key={value.id} value={value} wordsOf={wordsOf} replaced={replaced} />
        ))}
      </div>
    </section>
  );
}

/** The records of a window, measured and shown. */
export function ActivityValue({
  input,
  wordsOf,
  onlyRecallAndCitations = false,
}: {
  input: ValueInput;
  wordsOf?: WordsOf;
  onlyRecallAndCitations?: boolean;
}) {
  const report = useMemo(
    () => measureValue(input, onlyRecallAndCitations),
    [input, onlyRecallAndCitations],
  );
  const replaced = useMemo(() => {
    if (input.lines.state !== 'read') return undefined;
    const readable = new Set(input.readable);
    const set = new Set<string>();
    for (const line of input.lines.records) {
      if (
        readable.has(line.loc.vault) &&
        line.superseded_by?.some((by) => readable.has(by.vault))
      ) {
        set.add(placeKey(line.loc));
      }
    }
    return set.size > 0 ? set : undefined;
  }, [input]);
  return (
    <ValueView
      report={report}
      {...(wordsOf ? { wordsOf } : {})}
      {...(replaced ? { replaced } : {})}
    />
  );
}
