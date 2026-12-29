// What memory was worth in a window of time, from Activity, the trace and the lines
// behind them. Read-only: the caller reads the records, this measures and shows them.
// ActivitySnapshot supplies the write log's two measures. README.md has the rules.

export { ActivityValue, ValueView } from './ValueView';
export { measureValue } from './measure';
export { callsFrom, writesFrom } from './feeds';
export type {
  Baseline,
  Cited,
  Confirmation,
  Counterfactual,
  CrossAgentRecord,
  DestinationWriteRef,
  DownstreamBreakdown,
  DownstreamCitation,
  DownstreamGroup,
  Gap,
  Item,
  NoteRef,
  PlaceRef,
  Reason,
  Snapshot,
  SourceTrace,
  Span,
  UnclassifiedReason,
  UnresolvedReason,
  Unread,
  Value,
  ValueInput,
  ValueReport,
} from './types';
export type { WordsOf } from './ValueRecords';
