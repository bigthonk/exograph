import { forgetRediscovery } from '../rediscovery/state';
import { forgetChoices } from '../themes/choices';

/** Removes all that the parts of the panel keep in the browser for an identity. */
export function forgetDiscoveries(viewer: string): void {
  forgetRediscovery(viewer);
  forgetChoices(viewer);
}
