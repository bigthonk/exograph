// The palette's write actions (design spec 5): New observation and New note, listed
// under Actions after every view's Go to.

import type { Command } from '../command/types';
import { NewNoteIcon, PlusIcon } from '../components/icons';
import { requestNewObservation } from './compose-request';

/** The composer on its own, for any note the person may write (spec 5, 8.4). */
export const NEW_NOTE_HREF = '/inspect?compose=new';

/** NEW_NOTE_HREF from where the person is: a view at a past date stays at that date, so
 * the Inspector says why nothing is written there until they return to Now (spec 8.1). */
export function newNoteHref(search: string): string {
  const asOf = new URLSearchParams(search).get('as_of');
  return asOf ? `${NEW_NOTE_HREF}&as_of=${encodeURIComponent(asOf)}` : NEW_NOTE_HREF;
}

export const COMPOSE_COMMANDS: readonly Command[] = [
  {
    id: 'compose.observation',
    title: 'New observation',
    group: 'Actions',
    keywords: ['write', 'append', 'add', 'line', 'stated'],
    icon: PlusIcon,
    run: ({ navigate, location }) => {
      // On the note shown, as `n` there; elsewhere, in a note the person names.
      if (!requestNewObservation()) navigate(newNoteHref(location.search));
    },
  },
  {
    id: 'compose.note',
    title: 'New note',
    group: 'Actions',
    keywords: ['create', 'write', 'add', 'page'],
    icon: NewNoteIcon,
    run: ({ navigate, location }) => {
      navigate(newNoteHref(location.search));
    },
  },
];
