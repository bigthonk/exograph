import type { ObsLine } from '../api/generated';
import { lineBody, linkTarget, pointerText, textParts } from '../provenance';

/** Bind the review's own words and pointers to the observation while loading the note. */
export async function verifiedReview(line: ObsLine, raw: string | undefined) {
  if (!raw || !line.loc.line_id || raw.includes('\uFFFD')) return false;
  const links = textParts(lineBody(raw)).flatMap((part) =>
    part.kind === 'link' ? [linkTarget(part.target)] : [],
  );
  if (
    line.pointers.some(
      (p) =>
        p.type === 'endorses' &&
        !links.some((link) => link.title === p.target && link.lineId === p.line_id),
    )
  )
    return false;
  try {
    const bytes = new TextEncoder().encode(raw.trim().replace(/^- /, ''));
    const digest = await crypto.subtle.digest('SHA-256', bytes);
    const id = [...new Uint8Array(digest, 0, 6)]
      .map((n) => n.toString(16).padStart(2, '0'))
      .join('');
    return id === line.loc.line_id;
  } catch {
    return false;
  }
}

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
