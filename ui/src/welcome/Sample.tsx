import { useState } from 'react';

import { Button } from '../components/Button';

// Invented observations only. Closing the dialog discards the entire sample.
// It has no root, client, write session or persistent storage.
export function Sample() {
  const [corrected, setCorrected] = useState(false);
  return (
    <>
      <p>This example lives only in this dialog. Nothing here changes your vaults.</p>
      <article className="space-y-3 rounded-lg border border-line bg-surface-2 p-4">
        <h3 className="text-lg text-fg">When does Larkspur ship?</h3>
        <div aria-live="polite" aria-atomic="true" className="space-y-3">
          {corrected ? (
            <div>
              <p className="text-fg">We ship on Wednesdays so support has two days to follow up.</p>
              <p className="mt-1 text-sm text-prov-stated">Mira · Stated · Release meeting</p>
            </div>
          ) : null}
          <div>
            {corrected ? <p className="text-xs font-semibold uppercase">Superseded</p> : null}
            <p className="text-fg">We ship on Thursdays.</p>
            <p className="mt-1 text-sm text-prov-inferred">
              Assistant · Inferred · Last three releases
            </p>
          </div>
        </div>
      </article>
      <p>
        {corrected
          ? 'Mira’s correction takes precedence. The earlier line stays visible with its evidence.'
          : 'The release meeting moved shipping to Wednesday. Try correcting the assistant’s guess.'}
      </p>
      <div className="flex flex-wrap gap-2">
        <Button
          variant={corrected ? 'secondary' : 'primary'}
          aria-disabled={corrected}
          onClick={() => setCorrected(true)}
        >
          {corrected ? 'Changed to Wednesday' : 'Change to Wednesday'}
        </Button>
        <Button onClick={() => setCorrected(false)}>Reset sample</Button>
      </div>
    </>
  );
}
