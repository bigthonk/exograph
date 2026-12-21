import { lazy } from 'react';

import type { Feature } from '../app/feature';
import { SearchIcon } from '../components/icons';

export const search: Feature = {
  id: 'search',
  title: 'Search',
  summary: 'Notes, code and history, faceted by provenance, author, vault and date.',
  path: '/search',
  chord: 's',
  icon: SearchIcon,
  page: lazy(() => import('./SearchPage')),
  commands: [
    {
      id: 'search.open',
      title: 'Search',
      group: 'Go to',
      keywords: ['find', 'query'],
      icon: SearchIcon,
      run: ({ navigate }) => {
        navigate('/search');
      },
    },
  ],
  commandsFor: (query) => {
    const q = query.trim();
    if (!q) return [];
    return [
      {
        id: 'search.query',
        title: `Search for “${q}”`,
        group: 'Search',
        subtitle: 'Notes, code and history',
        icon: SearchIcon,
        run: ({ navigate }) => {
          navigate(`/search?${new URLSearchParams({ q }).toString()}`);
        },
      },
    ];
  },
};
