import { parseLine, textParts } from '../provenance/model';
import type { ShownLine } from './NoteLines';

/** Omit trailing references repeated in the card, never links inside a sentence. */
export function decisionText({ line, raw }: ShownLine): string {
  if (raw === undefined) return 'Line text unavailable';
  const body = parseLine(raw).body;
  const parts = textParts(body);
  while (parts.length) {
    const part = parts.at(-1);
    if (!part) break;
    if (part.kind === 'text' && part.text.trim()) break;
    if (part.kind === 'anchor' && !line.anchors.some((a) => a.anchor === part.text)) break;
    if (
      part.kind === 'link' &&
      !line.pointers.some(
        (p) => p.type === 'supersedes' && part.target === `${p.target}#^${p.line_id}`,
      )
    )
      break;
    parts.pop();
  }
  const statement = parts
    .map((p) => p.text)
    .join('')
    .trimEnd();
  // A sentence may need the final reference as its object ("replacing [[…]]").
  // Only detach references appended after a complete statement.
  return /[.!?。！？]$/u.test(statement) ? statement : body;
}
