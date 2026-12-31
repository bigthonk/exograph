// Restores an interrupted Inspector composer (Correct/Supersede, Endorse, or New
// observation) after sign-in, bound to the authenticated session that reopened it.

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate, useSearchParams } from 'react-router';

import { ApiError } from '../api/client';
import type { AppendResult } from '../api/generated';
import { SessionContext, useApi, useReadySession, useSession } from '../app/session-context';
import { Button } from '../components/Button';
import { Dialog } from '../components/Dialog';
import { ServerError } from '../components/RetryLater';
import { LoadingState } from '../components/states';
import { useAsOf } from '../inspector/useAsOf';
import { inspectHref, type ComposeRequest } from '../provenance';
import { destinationVisible } from './access';
import type { CaptureRecovery, ComposerDraft } from './capture-request';
import { formatSavedSources } from './saved-sources';
import { Composer } from './Composer';
import { loadComposeRequest, type LinePlace } from './request';
import { useReopen } from './useReopen';

export default function RecoveredComposer({
  recovery,
  onClose,
}: {
  recovery: CaptureRecovery<ComposerDraft>;
  onClose: () => void;
}) {
  const { draft } = recovery;
  const context = useSession();
  const guarded = useMemo(() => ({ ...context, api: recovery.api }), [context, recovery.api]);
  const [loaded, setLoaded] = useState<ComposeRequest | null>(() =>
    draft.compose === 'new'
      ? { kind: 'new', vault: draft.vault, note: draft.note, title: '', checksum: '' }
      : null,
  );
  const reopen = useReopen(onClose);
  const [params] = useSearchParams();
  const { asOf } = useAsOf(params.get('as_of') ?? undefined);
  const { pathname } = useLocation();
  const navigate = useNavigate();

  const missingLine = draft.compose !== 'new' && !draft.line;
  useEffect(() => {
    if (missingLine) onClose();
  }, [missingLine, onClose]);

  if (missingLine) return null;

  const done = (result: AppendResult) => {
    const line = result.written[0]?.line_id;
    if (!reopen.past && reopen.shows(result)) {
      reopen.open(inspectHref({ vault: result.vault, note: result.note, line }), {
        appended: result,
      });
    } else if (!reopen.past && draft.compose === 'new' && pathname.startsWith('/inspect')) {
      void navigate(inspectHref({ vault: result.vault, note: result.note }), {
        replace: true,
        state: { appended: result },
      });
      onClose();
    } else {
      onClose();
    }
  };

  const cancel = () => {
    onClose();
    // Opened after sign-in with its original opener gone: return focus to the
    // view's heading if nothing else took it, matching NewNoteComposer.
    window.setTimeout(() => {
      const focused = document.activeElement;
      if (focused === null || focused === document.body || !focused.isConnected) {
        document.querySelector<HTMLElement>('#main h1, h1[tabindex="-1"]')?.focus();
      }
    }, 0);
  };

  return (
    <SessionContext.Provider value={guarded}>
      {loaded ? (
        <Composer
          request={loaded}
          initialDraft={loaded.vault === draft.vault ? draft : { ...draft, sources: undefined }}
          asOf={asOf}
          onDone={done}
          onCancel={cancel}
        />
      ) : draft.line ? (
        <LoadComposerLine draft={draft} line={draft.line} onLoaded={setLoaded} onCancel={cancel} />
      ) : null}
    </SessionContext.Provider>
  );
}

function LoadComposerLine({
  draft,
  line,
  onLoaded,
  onCancel,
}: {
  draft: ComposerDraft;
  line: LinePlace;
  onLoaded: (request: ComposeRequest) => void;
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
    if (!activeCaptureRef || !session.rootId || !destinationVisible(session, draft.vault)) return;
    activeCaptureRef.current = draft;
    return () => {
      activeCaptureRef.current = null;
    };
  }, [activeCaptureRef, draft, session]);

  useEffect(() => {
    box.current?.focus();
  }, []);

  const kind = draft.compose === 'endorse' ? 'endorse' : 'replace';
  useEffect(() => {
    const controller = new AbortController();
    loadComposeRequest(api, kind, line, controller.signal).then(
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
  }, [api, kind, line, tries]);

  const title =
    kind === 'endorse' ? `Endorse line ${line.line_id}` : `Correct line ${line.line_id}`;

  return (
    <Dialog title={title} onClose={onCancel} width="max-w-[640px]" initialFocus={box}>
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
            <section
              aria-label="Recovered draft"
              className="flex flex-col gap-2 rounded-lg border border-line bg-surface-2 p-3 text-md"
            >
              <p className="text-sm font-medium text-fg-muted">Your unsaved draft</p>
              <p className="font-mono text-mono break-words whitespace-pre-wrap text-fg">
                {draft.text}
              </p>
              {draft.unsourced ? (
                <p className="text-sm text-fg-muted">Where stated: {draft.unsourced}</p>
              ) : null}
              {formatSavedSources(draft.sources) ? (
                <p className="text-sm text-fg-muted">
                  Sources: {formatSavedSources(draft.sources)}
                </p>
              ) : null}
            </section>
          </>
        ) : (
          <LoadingState label="Opening the memory" />
        )}
        <div className="flex gap-2">
          <Button onClick={onCancel}>Cancel</Button>
        </div>
      </div>
    </Dialog>
  );
}
