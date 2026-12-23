import { lazy } from 'react';

import type { Feature } from '../app/feature';
import { BriefingIcon } from './icon';

/**
 * The briefing, as a view of the app. It is not in `src/app/features.ts` yet: the shell
 * (#387) adds it there, and may make it Home (README.md in this folder).
 */
export const briefing: Feature = {
  id: 'briefing',
  title: 'Briefing',
  summary: 'What changed in a project since your last visit, and what still needs a look.',
  path: '/briefing',
  chord: 'b',
  icon: BriefingIcon,
  page: lazy(() => import('./BriefingPage')),
  commands: [
    {
      id: 'briefing.open',
      title: 'Briefing',
      group: 'Go to',
      subtitle: 'Changes since your last visit, unreviewed inferences, open questions',
      keywords: ['home', 'today', 'daily', 'digest', 'inbox', 'changes', 'pins', 'since'],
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
