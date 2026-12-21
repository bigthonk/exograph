import { Shell } from './Shell';
import { SignIn, Starting, Unreachable } from './SignIn';
import { useSession } from './session-context';

/** The shell when the tab is signed in; otherwise what it needs to be. */
export function Root() {
  const { state, signIn, retry } = useSession();
  switch (state.status) {
    case 'loading':
      return <Starting />;
    case 'signed-out':
      return <SignIn rejected={state.reason === 'rejected'} onSignIn={signIn} />;
    case 'unreachable':
      return <Unreachable message={state.message} onRetry={retry} />;
    case 'ready':
      return <Shell />;
  }
}
