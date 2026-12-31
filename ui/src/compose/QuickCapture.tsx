// The quick capture dialog (issue 375): add a memory or correct one in ordinary words.
// It moves between its steps (write, find the wrong line, correct it, saved) inside one
// dialog. Every write is the composer's: CaptureForm runs `useComposer`, and a step left
// without saving ends its write session with nothing written.

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router';

import { ApiError } from '../api/client';
import type { AppendResult, Session } from '../api/generated';
import { SessionContext, useApi, useReadySession, useSession } from '../app/session-context';
import { Button } from '../components/Button';
import { Dialog } from '../components/Dialog';
import { ServerError } from '../components/RetryLater';
import { LoadingState } from '../components/states';
import { REASON_NOT_A_PERSON, writeGate } from '../inspector/gate';
import { newNoteBlocked } from '../inspector/new-note';
import { useAsOf } from '../inspector/useAsOf';
import { inspectHref, type ComposeRequest } from '../provenance';
import { destinationVisible } from './access';
import { CaptureForm, type FormHandle } from './CaptureForm';
import type { AddCaptureDraft, CaptureRequest, CorrectCaptureDraft } from './capture-request';
import { formatSavedSources } from './saved-sources';
import { Choice } from './Choice';
import { FindMemory } from './FindMemory';
import { loadComposeRequest, loadCurrentRequest, type LinePlace } from './request';
import { SavedMemory } from './SavedMemory';
import { useReopen } from './useReopen';

type QuickCaptureRequest = Exclude<CaptureRequest, { mode: 'composer' }>;

type Step =
  | { at: 'add'; draft?: AddCaptureDraft | undefined }
  /** `kept`: a memory being added waits behind the search. */
  | { at: 'find'; kept: boolean }
  /** `current`: the line that holds now, when this one was replaced. `kept`: as above. */
  | {
      at: 'load';
      line: LinePlace;
      current: boolean;
      kept: boolean;
      draft?: CorrectCaptureDraft | undefined;
      recovered?: boolean | undefined;
    }
  | {
      at: 'correct';
      request: ComposeRequest;
      draft?: CorrectCaptureDraft | undefined;
      recovered?: boolean | undefined;
    }
  | { at: 'saved'; result: AppendResult; from: ComposeRequest; title: string };

function firstStep(request: QuickCaptureRequest): Step {
  if (request.mode === 'add') return { at: 'add', draft: request.recovery?.draft };
  return request.line
    ? {
        at: 'load',
        line: request.line,
        current: Boolean(request.recovery?.draft.current),
        kept: false,
        draft: request.recovery?.draft,
        recovered: Boolean(request.recovery),
      }
    : { at: 'find', kept: false };
}

/** Why nothing can be captured now: anywhere, or in the vault of the line to correct. */
function blockedNow(session: Session, asOf: string | undefined, vault: string | undefined) {
  if (vault === undefined) return newNoteBlocked(session, asOf);
  const gate = writeGate(session, vault, asOf);
  return gate.open ? undefined : gate.hidden ? REASON_NOT_A_PERSON : gate.reason;
}

const MODES = [
  ['add', 'Add a memory'],
  ['correct', 'Correct a memory'],
] as const;

