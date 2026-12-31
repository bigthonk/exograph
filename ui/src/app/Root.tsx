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
