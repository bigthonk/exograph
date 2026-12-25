// What a person asks for: later lines that speak to an open question, the topics that keep
// coming back and the thin places of the evidence, and what may be offered at all. It is
// worked out when it is opened.

import { useMemo } from 'react';

import { Followups, type Followup } from '../followups';
import type { Loaded } from '../load';
import { sameRef } from '../memory';
import { RediscoverySettings } from '../rediscovery';
import { choicesOf, type RediscoveryState } from '../rediscovery/state';
import { ThemesPanel, type Checklist } from '../themes';
import { followupsOf } from './followups';
import { withoutExcluded, withoutLeftOut, type LeftOut } from './leave-out';

export interface MoreProps {
  loaded: Loaded;
  viewer: string;
  readable: readonly string[];
  day: string;
  leftOut: LeftOut;
  state: RediscoveryState;
  checklists?: readonly Checklist[] | undefined;
  onReview: (item: Followup) => void;
  onResume: (item: Followup) => void;
  onDismiss: (item: Followup) => void;
}

export function More({
  loaded,
  viewer,
  readable,
  day,
  leftOut,
  state,
  checklists,
  onReview,
  onResume,
  onDismiss,
}: MoreProps) {
  const { vault } = loaded.scope;
  const allowed = useMemo(() => withoutExcluded(loaded, leftOut.rules), [loaded, leftOut]);
  const project = useMemo(() => withoutLeftOut(loaded, leftOut), [loaded, leftOut]);
  const work = useMemo(() => {
    const { dismissed } = choicesOf(state, vault);
    return followupsOf(loaded, leftOut, day, (ref) => dismissed.some((o) => sameRef(o, ref)));
  }, [loaded, leftOut, day, state, vault]);
  const allDismissed = useMemo(
    () => work.length === 0 && followupsOf(loaded, leftOut, day, () => false).length > 0,
    [work, loaded, leftOut, day],
  );
  return (
    <div className="flex flex-col gap-6">
      {project === loaded ? null : (
        <p className="text-md text-fg-muted">
          What you left out is not counted here, so this is not the whole project.
        </p>
      )}
      {work.length > 0 ? (
        <Followups
          project={project}
          asOf={day}
          work={work}
          onReview={onReview}
          onResume={onResume}
          onDismiss={onDismiss}
        />
      ) : (
        <p className="text-md text-fg-muted">
          {allDismissed
            ? 'You dismissed every follow-up there is. One comes back when another line speaks to its question.'
            : 'No open question that was read here has a later line that names or replaces it.'}
        </p>
      )}
      <ThemesPanel
        loaded={allowed}
        viewer={{ actor: viewer, readable }}
        day={day}
        {...(checklists ? { checklists } : {})}
      />
      <details>
        <summary className="cursor-pointer text-md text-fg">What may be offered</summary>
        <div className="mt-3">
          <RediscoverySettings viewer={viewer} vault={vault} />
        </div>
      </details>
    </div>
  );
}
