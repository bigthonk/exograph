import { lineBody, pointerText, textParts } from '../provenance';

/** The review text must itself contain the pointer at the line being judged. */
export const readableEndorsement = (raw: string, line: string) =>
  !raw.includes('\uFFFD') &&
  /^\s*- \[endorsed\]\s/.test(raw) &&
  textParts(lineBody(raw)).some(
    (part) =>
      part.kind === 'link' &&
      part.target
        .split('|')[0]
        ?.trim()
        .endsWith('#^' + line),
  );

// `review/dismiss` appends an `[endorsed]` line whose text starts with Dismissed: a
// person set a review finding about the line aside. That settles the finding. It does
// not approve the decision. The service puts the word in front of every dismissal, and
// `review/accept` takes any text, also one that starts with that word. So the word alone
// does not say which of the two a line is: it is no approval and no lack of one.
export const startsDismissed = (raw: string) =>
  /^\s*- \[[^\]]*\]\s+Dismissed/.test(raw) || lineBody(raw).startsWith('Dismissed');

/**
 * Whether `raw` is the line `review/dismiss` writes for `decision` when the person gives
 * no text: Dismissed, a pointer by the note's title, then each `code://` anchor of the
 * line as written, and after that the marks the service adds. That line is a dismissal.
 */
export function plainDismissal(
  raw: string,
  decision: { raw: string; title: string; line: string },
) {
  const anchors = textParts(decision.raw).flatMap((p) => (p.kind === 'anchor' ? [p.text] : []));
  const text = ['Dismissed', pointerText(decision.title, decision.line), ...anchors].join(' ');
  const line = `- [endorsed] ${text}`;
  return raw.startsWith(line + ' #stated (by:') && lineBody(raw) === lineBody(line);
}
