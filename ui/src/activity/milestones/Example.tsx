import { HARBOR, NOW, SESSION, TOPICS } from './fixture';
import { Milestones } from './index';

/** The view on invented records: README.md shows the same call with a real session. */
export function Example() {
  return <Milestones session={SESSION} history={HARBOR} topics={TOPICS} now={NOW} />;
}
