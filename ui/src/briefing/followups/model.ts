import type { ObsLine } from '../../api/generated';
import { parseLine } from '../../provenance';
import type { Item } from '../digest';
import type { Loaded } from '../load';
import { inScope } from '../scope';
import { daysOf, isDay } from '../time';

export type Reference = Pick<Item, 'vault' | 'note' | 'line'>;

/** Supplied relationships, scoped to one original. Never guess intent from age or wording. */
export interface Unfinished {
  original: Reference;
  kind: 'question' | 'paused-proposal' | 'unfinished-decision';
  answers: readonly {
    ref: Reference;
    /** Equal for the same answer. Different values mean mutually exclusive alternatives. */
    position: string;
    /** Only when this observation explicitly records a resolution of this work. */
    resolves?: true;
  }[];
}

export interface FollowupInput {
  /** A fresh reading with this viewer's access, including replacements within the project. */
  project: Pick<Loaded, 'scope' | 'notes' | 'gaps'>;
  asOf: string;
  work: readonly Unfinished[];
}

export interface Passage extends Reference {
  words: string;
  written: string;
  from: string | undefined;
  /** Inspector cannot select this line with a validity filter. */
  currentNoteOnly: boolean;
  provenance: ObsLine['provenance'];
}

export interface Evidence extends Passage {
  daysLater: number;
  role: 'candidate' | 'resolution' | 'withdrawn' | 'unchecked';
  caution?: string;
}

export interface Followup {
  original: Passage;
  originalState: 'current' | 'withdrawn' | 'unchecked';
  kind: Unfinished['kind'];
  asOf: string;
  status: 'open' | 'candidate' | 'resolution' | 'conflict' | 'review';
  evidence: Evidence[];
}

export const refKey = ({ vault, note, line }: Reference) => JSON.stringify([vault, note, line]);

export interface Entry {
  ref: Reference;
  line: ObsLine;
  raw: string;
}

/**
 * The server shortened the line or a part of it to the byte cap (contract 3.2), so a
 * member may have been left out.
 */
export const isShortened = (line: ObsLine): boolean =>
  line.cut === true ||
  line.loc.cut === true ||
  line.author.cut === true ||
  line.valid?.cut === true ||
  line.pointers.some((p) => p.cut === true);

// Gate all three clocks before pairing. In particular a backdated answer was not known
// until its stamp. A month or year alone can't give the gap between the two writings.
// `day` is what was on record. `effective` is the day the line must apply on: the same
// day here, and an earlier one when `./refresh` reads later writing for a fixed day. Then
// a line without a day of its own starts on the day it was written down, as
// `examples/current-answer` reads it, and a stamp of a month does not say which day that
// was. A line the server shortened may have a day that was left out, so its stamp alone
// does not put it later.
export function timing(
  line: ObsLine,
  day: string,
  purpose: 'comparison' | 'replacement' = 'comparison',
  effective: string = day,
) {
  const written = line.written === undefined ? undefined : daysOf(line.written);
  const observed = line.date === undefined ? undefined : daysOf(line.date);
  const undated = !line.valid;
  if (
    (written && written.first > day) ||
    (observed && observed.first > day) ||
    (line.valid && line.valid.from > effective) ||
    (undated && !isShortened(line) && written && written.first > effective)
  ) {
    return 'future';
  }
  if (
    line.cut ||
    line.loc.cut ||
    line.valid?.cut ||
    !written ||
    (purpose === 'comparison' ? written.first !== written.last : written.last > day) ||
    (undated && written.last > effective) ||
    (line.date !== undefined && !observed) ||
    (line.valid && !isDay(line.valid.from))
  ) {
    return 'unknown';
  }
  return 'visible';
}

export function passage(ref: Reference, entry: Pick<Entry, 'line' | 'raw'>): Passage {
  const { line, raw } = entry;
  // Project only these fields. A digest item may also carry current links and private text.
  return {
    vault: ref.vault,
    note: ref.note,
    line: ref.line,
    words: parseLine(raw).body,
    written: line.written ?? '',
    from: line.valid?.from,
    currentNoteOnly: line.valid?.to !== undefined && line.valid.to <= line.valid.from,
    provenance: line.provenance,
  };
}

// Ignore trivial rewordings of the prompt without erasing a sign, decimal or other
// punctuation that might distinguish two answers.
const wording = (text: string) => text.toLowerCase().replace(/[.?!\s]+$/u, '');

function caution(line: ObsLine): string | undefined {
  if (line.sources.some((s) => !s.resolved || s.cut)) return 'A citation is unavailable.';
  if (line.anchors.some((a) => a.drift !== 'none' || a.cut)) return 'Check the cited code.';
  if (!line.sources.length && !line.anchors.length && !line.unsourced)
    return 'No citation to check.';
  if (line.provenance !== 'stated') return 'This is not a stated answer.';
  return undefined;
}

/** A reading with a gap in its notes or their listing: other lines may exist. */
export const isIncomplete = (gaps: FollowupInput['project']['gaps']) =>
  gaps.some(
    (gap) =>
      gap.kind !== 'queue' && (gap.kind !== 'cut' || gap.what === 'note' || gap.what === 'listing'),
  );

type ReadNote = FollowupInput['project']['notes'][number];

/** A line of a note with its id and text, when the reading has both. */
export function identify(note: ReadNote, line: ObsLine): Entry | undefined {
  const loc = line.loc;
  if (loc.vault !== note.vault || loc.note !== note.path || !loc.line_id || !loc.lines) {
    return undefined;
  }
  const raw = note.text.get(loc.lines[0]);
  if (!raw) return undefined;
  return { ref: { vault: note.vault, note: note.path, line: loc.line_id }, line, raw };
}

