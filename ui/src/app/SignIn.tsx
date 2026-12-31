// The states that replace the frame (design spec 8.7 and 13.11): sign-in, starting, and
// no session, because the server was not reached or answered with an error.

import { useId, useState, type ReactNode } from 'react';

import { ApiError } from '../api/client';
import { tokenFromInput } from '../api/token';
import { Button } from '../components/Button';
import { AlertIcon, LogoMark } from '../components/icons';
import { CONFIG_UNREADABLE, ConfigAdvice } from '../components/states';
import type { DraftNotice, ReviewOutcome } from './session-context';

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
  review,
  draft,
  rejected,
  onSignIn,
}: {
  review?: ReviewOutcome | undefined;
  draft?: DraftNotice | undefined;
  rejected: boolean;
  onSignIn: (token: string) => void;
}) {
  const [input, setInput] = useState('');
  const [invalidLink, setInvalidLink] = useState(false);
  const showError = invalidLink || rejected;
  const id = useId();
  const alertId = useId();
  return (
    <Centered>
      <Mark />
      <h1 className="text-xl text-fg">Sign in to the inspector</h1>
      <p className="mt-2 text-md text-fg-muted">
        Each tab has its own sign-in. Paste the whole link{' '}
        <code className="text-mono text-fg">exograph ui</code> printed, or paste your credential
        token.
      </p>
      {draft === 'lost' ? (
        <p role="status" className="mt-4 text-md text-fg">
          Your draft was discarded. Check the note before appending again.
        </p>
      ) : draft === 'pending' ? (
        <p role="status" className="mt-4 text-md text-fg">
          To recover your draft, paste the new link or token here. Sign in as the same person with
          access to the same vault in the same memory root. If the server cannot verify the memory
          root, the draft will be discarded. Reloading this page discards the draft.
        </p>
      ) : null}
      {review ? (
        <p role="status" className="mt-4 text-md text-fg">
          {review === 'saved'
            ? 'Judgment saved. The latest verdict is unavailable.'
            : review === 'refused'
              ? 'Judgment not saved. The service refused this request.'
              : 'We do not know whether this was saved.'}{' '}
          Sign in and check saved judgments before submitting again.
        </p>
      ) : null}
      {showError ? (
        <p
          id={alertId}
          role="alert"
          className="mt-4 flex items-start gap-2 rounded-md border border-warning bg-warning-soft p-3 text-md text-fg"
        >
          <AlertIcon className="mt-1 shrink-0 text-warning" size={16} />
          {invalidLink ? (
            <span>Paste the sign-in link for this server or your credential token.</span>
          ) : (
            <span>
              That token was not accepted. A link from an earlier run of{' '}
              <code className="text-mono">exograph ui</code> stops working when that run ends.
            </span>
          )}
        </p>
      ) : null}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          const token = tokenFromInput(input);
          if (token) onSignIn(token);
          else setInvalidLink(true);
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
          value={input}
          aria-invalid={showError || undefined}
          aria-describedby={showError ? alertId : undefined}
          onChange={(event) => {
            setInput(event.target.value);
            setInvalidLink(false);
          }}
          className="min-h-9 w-full rounded-md border border-line-control bg-surface px-3 py-1 font-mono text-mono text-fg"
        />
        <div className="flex justify-end">
          <Button type="submit" variant="primary" disabled={!input.trim()}>
            Sign in
          </Button>
        </div>
      </form>
    </Centered>
  );
}

/**
 * The server gave no session. Only a call that got no whole answer asks whether the
 * server runs: one that was answered shows its error.
 */
export function Unreachable({ error, onRetry }: { error: Error; onRetry: () => void }) {
  const answered = error instanceof ApiError && error.status > 0;
  const config = answered ? error.configProblem : undefined;
  return (
    <Centered>
      <Mark />
      <h1 className="text-xl text-fg">
        {config !== undefined
          ? CONFIG_UNREADABLE
          : answered
            ? 'The server answered with an error'
            : 'The server could not be reached'}
      </h1>
      <div role="alert" className="mt-2 text-md break-words text-fg-muted">
        <p>
          {config || error.message}
          {answered ? null : (
            <>
              {' '}
              Is <code className="text-mono text-fg">exograph ui</code> still running?
            </>
          )}
        </p>
        {config !== undefined ? (
          <p className="mt-2">
            <ConfigAdvice reason={config} />
          </p>
        ) : null}
      </div>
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
