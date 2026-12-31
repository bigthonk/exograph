import {
  Suspense,
  lazy,
  useCallback,
  useEffect,
  useLayoutEffect,
  useState,
  type ComponentType,
} from 'react';

import { useReadySession, useSession } from '../app/session-context';
import { draftOwner } from './access';
import { useOverlay } from '../keyboard/useOverlay';
import { onCaptureRequest, type CaptureDraft, type CaptureRequest } from './capture-request';

const QuickCapture = lazy(() => import('./QuickCapture'));
const RecoveredComposer = lazy(() => import('./RecoveredComposer'));

interface CaptureProps {
  Loading?: ComponentType<{ onCancel: () => void }>;
}

/** Where the frame keeps quick capture: nothing until `requestCapture()` asks for it. */
export function CaptureHost(props: CaptureProps) {
  return <CallerCapture key={draftOwner(useReadySession())} {...props} />;
}

/** Keeps an interrupted draft registered while its lazy dialog chunk is still loading. */
function PendingFallback({
  draft,
  Loading,
  onCancel,
}: {
  draft?: CaptureDraft | undefined;
  Loading?: ComponentType<{ onCancel: () => void }> | undefined;
  onCancel: () => void;
}) {
  const { activeCaptureRef } = useSession();
  useLayoutEffect(() => {
    if (!activeCaptureRef || !draft) return;
    activeCaptureRef.current = draft;
    return () => {
      if (activeCaptureRef.current === draft) activeCaptureRef.current = null;
    };
  }, [activeCaptureRef, draft]);
  return Loading ? <Loading onCancel={onCancel} /> : null;
}

function CallerCapture({ Loading }: CaptureProps) {
  const { activeCaptureRef } = useSession();
  const [request, setRequest] = useState<CaptureRequest | null>(null);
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
    setRequest(null);
  }, [activeCaptureRef, recovery]);
  if (!request) return null;
  return (
    <Suspense
      fallback={<PendingFallback draft={recovery?.draft} Loading={Loading} onCancel={close} />}
    >
      {request.mode === 'composer' ? (
        <RecoveredComposer recovery={request.recovery} onClose={close} />
      ) : (
        <QuickCapture request={request} onClose={close} />
      )}
    </Suspense>
  );
}
