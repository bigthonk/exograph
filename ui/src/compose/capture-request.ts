// Asks the frame's quick capture to open, from anywhere: the palette, a button, a view
// that shows a wrong line. CaptureHost listens while it is mounted.

import type { ApiClient } from '../api/client';
import type { AppendResult, ReviewItem } from '../api/generated';
import type { ComposeKind } from '../provenance';
import type { Draft } from './draft';
import type { LinePlace } from './request';

export interface SavedDraftSource {
  title: string;
  at: string;
  /** An original is a reminder only. Consent belongs to the live form. */
  original: boolean;
}

interface DraftBase {
  rootId: string;
  owner: string;
  vault: string;
}

/** Only the person's inputs travel across sign-in. Look up the topic and sources anew. */
export interface AddCaptureDraft
  extends DraftBase, Pick<Draft, 'category' | 'evidence' | 'unsourced'> {
  kind: 'add';
  words: string;
  topic: string;
}

/** A quick-capture correction names its line (if chosen) and keeps only the person's inputs. */
export interface CorrectCaptureDraft extends DraftBase, Pick<Draft, 'evidence' | 'unsourced'> {
  kind: 'correct';
  /** Omitted while choosing a replacement line again in FindMemory. */
  line?: LinePlace | undefined;
  /** True while following "Correct the current version" to the latest replacement. */
  current?: boolean | undefined;
  /** Omitted when the person edited only evidence so the target line's own wording loads. */
  words?: string | undefined;
  sources?: readonly SavedDraftSource[] | undefined;
}

/** An Inspector composer keeps the person's inputs and re-reads its note/line anew. */
export interface ComposerDraft
  extends
    DraftBase,
    Pick<
      Draft,
      | 'note'
      | 'title'
      | 'type'
      | 'category'
      | 'text'
      | 'evidence'
      | 'unsourced'
      | 'date'
      | 'effectiveFrom'
      | 'effectiveTo'
    > {
  kind: 'composer';
  compose: ComposeKind;
  /** For replace/endorse: the line acted on, and the note title when captured. */
  line?: LinePlace | undefined;
  noteTitle?: string | undefined;
  sources?: readonly SavedDraftSource[] | undefined;
}

/** Review reopens the same action even when the line is off the first inbox page. */
export interface TriageDraft extends DraftBase {
  kind: 'triage';
  action: 'endorse' | 'replace' | 'dismiss';
  item: Pick<ReviewItem, 'kind' | 'vault' | 'note' | 'line_id' | 'provenance'>;
  noteTitle: string;
  text: string;
  mode: 'source' | 'unsourced' | 'anchor';
  source: string;
  unsourced: string;
  /** Remind the person which original sources to confirm again. */
  picked: string[];
}

export type CaptureDraft = AddCaptureDraft | CorrectCaptureDraft | ComposerDraft | TriageDraft;

export type TriageSaved = (
  item: TriageDraft['item'],
  action: TriageDraft['action'],
  result: AppendResult,
  title: string,
) => void;

export interface CaptureRecovery<D extends CaptureDraft = CaptureDraft> {
  draft: D;
  api: ApiClient;
  close: () => void;
}

export type CaptureRequest =
  | { mode: 'add'; recovery?: CaptureRecovery<AddCaptureDraft> }
  /** `line`: the line to correct; without it, the person searches for one. */
  | { mode: 'correct'; line?: LinePlace; recovery?: CaptureRecovery<CorrectCaptureDraft> }
  | { mode: 'composer'; recovery: CaptureRecovery<ComposerDraft | TriageDraft> };

const listeners = new Set<(request: CaptureRequest) => void>();

/** CaptureHost's listener; returns its removal. */
export function onCaptureRequest(listener: (request: CaptureRequest) => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** Opens quick capture; false when no host is mounted. One already open keeps its draft. */
export function requestCapture(request: CaptureRequest = { mode: 'add' }): boolean {
  for (const listener of [...listeners]) listener(request);
  return listeners.size > 0;
}
