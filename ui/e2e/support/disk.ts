// What a write left on disk, read straight from the vault files, never through the
// server: the note's lines, the author record a stamp names, and the write log entry
// that says what the writer had been served (contract 5.1 and 5.2).

import { createHash } from 'node:crypto';
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';

function vaultDir(root: string, vault: string) {
  return join(root, 'vaults', vault);
}

/** The lines of a note file, as written. */
export function noteLines(root: string, vault: string, path: string): string[] {
  return readFileSync(join(vaultDir(root, vault), path), 'utf8').split('\n');
}

/** The stamp of an observation line: `(by:<name>@<author id> <date>)`. */
export function stampOf(line: string): { name: string; id: string; date: string } | null {
  const match = /\(by:([^@\s]+)@([0-9a-f]{8}) (\d{4}-\d{2}-\d{2})\)/.exec(line);
  return match ? { name: match[1] ?? '', id: match[2] ?? '', date: match[3] ?? '' } : null;
}

/** The frontmatter of the author record `id` in a vault. */
export function authorRecord(root: string, vault: string, id: string): Record<string, string> {
  const text = readFileSync(
    join(vaultDir(root, vault), '.exograph', 'authors', `${id}.md`),
    'utf8',
  );
  const front = text.split('---')[1] ?? '';
  const record: Record<string, string> = {};
  for (const line of front.split('\n')) {
    const at = line.indexOf(':');
    if (at > 0) record[line.slice(0, at).trim()] = line.slice(at + 1).trim();
  }
  return record;
}

/** One entry of a vault's write log. */
export interface WriteLogEntry {
  note: string;
  author: string;
  lines: string[];
  served: {
    notes: Array<{ vault: string; path: string; checksum: string }>;
    tools: Record<string, number>;
  };
}

function* files(dir: string): Generator<string> {
  if (!existsSync(dir)) return;
  for (const name of readdirSync(dir).sort()) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) yield* files(path);
    else yield path;
  }
}

/** Every entry of a vault's write log. */
export function writeLog(root: string, vault: string): WriteLogEntry[] {
  const entries: WriteLogEntry[] = [];
  for (const file of files(join(vaultDir(root, vault), '.exograph', 'writes'))) {
    if (!file.endsWith('.jsonl')) continue;
    for (const line of readFileSync(file, 'utf8').split('\n')) {
      if (line.trim()) entries.push(JSON.parse(line) as WriteLogEntry);
    }
  }
  return entries;
}

/** A digest of every file under `vaults/`: path to SHA-256. */
export function vaultDigest(root: string): Record<string, string> {
  const digest: Record<string, string> = {};
  const base = join(root, 'vaults');
  for (const file of files(base)) {
    digest[relative(base, file)] = createHash('sha256').update(readFileSync(file)).digest('hex');
  }
  return digest;
}
