// The panel as a page mounts it, on the invented Tern ferry: the usage example of
// README.md, type-checked and run by Example.test.tsx. It asks no server.

import { useEffect, useMemo, useState } from 'react';
import { useLocation } from 'react-router';

import { loadProject, type Loaded } from '../../load';
import { DiscoverPanel, forgetDiscoveries } from '../index';
import { PROJECT, TERN, refused, sessionOf, ternClient } from '../testing';

// The app passes `session.caller.actor`. No server signs anybody in under this name, so
// what is tried here, on a made-up day, touches nothing the app keeps in the same browser.
const VIEWER = 'example';

export function Example({
  cutoff,
  quiet = false,
  exclude,
}: {
  cutoff?: string | undefined;
  /** Whether the server refuses the list a connection is looked for in. */
  quiet?: boolean;
  exclude?: string | undefined;
}) {
  const api = useMemo(
    () =>
      ternClient(({ route, args }) => {
        if (route === 'session') return sessionOf(VIEWER);
        return quiet && route === 'graph' && args['as_of'] !== undefined ? refused() : undefined;
      }),
    [quiet],
  );
  // The briefing has these from its `useProject`.
  const [loaded, setLoaded] = useState<Loaded>();
  const [error, setError] = useState<unknown>();
  useEffect(() => {
    void loadProject(api, PROJECT).then(setLoaded, setError);
  }, [api]);
  const [readable, setReadable] = useState(TERN.session.vaults.read);
  const { pathname, search } = useLocation();
  return (
    <main className="mx-auto flex max-w-[760px] flex-col gap-6 p-4">
      <h1 className="text-xl text-fg">Discovery, on invented notes</h1>
      <DiscoverPanel
        api={api}
        viewer={VIEWER}
        readable={readable}
        loaded={loaded}
        error={error}
        cutoff={cutoff}
        exclusions={exclude === undefined ? undefined : { folders: [exclude] }}
      />
      <div className="flex flex-wrap gap-4 text-sm text-fg-muted">
        <button
          type="button"
          className="underline"
          onClick={() => {
            setReadable(readable.length === 0 ? TERN.session.vaults.read : []);
          }}
        >
          {readable.length === 0 ? 'Give the access back' : 'Take the access away'}
        </button>
        <button
          type="button"
          className="underline"
          onClick={() => {
            forgetDiscoveries(VIEWER);
          }}
        >
          Forget what this browser keeps
        </button>
      </div>
      <p className="text-sm break-all text-fg-muted">
        Links lead nowhere here. The last one goes to: {pathname}
        {search}
      </p>
    </main>
  );
}
