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
};
