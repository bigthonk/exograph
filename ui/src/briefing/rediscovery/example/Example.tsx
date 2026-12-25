// The card as a page mounts it, on the invented Lantern club: the usage example of
// README.md, type-checked and run by Example.test.tsx. It asks no server.

import { useEffect, useMemo, useState } from 'react';
import { useLocation } from 'react-router';

import { loadProject, type Loaded } from '../../load';
import { RediscoveryCard, RediscoverySettings } from '../index';
import { LANTERN, PROJECT, lanternClient } from '../testing';

export function Example() {
  const api = useMemo(() => lanternClient(), []);
  const [loaded, setLoaded] = useState<Loaded>();
  useEffect(() => {
    void loadProject(api, PROJECT).then(setLoaded);
  }, [api]);
  const { caller, vaults } = LANTERN.session;
  const { pathname, search } = useLocation();
  return (
    <main className="mx-auto flex max-w-[760px] flex-col gap-6 p-4">
      <h1 className="text-xl text-fg">The daily memory, on invented notes</h1>
      <RediscoveryCard
        api={api}
        viewer={caller.actor}
        readable={vaults.read}
        loaded={loaded}
        exclusions={{ words: ['stipend'] }}
      />
      <section aria-label="Settings" className="rounded-lg border border-line p-4">
        <RediscoverySettings viewer={caller.actor} vault={PROJECT.vault} />
      </section>
      <p className="text-sm break-all text-fg-muted">
        Links lead nowhere here. The last one goes to: {pathname}
        {search}
      </p>
    </main>
  );
}
