import { Suspense, lazy, useEffect, useState } from 'react';

import { useReadySession } from '../app/session-context';
import { draftOwner } from './access';
import { useOverlay } from '../keyboard/useOverlay';
import { onCaptureRequest, type CaptureRequest } from './capture-request';

const QuickCapture = lazy(() => import('./QuickCapture'));

/** Where the frame keeps quick capture: nothing until `requestCapture()` asks for it. */
export function CaptureHost() {
  return <CallerCapture key={draftOwner(useReadySession())} />;
}

function CallerCapture() {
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
  if (!request) return null;
  return (
    <Suspense fallback={null}>
      <QuickCapture
        request={request}
        onClose={() => {
          setRequest(null);
        }}
      />
    </Suspense>
  );
}
