import { lazy } from 'react';

import type { Feature } from '../app/feature';
import { CompassIcon } from '../components/icons';

export const setup: Feature = {
  id: 'setup',
  title: 'Setup',
  summary: 'Connect one assistant and check what it saved.',
  path: '/setup',
  chord: 'c',
  icon: CompassIcon,
  page: lazy(() => import('./SetupPage')),
  commands: [
    {
      id: 'setup.open',
      title: 'Setup',
      group: 'Go to',
      keywords: ['connect', 'assistant', 'codex', 'claude', 'cursor', 'mcp'],
      icon: CompassIcon,
      run: ({ navigate }) => {
        navigate('/setup');
      },
    },
  ],
};
