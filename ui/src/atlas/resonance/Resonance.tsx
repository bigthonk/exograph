// The mark and its words as one button that opens the explanation.

import { useId, useState } from 'react';

import type { Resonance as Classified } from './classify';
import { ResonanceExplanation } from './ResonanceExplanation';
import { ResonanceMark } from './ResonanceMark';
import { useArrival } from './useArrival';
import { announcement, headline } from './words';

export function Resonance({
  resonance,
  before,
  defaultOpen = false,
}: {
  resonance: Classified;
  /** What was known before the news this view opens for (`useArrival`). */
  before?: Classified | undefined;
  defaultOpen?: boolean;
}) {
  const [open, setOpen] = useState(defaultOpen);
  const id = useId();
  const arrival = useArrival(resonance, before);
  const text = headline(resonance);
  return (
    <div className="flex flex-col gap-3">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        className="inline-flex min-h-9 w-fit items-center gap-2 rounded-md px-2 text-left text-md text-fg hover:bg-surface-2"
        onClick={() => {
          setOpen(!open);
        }}
      >
        <ResonanceMark resonance={resonance} arrival={arrival} decorative />
        {text}
      </button>
      {/* Always in the page, so that what comes into it is announced. */}
      <p role="status" className="sr-only">
        {announcement(arrival.origins)}
      </p>
      {open ? <ResonanceExplanation id={id} resonance={resonance} /> : null}
    </div>
  );
}
