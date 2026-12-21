// The states that replace the frame (design spec 8.7 and 13.11): sign-in, starting and
// unreachable.

import { useId, useState, type ReactNode } from 'react';

import { Button } from '../components/Button';
import { AlertIcon, LogoMark } from '../components/icons';

function Mark() {
  return (
    <div className="mb-6 flex items-center gap-3">
      <LogoMark size={24} className="text-accent" />
      <span className="text-lg font-semibold text-fg">Exograph</span>
    </div>
  );
}

/** Asks for a token: the tab has none, or the server refused the one it had. */
export function SignIn({
  rejected,
  onSignIn,
}: {
  rejected: boolean;
  onSignIn: (token: string) => void;
}) {
  const [token, setToken] = useState('');
  const id = useId();
  const alertId = useId();
  return (
    <Centered>
      <Mark />
      <h1 className="text-xl text-fg">Sign in to the inspector</h1>
      <p className="mt-2 text-md text-fg-muted">
        Open the link <code className="text-mono text-fg">exograph ui</code> printed, or paste your
        credential token.
      </p>
      {rejected ? (
        <p
          id={alertId}
          role="alert"
          className="mt-4 flex items-start gap-2 rounded-md border border-warning bg-warning-soft p-3 text-md text-fg"
        >
          <AlertIcon className="mt-1 shrink-0 text-warning" size={16} />
          <span>
            That token was not accepted. A link from an earlier run of{' '}
            <code className="text-mono">exograph ui</code> stops working when that run ends.
          </span>
        </p>
      ) : null}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (token.trim()) onSignIn(token.trim());
        }}
        className="mt-6 flex flex-col gap-3"
      >
        <label htmlFor={id} className="text-md font-medium text-fg">
          Token
        </label>
        <input
          id={id}
          type="password"
          autoComplete="off"
          spellCheck={false}
          value={token}
          aria-invalid={rejected || undefined}
          aria-describedby={rejected ? alertId : undefined}
          onChange={(event) => {
            setToken(event.target.value);
          }}
          className="h-9 w-full rounded-md border border-line-control bg-surface px-3 font-mono text-mono text-fg"
        />
        <div className="flex justify-end">
          <Button type="submit" variant="primary" disabled={!token.trim()}>
            Sign in
          </Button>
        </div>
      </form>
    </Centered>
  );
}

export function Unreachable({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <Centered>
      <Mark />
      <h1 className="text-xl text-fg">The server could not be reached</h1>
      <p role="alert" className="mt-2 text-md text-fg-muted">
        {message} Is <code className="text-mono text-fg">exograph ui</code> still running?
      </p>
      <div className="mt-6 flex justify-end">
        <Button variant="primary" onClick={onRetry}>
          Try again
        </Button>
      </div>
    </Centered>
  );
}

export function Starting() {
  return (
    <div role="status" className="grid h-full place-items-center bg-bg">
      <div className="flex items-center gap-3 text-md text-fg-muted">
        <LogoMark size={24} className="text-accent motion-safe:animate-pulse" />
        Opening the inspector
      </div>
    </div>
  );
}

function Centered({ children }: { children: ReactNode }) {
  return (
    <div className="grid min-h-full place-items-center bg-bg p-4">
      <main className="w-full max-w-sm rounded-xl border border-line bg-surface p-8 shadow-md">
        {children}
      </main>
    </div>
  );
}
