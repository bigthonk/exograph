import { lazy } from 'react';

import type { Feature } from '../app/feature';
import { StatusIcon } from '../components/icons';

export const status: Feature = {
  id: 'status',
  title: 'Status',
  summary: 'Who you are here, what you reach, and how current the index is.',
  path: '/status',
  chord: 't',
  icon: StatusIcon,
  page: lazy(() => import('./StatusPage')),
  commands: [
    {
      id: 'status.open',
      title: 'Status',
      group: 'Go to',
      keywords: ['health', 'index', 'vaults', 'identity', 'whoami'],
      icon: StatusIcon,
      run: ({ navigate }) => {
        navigate('/status');
      },
    },
  ],
};
