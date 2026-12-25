import { useId, useMemo } from 'react';

import { JourneyChoices, JourneyDetails, JourneyHeading } from './JourneyDetails';
import { planRoute } from './route';
import type { Access, JourneyActions, Suggestion } from './types';

/** The journey without a map, a camera or motion: the same words, evidence and choices. */
export function JourneyText({
  suggestion,
  access,
  onInspect,
  onDismiss,
  onReview,
}: JourneyActions & { suggestion: Suggestion; access: Access }) {
  const heading = useId();
  const route = useMemo(() => planRoute(suggestion, access), [suggestion, access]);
  return (
    <section aria-labelledby={heading} className="flex flex-col gap-3">
      <JourneyHeading id={heading} route={route} />
      {route ? (
        <>
          <JourneyDetails suggestion={suggestion} route={route} onInspect={onInspect} />
          <JourneyChoices suggestion={suggestion} onReview={onReview} onDismiss={onDismiss} />
        </>
      ) : null}
    </section>
  );
}
