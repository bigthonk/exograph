// A follow-up that was set aside with an answer is read again here. The answer it cited
// can be replaced or end, and its endorsement can too, by a line written down later for a
// day that has passed. So the day asked about (`asOf`) stays, and what counts as written
// down (`recorded`) moves on.
//
// What approves a line is the rule of examples/current-answer: a `#stated` line counts,
// and any other line counts once a person endorsed it in a `#stated` line that holds on
// the day. An endorsement counts for the lines it points at, so it says nothing of a line
// that replaces one of them.

import { isDay } from '../time';
import {
  fateOf,
  indexLines,
  isIncomplete,
  passage,
  refKey,
  timing,
  type Entry,
  type Followup,
  type FollowupInput,
  type Passage,
  type Reference,
  type Unfinished,
} from './model';

/** What the host keeps of a follow-up that was set aside: ids, and none of its words. */
export interface Kept {
  original: Reference;
  kind: Unfinished['kind'];
  /** The answer it cited then. */
  answer: Reference;
  /** The endorsements of that answer that held then. None for an answer stated itself. */
  approvals: readonly Reference[];
  /**
   * `dismissed` is the person's own choice: it is given back as it is and never judged,
   * and so is any other record of the same question and answer.
   */
  disposition: 'deferred' | 'dismissed';
}

export interface RefreshInput {
  /** A fresh reading with this viewer's access. */
  project: FollowupInput['project'];
  /** The day the answer is asked for. Keep it to read later writing for the same day. */
  asOf: string;
  /** What was written down by this day counts. The day of the reading; `asOf` when left out. */
  recorded?: string;
  kept: readonly Kept[];
}

export type Status = 'answered' | 'replaced' | 'unresolved' | 'inaccessible' | 'dismissed';

export type Reason =
  /** answered, replaced: how the line that holds is approved. */
  | 'stated'
  | 'endorsed'
  /** unresolved: the reading shows that no approved answer holds. */
  | 'unapproved-replacement'
  | 'competing-replacements'
  | 'ended'
  | 'approval-withdrawn'
  | 'no-approval'
  /** inaccessible: what could not be read or checked. Missing data, and no finding. */
  | 'question'
  | 'answer'
  | 'replacement'
  | 'approval'
  /** No approval was found, and not every note of the vault was read. */
  | 'incomplete'
  | 'dismissed';

export interface Trail extends Passage {
  /** `unchecked`: a line said to replace it could not be read or placed, so nothing is known. */
  state: 'holds' | 'replaced' | 'ended' | 'unchecked';
}

export interface Approval extends Passage {
  /** The line it endorses: the cited answer, or the line that replaced it. */
  of: Reference;
  state: 'holds' | 'withdrawn';
  /** The lines that replaced a withdrawn endorsement. None when it ended by its own date. */
  by: Passage[];
}

export interface Refreshed {
  kept: Kept;
  status: Status;
  reason: Reason;
  asOf: string;
  recorded: string;
  /** Left out when the question cannot be read, and for a dismissal. */
  original?: Passage;
  /** Left out when the cited answer cannot be read. */
  answer?: Trail;
  /** The lines on record that replaced the answer, each before the lines that replaced it. */
  replacements: Trail[];
  /** Endorsements of the answer, and of the one line that holds in its place. */
  approvals: Approval[];
}

export const keptKey = ({ original, answer }: Kept) => `${refKey(original)} ${refKey(answer)}`;

interface Reading {
  entries: Map<string, Entry>;
  /** The paths of the notes a pointer's target can mean, by title or path in lower case. */
  named: Map<string, Set<string>>;
  asOf: string;
  recorded: string;
  /** Notes of the vault were left unread, so a line that was not found may still exist. */
  incomplete: boolean;
}

