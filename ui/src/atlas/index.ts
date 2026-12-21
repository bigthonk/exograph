import { lazy } from 'react';

import type { Feature } from '../app/feature';
import { AtlasIcon } from '../components/icons';

export const atlas: Feature = {
  id: 'atlas',
  title: 'Atlas',
  summary: 'Vaults as islands, notes and the code they cite, and every typed edge between them.',
  path: '/atlas',
  chord: 'a',
  icon: AtlasIcon,
  page: lazy(() => import('./AtlasPage')),
  commands: [
    {
      id: 'atlas.open',
      title: 'Atlas',
      group: 'Go to',
      keywords: ['graph', 'map', 'brain'],
      icon: AtlasIcon,
      run: ({ navigate }) => {
        navigate('/atlas');
      },
    },
  ],
};
