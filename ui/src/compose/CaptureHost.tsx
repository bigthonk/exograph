import { useCallback, useEffect, useLayoutEffect, useState, type ComponentType } from 'react';

import { useReadySession, useSession } from '../app/session-context';
import { Button } from '../components/Button';
import { Dialog } from '../components/Dialog';
import { draftOwner } from './access';
import { useOverlay } from '../keyboard/useOverlay';
import { onCaptureRequest, type CaptureDraft, type CaptureRequest } from './capture-request';

type QuickCaptureComponent = ComponentType<{
  request: Exclude<CaptureRequest, { mode: 'composer' }>;
  onClose: () => void;
}>;
type RecoveredComposerComponent = ComponentType<{
  recovery: Extract<CaptureRequest, { mode: 'composer' }>['recovery'];
  onClose: () => void;
}>;

let cachedQuickCapture: QuickCaptureComponent | null = null;
let cachedRecoveredComposer: RecoveredComposerComponent | null = null;

function LoadedQuickCapture(props: {
  request: Exclude<CaptureRequest, { mode: 'composer' }>;
  onClose: () => void;
}) {
  const Component = cachedQuickCapture;
  return Component ? <Component {...props} /> : null;
}

function LoadedRecoveredComposer(props: {
  recovery: Extract<CaptureRequest, { mode: 'composer' }>['recovery'];
  onClose: () => void;
}) {
  const Component = cachedRecoveredComposer;
  return Component ? <Component {...props} /> : null;
}

interface CaptureProps {
  Loading?: ComponentType<{ onCancel: () => void }>;
}

/** Where the frame keeps quick capture: nothing until `requestCapture()` asks for it. */
export function CaptureHost(props: CaptureProps) {
  return <CallerCapture key={draftOwner(useReadySession())} {...props} />;
}

/** Keeps an interrupted draft registered while its lazy dialog chunk is loading or retrying. */
function KeepDraft({ draft }: { draft?: CaptureDraft | undefined }) {
  const { activeCaptureRef } = useSession();
  useLayoutEffect(() => {
    if (!activeCaptureRef || !draft) return;
    activeCaptureRef.current = draft;
    return () => {
      if (activeCaptureRef.current === draft) activeCaptureRef.current = null;
    };
  }, [activeCaptureRef, draft]);
  return null;
}

function CallerCapture({ Loading }: CaptureProps) {
  const { activeCaptureRef } = useSession();
  const [request, setRequest] = useState<CaptureRequest | null>(null);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [, setLoadedCount] = useState(0);
  const [failedAttempt, setFailedAttempt] = useState<number | null>(null);

  useEffect(
    () =>
      onCaptureRequest((next) => {
        // A capture already open keeps its draft.
        setRequest((open) => {
          if (open) return open;
          if (next.recovery && activeCaptureRef) {
            activeCaptureRef.current = next.recovery.draft;
          }
          return next;
        });
      }),
    [activeCaptureRef],
  );

  const kind = request ? (request.mode === 'composer' ? 'composer' : 'quick') : null;
  const cached =
    kind === 'composer'
      ? cachedRecoveredComposer !== null
      : kind === 'quick'
        ? cachedQuickCapture !== null
        : false;

  useEffect(() => {
    if (!kind || cached) return;
    let active = true;
    const load =
      kind === 'composer'
        ? import('./RecoveredComposer').then((mod) => {
            cachedRecoveredComposer = mod.default;
          })
        : import('./QuickCapture').then((mod) => {
            cachedQuickCapture = mod.default;
          });
    load.then(
      () => {
        if (active) {
          setFailedAttempt(null);
          setLoadedCount((n) => n + 1);
        }
      },
      () => {
        if (active) setFailedAttempt(loadAttempt);
      },
    );
    return () => {
      active = false;
    };
  }, [kind, cached, loadAttempt]);

  // From the moment it is asked for, not once its code has arrived: what the person types
  // meanwhile must not reach the view's own keys.
  useOverlay(request !== null);
  const recovery = request?.recovery;
  useLayoutEffect(() => recovery?.close, [recovery]);
  const close = useCallback(() => {
    if (activeCaptureRef && recovery && activeCaptureRef.current === recovery.draft) {
      activeCaptureRef.current = null;
    }
    recovery?.close();
    setFailedAttempt(null);
    setRequest(null);
  }, [activeCaptureRef, recovery]);

  if (!request) return null;

  if (!cached) {
    if (failedAttempt === loadAttempt) {
      return (
        <>
          <KeepDraft draft={recovery?.draft} />
          <Dialog title="Could not open the form" onClose={close} width="max-w-[640px]">
            <div className="flex flex-col gap-4 px-6 pt-2 pb-6">
              <p role="alert" className="text-md text-fg">
                {recovery?.draft
                  ? 'The form could not be loaded. Your draft is kept: try again once the server is back.'
                  : 'The form could not be loaded. Try again once the server is back.'}
              </p>
              <div className="flex gap-2">
                <Button
                  variant="primary"
                  onClick={() => {
                    setLoadAttempt((n) => n + 1);
                  }}
                >
                  Try again
                </Button>
                <Button onClick={close}>Cancel</Button>
              </div>
            </div>
          </Dialog>
        </>
      );
    }
    return (
      <>
        <KeepDraft draft={recovery?.draft} />
        {Loading ? <Loading onCancel={close} /> : null}
      </>
    );
  }

  return request.mode === 'composer' ? (
    <LoadedRecoveredComposer recovery={request.recovery} onClose={close} />
  ) : (
    <LoadedQuickCapture request={request} onClose={close} />
  );
}
