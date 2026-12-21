// A note as the inspector lists it: its title, and its observation and relation lines
// in file order, each observation with its ObsLine. Built from one or more `read`
// answers at `detailed` (a long note arrives in spans, spec 8.3).

import type { NoteLoc, ObsLine, ReadResult } from '../api/generated';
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

/** `title:` in the frontmatter, else the first `# ` heading, else the file name. */
export function noteTitle(text: Map<number, string>, path: string): string {
  const lines = [...text.entries()].sort(([a], [b]) => a - b).map(([, t]) => t);
  if (text.has(1) && lines[0]?.trim() === '---') {
    for (let i = 1; i < lines.length; i += 1) {
      const line = lines[i] ?? '';
      if (line.trim() === '---') break;
      const match = /^title:\s*(.+?)\s*$/.exec(line);
      if (match?.[1]) return match[1].replace(/^(['"])(.*)\1$/, '$2');
    }
  }
  const heading = lines.find((line) => /^# \S/.test(line));
  if (heading) return heading.slice(2).trim();
  const name = path.split('/').pop() ?? path;
  return name.replace(/\.md$/i, '');
}

/**
 * The note of one or more spans read from it, in order. Observation rows are the lines
 * the server parsed (`lines`), so a line inside a fenced code block, which the server
 * never parses, is never shown as one. Relation rows are read from the text outside
 * fences, as the server reads them (contract 4.1, 4.2).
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

  const rows: NoteRow[] = [];
  let fenced = false;
  // A parsed line whose text did not arrive is still listed, without its words.
  const numbers = new Set([...text.keys(), ...observations.keys()]);
  for (const number of [...numbers].sort((a, b) => a - b)) {
    const raw = text.get(number) ?? '';
    if (/^\s*(```|~~~)/.test(raw)) fenced = !fenced;
    const line = observations.get(number);
    if (line) {
      rows.push({ kind: 'observation', number, raw: text.get(number), line });
      continue;
    }
    if (fenced) continue;
    const relation = parseRelation(raw);
    if (relation) rows.push({ kind: 'relation', number, raw, ...relation });
  }
  return {
    vault: loc.vault,
    path: loc.note,
    checksum: loc.checksum,
    title: noteTitle(text, loc.note),
    rows,
  };
}
