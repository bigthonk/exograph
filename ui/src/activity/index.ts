import { lazy } from 'react';

import type { Feature } from '../app/feature';
import { ActivityIcon } from '../components/icons';

export const activity: Feature = {
  id: 'activity',
  title: 'Activity',
  summary: 'What agents read and wrote, as they did it.',
  path: '/activity',
  icon: ActivityIcon,
  page: lazy(() => import('./ActivityPage')),
  commands: [
    {
      id: 'activity.open',
      title: 'Open Agent Activity',
      group: 'Go to',
      keywords: ['agents', 'live', 'trace', 'events'],
      icon: ActivityIcon,
      run: ({ navigate }) => {
        navigate('/activity');
      },
    },
  ],
};
