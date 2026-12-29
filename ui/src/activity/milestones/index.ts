// Milestones and topic depth for one scope (#683). README.md has a usage example, what
// each milestone claims, and what it cannot tell.

export { Milestones, type MilestonesProps } from './Milestones';
export { TopicDepthList } from './TopicDepthList';
export { DISTANT_DAYS, milestonesOf, SIZES } from './compute';
export { folderTopics, topicDepth } from './depth';
export type {
  ConflictStatus,
  Evidence,
  Feed,
  Handoff,
  History,
  Kind,
  LineRef,
  Measure,
  Milestone,
  NoteRecord,
  Options,
  Report,
  Scope,
  Topic,
  TopicDepth,
} from './types';
