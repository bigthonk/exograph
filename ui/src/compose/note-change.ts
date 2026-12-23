// What changed in a note between two reads of it, line by line: what a person whose
// draft went stale compares it with before saving again (design spec 8.4). Lines are
// counted, not ordered, so a line that only moved is not a change. Pure, no React.

import { parseLine } from '../provenance';

/** A note's text as a write session read it. */
export interface NoteText {
  text: string;
  /** False when a part of a long note could not be read. */
  complete: boolean;
}

export interface NoteChange {
  /** Lines the note holds now and did not, in note order. */
  added: string[];
  /** Lines the note held and does not any more. */
  removed: string[];
  /** Both texts were read whole; else there may be more changes than these. */
  complete: boolean;
}

function counted(text: string): Map<string, number> {
  const counts = new Map<string, number>();
  for (const line of text.split(/\r?\n/)) {
    if (line.trim() !== '') counts.set(line, (counts.get(line) ?? 0) + 1);
  }
  return counts;
}

/** The lines of `text` beyond those `other` holds. */
function beyond(text: string, other: string): string[] {
  const left = counted(other);
  return text.split(/\r?\n/).filter((line) => {
    if (line.trim() === '') return false;
    const n = left.get(line) ?? 0;
    if (n === 0) return true;
    left.set(line, n - 1);
    return false;
  });
}

export function noteChange(before: NoteText, after: NoteText): NoteChange {
  return {
    added: beyond(after.text, before.text),
    removed: beyond(before.text, after.text),
    complete: before.complete && after.complete,
  };
}

/** An added line that says exactly `text`, in the same category: the draft, already written. */
export function alreadyWritten(change: NoteChange, category: string, text: string): boolean {
  return change.added.some((raw) => {
    const line = parseLine(raw);
    return line.category === category && line.body === text.replace(/\s+/g, ' ').trim();
  });
}

/** Whether an added line replaces the line `lineId`. */
export function replacedMeanwhile(change: NoteChange, lineId: string): boolean {
  return change.added.some(
    (raw) =>
      ['supersedes', 'superseded'].includes(parseLine(raw).category ?? '') &&
      raw.includes(`#^${lineId}]]`),
  );
}
