// The discovery panel (./discover) in its place under the recap. It gets no `cutoff`: the
// briefing is always of today, and the panel follows the reader's day across midnight.

import { useApi } from '../app/session-context';
import type { DiscoveryProps } from '../recap/morning';
import { DiscoverPanel } from './discover';
import { isRefused } from './discover/useAccess';

export default function DailyDiscovery({ session, loaded, error }: DiscoveryProps) {
  const api = useApi();
  // The page says why a project could not be read. That is no quiet day.
  const failed = error !== undefined && (!loaded || isRefused(error));
  return (
    <div className="flex flex-col gap-4">
      {failed ? null : (
        <p className="text-md text-fg-muted">
          At most one older line a day, and only one with a reason to come back. On a day without
          one, none is shown.
        </p>
      )}
      {loaded || failed ? null : (
        <p role="status" className="text-md text-fg-muted">
          Reading the project first…
        </p>
      )}
      <DiscoverPanel
        api={api}
        viewer={session.caller.actor}
        readable={session.vaults.read}
        loaded={loaded}
        error={error}
      />
    </div>
  );
}