export default function QuickCapture({
  request,
  onClose,
}: {
  request: QuickCaptureRequest;
  onClose: () => void;
}) {
  const session = useReadySession();
  const [params] = useSearchParams();
  const { asOf } = useAsOf(params.get('as_of') ?? undefined);
  // Only a person, at Now, in a vault they can write to. A capture that opened stays open
  // with its draft when this changes, and its form holds Save back.
  const blocked = blockedNow(
    session,
    asOf,
    request.mode === 'correct' ? request.line?.vault : undefined,
  );
  const recovery = request.recovery;
  const restored = recovery?.draft;
  const context = useSession();
  const guarded = useMemo(
    () => (recovery ? { ...context, api: recovery.api } : context),
    [context, recovery],
  );
  const [shut, setShut] = useState(blocked !== undefined && !restored);
  if (shut && blocked === undefined) setShut(false);
  const [step, setStep] = useState<Step>(() => firstStep(request));
  // The words typed so far go along when the person finds they meant to correct: into
  // the search, and into the correction. Search words alone are never a draft.
  const [words, setWords] = useState(restored?.words ?? '');
  const [carriedCorrection, setCarriedCorrection] = useState<CorrectCaptureDraft | undefined>(() =>
    restored?.kind === 'correct' ? restored : undefined,
  );
  const [query, setQuery] = useState('');
  const { activeCaptureRef } = context;
  // Keep a carried correction draft registered while searching for another line.
  useLayoutEffect(() => {
    if (
      !activeCaptureRef ||
      step.at !== 'find' ||
      step.kept ||
      !carriedCorrection ||
      !session.rootId ||
      !destinationVisible(session, carriedCorrection.vault)
    )
      return;
    const keptDraft: CorrectCaptureDraft = {
      ...carriedCorrection,
      rootId: session.rootId,
      line: undefined,
      current: undefined,
    };
    activeCaptureRef.current = keptDraft;
    return () => {
      if (activeCaptureRef.current === keptDraft) activeCaptureRef.current = null;
    };
  }, [activeCaptureRef, step, carriedCorrection, session]);
  const addField = useRef<HTMLElement>(null);
  const findField = useRef<HTMLElement>(null);
  const correctField = useRef<HTMLElement>(null);
  // The form shown, or kept behind the search: there is one at a time.
  const form = useRef<FormHandle>(null);

  // The last write to the note the page shows: closing opens it again, to show it too.
  const reopen = useReopen(onClose);
  const wrote = useRef<AppendResult>(undefined);
  const finish = () => {
    const last = wrote.current;
    // The page may have moved on since: then it stays where the person took it.
    if (!last || reopen.past || !reopen.shows(last)) onClose();
    else {
      const { vault, note } = last;
      const line = last.written[0]?.line_id;
      reopen.open(inspectHref({ vault, note, line }), { appended: last });
    }
  };

  // Every way out asks the form first: once its line was sent, the answer decides.
  const close = () => {
    if (form.current?.cancel() ?? true) finish();
  };
  const choose = (
    line: LinePlace,
    kept = false,
    carried?: CorrectCaptureDraft,
    recovered = false,
  ) => {
    const sameVault = carried?.vault === line.vault;
    const nextDraft = carried
      ? {
          ...carried,
          vault: line.vault,
          line,
          current: undefined,
          // Sources belong to a vault: never carry citations into another vault.
          ...(sameVault ? {} : { sources: undefined }),
        }
      : undefined;
    setStep({ at: 'load', line, current: false, kept, draft: nextDraft, recovered });
  };
  const saved = (result: AppendResult, from: ComposeRequest, title: string) => {
    if (reopen.shows(result)) wrote.current = result;
    // Add another starts a fresh form. Leave no carried search to run under it.
    if (restored) setQuery('');
    setCarriedCorrection(undefined);
    setStep({ at: 'saved', result, from, title });
  };

  const title =
    step.at === 'saved' ? 'Memory saved' : step.at === 'add' ? 'Add a memory' : 'Correct a memory';

  return (
    <Dialog
      title={title}
      onClose={close}
      width="max-w-[640px]"
      initialFocus={request.mode === 'add' ? addField : findField}
    >
      {shut ? (
        <div className="flex flex-col gap-4 px-6 pt-2 pb-6">
          <p className="text-md text-fg-muted">{blocked}</p>
          <div>
            <Button onClick={onClose}>Close</Button>
          </div>
        </div>
      ) : (
        <SessionContext.Provider value={guarded}>
          {step.at === 'add' || step.at === 'find' ? (
            <div className="px-6 pt-3">
              <Choice
                label="What to do"
                name="capture-mode"
                options={MODES}
                value={step.at === 'add' ? 'add' : 'correct'}
                onChange={(mode) => {
                  if (form.current?.saving()) return;
                  if (mode === 'correct' && words.trim() !== '') setQuery(words);
                  setStep(mode === 'add' ? { at: 'add' } : { at: 'find', kept: true });
                }}
              />
            </div>
          ) : null}
          {step.at === 'add' || ((step.at === 'find' || step.at === 'load') && step.kept) ? (
            // Kept until a line to correct is open, so coming back finds every field as it was.
            <div
              hidden={step.at !== 'add'}
              className={step.at === 'add' ? 'flex min-h-0 flex-1 flex-col' : 'hidden'}
            >
              <CaptureForm
                initialDraft={step.at === 'add' ? step.draft : undefined}
                request={{
                  kind: 'new',
                  vault: session.vaults.write[0] ?? '',
                  note: '',
                  title: '',
                  checksum: '',
                }}
                words={words}
                active={step.at === 'add'}
                onWords={setWords}
                first={addField}
                handle={form}
                asOf={asOf}
                onSaved={saved}
                onCancel={close}
              />
            </div>
          ) : null}
          {step.at === 'find' ? (
            <FindMemory
              query={query}
              onQuery={setQuery}
              first={findField}
              draft={restored && !step.kept ? carriedCorrection : undefined}
              onChoose={(line) => {
                const carried = step.kept ? undefined : carriedCorrection;
                choose(
                  line,
                  step.kept,
                  carried,
                  Boolean(restored) && !step.kept && Boolean(carried),
                );
              }}
              onCancel={close}
            />
          ) : null}
          {step.at === 'load' ? (
            <LoadLine
              line={step.line}
              current={step.current}
              draft={step.draft}
              onLoaded={(loaded) => {
                const resolvedId = loaded.line?.loc.line_id;
                const sameVault = step.draft?.vault === loaded.vault;
                const resolvedDraft =
                  step.draft && resolvedId
                    ? {
                        ...step.draft,
                        vault: loaded.vault,
                        line: { vault: loaded.vault, note: loaded.note, line_id: resolvedId },
                        current: undefined,
                        ...(sameVault ? {} : { sources: undefined }),
                      }
                    : undefined;
                setStep({
                  at: 'correct',
                  request: loaded,
                  draft: resolvedDraft,
                  recovered: step.recovered,
                });
              }}
              onFind={() => {
                if (step.draft) setCarriedCorrection(step.draft);
                setStep({ at: 'find', kept: step.kept });
              }}
              onCancel={close}
            />
          ) : null}
          {step.at === 'correct' ? (
            <CaptureForm
              key={`${step.request.line?.loc.line_id ?? ''} ${step.request.note}`}
              initialDraft={step.draft}
              recovered={Boolean(step.recovered)}
              request={step.request}
              words={words}
              onWords={setWords}
              first={correctField}
              handle={form}
              asOf={asOf}
              onFind={(draft) => {
                setCarriedCorrection(draft);
                setStep({ at: 'find', kept: false });
              }}
              onCorrectCurrent={(line, draft) => {
                setCarriedCorrection(draft);
                setStep({
                  at: 'load',
                  line,
                  current: true,
                  kept: false,
                  draft: draft ? { ...draft, vault: line.vault, line, current: true } : undefined,
                  recovered: Boolean(step.recovered && draft),
                });
              }}
              onSaved={saved}
              onCancel={close}
            />
          ) : null}
          {step.at === 'saved' ? (
            <SavedMemory
              result={step.result}
              from={step.from}
              title={step.title}
              reopen={reopen}
              onClose={onClose}
              onDone={finish}
              onCorrect={(line) => {
                setWords('');
                choose(line);
              }}
              onAdd={() => {
                setWords('');
                setStep({ at: 'add' });
              }}
            />
          ) : null}
        </SessionContext.Provider>
      )}
    </Dialog>
  );
}

