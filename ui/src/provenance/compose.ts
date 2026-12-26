// What the inspector hands a composer (design spec 8.4). The inspector owns the actions
// (the replacement action, Endorse, New observation), when they are offered, and the
// keys `c`, `s`, `e` and `n`; a composer owns the form. A composer gets one request,
// and says how it ended: `onDone` with the `note_append` answer (at `detailed`), so the
// inspector can show the provisional row and wait for the index, or `onCancel`.

import type { AppendResult, ObsLine } from '../api/generated';
import {
  linkTarget,
  parseLine,
  pointerText,
  replacementAction,
  textParts,
  type ParsedLine,
} from './model';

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

/** Both composers put the replacement pointer after the person's words. */
export function withReplacement(words: string, pointer: string): string {
  return /[.!?…]$/.test(words) ? `${words} Replaces ${pointer}` : `${words}, replacing ${pointer}`;
}

/** Join the words on either side of a pointer, dropping its label and punctuation. */
function joinAroundPointer(before: string, after: string): string {
  let left = before.replace(/\b(?:replacing|replaces) $/i, '').trimEnd();
  let right = after;
  if (left.endsWith('(') && right.startsWith(')')) {
    left = left.slice(0, -1).trimEnd();
    right = right.slice(1);
  }
  left = left.replace(/[,;]$/, '').trimEnd();
  if (!left || /[.!?…]$/.test(left)) right = right.replace(/^[.,;]/, '');
  return (left + right).trimStart();
}

/** Every line pointer in a correction is a replacement (contract 4.4), even when
 * several accumulated on an older line. Keep ordinary note links and anchors. */
export function replacementWords({ body, category }: ParsedLine): string {
  if (category !== 'supersedes' && category !== 'superseded') return body;
  const fragments: string[] = [];
  let words = '';
  for (const part of textParts(body)) {
    const target = part.kind === 'link' ? linkTarget(part.target) : undefined;
    if (!target?.title || !target.lineId) {
      words += part.text;
      continue;
    }
    // A list such as “Replaces [[…]], [[…]] and [[…]]” is one clause.
    if (!fragments.length || !/^[,;]?\s*(?:and\s+)?$/i.test(words)) fragments.push(words);
    words = '';
  }
  fragments.push(words);
  return fragments.reduce(joinAroundPointer).trim();
}

/** Replace starts with the original words (minus earlier replacement pointers
 * when correcting a correction) and a pointer to the selected line.
 * Endorse starts with the pointer alone. New starts empty (spec 8.4). */
export function composeDraft(request: ComposeRequest): string {
  const id = request.line?.loc.line_id;
  if (request.kind === 'new' || !id) return '';
  const pointer = pointerText(request.title, id);
  if (request.kind === 'endorse') return pointer;
  const words = request.raw === undefined ? '' : replacementWords(parseLine(request.raw));
  return words ? withReplacement(words, pointer) : pointer;
}

/** The fixed category of each kind; undefined when the person picks it. */
export function composeCategory(kind: ComposeKind): string | undefined {
  return kind === 'replace' ? 'supersedes' : kind === 'endorse' ? 'endorsed' : undefined;
}