function readingOf({ project, asOf, recorded = asOf }: Omit<RefreshInput, 'kept'>): Reading {
  const named = new Map<string, Set<string>>();
  for (const { path, title } of project.notes) {
    for (const name of [title, path, path.replace(/\.md$/i, '')]) {
      const key = name.toLowerCase();
      named.set(key, (named.get(key) ?? new Set()).add(path));
    }
  }
  return {
    entries: indexLines(project),
    named,
    asOf,
    recorded,
    // An endorsement can be in any note of the vault, and nothing on the endorsed line
    // names it. So only a whole vault read to its end shows that there is none.
    incomplete: isIncomplete(project.gaps) || project.scope.folder !== null,
  };
}

interface Judged {
  /** Endorsements that hold, and ones that ended or were replaced. */
  found: Approval[];
  /** An endorsement that may hold could not be judged. */
  unknown: boolean;
}

function endorsements(reading: Reading, target: Entry, kept: readonly Reference[]): Judged {
  const { entries, named, asOf, recorded } = reading;
  const found: Approval[] = [];
  const judged = new Set<string>();
  let unknown = false;
  // Whether a pointer is at the target: yes, no, or not to be told.
  const aims = (p: Entry['line']['pointers'][number]) => {
    if (p.type !== 'endorses' || p.line_id !== target.ref.line) return 'no';
    // A title that two notes share names neither when both hold a line with this id.
    const notes = [...(named.get(p.target.toLowerCase()) ?? [])].filter((path) =>
      entries.has(refKey({ ...target.ref, note: path })),
    );
    if (!notes.includes(target.ref.note)) return 'no';
    return notes.length > 1 || p.cut || !p.resolved ? 'unsure' : 'yes';
  };
  for (const entry of entries.values()) {
    const { line, ref } = entry;
    const aimed = line.pointers.map(aims);
    if (!aimed.includes('yes')) {
      unknown ||= aimed.includes('unsure');
      continue;
    }
    const when = timing(line, recorded, 'replacement', asOf);
    if (when === 'unknown' || line.author.cut) {
      unknown = true;
      continue;
    }
    judged.add(refKey(ref));
    // Only a person's stated line approves. One without a day of its own confirms nothing,
    // and one that starts or is written down later does not hold yet.
    if (when !== 'visible' || !line.valid) continue;
    if (line.provenance !== 'stated' || line.author.kind !== 'human') continue;
    const fate = fateOf(entries, entry, asOf, recorded);
    const shown = { ...passage(ref, entry), of: target.ref };
    if (fate.by.length || fate.ended) {
      found.push({ ...shown, state: 'withdrawn', by: fate.by.map((one) => passage(one.ref, one)) });
    } else if (fate.unchecked) {
      unknown = true;
    } else {
      found.push({ ...shown, state: 'holds', by: [] });
    }
  }
  // An endorsement that held then and is not among the lines read now is missing data.
  if (kept.some((ref) => !judged.has(refKey(ref)))) unknown = true;
  return { found, unknown };
}

const holds = ({ found }: Judged) => found.some((one) => one.state === 'holds');

/** Whether the line itself is an answer somebody stands behind. */
const stated = ({ line }: Entry) => line.provenance === 'stated';

interface Walk {
  /** Every line on record that replaced the start, or replaced one of those. */
  replaced: Trail[];
  /** The lines at the ends that hold on the day. */
  standing: Entry[];
  unchecked: boolean;
  /** How the start itself stands. */
  start: Trail['state'];
}

function walk(reading: Reading, start: Entry): Walk {
  const { entries, asOf, recorded } = reading;
  const replaced: Trail[] = [];
  const standing: Entry[] = [];
  const seen = new Set<string>();
  let unchecked = false;
  let first: Trail['state'] = 'holds';
  const visit = (entry: Entry) => {
    const key = refKey(entry.ref);
    if (seen.has(key)) return;
    seen.add(key);
    const fate = fateOf(entries, entry, asOf, recorded);
    unchecked ||= fate.unchecked;
    const state = fate.by.length
      ? 'replaced'
      : fate.ended
        ? 'ended'
        : fate.unchecked
          ? 'unchecked'
          : 'holds';
    if (entry === start) first = state;
    else replaced.push({ ...passage(entry.ref, entry), state });
    if (state === 'holds') standing.push(entry);
    for (const next of fate.by) visit(next);
  };
  visit(start);
  return { replaced, standing, unchecked, start: first };
}