/** Reads the line to correct, as the inspector would hand it to a composer. */
function LoadLine({
  line,
  current,
  draft,
  onLoaded,
  onFind,
  onCancel,
}: {
  line: LinePlace;
  current: boolean;
  draft?: CorrectCaptureDraft | undefined;
  onLoaded: (request: ComposeRequest) => void;
  /** Back to the search: the line may be gone for good. */
  onFind: () => void;
  onCancel: () => void;
}) {
  const api = useApi();
  const session = useReadySession();
  const { activeCaptureRef } = useSession();
  const [error, setError] = useState<Error | null>(null);
  const [tries, setTries] = useState(0);
  const loaded = useRef(onLoaded);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    loaded.current = onLoaded;
  });
  useLayoutEffect(() => {
    if (!activeCaptureRef || !draft || !session.rootId || !destinationVisible(session, draft.vault))
      return;
    const keptDraft: CorrectCaptureDraft = { ...draft, line, current: current || undefined };
    activeCaptureRef.current = keptDraft;
    return () => {
      if (activeCaptureRef.current === keptDraft) activeCaptureRef.current = null;
    };
  }, [activeCaptureRef, draft, session, line, current]);
  useEffect(() => {
    // The control that led here is gone: the keys stay in the dialog.
    box.current?.focus();
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    const load = current ? loadCurrentRequest : loadComposeRequest;
    load(api, 'replace', line, controller.signal).then(
      (request) => {
        if (!controller.signal.aborted) loaded.current(request);
      },
      (cause: unknown) => {
        if (controller.signal.aborted) return;
        setError(cause instanceof Error ? cause : new ApiError(0, 'internal', String(cause)));
      },
    );
    return () => {
      controller.abort();
    };
  }, [api, line, current, tries]);
  return (
    <div
      ref={box}
      tabIndex={-1}
      className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-6 pt-2 pb-6"
    >
      {error ? (
        <>
          <ServerError
            error={error}
            onRetry={() => {
              setError(null);
              setTries((n) => n + 1);
            }}
          />
          {draft ? (
            <section
              aria-label="Recovered draft"
              className="flex flex-col gap-2 rounded-lg border border-line bg-surface-2 p-3 text-md"
            >
              <p className="text-sm font-medium text-fg-muted">Your unsaved draft</p>
              {draft.words ? (
                <p className="break-words whitespace-pre-wrap text-fg">{draft.words}</p>
              ) : null}
              {draft.unsourced ? (
                <p className="text-sm text-fg-muted">Where said: {draft.unsourced}</p>
              ) : null}
              {formatSavedSources(draft.sources) ? (
                <p className="text-sm text-fg-muted">
                  Sources: {formatSavedSources(draft.sources)}
                </p>
              ) : null}
            </section>
          ) : null}
        </>
      ) : (
        <LoadingState label="Opening the memory" />
      )}
      <div className="flex gap-2">
        {error ? <Button onClick={onFind}>Find it again</Button> : null}
        <Button onClick={onCancel}>Cancel</Button>
      </div>
    </div>
  );
}
