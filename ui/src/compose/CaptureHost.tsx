import {
  Suspense,
  lazy,
  useCallback,
  useEffect,
  useLayoutEffect,
  useState,
  type ComponentType,
} from 'react';

import { useReadySession } from '../app/session-context';
import { draftOwner } from './access';
import { useOverlay } from '../keyboard/useOverlay';
import { onCaptureRequest, type CaptureRequest } from './capture-request';

const QuickCapture = lazy(() => import('./QuickCapture'));
const RecoveredComposer = lazy(() => import('./RecoveredComposer'));

interface CaptureProps {
  Loading?: ComponentType<{ onCancel: () => void }>;
}

/** Where the frame keeps quick capture: nothing until `requestCapture()` asks for it. */
export function CaptureHost(props: CaptureProps) {
  return <CallerCapture key={draftOwner(useReadySession())} {...props} />;
}

function CallerCapture({ Loading }: CaptureProps) {
  const [request, setRequest] = useState<CaptureRequest | null>(null);
  useEffect(
    () =>
      onCaptureRequest((next) => {
        // A capture already open keeps its draft.
        setRequest((open) => open ?? next);
      }),
    [],
  );
  // From the moment it is asked for, not once its code has arrived: what the person types
  // meanwhile must not reach the view's own keys.
  useOverlay(request !== null);
  const recovery = request?.recovery;
  useLayoutEffect(() => recovery?.close, [recovery]);
  const close = useCallback(() => {
    recovery?.close();
    setRequest(null);
  }, [recovery]);
  if (!request) return null;
  return (
    <Suspense fallback={Loading ? <Loading onCancel={close} /> : null}>
      {request.mode === 'composer' ? (
        <RecoveredComposer recovery={request.recovery} onClose={close} />
      ) : (
        <QuickCapture request={request} onClose={close} />
      )}
    </Suspense>
  );
}
