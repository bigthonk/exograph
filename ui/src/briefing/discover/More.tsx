// What a person asks for: later lines that speak to an open question, the topics that keep
// coming back and the thin places of the evidence, and what may be offered at all. It is
// worked out when it is opened.

import { useMemo } from 'react';

import type { ApiClient } from '../../api/client';
import { Followups, type Followup } from '../followups';
import type { Loaded } from '../load';
import { RediscoverySettings } from '../rediscovery';
import { choicesOf, type RediscoveryState } from '../rediscovery/state';
import { ThemesPanel, type Checklist } from '../themes';
import { followupsOf } from './followups';
import { needsPlaces, withoutExcluded, withoutLeftOut, type LeftOut } from './leave-out';
import { usePlaces } from './usePlaces';

export interface MoreProps {
  api: ApiClient;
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
  /** A call was refused. Keep the function between renders. */
  onRefused: () => void;
}

export function More(props: MoreProps) {
  const { api, loaded, day, leftOut, onRefused } = props;
  const needed = needsPlaces(leftOut);
  const places = usePlaces(api, loaded, day, needed, onRefused);
  const known = useMemo(() => ({ ...leftOut, places }), [leftOut, places]);
  if (needed && !places) {
    // Nothing that was left out is shown while it is not known to be.
    return <p className="text-md text-fg-muted">Checking what you left out…</p>;
  }
  return <Parts {...props} leftOut={known} />;
}

function Parts({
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
  const allowed = useMemo(() => withoutExcluded(loaded, leftOut), [loaded, leftOut]);
  const project = useMemo(() => withoutLeftOut(loaded, leftOut), [loaded, leftOut]);
  const work = useMemo(
    () => followupsOf(loaded, leftOut, day, choicesOf(state, vault).dismissed),
    [loaded, leftOut, day, state, vault],
  );
  const allDismissed = useMemo(
    () => work.length === 0 && followupsOf(loaded, leftOut, day, []).length > 0,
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
