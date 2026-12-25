// The private review of a week or a year in the briefing (../../recap/review), over the
// project the page has read. It asks the server for nothing itself, except for the titles
// of the vault while something is left out, and it makes and saves no picture by itself.

import { useMemo } from 'react';

import { useApi } from '../../app/session-context';
import { LoadingState } from '../../components/states';
import { RecapReview, shareReader } from '../../recap/review';
import type { DiscoveryProps } from '../../recap/morning';
import { needsPlaces } from '../discover/leave-out';
import { isRefused } from '../discover/useAccess';
import { usePlaces } from '../discover/usePlaces';
import type { Loaded } from '../load';
import { useLocalDay, useRediscoveryState, type Exclusions } from '../rediscovery';
import { rulesOf } from '../rediscovery/exclusions';
import { choicesOf } from '../rediscovery/state';
import { scopeKey, scopeName } from '../scope';
import { useChoices } from '../themes';
import { reviewInput } from './input';

export type PrivateReviewProps = Pick<DiscoveryProps, 'session' | 'loaded' | 'error'>;

export default function PrivateReview({ session, loaded, error }: PrivateReviewProps) {
  if (isRefused(error)) {
    return (
      <p role="status" className="text-md text-fg-muted">
        The server refused the project, so nothing of it is reviewed here.
      </p>
    );
  }
  if (!loaded) {
    // The page says why a project could not be read.
    return error ? null : <LoadingState label="Reading the project to review" lines={3} />;
  }
  // Another person or project starts afresh: no period, open source or picture is kept.
  const key = JSON.stringify([session.caller.actor, scopeKey(loaded.scope)]);
  return <Review key={key} session={session} loaded={loaded} error={error} />;
}

function Review({ session, loaded, error }: PrivateReviewProps & { loaded: Loaded }) {
  const api = useApi();
  const { scope } = loaded;
  const { vault, folder } = scope;
  // The same day and the same person's choices as on the discovery cards.
  const today = useLocalDay();
  const { notes, folders } = choicesOf(useRediscoveryState(session.caller.actor).state, vault);
  const { excluded } = useChoices(session.caller.actor, vault).choices;

  const exclusions = useMemo<Exclusions>(
    // A topic counts as its words too, for what knows no topics: the milestones and the
    // public picture. That leaves out more than the cards do, never less.
    () => ({ notes, folders, words: excluded.flat() }),
    [notes, folders, excluded],
  );
  const leftOut = useMemo(
    () => ({ rules: rulesOf(exclusions), topics: excluded.map(([topic]) => topic) }),
    [exclusions, excluded],
  );
  const needed = needsPlaces(leftOut);
  const places = usePlaces(api, loaded, today, needed);
  const input = useMemo(
    () =>
      reviewInput(loaded, {
        leftOut: { ...leftOut, places },
        today,
        fresh: error === undefined,
      }),
    [loaded, leftOut, places, today, error],
  );
  const readShare = useMemo(() => shareReader(api, [{ vault, folder }]), [api, vault, folder]);

  if (needed && !places) {
    // Nothing that was left out is shown while it is not known to be.
    return (
      <p role="status" className="text-md text-fg-muted">
        Checking what you left out…
      </p>
    );
  }
  return (
    <div className="flex flex-col gap-4">
      <p className="text-md text-fg-muted">
        Only you see this. It is made from what the briefing read of {scopeName(scope)}, and is
        saved nowhere.
        {needed
          ? ' What you left out under “Rediscover something older” is left out here, and of a public picture too. A topic you excluded leaves out every line that holds its letters.'
          : ''}
      </p>
      <RecapReview
        session={session}
        today={today}
        timeZone={Intl.DateTimeFormat().resolvedOptions().timeZone}
        {...input}
        exclusions={exclusions}
        readShare={readShare}
      />
    </div>
  );
}
