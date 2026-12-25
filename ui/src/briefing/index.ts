import { lazy } from 'react';

import type { Feature } from '../app/feature';
import { BriefingIcon } from './icon';

/** The briefing, as a view of the app: beside the Atlas, which stays Home. */
export const briefing: Feature = {
  id: 'briefing',
  title: 'Briefing',
  summary: 'What changed while you were away, and what still needs a look in a project.',
  path: '/briefing',
  chord: 'b',
  icon: BriefingIcon,
  page: lazy(() => import('./BriefingPage')),
  commands: [
    {
      id: 'briefing.open',
      title: 'Briefing',
      group: 'Go to',
      subtitle: 'While you were away, unreviewed inferences, open questions',
      keywords: [
        'home',
        'today',
        'daily',
        'digest',
        'inbox',
        'changes',
        'pins',
        'since',
        'recap',
        'overnight',
        'replay',
      ],
      icon: BriefingIcon,
      run: ({ navigate }) => {
        navigate('/briefing');
      },
    },
  ],
  keys: [
    { keys: ['j'], action: 'Briefing: next item' },
    { keys: ['k'], action: 'Briefing: previous item' },
    { keys: ['Enter'], action: 'Briefing: open the item’s evidence in the Inspector' },
  ],
};
