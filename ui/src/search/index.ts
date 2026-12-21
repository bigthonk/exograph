import { lazy } from 'react';

import type { Feature } from '../app/feature';
import { SearchIcon } from '../components/icons';
import { parseTypedQuery, searchHref } from './grammar';

export const search: Feature = {
  id: 'search',
  title: 'Search',
  summary: 'Notes, code and history, faceted by provenance, author, vault and date.',
  path: '/search',
  chord: 's',
  icon: SearchIcon,
  page: lazy(() => import('./SearchPage')),
  keys: [
    { keys: ['↑', '↓'], action: 'Move the hit cursor' },
    { keys: ['Enter'], action: 'Open the hit in the Inspector' },
  ],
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
    const typed = query.trim();
    if (!typed) return [];
    const parsed = parseTypedQuery(typed);
    const label = parsed.q || typed;
    return [
      {
        id: 'search.query',
        title: `Search for “${label}”`,
        group: 'Search',
        subtitle: 'Notes, code and history',
        icon: SearchIcon,
        run: ({ navigate }) => {
          navigate(searchHref(parsed.q ? parsed : { ...parsed, q: typed }));
        },
      },
    ];
  },
};
