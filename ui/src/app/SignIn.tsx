import { useId, useState } from 'react';

import { Button } from '../components/Button';
import { AlertIcon, LockIcon, LogoMark } from '../components/icons';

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
  return (
    <Centered>
      <div className="mb-6 flex items-center gap-2.5">
        <LogoMark size={26} className="text-accent" />
        <span className="text-lg font-semibold tracking-tight">Exograph</span>
      </div>
      <h1 className="text-xl font-semibold tracking-tight">Sign in to the inspector</h1>
      <p className="mt-2 text-sm leading-relaxed text-fg-muted">
        On your own machine, open the link <code className="text-fg">exograph ui</code> printed: it
        signs this tab in. On a shared server, paste the token of your own credential.
      </p>
      {rejected ? (
        <p
          role="alert"
          className="mt-4 flex items-start gap-2 rounded-lg border border-warning/30 bg-warning-soft p-3 text-sm text-fg"
        >
          <AlertIcon className="mt-0.5 shrink-0 text-warning" size={16} />
          That link or token is not valid any more. A link from an earlier run of{' '}
          <code>exograph ui</code> stops working when it stops.
        </p>
      ) : null}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (token.trim()) onSignIn(token.trim());
        }}
        className="mt-6 space-y-3"
      >
        <label htmlFor={id} className="block text-sm font-medium text-fg">
          Token
        </label>
        <div className="relative">
          <LockIcon
            size={16}
            className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-fg-subtle"
          />
          <input
            id={id}
            type="password"
            autoComplete="off"
            spellCheck={false}
            value={token}
            onChange={(event) => {
              setToken(event.target.value);
            }}
            placeholder="exg_… or exgui_…"
            className="h-10 w-full rounded-lg border border-line bg-surface pr-3 pl-9 font-mono text-sm text-fg shadow-sm outline-none placeholder:text-fg-subtle focus:border-focus focus:ring-2 focus:ring-focus/25"
          />
        </div>
        <Button type="submit" variant="primary" className="w-full" disabled={!token.trim()}>
          Sign in
        </Button>
      </form>
      <p className="mt-5 text-xs leading-relaxed text-fg-subtle">
        The token stays in this tab only, and is sent to this server only.
      </p>
    </Centered>
  );
}

export function Unreachable({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <Centered>
      <div className="mb-4 grid size-11 place-items-center rounded-xl bg-danger-soft text-danger">
        <AlertIcon />
      </div>
      <h1 className="text-xl font-semibold tracking-tight">The server is not answering</h1>
      <p className="mt-2 text-sm leading-relaxed text-fg-muted">
        Is <code className="text-fg">exograph ui</code> still running? {message}
      </p>
      <Button variant="primary" className="mt-6" onClick={onRetry}>
        Try again
      </Button>
    </Centered>
  );
}

export function Starting() {
  return (
    <div role="status" aria-live="polite" className="grid h-full place-items-center">
      <div className="flex items-center gap-3 text-sm text-fg-muted">
        <LogoMark size={22} className="animate-pulse text-accent" />
        Connecting…
      </div>
    </div>
  );
}

function Centered({ children }: { children: React.ReactNode }) {
  return (
    <div className="grid min-h-full place-items-center bg-bg px-4 py-12">
      <main className="w-full max-w-sm rounded-2xl border border-line bg-surface p-8 shadow-md">
        {children}
      </main>
    </div>
  );
}
