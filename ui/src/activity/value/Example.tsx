// How a page shows the view: it reads the records, and hands them over. This one hands
// over the invented harbour project. It is not part of the app.

import { ActivityValue } from './index';
import { BERTH, HARBOR, PLAN } from './fixture';
import type { PlaceRef } from './types';

const WORDS = new Map([
  [BERTH.line_id, 'Tankers berth at the north quay'],
  [PLAN.line_id, 'The new crane stands clear of the tanker berth'],
]);

function wordsOf(place: PlaceRef): string | undefined {
  return WORDS.get(place.line_id ?? '');
}

export function Example() {
  return <ActivityValue input={HARBOR} wordsOf={wordsOf} />;
}
