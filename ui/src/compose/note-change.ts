// What changed in a note between two reads of it, line by line: what a person whose
// draft went stale compares it with before saving again (design spec 8.4). Lines are
// counted, not ordered, so a line that only moved is not a change. Pure, no React.

import { lineKinds, noteTitle, parseLine } from '../provenance';

export interface NoteChange {
  /** Lines the note holds now and did not, in note order. */
  added: string[];
  /** Lines the note held and does not any more. */
  removed: string[];
  /** The new lines that say something: an example in a code fence does not. */
  said: string[];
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

/**
 * The lines of `text` beyond those `other` holds. The same words inside a code fence and
 * outside of it are two lines: a fence that moves makes a memory of an example.
 */
function beyond(text: string, other: string): Line[] {
  const key = (line: Line) => `${line.text ? 'says' : 'shows'} ${line.raw}`;
  const left = new Map<string, number>();
  for (const line of linesOf(other)) left.set(key(line), (left.get(key(line)) ?? 0) + 1);
  return linesOf(text).filter((line) => {
    const n = left.get(key(line)) ?? 0;
    if (n === 0) return true;
    left.set(key(line), n - 1);
    return false;
  });
}

const raws = (lines: readonly Line[]) => lines.map(({ raw }) => raw);

/** What changed between two whole texts of a note. */
export function noteChange(before: string, after: string): NoteChange {
  const more = beyond(after, before);
  return {
    added: raws(more),
    removed: raws(beyond(before, after)),
    said: raws(more.filter((line) => line.text)),
  };
}

/** The lines beyond those of `others`, each counted as often as it is there. */
export function without(lines: readonly string[], others: readonly string[]): string[] {
  const left = [...others];
  return lines.filter((raw) => {
    const at = left.indexOf(raw);
    if (at >= 0) left.splice(at, 1);
    return at < 0;
  });
}

/** Whether a line says exactly `text` in the same category, whoever wrote it. */
export function saysTheSame(raw: string, category: string, text: string): boolean {
  const line = parseLine(raw);
  return line.category === category.trim() && line.body === text.replace(/\s+/g, ' ').trim();
}

/** The lines of a note that say exactly `words` in this category. */
export function linesSaying(text: string, category: string, words: string): string[] {
  return linesOf(text).flatMap((l) =>
    l.text && saysTheSame(l.raw, category, words) ? [l.raw] : [],
  );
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
