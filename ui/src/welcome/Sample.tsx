import { useId, useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from 'react';

import { Button } from '../components/Button';
import { SAMPLE_PROJECT, buildTextAlternative } from './sample-data';

const STEPS = [
  '1. Choose an action',
  '2. Follow the correction',
  '3. Inspect why the old answer no longer holds',
] as const;

function Heading({
  level,
  className,
  children,
}: {
  level: 2 | 3 | 4;
  className: string;
  children: ReactNode;
}) {
  if (level === 2) return <h2 className={className}>{children}</h2>;
  if (level === 3) return <h3 className={className}>{children}</h3>;
  return <h4 className={className}>{children}</h4>;
}

// Invented observations only. Closing the dialog or leaving the page discards the entire
// sample. It has no root, client, write session, recent-note entry or persistent storage.
export function Sample({
  headingLevel = 3,
  primaryRef,
  onExit,
  exitLabel = 'Return to current project',
}: {
  /** Heading level for the main sample card: 3 inside a dialog (h2), 2 on a page (h1). */
  headingLevel?: 2 | 3;
  /** Optional ref for the first action button (`Change to Wednesday`). */
  primaryRef?: RefObject<HTMLButtonElement | null>;
  /** Optional exit action back to the current project (used when reopened standalone). */
  onExit?: () => void;
  exitLabel?: string;
}) {
  const [corrected, setCorrected] = useState(false);
  const [keptThursday, setKeptThursday] = useState(false);
  const [followed, setFollowed] = useState(false);
  const [inspected, setInspected] = useState(false);
  const [textAlternative, setTextAlternative] = useState(false);
  const subLevel: 3 | 4 = headingLevel === 2 ? 3 : 4;
  const textRegionId = useId();

  const stepIndex = !corrected ? 0 : !followed ? 1 : 2;
  const { oldLine, correctionLine, dependentNote, missingRecordNote } = SAMPLE_PROJECT;
  const localPrimary = useRef<HTMLButtonElement>(null);
  const change = primaryRef ?? localPrimary;
  const action = useRef<HTMLButtonElement>(null);

  // New evidence grows above the buttons. Reveal the next action without
  // moving focus. At high zoom the whole button group may not fit.
  useLayoutEffect(() => {
    if (stepIndex === 0 && !keptThursday) return;
    action.current?.scrollIntoView({ block: 'nearest' });
    // Keeping the guess leaves the next choice above the button just used.
    if (keptThursday) change.current?.scrollIntoView({ block: 'nearest' });
  }, [stepIndex, keptThursday, inspected, change]);

  const applyCorrection = () => {
    setCorrected(true);
    setKeptThursday(false);
  };

  const reset = () => {
    setCorrected(false);
    setKeptThursday(false);
    setFollowed(false);
    setInspected(false);
    setTextAlternative(false);
  };

  const statusAnnouncement = !corrected
    ? keptThursday
      ? 'Kept the Thursday guess. Without a linked correction, Support handoff still plans for Thursday.'
      : ''
    : inspected
      ? 'Walkthrough complete. Inspected why Thursday no longer holds and why a missing record is not a negative result.'
      : followed
        ? 'Followed the correction to Support handoff. Staffing moves to Wednesday through Friday.'
        : 'Recorded Mira’s correction to Wednesday. The Thursday inference stays in history as replaced.';

  const textBlocks = textAlternative
    ? buildTextAlternative({ corrected, keptThursday, followed, inspected })
    : [];

  // Position the sr-only status inside the sample so it doesn't extend the
  // outer dialog's scroll area past its already scrollable body.
  return (
    <div className="relative min-w-0 space-y-4">
      <div className="flex flex-wrap items-center gap-2 rounded-md border border-line bg-surface-2 px-3 py-2 text-sm text-fg">
        <span className="inline-flex items-center rounded-sm bg-accent-soft px-2 py-1 text-xs font-semibold text-accent-soft-fg">
          Local sample project · Disposable
        </span>
        <span className="min-w-0 flex-1 text-fg-muted">
          This example lives only in this walkthrough. Nothing here changes your vaults, history or
          recent items.
        </span>
      </div>

      <ol aria-label="Walkthrough steps" className="grid grid-cols-1 gap-2 text-sm sm:grid-cols-3">
        {STEPS.map((label, index) => {
          const done =
            (index === 0 && corrected) || (index === 1 && followed) || (index === 2 && inspected);
          const current =
            (index === 0 && !corrected) ||
            (index === 1 && corrected && !followed) ||
            (index === 2 && corrected && followed && !inspected);
          return (
            <li
              key={label}
              aria-current={current ? 'step' : undefined}
              className={`min-w-0 rounded-md border px-3 py-2 ${
                done
                  ? 'border-line bg-success-soft text-success'
                  : current
                    ? 'border-accent bg-accent-soft text-accent-soft-fg'
                    : 'border-line bg-surface text-fg-muted'
              }`}
            >
              <span className="block font-medium">{label}</span>
              <span className="text-xs">{done ? 'Done' : current ? 'Current step' : 'Next'}</span>
            </li>
          );
        })}
      </ol>

      {textAlternative ? (
        <section
          id={textRegionId}
          aria-label="Accessible text alternative"
          className="min-w-0 space-y-4 rounded-lg border border-line bg-surface-2 p-4 text-md text-fg"
        >
          <Heading level={headingLevel} className="text-lg text-fg">
            Text alternative · {SAMPLE_PROJECT.question}
          </Heading>
          {textBlocks.map((block) => (
            <div key={block.heading} className="space-y-1">
              <Heading level={subLevel} className="text-sm font-semibold text-fg">
                {block.heading}
              </Heading>
              <ul className="list-disc space-y-1 pl-5 text-sm text-fg-muted">
                {block.items.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </div>
          ))}
        </section>
      ) : (
        <article className="min-w-0 space-y-3 rounded-lg border border-line bg-surface-2 p-4">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <Heading level={headingLevel} className="text-lg text-fg">
              {SAMPLE_PROJECT.question}
            </Heading>
            <span className="font-mono text-mono text-fg-subtle">
              {SAMPLE_PROJECT.decisionPath}
            </span>
          </div>

          <div aria-live="polite" aria-atomic="true" className="space-y-3">
            {corrected ? (
              <div className="rounded-md border border-line bg-surface p-3">
                <p className="text-xs font-semibold text-prov-stated uppercase">Current answer</p>
                <p className="mt-1 text-fg">{correctionLine.text}</p>
                <p className="mt-1 text-sm text-prov-stated">{correctionLine.meta}</p>
              </div>
            ) : null}

            {corrected ? (
              <p className="flex items-center gap-2 text-sm font-medium text-edge-supersedes">
                <span aria-hidden="true">↓</span>
                <span>
                  <code>@{correctionLine.id}</code> supersedes <code>@{oldLine.id}</code>
                </span>
              </p>
            ) : null}

            <div className="rounded-md border border-line bg-surface p-3">
              {corrected ? (
                <p className="text-xs font-semibold text-edge-supersedes uppercase">Superseded</p>
              ) : null}
              <p className={corrected ? 'mt-1 text-fg line-through' : 'text-fg'}>{oldLine.text}</p>
              <p className="mt-1 text-sm text-prov-inferred">{oldLine.meta}</p>
            </div>
          </div>

          {!corrected && keptThursday ? (
            <div className="rounded-md border border-line bg-surface p-3 text-sm">
              <p className="font-medium text-warning">
                You acted on an unverified AI inference without recording a correction.
              </p>
              <p className="mt-1 text-fg-muted">
                {dependentNote.title} ({dependentNote.path}) still plans for Thursday. Choose{' '}
                <strong>Change to Wednesday</strong> to link Mira’s decision instead of silently
                overwriting history.
              </p>
            </div>
          ) : null}

          {corrected ? (
            <section
              aria-label="Sample relationships"
              className="space-y-2 border-t border-line pt-3"
            >
              <Heading level={subLevel} className="text-sm font-semibold text-fg">
                Relationships in this sample
              </Heading>
              <ul className="space-y-2 text-sm">
                <li className="rounded-md border border-line bg-surface p-3 text-fg-muted">
                  <code>@{correctionLine.id}</code>{' '}
                  <span className="font-medium text-edge-citation">cites</span>{' '}
                  <span className="text-fg">{correctionLine.sourceTitle}</span> (
                  <code>{correctionLine.sourcePath}</code>)
                </li>
                <li className="rounded-md border border-line bg-surface p-3 text-fg-muted">
                  <span className="text-fg">{dependentNote.title}</span> (
                  <code>{dependentNote.path}</code>){' '}
                  <span className="font-medium text-edge-relation">{dependentNote.relation}</span>{' '}
                  <code>{SAMPLE_PROJECT.decisionPath}</code>
                  {followed ? (
                    <div className="mt-2 space-y-1 border-t border-line pt-2 text-sm">
                      <p className="text-fg">
                        Updated plan: <strong>{dependentNote.afterGuidance}</strong>
                      </p>
                      <p className="text-fg-subtle">
                        Previous plan from Thursday guess: {dependentNote.beforeGuidance}
                      </p>
                    </div>
                  ) : (
                    <p className="mt-1 text-fg-subtle">
                      Follow the correction to see how this linked note changes.
                    </p>
                  )}
                </li>
              </ul>
            </section>
          ) : null}

          {corrected && inspected ? (
            <section
              aria-label="Why the old answer no longer holds"
              className="space-y-3 border-t border-line pt-3"
            >
              <Heading level={subLevel} className="text-sm font-semibold text-fg">
                Why the old answer no longer holds
              </Heading>
              <dl className="grid grid-cols-1 gap-3 text-sm sm:grid-cols-2">
                <div className="rounded-md border border-line bg-surface p-3">
                  <dt className="font-semibold text-prov-stated">
                    New decision ({correctionLine.date})
                  </dt>
                  <dd className="mt-1 space-y-1 text-fg-muted">
                    <p>
                      Human · Stated · links <code>supersedes</code> to <code>@{oldLine.id}</code>.
                    </p>
                    <p className="text-fg">{correctionLine.sourceExcerpt}</p>
                  </dd>
                </div>
                <div className="rounded-md border border-line bg-surface p-3">
                  <dt className="font-semibold text-prov-inferred">
                    Earlier guess ({oldLine.date})
                  </dt>
                  <dd className="mt-1 space-y-1 text-fg-muted">
                    <p>AI · Inferred from past release dates without human confirmation.</p>
                    <p className="text-fg">{oldLine.sourceExcerpt}</p>
                  </dd>
                </div>
              </dl>
              <div className="rounded-md border border-line bg-surface p-3 text-sm">
                <p className="font-semibold text-fg">{missingRecordNote.heading}</p>
                <p className="mt-1 text-fg-muted">
                  {missingRecordNote.summary} {missingRecordNote.detail}
                </p>
              </div>
            </section>
          ) : null}
        </article>
      )}

      <p className="text-sm text-fg-muted">
        {!corrected
          ? 'The release meeting moved shipping to Wednesday. Try correcting the assistant’s guess, or see what happens if you keep Thursday.'
          : !followed
            ? 'Mira’s correction takes precedence. The earlier line stays visible with its evidence. Next, follow the correction to see which work depends on it.'
            : !inspected
              ? 'Support handoff followed the link to Wednesday. Next, inspect the evidence to see why the Thursday inference no longer holds.'
              : 'Walkthrough complete: the correction, its dependent note and the evidence stay linked in this disposable sample.'}
      </p>

      {/* Keyboard order: Change to Wednesday first, Reset sample immediately second (welcome-1). */}
      <div className="flex flex-wrap gap-2 *:scroll-my-2">
        <Button
          ref={change}
          variant={corrected ? 'secondary' : 'primary'}
          aria-disabled={corrected}
          onClick={applyCorrection}
        >
          {corrected ? 'Changed to Wednesday' : 'Change to Wednesday'}
        </Button>
        <Button onClick={reset}>Reset sample</Button>
        {!corrected ? (
          <Button
            ref={action}
            variant="secondary"
            aria-disabled={keptThursday}
            onClick={() => {
              setKeptThursday(true);
            }}
          >
            {keptThursday ? 'Kept Thursday guess' : 'Keep Thursday guess'}
          </Button>
        ) : (
          <>
            <Button
              ref={followed ? undefined : action}
              variant={!followed ? 'primary' : 'secondary'}
              aria-disabled={followed}
              onClick={() => {
                setFollowed(true);
              }}
            >
              {followed ? 'Correction followed' : 'Follow the correction'}
            </Button>
            <Button
              ref={followed ? action : undefined}
              variant={followed && !inspected ? 'primary' : 'secondary'}
              aria-disabled={!followed || inspected}
              onClick={() => {
                if (!followed) return;
                setInspected(true);
              }}
            >
              {inspected ? 'Evidence inspected' : 'Inspect why Thursday no longer holds'}
            </Button>
          </>
        )}
        <Button
          variant="ghost"
          className={
            textAlternative ? 'border border-accent bg-accent-soft text-accent-soft-fg' : ''
          }
          aria-pressed={textAlternative}
          aria-controls={textAlternative ? textRegionId : undefined}
          onClick={() => {
            setTextAlternative((open) => !open);
          }}
        >
          Text alternative
        </Button>
        {onExit ? (
          <Button variant="secondary" onClick={onExit}>
            {exitLabel}
          </Button>
        ) : null}
      </div>

      <p role="status" className="sr-only" data-walkthrough-step={stepIndex + 1}>
        {statusAnnouncement}
      </p>
    </div>
  );
}
