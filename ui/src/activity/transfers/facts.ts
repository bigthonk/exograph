// The answers of the contract, put together by line: who wrote each one, when, and what
// replaced it. Everything the viewer may not read is dropped here, before anything is
// compared or counted, so nothing later can tell that it was there.

import type { Author, Link, NoteLoc } from '../../api/generated';
import { rawLine, textByLine } from '../../provenance/note';
import type { LineRef, NoteRef, RecordedCall, TransferInput, TransferTime } from './types';
import { whenOfCall, whenOfSecond, whenOfStamp, type When } from './when';

export interface Line {
  ref: LineRef;
  author: Author;
  category: string;
  text: string | undefined;
  /** The session and number of the write that made it, when the write log holds it. */
  write_id: string | undefined;
  when: When | undefined;
  time: TransferTime | undefined;
  /** Its number in the file, when it was read. */
  number: number | undefined;
  /** The readable lines that replace it; undefined when the line itself was not read. */
  replacedBy: LineRef[] | undefined;
}

export interface Facts {
  lines: Map<string, Line>;
  /** The lines of each note, by `noteKey`. */
  byNote: Map<string, Line[]>;
  /** How many lines of text each note has that was read whole in one version. */
  lengths: Map<string, number>;
  /** From a note line to a note or a line, both readable. */
  links: Array<Link & { from: NoteLoc; to: NoteLoc }>;
  calls: RecordedCall[];
  isReadable: (vault: string) => boolean;
}

export const noteKey = (at: NoteRef) => `${at.vault}\n${at.note}`;
export const lineKey = (at: LineRef) => `${noteKey(at)}\n${at.line_id}`;

/** One recorded call. A new event file counts `seq` from 1 again. */
export const callKey = (call: Pick<RecordedCall, 'session' | 'seq' | 't'>) =>
  `${call.session}\n${String(call.seq)}\n${call.t}`;

export function lineRef(at: {
  vault: string;
  note: string;
  line_id?: string;
}): LineRef | undefined {
  return at.line_id === undefined
    ? undefined
    : { vault: at.vault, note: at.note, line_id: at.line_id };
}

/** A pointer at a line of a note, `[[Title#^0123456789ab]]`; a note alone is `[[Title]]`. */
export const POINTER = /#\^[0-9a-f]{12}\s*(?:\|[^[\]]*)?\]\]/;

/** Adds to the list under `key`. */
export function push<T>(lists: Map<string, T[]>, key: string, item: T): void {
  const list = lists.get(key);
  if (list) list.push(item);
  else lists.set(key, [item]);
}

export function gatherFacts(input: TransferInput): Facts {
  const readable = new Set(input.readable);
  const lines = new Map<string, Line>();

  const calls = new Map<string, RecordedCall>();
  for (const call of input.calls ?? []) {
    calls.set(callKey(call), call); // a page and the live stream can both hold it
  }

  /** The second in which the write log has each line written. */
  const logged = new Map<string, When>();
  for (const write of input.writes ?? []) {
    if (!readable.has(write.vault)) continue;
    for (const line of write.lines) {
      const ref = { vault: write.vault, note: write.note, line_id: line.line_id };
      const second = whenOfSecond(write.t);
      if (second) logged.set(lineKey(ref), second);
      lines.set(lineKey(ref), {
        ref,
        author: write.author,
        category: line.category,
        text: line.cut ? undefined : line.text,
        write_id: write.write_id,
        when: second,
        time: { at: write.t, basis: 'write-log' },
        number: undefined,
        replacedBy: undefined,
      });
    }
  }

  // A note's length is known only from an answer that holds all of it, which is one whose
  // place names no lines. Two answers of different versions leave it open.
  const versions = new Map<string, { checksum: string; mixed: boolean; length?: number }>();
  for (const read of input.reads ?? []) {
    if (!('note' in read.loc) || !readable.has(read.loc.vault)) continue;
    const key = noteKey(read.loc);
    const version = versions.get(key) ?? { checksum: read.loc.checksum, mixed: false };
    versions.set(key, version);
    if (version.checksum !== read.loc.checksum) version.mixed = true;
    if (!read.loc.lines && !read.truncated && !read.cut) version.length = textByLine(read).size;
    for (const line of read.lines ?? []) {
      const ref = lineRef(line.loc);
      if (!ref) continue;
      const known = lines.get(lineKey(ref));
      const stamp = line.written === undefined ? undefined : whenOfStamp(line.written);
      lines.set(lineKey(ref), {
        ref,
        author: line.author,
        category: line.category,
        text: known?.text ?? (read.cut || line.cut ? undefined : rawLine(read, line)),
        write_id: line.write_id ?? known?.write_id,
        when: known?.when ?? stamp,
        time:
          known?.time ??
          (stamp && line.written !== undefined ? { at: line.written, basis: 'stamp' } : undefined),
        number: line.loc.lines?.[0],
        replacedBy:
          line.cut && !line.superseded_by
            ? undefined
            : (line.superseded_by ?? []).flatMap((by) => {
                const to = readable.has(by.vault) ? lineRef(by) : undefined;
                return to ? [to] : [];
              }),
      });
    }
  }

  // The trace has a write to the millisecond, which tells it from a read in the same second.
  // Only the first call of the line's own session in the second that the write log has is its
  // write: an old line written again leaves a later call that did not make it. Without the write
  // log no call is known to be the one, and the line keeps the day of its stamp. Both records
  // hold, so the line was written in the time that they share.
  const inOrder = [...calls.values()].sort((a, b) => a.t.localeCompare(b.t) || a.seq - b.seq);
  for (const call of inOrder) {
    const when = whenOfCall(call);
    if (!call.ok || !call.write || !when) continue;
    for (const line_id of call.write.line_ids) {
      const key = lineKey({ ...call.write, line_id });
      const [line, second] = [lines.get(key), logged.get(key)];
      if (!second || line?.write_id?.split('.')[0] !== call.session) continue;
      if (second.from > when.to || when.from > second.to) continue;
      if (line.time?.basis === 'trace') continue; // not the first
      const to = Math.min(second.to, when.to);
      line.when = { ...when, from: Math.max(second.from, when.from), to };
      line.time = { at: new Date(to).toISOString(), basis: 'trace' };
    }
  }

  const byNote = new Map<string, Line[]>();
  for (const line of lines.values()) push(byNote, noteKey(line.ref), line);
  const lengths = new Map<string, number>();
  for (const [key, version] of versions) {
    if (!version.mixed && version.length !== undefined) lengths.set(key, version.length);
  }

  return {
    lines,
    byNote,
    lengths,
    calls: [...calls.values()],
    isReadable: (vault) => readable.has(vault),
    links: (input.links ?? []).filter(
      (link): link is Facts['links'][number] =>
        'note' in link.from &&
        'note' in link.to &&
        readable.has(link.from.vault) &&
        readable.has(link.to.vault),
    ),
  };
}
