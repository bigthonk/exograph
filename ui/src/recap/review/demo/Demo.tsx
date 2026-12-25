// The recap over an invented memory, with a server that lives in the page. The buttons at
// the top change that server behind the view's back, as another person or an agent would.

import { useMemo, useState } from 'react';

import { Button } from '../../../components/Button';
import { RecapReview, shareReader } from '../index';
import { RECAP, SCOPES, VAULT, World } from '../testing';

const EXCLUSIONS = { folders: ['canary-diary'], categories: ['canary-salary'] };

export function Demo() {
  const [world] = useState(() => new World());
  const [session, setSession] = useState(world.session);
  const [said, setSaid] = useState('');
  const read = useMemo(() => shareReader(world.api, SCOPES), [world]);
  return (
    <main className="mx-auto flex max-w-4xl flex-col gap-6 bg-bg p-6 text-fg">
      <h1 className="text-xl font-semibold">Private recap</h1>
      <section aria-label="Behind the scenes" className="flex flex-wrap items-center gap-3 text-sm">
        <p className="text-fg-muted">An invented memory. Change it behind the recap:</p>
        <Button
          onClick={() => {
            world.revoke(VAULT);
            setSaid('The server no longer lets you read team/harbor. The page has not heard yet.');
          }}
        >
          Take away team/harbor
        </Button>
        <Button
          onClick={() => {
            world.write();
            setSaid('Somebody wrote one more note in team/harbor.');
          }}
        >
          Write a note
        </Button>
        <Button
          onClick={() => {
            setSession(world.session);
            setSaid('The page now has the session the server has.');
          }}
        >
          Refresh the session
        </Button>
        <p role="status">{said}</p>
      </section>
      <RecapReview {...RECAP} session={session} exclusions={EXCLUSIONS} readShare={read} />
    </main>
  );
}
