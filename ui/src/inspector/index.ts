import { lazy } from 'react';

import type { Feature } from '../app/feature';
import { InspectorIcon } from '../components/icons';

export const inspector: Feature = {
  id: 'inspector',
  title: 'Inspector',
  summary:
    'One note, line by line: who wrote each line, for whom, on what evidence, and what replaced it.',
  path: '/inspect',
  chord: 'i',
  icon: InspectorIcon,
  // With no note named (a code anchor, a new note, nothing yet) it shows no selection.
  selects: (params) => params.has('note'),
  page: lazy(() => import('./InspectorPage')),
  commands: [
    {
      id: 'inspector.open',
      title: 'Inspector',
      group: 'Go to',
      keywords: ['note', 'provenance', 'lineage'],
      icon: InspectorIcon,
      run: ({ navigate }) => {
        navigate('/inspect');
      },
    },
  ],
  // Design spec 6: the inspector's own keys.
  keys: [
    { keys: ['j', 'k'], action: 'Inspector: next or previous line' },
    { keys: ['c'], action: 'Inspector: correct or supersede the selected line' },
    { keys: ['s'], action: 'Inspector: correct or supersede the selected line' },
    { keys: ['e'], action: 'Inspector: endorse the selected line' },
    { keys: ['n'], action: 'Inspector: new observation on this note' },
  ],
};
