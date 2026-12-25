// How a page mounts the display: a button opens it, and `onExit` takes it away.

import { useEffect, useState } from 'react';

import { Button } from '../../../components/Button';
import { AmbientDisplay, type DisplaySound, type PrivateSource } from '..';

export function Example({
  sources,
  sound,
}: {
  /** One for each person who can sign in here. */
  sources: readonly PrivateSource[];
  sound: DisplaySound;
}) {
  const [open, setOpen] = useState(false);
  const [viewer, setViewer] = useState(0);
  useEffect(() => {
    // As if somebody else had signed in, in another tab.
    const next = () => {
      setViewer((n) => (n + 1) % sources.length);
    };
    window.addEventListener('example:next-viewer', next);
    return () => {
      window.removeEventListener('example:next-viewer', next);
    };
  }, [sources]);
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
          privateSource={sources[viewer] ?? null}
          sound={sound}
          onExit={() => {
            setOpen(false);
          }}
        />
      ) : null}
    </main>
  );
}
