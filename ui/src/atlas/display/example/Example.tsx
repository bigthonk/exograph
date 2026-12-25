// How a page mounts the display: a button opens it, and `onExit` takes it away.

import { useState } from 'react';

import { Button } from '../../../components/Button';
import { AmbientDisplay, type DisplaySound, type PrivateSource } from '..';

export function Example({ source, sound }: { source: PrivateSource; sound: DisplaySound }) {
  const [open, setOpen] = useState(false);
  return (
    <main className="flex flex-col items-start gap-4 p-6">
      <h1 className="text-xl">Ambient display example</h1>
      <p className="text-md text-fg-muted">
        Everything here is invented, “your graph” included. No server is asked.
      </p>
      <Button
        variant="primary"
        onClick={() => {
          setOpen(true);
        }}
      >
        Open the display
      </Button>
      {open ? (
        <AmbientDisplay
          privateSource={source}
          sound={sound}
          onExit={() => {
            setOpen(false);
          }}
        />
      ) : null}
    </main>
  );
}