function refresh(reading: Reading, kept: Kept, dismissed: boolean): Refreshed {
  const { entries, asOf, recorded } = reading;
  const result = (status: Status, reason: Reason, more: Partial<Refreshed> = {}): Refreshed => ({
    kept,
    status,
    reason,
    asOf,
    recorded,
    replacements: [],
    approvals: [],
    ...more,
  });
  if (dismissed) return result('dismissed', 'dismissed');

  const readable = (ref: Reference) => {
    const entry = entries.get(refKey(ref));
    if (!entry || timing(entry.line, recorded, 'comparison', asOf) !== 'visible') return undefined;
    return passage(ref, entry).words ? entry : undefined;
  };
  const source = readable(kept.original);
  if (!source) return result('inaccessible', 'question');
  const original = passage(kept.original, source);
  const cited = readable(kept.answer);
  if (!cited) return result('inaccessible', 'answer', { original });

  const { replaced, standing, unchecked, start } = walk(reading, cited);
  const answer: Trail = { ...passage(kept.answer, cited), state: start };
  const own = endorsements(reading, cited, kept.approvals);
  const shown = { original, answer, replacements: replaced, approvals: own.found };
  if (unchecked) return result('inaccessible', 'replacement', shown);
  const [tip, ...others] = standing;
  if (!tip) return result('unresolved', 'ended', shown);
  if (others.length) return result('unresolved', 'competing-replacements', shown);

  const judged = tip === cited ? own : endorsements(reading, tip, []);
  const approvals = tip === cited ? own.found : [...own.found, ...judged.found];
  const all = { ...shown, approvals };
  const approved = stated(tip) ? 'stated' : holds(judged) ? 'endorsed' : undefined;
  if (approved) return result(tip === cited ? 'answered' : 'replaced', approved, all);
  // No approval was found. That is a finding only when nothing was left unread.
  if (judged.unknown) return result('inaccessible', 'approval', all);
  if (reading.incomplete) return result('inaccessible', 'incomplete', all);
  if (tip !== cited) return result('unresolved', 'unapproved-replacement', all);
  return result('unresolved', judged.found.length ? 'approval-withdrawn' : 'no-approval', all);
}

const days = ({ asOf, recorded = asOf }: Pick<RefreshInput, 'asOf' | 'recorded'>) =>
  isDay(asOf) && isDay(recorded);

/**
 * Each kept follow-up as this reading has it, in the order given. Nothing is stored or
 * written, and a dismissal is never opened again.
 */
export function refreshFollowups(input: RefreshInput): Refreshed[] {
  if (!days(input)) return [];
  const reading = readingOf(input);
  const dismissed = new Set(
    input.kept.filter((kept) => kept.disposition === 'dismissed').map(keptKey),
  );
  return input.kept.map((kept) => refresh(reading, kept, dismissed.has(keptKey(kept))));
}

/**
 * What to keep of a follow-up that is set aside or dismissed: one record for each answer
 * it shows as holding, with the endorsements of that answer that hold in this reading.
 */
export function keepFollowup(
  input: Omit<RefreshInput, 'kept'>,
  item: Pick<Followup, 'original' | 'kind' | 'evidence'>,
  disposition: Kept['disposition'] = 'deferred',
): Kept[] {
  if (!days(input)) return [];
  const reading = readingOf(input);
  const ref = ({ vault, note, line }: Reference): Reference => ({ vault, note, line });
  return item.evidence.flatMap((answer): Kept[] => {
    if (answer.role !== 'candidate' && answer.role !== 'resolution') return [];
    const entry = reading.entries.get(refKey(answer));
    if (!entry) return [];
    const approvals = endorsements(reading, entry, [])
      .found.filter((one) => one.state === 'holds')
      .map(ref);
    return [
      {
        original: ref(item.original),
        kind: item.kind,
        answer: ref(answer),
        approvals,
        disposition,
      },
    ];
  });
}
