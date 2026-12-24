// A note as the inspector lists it: its title, and its observation and relation lines
// in file order, each observation with its ObsLine. Built from one or more `read`
// answers at `detailed` (a long note arrives in spans, spec 8.3).

import type { NoteLoc, ObsLine, ReadResult } from '../api/generated';
import { frontmatterText, parseFrontmatter } from './frontmatter';
import { parseRelation } from './model';

export type NoteRow =
  /** `raw` is undefined when the server parsed the line but its text was not read. */
  | { kind: 'observation'; number: number; raw: string | undefined; line: ObsLine }
  | { kind: 'relation'; number: number; raw: string; type: string; target: string };

export interface NoteView {
  vault: string | undefined;
  path: string;
  checksum: string;
  title: string;
  rows: NoteRow[];
  /** Every line read, by its number in the file, in order. */
  text: ReadonlyMap<number, string>;
}

/** Whether a note is a source: its file is kept as it is, and none of it is an observation. */
export function isSource(path: string): boolean {
  return path.startsWith('sources/');
}

function isNoteLoc(loc: ReadResult['loc']): loc is NoteLoc {
  return 'note' in loc;
}

/** The first line number of a read's span: 1 unless the server says otherwise. */
function firstLine(read: ReadResult): number {
  return isNoteLoc(read.loc) ? (read.loc.lines?.[0] ?? 1) : 1;
}

/** Every line of a read's text, by its line number in the file. */
export function textByLine(read: ReadResult): Map<number, string> {
  const first = firstLine(read);
  const lines = read.text.split('\n');
  // A text ending in a line feed has no line after it.
  if (lines.length > 1 && lines[lines.length - 1] === '') lines.pop();
  return new Map(lines.map((text, i) => [first + i, text.replace(/\r$/, '')]));
}

/** The raw text of one observation line from a read that holds it. */
export function rawLine(read: ReadResult, line: Pick<ObsLine, 'loc'>): string | undefined {
  const number = line.loc.lines?.[0];
  return number === undefined ? undefined : textByLine(read).get(number);
}

/**
 * A fence line, as the server reads one (`fence_of`, src/vault/parse.rs): three or more
 * backticks or tildes, the character and run length, and whether anything follows
 * (an info string). A backtick fence may not carry a backtick after its run.
 */
export function fenceOf(line: string): { char: string; length: number; info: boolean } | undefined {
  const t = line.trimStart();
  const char = t[0];
  if (char !== '`' && char !== '~') return undefined;
  let length = 0;
  while (t[length] === char) length += 1;
  if (length < 3) return undefined;
  const rest = t.slice(length);
  if (char === '`' && rest.includes('`')) return undefined;
  return { char, length, info: rest.trim() !== '' };
}

/** Each line's kind, as the server's `classify`: frontmatter, fenced code, or text. */
export function lineKinds(lines: readonly string[]): ('front' | 'fence' | 'text')[] {
  const front = parseFrontmatter(lines).lines;
  let open: { char: string; length: number } | undefined;
  return lines.map((line, i) => {
    if (i < front) return 'front';
    const fence = fenceOf(line);
    if (!open) {
      if (!fence) return 'text';
      open = { char: fence.char, length: fence.length };
      return 'fence';
    }
    // Closed only by the same character, a run at least as long, and no info string.
    if (fence && fence.char === open.char && fence.length >= open.length && !fence.info) {
      open = undefined;
    }
    return 'fence';
  });
}

/** The text of an ATX heading (levels 1 to 6, indent at most 3), as the server's `heading_of`. */
export function headingText(line: string): string | undefined {
  const t = line.trimStart();
  if (line.length - t.length > 3) return undefined;
  let level = 0;
  while (t[level] === '#') level += 1;
  if (level < 1 || level > 6) return undefined;
  const rest = t.slice(level);
  if (rest !== '' && rest[0] !== ' ' && rest[0] !== '\t') return undefined;
  const text = rest.trim();
  // A closing run of `#` is decoration.
  const without = text.replace(/#+$/, '');
  return without.length < text.length && (without === '' || without.endsWith(' '))
    ? without.trimEnd()
    : text;
}

/**
 * The note's title as the server names it (`title_of`): `title:` in the frontmatter,
 * else the first heading outside fenced code, else the file name without `.md`. A note
 * pointer is `[[<title>#^<id>]]`, so this must match the server exactly (spec 8.4).
 */
export function noteTitle(text: Map<number, string>, path: string): string {
  const lines = [...text.entries()].sort(([a], [b]) => a - b).map(([, t]) => t);
  if (text.has(1)) {
    const title = frontmatterText(parseFrontmatter(lines), 'title');
    if (title) return title;
  }
  const kinds = text.has(1) ? lineKinds(lines) : lines.map(() => 'text' as const);
  for (const [i, line] of lines.entries()) {
    if (kinds[i] !== 'text') continue;
    const heading = headingText(line);
    if (heading) return heading;
  }
  const name = path.split('/').pop() ?? path;
  return name.replace(/\.md$/, '');
}

/**
 * The note of one or more spans read from it, in order. Observation rows are the lines
 * the server parsed (`lines`), so a line inside a fenced code block, which the server
 * never parses, is never shown as one. Relation rows are read from the text lines
 * outside frontmatter and fences, with the server's fence rules (contract 4.1, 4.2). A
 * source has neither, whatever its lines look like.
 */
export function buildNote(reads: readonly ReadResult[]): NoteView | undefined {
  const first = reads[0];
  if (!first || !isNoteLoc(first.loc)) return undefined;
  const text = new Map<number, string>();
  const observations = new Map<number, ObsLine>();
  for (const read of reads) {
    for (const [n, t] of textByLine(read)) text.set(n, t);
    for (const line of read.lines ?? []) {
      const n = line.loc.lines?.[0];
      if (n !== undefined) observations.set(n, line);
    }
  }
  const last = reads[reads.length - 1] ?? first;
  const loc = isNoteLoc(last.loc) ? last.loc : first.loc;

  // Kinds are known only from the file's first line on; a note read from a later span
  // takes its text lines as text.
  const numbered = [...text.entries()].sort(([a], [b]) => a - b);
  const kinds = text.has(1)
    ? lineKinds(numbered.map(([, t]) => t))
    : numbered.map(() => 'text' as const);
  const kindOf = new Map(numbered.map(([n], i) => [n, kinds[i]]));

  const rows: NoteRow[] = [];
  // A parsed line whose text did not arrive is still listed, without its words.
  const numbers = new Set([...text.keys(), ...observations.keys()]);
  for (const number of [...numbers].sort((a, b) => a - b)) {
    const line = observations.get(number);
    if (line) {
      rows.push({ kind: 'observation', number, raw: text.get(number), line });
      continue;
    }
    const raw = text.get(number);
    if (raw === undefined || kindOf.get(number) !== 'text' || isSource(loc.note)) continue;
    const relation = parseRelation(raw);
    if (relation) rows.push({ kind: 'relation', number, raw, ...relation });
  }
  return {
    vault: loc.vault,
    path: loc.note,
    checksum: loc.checksum,
    title: noteTitle(text, loc.note),
    rows,
    text: new Map(numbered),
  };
}
