// What the inspector hands a composer (design spec 8.4). The inspector owns the actions
// (the replacement action, Endorse, New observation), when they are offered, and the
// keys `c`, `s`, `e` and `n`; a composer owns the form. A composer gets one request,
// and says how it ended: `onDone` with the `note_append` answer (at `detailed`), so the
// inspector can show the provisional row and wait for the index, or `onCancel`.

import type { AppendResult, ObsLine } from '../api/generated';
import { lineBody, pointerText, replacementAction } from './model';

/** What the person asked to write. `replace` is Correct or Supersede (one write, two labels). */
export type ComposeKind = 'replace' | 'endorse' | 'new';

export const COMPOSE_KINDS: readonly ComposeKind[] = ['replace', 'endorse', 'new'];

export function isComposeKind(value: string | null): value is ComposeKind {
  return value !== null && (COMPOSE_KINDS as readonly string[]).includes(value);
}

export interface ComposeRequest {
  kind: ComposeKind;
  /** The vault of the note written to: the line's own for replace and endorse. */
  vault: string;
  /** The note's path in that vault. */
  note: string;
  /** The note's title, for `[[<Note Title>#^<line_id>]]`. */
  title: string;
  /** The note's checksum as last read: sent as `expected_checksum`. */
  checksum: string;
  /** For replace and endorse: the line acted on, and its raw text. */
  line?: ObsLine;
  raw?: string | undefined;
}

export interface ComposerProps {
  request: ComposeRequest;
  /** The write succeeded: the `note_append` answer, at `detailed`. */
  onDone: (result: AppendResult) => void;
  /** The person cancelled; the composer has ended its write session. */
  onCancel: () => void;
}

/** The composer's title (wireframes 13.5, 13.14, 13.17). */
export function composeTitle(request: ComposeRequest): string {
  const id = request.line?.loc.line_id;
  if (request.kind === 'new') return 'New observation';
  if (request.kind === 'endorse') return `Endorse line ${id ?? ''}`.trim();
  return `${replacementAction(request.line?.provenance)} line ${id ?? ''}`.trim();
}

/**
 * The draft text a composer starts from (spec 8.4). Replace: the original line's words
 * (category, `@effective`, tag, stamp, citations, unsourced marker and date removed;
 * anchors and wiki links kept), then the pointer at it. Endorse: the pointer alone, for
 * the person to write around. New: empty.
 */
export function composeDraft(request: ComposeRequest): string {
  const id = request.line?.loc.line_id;
  if (request.kind === 'new' || !id) return '';
  const pointer = pointerText(request.title, id);
  if (request.kind === 'endorse') return pointer;
  const body = request.raw === undefined ? '' : lineBody(request.raw);
  return body ? `${body}, replacing ${pointer}` : pointer;
}

/** The fixed category of each kind; undefined when the person picks it. */
export function composeCategory(kind: ComposeKind): string | undefined {
  return kind === 'replace' ? 'supersedes' : kind === 'endorse' ? 'endorsed' : undefined;
}
