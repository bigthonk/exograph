// Every view of the UI, in the order the sidebar lists them. Adding a view is one line
// here and a folder of its own (see feature.ts).

import { activity } from '../activity';
import { atlas } from '../atlas';
import { briefing } from '../briefing';
import { inspector } from '../inspector';
import { review } from '../review';
import { search } from '../search';
import { setup } from '../setup';
import { status } from '../status';
import type { Feature } from './feature';

export const FEATURES: readonly Feature[] = [
  atlas,
  briefing,
  search,
  inspector,
  activity,
  review,
  status,
  setup,
];

/** Where `/` goes. */
export const HOME = atlas.path;
