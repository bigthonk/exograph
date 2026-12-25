// The discovery panel (./discover) in its place under the recap. It gets no `cutoff`: the
// briefing is always of today, and the panel follows the reader's day across midnight.

import { useApi } from '../app/session-context';
import type { DiscoveryProps } from '../recap/morning';
import { DiscoverPanel } from './discover';

export default function DailyDiscovery({ session, loaded, error }: DiscoveryProps) {
  return (
    <div className="flex flex-col gap-4">
      <p className="text-md text-fg-muted">
        At most one older line a day, and only one with a reason to come back. On a day without one,
        none is shown.
      </p>
      {loaded || error ? null : (
        <p role="status" className="text-md text-fg-muted">
          Reading the project first…
        </p>
      )}
      <DiscoverPanel
        api={useApi()}
        viewer={session.caller.actor}
        readable={session.vaults.read}
        loaded={loaded}
        error={error}
      />
    </div>
  );
}
