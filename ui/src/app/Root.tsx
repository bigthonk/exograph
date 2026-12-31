import { useLayoutEffect, useRef } from 'react';
import { useLocation, useNavigate } from 'react-router';

import { Shell } from './Shell';
import { SignIn, Starting, Unreachable } from './SignIn';
import { useSession } from './session-context';

/** The shell when the tab is signed in; otherwise what it needs to be. */
export function Root() {
  const { state, signIn, retry, dropCompose } = useSession();
  const location = useLocation();
  const navigate = useNavigate();
  const lastDropped = useRef(dropCompose ?? 0);
  // An interrupted Inspector composer must not silently reopen a reset dialog from its
  // URL param after sign-out, reload, or signing into another root.
  useLayoutEffect(() => {
    if (dropCompose === undefined || dropCompose === lastDropped.current) return;
    lastDropped.current = dropCompose;
    const next = new URLSearchParams(location.search);
    if (!next.has('compose')) return;
    next.delete('compose');
    const search = next.toString();
    void navigate(
      { pathname: location.pathname, search: search ? `?${search}` : '', hash: location.hash },
      { replace: true, state: location.state as unknown },
    );
  }, [dropCompose, location, navigate]);
  switch (state.status) {
    case 'loading':
      return <Starting />;
    case 'signed-out':
      return (
        <SignIn
          review={state.review}
          hasDraft={state.hasDraft}
          rejected={state.reason === 'rejected'}
          onSignIn={signIn}
        />
      );
    case 'unreachable':
      return <Unreachable error={state.error} onRetry={retry} />;
    case 'ready':
      return <Shell />;
  }
}
