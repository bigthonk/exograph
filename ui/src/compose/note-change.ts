// What changed in a note between two reads of it, line by line: what a person whose
// draft went stale compares it with before saving again (design spec 8.4). Lines are
// counted, not ordered, so a line that only moved is not a change. Pure, no React.

import { lineKinds, parseLine } from '../provenance';

/** A note's text as a write session read it. */
export interface NoteText {
  text: string;
  /** False when a part of a long note could not be read. */
  complete: boolean;
}

export interface NoteChange {
  /** Lines the note holds now and did not, in note order; none when it is not known. */
  added: string[];
  /** Lines the note held and does not any more; none when it is not known. */
  removed: string[];
  /** Both texts were read whole; else there may be more changes than these. */
  complete: boolean;
}

/** The lines that say something, without their line endings. */
function linesOf(text: string): string[] {
  return text
    .split('\n')
    .map((line) => line.replace(/\r$/, ''))
    .filter((line) => line.trim() !== '');
}

/** The lines of `text` beyond those `other` holds. */
function beyond(text: string, other: string): string[] {
  const left = new Map<string, number>();
  for (const line of linesOf(other)) left.set(line, (left.get(line) ?? 0) + 1);
  return linesOf(text).filter((line) => {
    const n = left.get(line) ?? 0;
    if (n === 0) return true;
    left.set(line, n - 1);
    return false;
  });
}

/**
 * What changed, as far as the two texts show it: a line is new only when all of the
 * earlier text is known, and gone only when all of the later one is.
 */
export function noteChange(before: NoteText, after: NoteText): NoteChange {
  return {
    added: before.complete ? beyond(after.text, before.text) : [],
    removed: after.complete ? beyond(before.text, after.text) : [],
    complete: before.complete && after.complete,
  };
}

/** Whether an added line says exactly `text` in the same category, whoever wrote it. */
export function holdsSameWords(change: NoteChange, category: string, text: string): boolean {
  return change.added.some((raw) => {
    const line = parseLine(raw);
    return line.category === category && line.body === text.replace(/\s+/g, ' ').trim();
  });
}

function replaces(raw: string, lineId: string): boolean {
  return (
    ['supersedes', 'superseded'].includes(parseLine(raw).category ?? '') &&
    raw.includes(`#^${lineId}]]`)
  );
}

/** Whether an added line replaces the line `lineId`. */
export function replacedMeanwhile(change: NoteChange, lineId: string): boolean {
  return change.added.some((raw) => replaces(raw, lineId));
}

/** The lines of a note that replace the line `lineId`; an example in a code fence does not. */
export function replacementsIn(text: string, lineId: string): string[] {
  const lines = text.split('\n').map((line) => line.replace(/\r$/, ''));
  const kinds = lineKinds(lines);
  return lines.filter((raw, i) => kinds[i] === 'text' && replaces(raw, lineId));
}
