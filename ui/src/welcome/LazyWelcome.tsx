// The welcome page and its sample walkthrough, fetched when one of them is first shown.
// They are for a memory's first minutes and for `?walkthrough=1`, so the Atlas does not
// carry them: its chunk has to stay within 120 KiB as sent (ui/e2e/shell.e2e.ts).

import { useEffect, useState, type ComponentType } from 'react';

import { ApiError } from '../api/client';
import { Button } from '../components/Button';
import { ErrorState, LoadingState } from '../components/states';
import { useOverlay } from '../keyboard/useOverlay';
import { useLeaveWalkthrough } from './useFirstRun';

interface Props {
  onOpenAtlas: () => void;
}
type Page = ComponentType<Props>;
/** Where the page comes from. A test gives one that fails. */
export type LoadWelcome = () => Promise<{ Welcome: Page }>;

const fromChunk: LoadWelcome = () => import('./Welcome');
/** The pages that have arrived: shown at once the next time, with no loading state between. */
const arrived = new WeakMap<LoadWelcome, Page>();

export function LazyWelcome({
  onOpenAtlas,
  load = fromChunk,
}: Props & { load?: LoadWelcome | undefined }) {
  const walkthrough = useLeaveWalkthrough();
  const [attempt, setAttempt] = useState(0);
  // The attempt that failed: a new one is loading again, not failed still.
  const [failed, setFailed] = useState<number | null>(null);
  const [Welcome, setWelcome] = useState<Page | undefined>(() => arrived.get(load));
  useEffect(() => {
    if (Welcome) return;
    let wanted = true;
    load().then(
      (module) => {
        arrived.set(load, module.Welcome);
        if (wanted) setWelcome(() => module.Welcome);
      },
      () => {
        if (wanted) setFailed(attempt);
      },
    );
    return () => {
      wanted = false;
    };
  }, [load, attempt, Welcome]);
  // As the walkthrough itself does once it is here: the keys of the Atlas underneath stay
  // quiet from the moment it is asked for, not once its code has arrived.
  useOverlay(walkthrough.requested && !Welcome);

  if (Welcome) return <Welcome onOpenAtlas={onOpenAtlas} />;
  const what = walkthrough.requested ? 'The sample walkthrough' : 'The welcome page';
  if (failed === attempt) {
    return (
      <div className="mx-auto flex w-full max-w-xl flex-col items-start gap-4 p-4 md:p-6">
        <div className="w-full">
          <ErrorState
            error={new ApiError(0, 'network', `${what} could not be loaded.`)}
            onRetry={() => {
              setAttempt((n) => n + 1);
            }}
          />
        </div>
        {/* The Atlas is here already: its way out does not wait for the page. */}
        {walkthrough.requested ? (
          <Button onClick={walkthrough.leave}>Return to current project</Button>
        ) : (
          <Button onClick={onOpenAtlas}>Open Atlas</Button>
        )}
      </div>
    );
  }
  return (
    <div className="mx-auto w-full max-w-[1120px] p-4 md:p-6">
      <LoadingState
        label={
          walkthrough.requested ? 'Loading the sample walkthrough' : 'Loading the welcome page'
        }
      />
    </div>
  );
}
