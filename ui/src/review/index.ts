import { lazy } from 'react';

import type { Feature } from '../app/feature';
import type { Command } from '../command/types';
import { InboxIcon } from '../components/icons';
import { ReviewBadge } from './ReviewBadge';

/** The three queues, offered when what was typed names one of them. */
const QUEUES: readonly Command[] = [
  {
    id: 'review.defects',
    title: 'Review defects',
    group: 'Go to',
    subtitle: 'Lines with no provenance tag or no evidence',
    keywords: ['defect', 'evidence', 'provenance', 'inbox'],
    icon: InboxIcon,
    run: ({ navigate }) => {
      navigate('/review?kind=defect');
    },
  },
  {
    id: 'review.drift',
    title: 'Review drifted anchors',
    group: 'Go to',
    subtitle: 'code:// anchors whose code changed or is gone',
    keywords: ['drift', 'code', 'anchor', 'inbox'],
    icon: InboxIcon,
    run: ({ navigate }) => {
      navigate('/review?kind=drift');
    },
  },
  {
    id: 'review.inferences',
    title: 'Review unreviewed inferences',
    group: 'Go to',
    subtitle: '#inferred and #hunch lines nobody endorsed or superseded',
    keywords: ['inferred', 'hunch', 'endorse', 'inbox'],
    icon: InboxIcon,
    run: ({ navigate }) => {
      navigate('/review?kind=inference');
    },
  },
];

export const review: Feature = {
  id: 'review',
  title: 'Review',
  summary: 'Lines without provenance or evidence, and anchors whose code has drifted.',
  path: '/review',
  chord: 'r',
  icon: InboxIcon,
  page: lazy(() => import('./ReviewPage')),
  badge: ReviewBadge,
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
  commandsFor: (query) => {
    const q = query.trim().toLowerCase();
    if (q.length < 2) return [];
    return QUEUES.filter((c) =>
      [c.title, ...(c.keywords ?? [])].some((word) => word.toLowerCase().includes(q)),
    );
  },
  keys: [
    { keys: ['j'], action: 'Next item' },
    { keys: ['k'], action: 'Previous item' },
    { keys: ['Enter'], action: 'Open the item in the Inspector' },
  ],
};
