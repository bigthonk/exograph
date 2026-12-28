import type { Author, NoteAppendArgs, ObsLine } from '../api/generated';
import { observationLine } from './draft';
import type { WholeNote } from './useComposer';

export interface LostSave {
  before: WholeNote;
  args: NoteAppendArgs;
  owner: string;
  version: string;
}

export const INCOMPLETE = 'The note or its write details are incomplete. Check again later.';
export const UNAVAILABLE = 'The note is missing or access has changed. The save is unresolved.';
const UNCHANGED =
  'The original revision is unchanged. No new observation was visible at this check. A save may still be in flight.';

export type Finding =
  | string
  | {
      number: number;
      raw: string;
      id: string;
      write: string;
      shared: boolean;
    };

function rows(note: WholeNote) {
  const text = note.text.split(/\r?\n/);
  let last = 0;
  return note.observations?.map((line) => {
    const number = line.loc.lines?.[0];
    const id = line.loc.line_id;
    if (!number || number <= last || !Number.isInteger(number) || !id || !/^[a-f0-9]{12}$/.test(id))
      throw new Error(INCOMPLETE);
    const raw = text[number - 1];
    if (!raw) throw new Error(INCOMPLETE);
    last = number;
    return { line, number, raw, id, write: line.write_id };
  });
}

// insert_block adds a contiguous run. When creating the section it may
// also finish a line, add a heading and separate it from adjacent text.
function follows(before: string, after: string, first: number, count: number) {
  const lines = after.split('\n');
  const head = lines.slice(0, first - 1).join('\n') + (first > 1 ? '\n' : '');
  const tail = lines.slice(first - 1 + count).join('\n');
  const eol = lines[0]?.endsWith('\r') ? '\r\n' : '\n';
  const heading = `## Observations${eol}${eol}`;
  const prefixes = [head];
  if (head.endsWith(heading)) prefixes.push(head.slice(0, -heading.length));
  for (let prefix of prefixes) {
    for (let n = 0; n <= 2; n++) {
      if (
        prefix + tail === before ||
        (tail.startsWith(eol) && prefix + tail.slice(eol.length) === before)
      )
        return true;
      if (!prefix.endsWith(eol)) break;
      prefix = prefix.slice(0, -eol.length);
    }
  }
  return false;
}

function attributed(line: ObsLine, author: Author) {
  const by = line.author;
  return (
    !by.cut &&
    by.origin === 'record' &&
    by.kind === 'human' &&
    by.actor === author.actor &&
    by.id === author.id &&
    by.identity_trust === author.identity_trust &&
    JSON.stringify(by.chain) === JSON.stringify(author.chain) &&
    by.harness === author.harness &&
    by.harness_trust === author.harness_trust &&
    !by.model &&
    !by.model_trust &&
    Object.keys(by.owners).length === 0
  );
}

export function reconcile({ before, args }: LostSave, after: WholeNote, author: Author): Finding {
  if (
    after.vault !== before.vault ||
    after.note !== before.note ||
    args.vault !== before.vault ||
    args.note !== before.note ||
    !before.checksum ||
    args.expected_checksum !== before.checksum ||
    !after.checksum
  )
    return UNAVAILABLE;
  const sent = args.observations?.[0];
  const old = rows(before);
  if (!old) {
    if (after.checksum === before.checksum)
      return before.text === after.text ? UNCHANGED : INCOMPLETE;
    return 'The revision changed. Without the original write details this check cannot identify the save. Review the note before saving again.';
  }
  const now = rows(after);
  if (!sent || !now) return INCOMPLETE;
  // Keep occurrences in order. Identical lines have the same line ID.
  if (
    !old.every(({ id, number, raw, write }, i) => {
      const row = now[i];
      return (
        row &&
        row.id === id &&
        row.number === number &&
        row.raw === raw &&
        // The index can fill a previously missing record. Never accept a
        // changed or missing ID for a record that was already known.
        (write === undefined || row.write === write)
      );
    })
  )
    return 'Earlier observations or their write records changed. Review the note.';
  if (after.checksum === before.checksum)
    return before.text === after.text && old.length === now.length ? UNCHANGED : INCOMPLETE;

  const added = now.slice(old.length);
  const first = added[0];
  if (
    !first ||
    !added.every(({ number }, i) => number === first.number + i) ||
    !follows(before.text, after.text, first.number, added.length)
  )
    return 'The changes cannot be traced to the original revision. Review the note.';

  const category = sent.category === 'superseded' ? 'supersedes' : sent.category;
  let match: Exclude<Finding, string> | undefined;
  for (const { number, raw, id, write, line } of added) {
    // Once a write is attributable, a later unrelated line need not have
    // finished indexing. A possible duplicate still needs its full record.
    if (match && !raw.includes(` ${sent.text} #${sent.provenance} `)) continue;
    const day = line.written;
    if (
      !write ||
      !/^[a-f0-9]{12}\.[1-9]\d*$/.test(write) ||
      !day ||
      !/^\d{4}-\d{2}-\d{2}$/.test(day) ||
      line.author.cut ||
      line.author.origin !== 'record'
    )
      return INCOMPLETE;
    const stamp = `(by:${line.author.actor.split(':')[1] ?? ''}@${line.author.id} ${day})`;
    if (raw !== observationLine({ ...sent, category }, stamp, day)) continue;
    if (match)
      return 'Multiple new observations match the request. Review them before saving again.';
    if (
      !attributed(line, author) ||
      line.category !== category ||
      line.provenance !== sent.provenance ||
      now.filter((row) => row.write === write).length !== 1
    )
      return 'A matching line has a different author or a shared write. The save is unresolved.';
    match = { number, raw, id, write, shared: old.some((row) => row.id === id) };
  }
  if (!match)
    return 'No new observation matched the full request. Review the changes before saving again.';
  if (match.number !== first.number)
    return 'A matching line follows another write on a newer revision. Review the changes.';
  return match;
}
