// When one agent was sent, cites or acts on a line another agent wrote (#677). README.md
// says what counts, what does not, and what the records cannot tell.
//
//   const input = await loadTransferInput(api, { signal });
//   const { transfers, gaps } = classifyTransfers(input);
//   transfers.map(explainTransfer); gaps.map(explainGap);

export { classifyTransfers } from './classify';
export { explainGap, explainTransfer, LIMITS } from './explain';
export { AccessChanged, LOAD_LIMITS, loadTransferInput, type LoadLimits } from './load';
export {
  inspectReceipt,
  liveSourceChecksum,
  RECEIPT_SCHEMA,
  type ContradictionResult,
  type ContradictoryOutcome,
  type ExpectedRevision,
  type ExpectedSourceChecksum,
  type IndependentCheck,
  type IndependentCheckOutcome,
  type IndependentCheckResult,
  type ReceiptCitation,
  type ReceiptContext,
  type ReceiptDestinationCitation,
  type ReceiptEvaluation,
  type ReceiptInspectionResult,
  type ReceiptProvenance,
  type ReceiptReference,
  type ReceiptVerdict,
  type ReportedAction,
  type ReportedActionStatus,
  type ReviewedReceipt,
  type SelfReportResult,
} from './receipt';
export { ReceiptInspector, type ReceiptInspectorProps } from './ReceiptInspector';
export {
  STRENGTHS,
  type Gap,
  type GapReason,
  type LineRef,
  type NoteRef,
  type RecordedCall,
  type Replaced,
  type Strength,
  type Support,
  type Transfer,
  type TransferInput,
  type TransferKind,
  type TransferOptions,
  type TransferResult,
  type TransferTime,
} from './types';
