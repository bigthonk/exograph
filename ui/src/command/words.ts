// The words of the palette's note hits (design spec section 5).

import type { Hit } from '../api/generated';
import { describeAnchor, lineBody, textParts } from '../provenance/model';

export interface HitWords {
  /** What the hit says, in plain words. Empty for a hit on the note itself, which has no text. */
  words: string;
  /** Whether the row must be shown whole: its words start like those of another hit, or it has
   * only a title, which may do so too. */
  whole: boolean;
}

/** Hits that differ sooner do so by the second line of a row, however their words wrap, as long
 * as a line has room for this many characters: of the widest ones too, on a phone with its text
 * enlarged. */
const ALIKE = 10;

/**
 * The words of each hit, so that rows whose words differ do not look the same: a line
 * without its category, provenance, stamp and citations, other text of a note as written. A
 * `code://` anchor goes by its file and symbol or lines, unless another hit then reads alike.
 */
export function hitWords(hits: readonly Hit[]): HitWords[] {
  const full = hits.map(plainWords);
  const short = full.map(shortAnchors);
  const all = short.map((words, i) =>
    short.some((other, j) => other === words && full[j] !== full[i]) ? (full[i] ?? '') : words,
  );
  return all.map((words) => ({
    words,
    whole: !words || all.some((other) => startAlike(words, other)),
  }));
}

function plainWords(hit: Hit): string {
  const raw = hit.text?.[0] ?? '';
  // Read as written: two spaces keep `(by:alice  2026)` from being a stamp.
  return asDrawn((hit.line && lineBody(raw)) || raw);
}

/** With its white space as a page draws it, so that texts that look the same are the same. */
function asDrawn(text: string): string {
  return text.replace(/\s+/g, ' ').trim();
}

function shortAnchors(text: string): string {
  const parts = textParts(text).map((part) => {
    const at = part.kind === 'anchor' ? describeAnchor(part.text) : undefined;
    if (!at) return part.text;
    const file = at.place.split('/').pop() ?? at.place;
    return at.fragment ? `${file}#${at.fragment}` : file;
  });
  return asDrawn(parts.join(''));
}

/** Whether two different texts have their first `ALIKE` characters in common. */
function startAlike(a: string, b: string): boolean {
  return a !== b && a.length >= ALIKE && a.slice(0, ALIKE) === b.slice(0, ALIKE);
}
