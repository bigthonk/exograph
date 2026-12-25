// How the graph of a scope changed over a range of days (issue 674). README.md has the
// usage, what a frame claims, and what it does not.

export {
  compareFrames,
  type Changes,
  type Doubt,
  type FrameChanges,
  type Unknown,
} from './compare';
export { DEFAULT_FRAMES, DEFAULT_REQUESTS, HistoryReader, type HistoryViewer } from './reader';
export type { HistorySource } from './listing';
export type * from './types';
