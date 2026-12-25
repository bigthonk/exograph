// What a note's reversals and predictions rest on: the cards of ../reflections over the note
// as it reads now. It takes the place of the days while it is open.

import { useEffect, useId, useMemo, useRef, useState, type RefObject } from 'react';
import { Link } from 'react-router';

import { useApi, useReadySession } from '../../app/session-context';
import { Button } from '../../components/Button';
import { ServerError } from '../../components/RetryLater';
import { LoadingState } from '../../components/states';
import { LINK, currentDay, inspectHref } from '../../provenance';
import { ReflectionCards, reflect } from '../reflections';
import { about, isEmpty, readEvidence, type Evidence, type EvidenceNote } from './evidence';
import { count } from './words';

type Got = { round: number } & ({ evidence: Evidence } | { error: Error });

export function EvidenceView({
  note,
  day,
  life,
  onRefused,
  onBack,
}: {
  note: EvidenceNote;
  /** The day it was opened from. */
  day: string;
  /** Told of each call that the server refuses, also after the reader has left. */
  onRefused: () => void;
  /**
   * Ends with the days, not with this view: a refusal can be on its way when the reader goes
   * back to them, and a call that is called off would never tell of it.
   */
  life: RefObject<AbortController | null>;
  onBack: () => void;
}) {
  const api = useApi();
  const { caller } = useReadySession();
  const [round, setRound] = useState(0);
  const [got, setGot] = useState<Got | null>(null);
  const heading = useId();
  const top = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    top.current?.focus();
  }, []);
  useEffect(() => {
    const { signal } = life.current ?? new AbortController();
    let here = true;
    readEvidence(api, note, signal, onRefused).then(
      (evidence) => {
        if (here) setGot({ round, evidence });
      },
      (error: unknown) => {
        if (!here || signal.aborted) return;
        setGot({ round, error: error instanceof Error ? error : new Error(String(error)) });
      },
    );
    return () => {
      here = false;
    };
  }, [api, note, round, life, onRefused]);

  const settled = got?.round === round ? got : null;
  const evidence = settled && 'evidence' in settled ? settled.evidence : undefined;
  const cards = useMemo(() => {
    if (!evidence) return undefined;
    const written = evidence.reads.flatMap((read) => (read.lines ?? []).map((l) => l.written));
    const all = reflect({ reads: evidence.reads, today: currentDay(written) });
    return about(all, note.vault, evidence.path);
  }, [evidence, note.vault]);

  return (
    <section aria-labelledby={heading} className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <h2 id={heading} ref={top} tabIndex={-1} className="text-lg font-semibold text-fg">
          Evidence: {note.title}
        </h2>
        <Button className="ml-auto h-8 text-sm" onClick={onBack}>
          Back to the timelapse
        </Button>
      </div>
      <p className="text-md text-fg-muted">
        These are the note’s lines as they read now, not as they stood on {day}. They can hold
        evidence from after that day: each line has its own dates.
      </p>
      {settled && 'error' in settled ? (
        <ServerError
          error={settled.error}
          onRetry={() => {
            setRound((n) => n + 1);
            // The button goes with the answer: the heading takes the focus.
            top.current?.focus();
          }}
        />
      ) : !evidence || !cards ? (
        <LoadingState label="Reading the evidence" />
      ) : (
        <>
          {isEmpty(cards) ? (
            <p className="text-md text-fg">
              No replaced position and no prediction was found in what was read of this note.
              {cards.incomplete.length > 0
                ? ` Not read whole: ${cards.incomplete.join(', ')}.`
                : ''}
            </p>
          ) : (
            <ReflectionCards reflections={cards} viewer={caller.actor} />
          )}
          {evidence.unsure || evidence.skipped + evidence.failed > 0 ? (
            <p className="text-md text-fg-muted">
              {[
                evidence.skipped > 0
                  ? `${count(evidence.skipped, 'more linked note was', 'more linked notes were')} not read.`
                  : '',
                evidence.unsure
                  ? 'More notes may be linked with this one than are known here.'
                  : '',
                evidence.failed > 0
                  ? `${count(evidence.failed, 'linked note', 'linked notes')} could not be read.`
                  : '',
              ]
                .filter(Boolean)
                .join(' ')}{' '}
              A replacement, an objection or an outcome can be missing here.
            </p>
          ) : null}
        </>
      )}
      <p>
        <Link className={LINK} to={inspectHref({ vault: note.vault, note: note.path })}>
          Open the note in the Inspector
        </Link>
      </p>
    </section>
  );
}
