// What changed in a note between two reads of it, line by line: what a person whose
// draft went stale compares it with before saving again (design spec 8.4). Lines are
// counted, not ordered, so a line that only moved is not a change. Pure, no React.

import { lineKinds, noteTitle, parseLine } from '../provenance';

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
  /**
   * The lines that say something (an example in a code fence does not) and that the
   * earlier text, as far as it was read, did not hold: new, unless that text is not whole.
   */
  said: string[];
  /** Both texts were read whole; else there may be more changes than these. */
  complete: boolean;
}

interface Line {
  raw: string;
  /** Outside frontmatter and code fences, where the server reads observations. */
  text: boolean;
}

/** The lines that are not blank, without their line endings. */
function linesOf(text: string): Line[] {
  const lines = text.split('\n').map((line) => line.replace(/\r$/, ''));
  const kinds = lineKinds(lines);
  return lines
    .map((raw, i) => ({ raw, text: kinds[i] === 'text' }))
    .filter(({ raw }) => raw.trim() !== '');
}

/** The lines of `text` beyond those `other` holds. */
function beyond(text: string, other: string): Line[] {
  const left = new Map<string, number>();
  for (const { raw } of linesOf(other)) left.set(raw, (left.get(raw) ?? 0) + 1);
  return linesOf(text).filter(({ raw }) => {
    const n = left.get(raw) ?? 0;
    if (n === 0) return true;
    left.set(raw, n - 1);
    return false;
  });
}

const raws = (lines: readonly Line[]) => lines.map(({ raw }) => raw);

/**
 * What changed, as far as the two texts show it: a line is new only when all of the
 * earlier text is known, and gone only when all of the later one is.
 */
export function noteChange(before: NoteText, after: NoteText): NoteChange {
  const more = beyond(after.text, before.text);
  return {
    added: before.complete ? raws(more) : [],
    removed: after.complete ? raws(beyond(before.text, after.text)) : [],
    said: raws(more.filter((line) => line.text)),
    complete: before.complete && after.complete,
  };
}

/** Whether a line says exactly `text` in the same category, whoever wrote it. */
export function saysTheSame(raw: string, category: string, text: string): boolean {
  const line = parseLine(raw);
  return line.category === category && line.body === text.replace(/\s+/g, ' ').trim();
}

/** Whether a line replaces the line `lineId`. */
export function replaces(raw: string, lineId: string): boolean {
  return (
    ['supersedes', 'superseded'].includes(parseLine(raw).category ?? '') &&
    raw.includes(`#^${lineId}]]`)
  );
}

/** The lines of a note that replace the line `lineId`. */
export function replacementsIn(text: string, lineId: string): string[] {
  return linesOf(text).flatMap((l) => (l.text && replaces(l.raw, lineId) ? [l.raw] : []));
}

/** Whether a note's text holds this line, as more than an example. */
export function holdsLine(text: string, raw: string): boolean {
  return linesOf(text).some((line) => line.text && line.raw === raw);
}

/** The title a note's text gives it, however far down its heading is; without one, undefined. */
export function titleIn(text: string): string | undefined {
  const lines = text.split('\n').map((line) => line.replace(/\r$/, ''));
  // Of a note with no title of its own, the path is the title: here there is none.
  return noteTitle(new Map(lines.map((line, i) => [i + 1, line])), '') || undefined;
}
