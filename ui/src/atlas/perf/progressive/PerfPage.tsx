// What the benchmark's own page shows: the progressive prototype, or with
// `?profile=<vault>` the read-only rendering profile. It reads the session itself: the
// page has no shell and no sign-in form, only the token of the link it was opened with.

import { useEffect, useState } from 'react';

import type { ApiClient } from '../../../api/client';
import { Profile } from './Profile.tsx';
import { Prototype } from './Prototype';

/** How often the prototype looks for changes unless `?poll=` says otherwise, in seconds. */
const POLL_SECONDS = 2;

export function PerfPage({ api }: { api: ApiClient }) {
  const params = new URLSearchParams(window.location.search);
  const profile = params.get('profile');
  const poll = Number(params.get('poll') ?? POLL_SECONDS);
  const [session, setSession] = useState<
    { readable: readonly string[] } | { error: string } | null
  >(null);
  useEffect(() => {
    const controller = new AbortController();
    api.session({ signal: controller.signal }).then(
      (answer) => {
        setSession({ readable: answer.vaults.read });
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        setSession({ error: error instanceof Error ? error.message : String(error) });
      },
    );
    return () => {
      controller.abort();
    };
  }, [api]);

  if (profile !== null) return <Profile api={api} vault={profile} />;
  if (session === null) {
    return (
      <p role="status" className="p-4 text-sm text-fg-muted">
        Signing in.
      </p>
    );
  }
  if ('error' in session) {
    return (
      <p role="alert" className="p-4 text-sm text-fg">
        The session could not be read: {session.error} Open the page with the link the benchmark
        prints, which carries the token.
      </p>
    );
  }
  return (
    <Prototype
      api={api}
      readable={session.readable}
      initialVault={params.get('vault')}
      pollSeconds={Number.isFinite(poll) ? poll : POLL_SECONDS}
    />
  );
}
