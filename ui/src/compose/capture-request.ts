// Asks the frame's quick capture to open, from anywhere: the palette, a button, a view
// that shows a wrong line. CaptureHost listens while it is mounted.

import type { ApiClient } from '../api/client';
import type { ComposeKind } from '../provenance';
import { blankSource, sourceKey, type Draft, type DraftSource } from './draft';
import type { LinePlace } from './request';

export interface SavedDraftSource {
  title: string;
  at: string;
  checked: boolean;
  original: boolean;
}

/** True when the person confirmed an original source or entered a source citation. */
export function hasSourceEdits(sources: readonly DraftSource[]): boolean {
  return sources.some((s) => (s.original ? s.checked : s.title !== '' || s.at !== ''));
}

/** Keeps only the person's source inputs (checked originals and non-empty added rows). */
export function serializeSources(sources: readonly DraftSource[]): SavedDraftSource[] {
  return sources
    .filter((s) => (s.original ? s.checked : s.title !== '' || s.at !== ''))
    .map(({ title, at, checked, original }) => ({ title, at, checked, original }));
}

/**
 * Restores saved added source inputs onto a freshly read line's sources as unconfirmed
 * inputs. Original line sources stay unchecked so the person confirms each one again.
 */
export function restoreSources(
  base: readonly DraftSource[],
  saved?: readonly SavedDraftSource[],
): DraftSource[] {
  if (!saved || saved.length === 0) return [...base];
  const originals = base.filter((s) => s.original);
  const added = saved
    .filter((s) => !s.original && (s.title !== '' || s.at !== ''))
    .map<DraftSource>((s) => ({
      key: sourceKey(),
      title: s.title,
      at: s.at,
      checked: true,
      original: false,
    }));
  const combined = [...originals, ...added];
  return combined.length > 0 ? combined : [blankSource()];
}

/** Plain summary of saved sources for recovery fallback panels. */
export function formatSavedSources(sources?: readonly SavedDraftSource[]): string {
  return (sources ?? [])
    .filter((s) => s.title !== '' || s.at !== '')
    .map((s) => (s.at ? `${s.title || '(untitled)'} (${s.at})` : s.title))
    .join(', ');
}

/** Previously checked original sources that must be confirmed again after recovery. */
export function unconfirmedOriginalSources(sources?: readonly SavedDraftSource[]): string {
  return formatSavedSources((sources ?? []).filter((s) => s.original && s.checked));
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

export type CaptureDraft = AddCaptureDraft | CorrectCaptureDraft | ComposerDraft;

export interface CaptureRecovery<D extends CaptureDraft = CaptureDraft> {
  draft: D;
  api: ApiClient;
  close: () => void;
}

export type CaptureRequest =
  | { mode: 'add'; recovery?: CaptureRecovery<AddCaptureDraft> }
  /** `line`: the line to correct; without it, the person searches for one. */
  | { mode: 'correct'; line?: LinePlace; recovery?: CaptureRecovery<CorrectCaptureDraft> }
  | { mode: 'composer'; recovery: CaptureRecovery<ComposerDraft> };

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
