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

/** A phone's row has room for this many of the widest characters and a word after them within
 * its three lines, however they wrap: hits that differ sooner do so in sight. */
const ALIKE = 20;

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
  // Spaces as a page draws them.
  const raw = (hit.text?.[0] ?? '').replace(/\s+/g, ' ').trim();
  return hit.line ? lineBody(raw) || raw : raw;
}

function shortAnchors(text: string): string {
  return textParts(text)
    .map((part) => {
      const at = part.kind === 'anchor' ? describeAnchor(part.text) : undefined;
      if (!at) return part.text;
      const file = at.place.split('/').pop() ?? at.place;
      return at.fragment ? `${file}#${at.fragment}` : file;
    })
    .join('')
    .replace(/\s+/g, ' ');
}

/** Whether two different texts have their first `ALIKE` characters in common. */
function startAlike(a: string, b: string): boolean {
  return a !== b && a.length >= ALIKE && a.slice(0, ALIKE) === b.slice(0, ALIKE);
}
