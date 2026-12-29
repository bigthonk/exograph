import { useId, useState } from 'react';
import { inspectLineHref } from '../../provenance/model';
import { composeReview, themes, type Citation, type ReviewInput } from './compose';
import type { Chain } from './history';

export interface PeriodReviewProps extends ReviewInput {
  mode?: 'draft' | 'presentation';
}

function Support({ lines, label, draft }: { lines: Citation[]; label: string; draft: boolean }) {
  const tags = new Set(
    lines.filter((line) => !line.contrary).map((line) => line.provenance ?? 'untagged'),
  );
  return (
    <>
      {(tags.size > 1 || !tags.has('stated')) && (
        <p className="text-sm text-fg-muted">Evidence · {[...tags].join(', ')}</p>
      )}
      {draft && (
        <Sources key={JSON.stringify(lines.map((line) => line.loc))} label={label} lines={lines} />
      )}
    </>
  );
}

function Sources({ label, lines }: { label: string; lines: Citation[] }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <div className="mt-2 text-sm">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen(!open)}
        className="cursor-pointer rounded-sm py-1 font-medium text-accent hover:underline"
      >
        {open ? 'Hide' : 'Inspect'} sources ({lines.length})
        <span className="sr-only"> for {label}</span>
      </button>
      <ul id={id} hidden={!open} role="list" className="mt-2 space-y-3 rounded-md bg-surface-2 p-4">
        {lines.map(({ loc, excerpt, provenance, contrary }, index) => (
          <li key={index}>
            <p className="text-fg-muted">
              {contrary && <strong className="text-warning">Conflicting account · </strong>}
              {loc.vault}/{loc.note}
              {loc.line_id && ' #^' + loc.line_id}
              {loc.lines && ' · lines ' + loc.lines.join('–')} · {provenance ?? 'untagged'}
            </p>
            <blockquote className="mt-1 whitespace-pre-wrap font-mono text-mono">
              {excerpt}
            </blockquote>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Reversal({ steps, sources }: Chain) {
  const title = useId();
  return (
    <section aria-labelledby={title} className="border-t border-line p-5">
      <h3 id={title} className="text-lg font-semibold">
        Reversal and restoration
      </h3>
      <p className="text-sm text-fg-muted">Two replacements returned to the opening wording.</p>
      {sources.some((line) => line.contrary) && (
        <p className="font-medium text-warning">Sources disagree</p>
      )}
      <ol role="list" className="mt-3 space-y-3">
        {steps.map(({ source, words, written, effective, date }, i) => (
          <li key={source.loc.line_id}>
            <a href={inspectLineHref(source.loc)} className="font-semibold text-accent underline">
              {['Opening', 'Reversal', 'Restoration'][i]} · {words}
            </a>
            <p className="text-sm tabular-nums text-fg-muted">
              Written {written}
              {effective && ' · Effective from ' + effective.from}
              {effective?.to && ' until ' + effective.to}
              {date && ' · Observed ' + date}
            </p>
          </li>
        ))}
      </ol>
      <Support draft label="reversal and restoration" lines={sources} />
    </section>
  );
}

/** Presentation removes the source material from the DOM. */
export function PeriodReview({ mode = 'draft', ...input }: PeriodReviewProps) {
  const title = useId();
  const draft = mode === 'draft';
  // Re-resolve all dependencies on every render, including while a disclosure is open.
  const review = composeReview(input);
  const weekly = input.kind === 'week';
  if (!review) return <p role="status">Coverage unavailable for this period.</p>;
  const { window, highlights, metrics, history } = review;
  return (
    <article
      key={JSON.stringify([input.kind, input.timeZone, window.from, window.through])}
      aria-labelledby={title}
      className="mx-auto max-w-3xl rounded-lg border border-line bg-surface text-md text-fg wrap-anywhere"
    >
      <header className="rounded-t-lg border-b border-line bg-accent-soft p-5 text-accent-soft-fg">
        <p className="text-xs font-semibold uppercase tracking-wider">
          {draft ? 'Private draft' : 'Private presentation · Read only'}
        </p>
        <h2 id={title} className="mt-2 text-2xl">
          {weekly ? 'Weekly recap' : 'Annual review · ' + window.period.from.slice(0, 4)}
        </h2>
        <p className="mt-1 tabular-nums">
          {window.period.from} – {window.period.through} · {input.timeZone}
        </p>
      </header>
      {!window.full && (
        <p className="bg-warning-soft px-5 py-3 text-sm text-warning">
          <strong>Partial coverage</strong> · {window.from} – {window.through}. Some changes may be
          missing.
        </p>
      )}
      {highlights.length === 0 && metrics.length === 0 && (
        <p className="p-5 text-fg-muted">No supported highlights for this period.</p>
      )}
      {highlights.length > 0 && (
        <ol role="list" className="divide-y divide-line px-5">
          {highlights.map(({ theme, day, summary, origin, sources }, i) => (
            <li key={JSON.stringify([theme, day, origin, summary])} className="flex gap-4 py-5">
              <span aria-hidden="true" className="shrink-0 font-mono text-lg text-accent">
                0{i + 1}
              </span>
              <div className="min-w-0 grow">
                <h3 className="text-lg font-semibold">{themes[theme]}</h3>
                <p className="mb-2 text-sm tabular-nums text-fg-muted">
                  {origin === 'import' ? 'Imported' : 'New work'} ·{' '}
                  <time dateTime={day}>{day}</time>
                </p>
                {sources.some((line) => line.contrary) && (
                  <p className="font-medium text-warning">Sources disagree</p>
                )}
                <p>{summary}</p>
                <Support draft={draft} label={themes[theme]} lines={sources} />
              </div>
            </li>
          ))}
        </ol>
      )}
      {draft && history.checked && (
        <>
          {[...history.chains].map(([key, chain]) => (
            <Reversal key={key} {...chain} />
          ))}
          {history.incomplete ? (
            <p className="border-t border-line p-5 text-sm text-warning">
              Decision history is incomplete. Some changes may be missing.
            </p>
          ) : (
            history.chains.size === 0 && (
              <p className="border-t border-line p-5 text-sm text-fg-muted">
                No explicit reversal and restoration found in the visible evidence.
              </p>
            )
          )}
        </>
      )}
      {metrics.length > 0 && (
        <section className="border-t border-line p-5">
          <h3 className="text-lg font-semibold">In context</h3>
          <div className="mt-3 grid gap-4 sm:grid-cols-2">
            {metrics.map(({ record, previous }) => (
              <div
                key={JSON.stringify([record.measure, record.origin, record.scope])}
                className="min-w-0 tabular-nums"
              >
                <p className="text-sm text-fg-muted">
                  {record.origin === 'import' ? 'Imports' : 'New work'}
                  {(!record.coverage.complete || !window.full) && ' · Partial coverage'}
                </p>
                <p>
                  <strong className="text-xl">{record.value}</strong> {record.measure}
                </p>
                <Support draft={draft} label={record.measure} lines={record.sources} />
                {previous && (
                  <>
                    <p className="mt-2 text-sm">
                      Previous {weekly ? 'week' : 'year'} · {previous.value} {previous.measure}
                    </p>
                    <Support
                      draft={draft}
                      label={'previous ' + record.measure}
                      lines={previous.sources}
                    />
                  </>
                )}
              </div>
            ))}
          </div>
        </section>
      )}
    </article>
  );
}
