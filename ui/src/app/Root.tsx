import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router';

import { Shell } from './Shell';
import { SignIn, Starting, Unreachable } from './SignIn';
import { SessionContext, useSession } from './session-context';

/** The shell when the tab is signed in; otherwise what it needs to be. */
export function Root() {
  const sessionCtx = useSession();
  const { state, signIn, retry, dropCompose } = sessionCtx;
  const location = useLocation();
  const navigate = useNavigate();
  const hasCompose = new URLSearchParams(location.search).has('compose');
  const [handledDrop, setHandledDrop] = useState(dropCompose ?? 0);
  const lastDropped = useRef(dropCompose ?? 0);
  const droppingCompose = dropCompose !== undefined && hasCompose && dropCompose !== handledDrop;
  // An interrupted Inspector composer or pending recovery must not open a competing
  // URL-driven composer dialog from `?compose=`.
  useLayoutEffect(() => {
    if (dropCompose === undefined || dropCompose === lastDropped.current) return;
    lastDropped.current = dropCompose;
    const next = new URLSearchParams(location.search);
    if (!next.has('compose')) return;
    next.delete('compose');
    const search = next.toString();
    // Never write a scrubbed `#token=` fragment back if React Router still cached it.
    let hash = location.hash;
    if (hash) {
      const fragment = new URLSearchParams(hash.startsWith('#') ? hash.slice(1) : hash);
      if (fragment.has('token')) {
        fragment.delete('token');
        const rest = fragment.toString();
        hash = rest ? `#${rest}` : '';
      }
    }
    void navigate(
      { pathname: location.pathname, search: search ? `?${search}` : '', hash },
      { replace: true, state: location.state as unknown },
    );
  }, [dropCompose, location, navigate]);
  if (dropCompose !== undefined && !hasCompose && handledDrop !== dropCompose) {
    setHandledDrop(dropCompose);
  }
  const value = useMemo(
    () => (droppingCompose ? { ...sessionCtx, suppressUrlComposer: true } : sessionCtx),
    [droppingCompose, sessionCtx],
  );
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
      return (
        <SessionContext.Provider value={value}>
          <Shell />
        </SessionContext.Provider>
      );
  }
}
