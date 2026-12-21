import { lazy } from 'react';

import type { Feature } from '../app/feature';
import { InboxIcon } from '../components/icons';

export const review: Feature = {
  id: 'review',
  title: 'Review',
  summary: 'Lines without provenance or evidence, and anchors whose code has drifted.',
  path: '/review',
  chord: 'r',
  icon: InboxIcon,
  page: lazy(() => import('./ReviewPage')),
  commands: [
    {
      id: 'review.open',
      title: 'Review',
      group: 'Go to',
      keywords: ['defects', 'drift', 'triage', 'inbox'],
      icon: InboxIcon,
      run: ({ navigate }) => {
        navigate('/review');
      },
    },
  ],
};
