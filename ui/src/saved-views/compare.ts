// What changed between a checkpoint and a reading. Only what the reading shows is called
// new or changed, and only what it can rule out is called gone.

import { worstDrift } from '../provenance';
import type { Checkpoint } from './checkpoint';
import type { Entry, ListedNote, Reading } from './reading';

export interface Changed {
  entry: Entry;
  /** It was replaced, or began or ceased to hold. */
  standing: boolean;
  /** The code it cites compares differently. */
  code: boolean;
}

export interface Changes {
  /**
   * False when no entry of the checkpoint was met. Then nothing tells an edited memory from
   * another root on the same address, and `fresh` is what the view holds, not what is new.
   */
  known: boolean;
  fresh: Entry[];
  /** Entries in a vault that was not open to the reader then, so they may be older. */
  opened: Entry[];
  changed: Changed[];
  /** Nothing else differs, but the code they cite is not available now, so it was not compared. */
  codeless: Entry[];
  /** Still in their note, but outside the view's date or filters. */
  left: Entry[];
  /** Lines that their note, read whole, no longer holds as they were. */
  edited: { note: ListedNote; lines: number }[];
  /** Lines of notes that a whole listing no longer names. */
  gone: { notes: number; lines: number };
  /** Lines in vaults that are not open to the reader now. */
  closed: number;
  /** Lines the reading did not reach. */
  unchecked: number;
}

export function compare(checkpoint: Checkpoint, reading: Reading): Changes {
  const changes: Changes = {
    known: true,
    fresh: [],
    opened: [],
    changed: [],
    codeless: [],
    left: [],
    edited: [],
    gone: { notes: 0, lines: 0 },
    closed: 0,
    unchecked: 0,
  };
  const now = new Map<string, Set<string>>();
  let met = false;
  for (const entry of reading.entries) {
    const { noteKey, lineKey, marks, out } = entry;
    now.set(noteKey, (now.get(noteKey) ?? new Set()).add(lineKey));
    const then = checkpoint.notes.get(noteKey)?.get(lineKey);
    if (!then) {
      if (out) continue;
      const open = checkpoint.open.has(noteKey.split('.')[0] ?? '');
      (open ? changes.fresh : changes.opened).push(entry);
      continue;
    }
    // The same words at the same place, from two different writes, are two roots' lines.
    met ||= !then[2] || !marks[2] || then[2] === marks[2];
    const standing = then[0] !== marks[0];
    const code = then[1] !== marks[1];
    if (out) changes.left.push(entry);
    else if (code && !standing && worstDrift(entry.line.anchors) === 'unresolved')
      changes.codeless.push(entry);
    else if (standing || code) changes.changed.push({ entry, standing, code });
  }

  let count = 0;
  for (const [noteKey, lines] of checkpoint.notes) {
    count += lines.size;
    const note = reading.notes.get(noteKey);
    const vault = reading.vaults.get(noteKey.split('.')[0] ?? '');
    if (note?.read) {
      const held = now.get(noteKey);
      const missing = [...lines.keys()].filter((line) => !held?.has(line)).length;
      if (missing) changes.edited.push({ note, lines: missing });
    } else if (!note && vault === 'whole') {
      changes.gone.notes += 1;
      changes.gone.lines += lines.size;
    } else if (!vault && !reading.gaps.reach) {
      changes.closed += lines.size;
    } else {
      changes.unchecked += lines.size;
    }
  }
  if (met || count === 0) return changes;
  return {
    ...changes,
    known: false,
    fresh: reading.entries.filter((entry) => !entry.out),
    opened: [],
    changed: [],
    codeless: [],
    left: [],
  };
}

/** How many entries of the checkpoint the view no longer shows, whatever the reason. */
export function notVisible({ left, edited, gone, closed }: Changes): number {
  return left.length + edited.reduce((n, one) => n + one.lines, 0) + gone.lines + closed;
}
