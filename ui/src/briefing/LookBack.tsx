// The way to the two optional parts of the briefing, under the recap: something older worth
// a look today, and the private review of a week or a year. Neither opens by itself. Which
// one is open is in the address, so that Back from the map or the Inspector finds it open.

import { useId, type ReactNode } from 'react';

import { Button } from '../components/Button';
import type { Part } from './scope';

const PARTS: ReadonlyArray<{ part: Part; action: string }> = [
  { part: 'discover', action: 'Rediscover something older' },
  { part: 'review', action: 'Review a week or a year' },
];

export function LookBack({
  show,
  onShow,
  children,
}: {
  show: Part | null;
  /** A part was asked for, or null to close the one that is open. */
  onShow: (part: Part | null) => void;
  /** The part that is open. */
  children: ReactNode;
}) {
  const id = useId();
  return (
    <section aria-labelledby={`${id}-title`} data-briefing-look-back className="mb-8">
      <h2 id={`${id}-title`} className="text-lg text-fg">
        Look further back
      </h2>
      <div className="mt-3 flex flex-wrap gap-2">
        {PARTS.map(({ part, action }) => (
          <Button
            key={part}
            aria-expanded={show === part}
            aria-controls={`${id}-part`}
            onClick={() => {
              onShow(show === part ? null : part);
            }}
          >
            {action}
          </Button>
        ))}
      </div>
      <div id={`${id}-part`} className={show ? 'mt-4' : undefined}>
        {children}
      </div>
    </section>
  );
}
