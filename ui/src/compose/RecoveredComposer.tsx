// Restores an interrupted Inspector or Review composer after sign-in, bound to
// the authenticated session that reopened it.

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
import { inspectHref, replacementAction, type ComposeRequest } from '../provenance';
import { TriageDialog } from '../review/TriageDialog';
import { REVIEW_CHANGED } from '../review/data';
import { destinationVisible } from './access';
import type { CaptureRecovery, ComposerDraft, TriageDraft } from './capture-request';
import { formatSavedSources } from './saved-sources';
import { Composer } from './Composer';
import { loadComposeRequest, type LinePlace } from './request';
import { useReopen } from './useReopen';

export default function RecoveredComposer({
  recovery,
  onClose,
}: {
  recovery: CaptureRecovery<ComposerDraft | TriageDraft>;
  onClose: () => void;
}) {
  const { draft } = recovery;
  const context = useSession();
  const guarded = useMemo(() => ({ ...context, api: recovery.api }), [context, recovery.api]);
  return (
    <SessionContext.Provider value={guarded}>
      {draft.kind === 'triage' ? (
        <TriageDialog
          restored={draft}
          item={draft.item}
          kind={draft.action}
          label={replacementAction(draft.item.provenance)}
          onCancel={onClose}
          onDone={(result, title) => {
            onClose();
            context.triageSavedRef?.current?.(draft.item, draft.action, result, title);
            window.dispatchEvent(new Event(REVIEW_CHANGED));
          }}
        />
      ) : (
        <RecoveredInspector draft={draft} onClose={onClose} />
      )}
    </SessionContext.Provider>
  );
}

function RecoveredInspector({ draft, onClose }: { draft: ComposerDraft; onClose: () => void }) {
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

  return loaded ? (
    <Composer
      request={loaded}
      initialDraft={loaded.vault === draft.vault ? draft : { ...draft, sources: undefined }}
      asOf={asOf}
      onDone={done}
      onCancel={cancel}
    />
  ) : draft.line ? (
    <LoadComposerLine draft={draft} line={draft.line} onLoaded={setLoaded} onCancel={cancel} />
  ) : null;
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