/** Every identified line of the reading that is in its scope, by `refKey`. */
export function indexLines(project: FollowupInput['project']): Map<string, Entry> {
  const entries = new Map<string, Entry>();
  for (const note of project.notes) {
    if (!inScope(project.scope, note.vault, note.path)) continue;
    for (const line of note.lines) {
      const entry = identify(note, line);
      if (entry) entries.set(refKey(entry.ref), entry);
    }
  }
  return entries;
}

/**
 * Every line whose id the reading has, with or without its text: enough to tell which
 * line is meant and when it was written down, though not to show it.
 */
export function knownLines(project: FollowupInput['project']): Map<string, ObsLine> {
  const known = new Map<string, ObsLine>();
  for (const note of project.notes) {
    for (const line of note.lines) {
      const { vault, note: path, line_id: id } = line.loc;
      if (vault !== note.vault || path !== note.path || !id) continue;
      known.set(refKey({ vault, note: path, line: id }), line);
    }
  }
  return known;
}

/** What ends a line by `asOf`, from what was written down by `recorded`. */
export interface Fate {
  /** Its own end has passed. */
  ended: boolean;
  /** The replacements that are on record and have started. */
  by: Entry[];
  /** A replacement that is not in the reading, was cut, or has no day to place it by. */
  unchecked: boolean;
}

export function fateOf(
  entries: ReadonlyMap<string, Entry>,
  { line, raw }: Pick<Entry, 'line' | 'raw'>,
  asOf: string,
  /** For `./refresh`: what was written down by another day, and every line it can tell. */
  later?: { recorded: string; known: ReadonlyMap<string, ObsLine> },
): Fate {
  const named = line.superseded_by ?? [];
  // valid.to can be derived from a *later writing*, even one backdated into
  // this view. Only an explicit end on the original is independent of that writing.
  const ended = Boolean(
    line.valid?.to && line.valid.to <= asOf && (!named.length || parseLine(raw).effective?.to),
  );
  const by: Entry[] = [];
  let unchecked = false;
  for (const loc of named) {
    const key = loc.line_id && refKey({ vault: loc.vault, note: loc.note, line: loc.line_id });
    const replacement = key ? entries.get(key) : undefined;
    if (later && key) {
      // A line that was written down or starts later replaces nothing yet. Its id and
      // its stamp say so, whether or not its text was read.
      const told = later.known.get(key);
      if (told && timing(told, later.recorded, 'replacement', asOf) === 'future') continue;
    }
    if (!replacement || loc.cut || replacement.line.loc.checksum !== loc.checksum) {
      unchecked = true;
      continue;
    }
    // A replacement needs no day gap. Once the entire stamp period has
    // passed we can tell that it was written by the cutoff.
    if (!later) {
      const when = timing(replacement.line, asOf, 'replacement');
      if (when === 'visible') by.push(replacement);
      if (when === 'unknown') unchecked = true;
      continue;
    }
    // A shortened replacement may lack what names its own replacement.
    const when = timing(replacement.line, later.recorded, 'replacement', asOf);
    if (when === 'visible' && !isShortened(replacement.line)) by.push(replacement);
    else unchecked = true;
  }
  return { ended, by, unchecked };
}

/** Review suggestions only. No state, writes, or choice of a winner by recency. */
export function buildFollowups({ project, asOf, work }: FollowupInput): Followup[] {
  if (!isDay(asOf)) return [];
  const entries = indexLines(project);
  const standing = (entry: Entry) => {
    const fate = fateOf(entries, entry, asOf);
    if (fate.ended || fate.by.length) return 'withdrawn';
    return fate.unchecked ? 'unchecked' : 'current';
  };

  const followups: Followup[] = [];
  for (const item of work) {
    const source = entries.get(refKey(item.original));
    if (!source || timing(source.line, asOf) !== 'visible') continue;
    const original = passage(item.original, source);
    if (!original.words) continue;
    const evidence: Evidence[] = [];
    const positions = new Set<string>();
    const seen = new Set<string>();
    for (const { ref, position, resolves } of item.answers) {
      const key = refKey(ref);
      const entry = entries.get(key);
      if (!entry || seen.has(key) || timing(entry.line, asOf) !== 'visible') continue;
      seen.add(key);
      const answer = passage(ref, entry);
      if (
        !answer.words ||
        answer.written <= original.written ||
        entry.line.category === 'question' ||
        wording(answer.words) === wording(original.words)
      ) {
        continue;
      }
      const state = standing(entry);
      const warning = caution(entry.line);
      if (state === 'current') positions.add(position);
      evidence.push({
        ...answer,
        daysLater: (Date.parse(answer.written) - Date.parse(original.written)) / 86400000,
        role: state !== 'current' ? state : resolves && !warning ? 'resolution' : 'candidate',
        ...(warning
          ? { caution: warning }
          : entry.line.unsourced
            ? { caution: 'Owner statement without an external citation.' }
            : {}),
      });
    }
    // A resolution can replace the original and then be withdrawn. Keep both
    // for review without claiming the withdrawal reopened the original.
    const originalState = standing(source);
    if (!evidence.length && originalState === 'withdrawn') continue;
    let status: Followup['status'] = 'open';
    if (positions.size > 1) status = 'conflict';
    else if (originalState === 'unchecked' || evidence.some((e) => e.role === 'unchecked'))
      status = 'review';
    else if (evidence.some((e) => e.role === 'resolution')) status = 'resolution';
    else if (positions.size) status = 'candidate';
    else if (originalState === 'withdrawn') status = 'review';
    followups.push({
      original,
      originalState,
      kind: item.kind,
      asOf,
      evidence,
      status,
    });
  }
  return followups;
}
