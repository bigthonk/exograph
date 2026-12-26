// The checkpoint of a saved view: which entries it held when the person last said "I have
// seen this". It stays in this browser, under the random id of its bookmark, and only the
// person's own button writes or removes it.
//
// It holds a time and digests, never what they stand for: no note text, title, path, vault,
// line id or name. The digests are made with the random salt of the bookmark's reference
// (reference.ts), so without the memory at hand they say nothing but how many there are.
// Like that reference they are no encryption: who can guess a path can check the guess.

import type { Reading } from './reading';

const PREFIX = 'exograph.checkpoints.1.';

/** An anchor whose code was not available, in the marks of a line's code. */
export const UNAVAILABLE = '-';

/**
 * Digests of how a line stands, how each anchor of its code compares (joined by dots, ''
 * without any), and which write made it ('' if unknown).
 */
export type Marks = readonly [standing: string, code: string, write: string];

export interface Checkpoint {
  /** Whose it is, as a digest of the mode, the actor and the chain. */
  reader: string;
  /** When the reading it was made from began, in milliseconds. For display only. */
  at: number;
  /** The vaults of the view that were open to the reader then. */
  open: ReadonlySet<string>;
  /** By note, by line. */
  notes: ReadonlyMap<string, ReadonlyMap<string, Marks>>;
}

/** What storage holds for a bookmark. `text` tells whether another tab has changed it since. */
export interface Stored {
  text: string | null;
  checkpoint: Checkpoint | null;
  /** Something is there, but it is damaged or another reader's: not the same as nothing. */
  unusable: boolean;
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);
const isDigest = (value: unknown): value is string =>
  typeof value === 'string' && /^[a-f0-9]{32}$/.test(value);

const MARKS = [/^[a-f0-9]{16}$/, /^(([a-f0-9]{8}|-)(\.([a-f0-9]{8}|-))*)?$/, /^([a-f0-9]{16})?$/];

function isMarks(value: unknown): value is Marks {
  return (
    Array.isArray(value) &&
    value.length === MARKS.length &&
    MARKS.every((form, i) => typeof value[i] === 'string' && form.test(value[i]))
  );
}

/** A day the browser can show, in milliseconds. */
const isTime = (value: unknown): value is number =>
  Number.isSafeInteger(value) && !Number.isNaN(new Date(value as number).getTime());

/** The whole checkpoint or nothing: with a part of one, old entries would look new. */
function parse(text: string): Checkpoint | null {
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch {
    return null;
  }
  if (!isRecord(value)) return null;
  const { reader, at, open, notes } = value;
  if (!isDigest(reader) || !isTime(at) || !isRecord(notes)) return null;
  if (!Array.isArray(open) || !open.every(isDigest)) return null;
  const read = new Map<string, Map<string, Marks>>();
  for (const [note, lines] of Object.entries(notes)) {
    if (!/^[a-f0-9]{32}\.[a-f0-9]{32}$/.test(note) || !isRecord(lines)) return null;
    const kept = new Map<string, Marks>();
    for (const [line, marks] of Object.entries(lines)) {
      if (!isDigest(line) || !isMarks(marks)) return null;
      kept.set(line, marks);
    }
    read.set(note, kept);
  }
  // One is never made of an empty view: there would be nothing to know its root by.
  if (![...read.values()].some((lines) => lines.size > 0)) return null;
  return { reader, at, open: new Set(open), notes: read };
}

export function storedText(bookmark: string): string | null {
  return localStorage.getItem(PREFIX + bookmark);
}

export function loadCheckpoint(bookmark: string, reader: string): Stored {
  const text = storedText(bookmark);
  const found = text === null ? null : parse(text);
  const checkpoint = found?.reader === reader ? found : null;
  return { text, checkpoint, unusable: text !== null && checkpoint === null };
}

/** The checkpoint of what a reading showed. */
export function checkpointOf(reading: Reading): Checkpoint {
  const notes = new Map<string, Map<string, Marks>>();
  for (const { noteKey, lineKey, marks, out } of reading.entries) {
    if (out) continue;
    const lines = notes.get(noteKey) ?? new Map<string, Marks>();
    lines.set(lineKey, marks);
    notes.set(noteKey, lines);
  }
  return {
    reader: reading.reader,
    at: reading.at,
    open: new Set(reading.vaults.keys()),
    notes,
  };
}

/** Writes a checkpoint and gives what is stored now. Throws when the browser refuses. */
export function saveCheckpoint(bookmark: string, checkpoint: Checkpoint): Stored {
  const { reader, at, open, notes } = checkpoint;
  const text = JSON.stringify({
    reader,
    at,
    open: [...open],
    notes: Object.fromEntries([...notes].map(([note, lines]) => [note, Object.fromEntries(lines)])),
  });
  localStorage.setItem(PREFIX + bookmark, text);
  return { text, checkpoint, unusable: false };
}

export function removeCheckpoint(bookmark: string): void {
  localStorage.removeItem(PREFIX + bookmark);
}
