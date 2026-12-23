// The quick capture dialog (issue 375): add a memory or correct one in ordinary words.
// It moves between its steps (write, find the wrong line, correct it, saved) inside one
// dialog. Every write is the composer's: CaptureForm runs `useComposer`, and a step left
// without saving ends its write session with nothing written.

import { useCallback, useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router';

import { ApiError } from '../api/client';
import type { AppendResult } from '../api/generated';
import { useApi, useReadySession } from '../app/session-context';
import { Button } from '../components/Button';
import { Dialog } from '../components/Dialog';
import { ServerError } from '../components/RetryLater';
import { LoadingState } from '../components/states';
import { newNoteBlocked } from '../inspector/new-note';
import { useAsOf } from '../inspector/useAsOf';
import type { ComposeRequest } from '../provenance';
import { CaptureForm } from './CaptureForm';
import type { CaptureRequest } from './capture-request';
import { Choice } from './Choice';
import { FindMemory } from './FindMemory';
import { loadComposeRequest, type LinePlace } from './request';
import { SavedMemory } from './SavedMemory';

type Step =
  | { at: 'add'; key: number }
  | { at: 'find' }
  | { at: 'load'; line: LinePlace }
  | { at: 'correct'; request: ComposeRequest }
  | { at: 'saved'; result: AppendResult; from: ComposeRequest; title: string };

function firstStep(request: CaptureRequest): Step {
  if (request.mode === 'add') return { at: 'add', key: 0 };
  return request.line ? { at: 'load', line: request.line } : { at: 'find' };
}

const MODES = [
  ['add', 'Add a memory'],
  ['correct', 'Correct a memory'],
] as const;

export default function QuickCapture({
  request,
  onClose,
}: {
  request: CaptureRequest;
  onClose: () => void;
}) {
  const session = useReadySession();
  const [params] = useSearchParams();
  const { asOf } = useAsOf(params.get('as_of') ?? undefined);
  // Decided once, on opening: only a person, at Now, with a vault to write to.
  const [blocked] = useState(() => newNoteBlocked(session, asOf));
  const [step, setStep] = useState<Step>(() => firstStep(request));
  // The words typed so far go along when the person finds they meant to correct: into
  // the search, and into the correction. Search words alone are never a draft.
  const [words, setWords] = useState('');
  const [query, setQuery] = useState('');
  const first = useRef<HTMLElement>(null);
  // Set by the form once its line was sent: the answer decides, so nothing closes it.
  const sent = useRef(false);
  const onSent = useCallback((on: boolean) => {
    sent.current = on;
  }, []);

  const close = () => {
    if (!sent.current) onClose();
  };
  const choose = (line: LinePlace) => {
    setStep({ at: 'load', line });
  };
  const add = () => {
    setStep((s) => ({ at: 'add', key: s.at === 'add' ? s.key + 1 : 0 }));
  };

  const title =
    step.at === 'saved' ? 'Memory saved' : step.at === 'add' ? 'Add a memory' : 'Correct a memory';

  return (
    <Dialog title={title} onClose={close} width="max-w-[640px]" initialFocus={first}>
      {blocked !== undefined ? (
        <div className="flex flex-col gap-4 px-6 pt-2 pb-6">
          <p className="text-md text-fg-muted">{blocked}</p>
          <div>
            <Button onClick={onClose}>Close</Button>
          </div>
        </div>
      ) : (
        <>
          {step.at === 'add' || step.at === 'find' ? (
            <div className="px-6 pt-3">
              <Choice
                label="What to do"
                name="capture-mode"
                options={MODES}
                value={step.at === 'add' ? 'add' : 'correct'}
                onChange={(mode) => {
                  if (sent.current) return;
                  if (mode === 'add') add();
                  else {
                    if (words.trim() !== '') setQuery(words);
                    setStep({ at: 'find' });
                  }
                }}
              />
            </div>
          ) : null}
          {step.at === 'add' ? (
            <CaptureForm
              key={step.key}
              request={{
                kind: 'new',
                vault: session.vaults.write[0] ?? '',
                note: '',
                title: '',
                checksum: '',
              }}
              words={words}
              onWords={setWords}
              first={first}
              onSent={onSent}
              onSaved={(result, from, noteTitle) => {
                setStep({ at: 'saved', result, from, title: noteTitle });
              }}
              onCancel={close}
            />
          ) : null}
          {step.at === 'find' ? (
            <FindMemory
              query={query}
              onQuery={setQuery}
              first={first}
              onChoose={choose}
              onCancel={close}
            />
          ) : null}
          {step.at === 'load' ? (
            <LoadLine
              line={step.line}
              onLoaded={(loaded) => {
                setStep({ at: 'correct', request: loaded });
              }}
              onCancel={close}
            />
          ) : null}
          {step.at === 'correct' ? (
            <CaptureForm
              key={`${step.request.line?.loc.line_id ?? ''} ${step.request.note}`}
              request={step.request}
              words={words}
              onWords={setWords}
              first={first}
              onSent={onSent}
              onCorrect={choose}
              onSaved={(result, from, noteTitle) => {
                setStep({ at: 'saved', result, from, title: noteTitle });
              }}
              onCancel={close}
            />
          ) : null}
          {step.at === 'saved' ? (
            <SavedMemory
              result={step.result}
              from={step.from}
              title={step.title}
              onClose={onClose}
              onCorrect={(line) => {
                setWords('');
                choose(line);
              }}
              onAdd={() => {
                setWords('');
                add();
              }}
            />
          ) : null}
        </>
      )}
    </Dialog>
  );
}

/** Reads the line to correct, as the inspector would hand it to a composer. */
function LoadLine({
  line,
  onLoaded,
  onCancel,
}: {
  line: LinePlace;
  onLoaded: (request: ComposeRequest) => void;
  onCancel: () => void;
}) {
  const api = useApi();
  const [error, setError] = useState<Error | null>(null);
  const [tries, setTries] = useState(0);
  const loaded = useRef(onLoaded);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    loaded.current = onLoaded;
  });
  useEffect(() => {
    // The control that led here is gone: the keys stay in the dialog.
    box.current?.focus();
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    loadComposeRequest(api, 'replace', line, controller.signal).then(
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
  }, [api, line, tries]);
  return (
    <div
      ref={box}
      tabIndex={-1}
      className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-6 pt-2 pb-6"
    >
      {error ? (
        <ServerError
          error={error}
          onRetry={() => {
            setError(null);
            setTries((n) => n + 1);
          }}
        />
      ) : (
        <LoadingState label="Opening the memory" />
      )}
      <div>
        <Button onClick={onCancel}>Cancel</Button>
      </div>
    </div>
  );
}
