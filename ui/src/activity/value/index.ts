// What memory was worth in a window of time, from Activity, the trace and the lines
// behind them. Read-only: the caller reads the records, this measures and shows them.
// README.md has the rules and what to read. No view is registered here (issue 682).

export { ActivityValue, ValueView } from './ValueView';
export { measureValue } from './measure';
export { callsFrom, writesFrom } from './feeds';
export type {
  Baseline,
  Cited,
  Confirmation,
  Counterfactual,
  CrossAgentRecord,
  Gap,
  Item,
  NoteRef,
  PlaceRef,
  Reason,
  Snapshot,
  SourceTrace,
  Span,
  Unread,
  Value,
  ValueInput,
  ValueReport,
} from './types';
export type { WordsOf } from './ValueRecords';
