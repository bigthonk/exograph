// A short silent movie of a graph growing, made in the browser from frames that are already
// safe to share (#693). README.md says what it takes, what it gives and what it cannot know.

export { drawMovie } from './draw';
export { exportMovie } from './export';
export { describePlan, LIMITS, planMovie, type MoviePlan } from './plan';
export {
  MovieError,
  type MovieCaption,
  type MovieEdge,
  type MovieErrorCode,
  type MovieFrame,
  type MovieInput,
  type MovieLook,
  type MovieNode,
  type MovieOptions,
  type MovieResult,
  type StillReason,
} from './types';
