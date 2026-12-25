// The card as a page mounts it, on the invented Lantern club: the usage example of
// README.md, type-checked and run by Example.test.tsx. It asks no server.

import { useEffect, useMemo, useState } from 'react';
import { useLocation } from 'react-router';

import { loadProject, type Loaded } from '../../load';
import { RediscoveryCard, RediscoverySettings } from '../index';
import { LANTERN, PROJECT, lanternClient } from '../testing';

// The app passes `session.caller.actor`. No server signs anybody in under this name, so
// what is tried here, on a made-up day, touches nothing the app keeps in the same browser.
const VIEWER = 'example';

export function Example() {
  const api = useMemo(() => lanternClient(), []);
  // The briefing has these from its `useProject`.
  const [loaded, setLoaded] = useState<Loaded>();
  const [error, setError] = useState<unknown>();
  useEffect(() => {
    void loadProject(api, PROJECT).then(setLoaded, setError);
  }, [api]);
  const { vaults } = LANTERN.session;
  const { pathname, search } = useLocation();
  return (
    <main className="mx-auto flex max-w-[760px] flex-col gap-6 p-4">
      <h1 className="text-xl text-fg">The daily memory, on invented notes</h1>
      <RediscoveryCard
        api={api}
        viewer={VIEWER}
        readable={vaults.read}
        loaded={loaded}
        error={error}
        exclusions={{ words: ['stipend'] }}
      />
      <section aria-label="Settings" className="rounded-lg border border-line p-4">
        <RediscoverySettings viewer={VIEWER} vault={PROJECT.vault} />
      </section>
      <p className="text-sm break-all text-fg-muted">
        Links lead nowhere here. The last one goes to: {pathname}
        {search}
      </p>
    </main>
  );
}
