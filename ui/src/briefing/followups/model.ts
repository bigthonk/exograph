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

interface Passage extends Reference {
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

interface Entry {
  line: ObsLine;
  raw: string;
}

// Gate all three clocks before pairing. In particular a backdated answer was not known
// until its stamp. A month or year alone can't give the gap between the two writings.
function timing(line: ObsLine, day: string, purpose: 'comparison' | 'replacement' = 'comparison') {
  const written = line.written === undefined ? undefined : daysOf(line.written);
  const observed = line.date === undefined ? undefined : daysOf(line.date);
  if (
    (written && written.first > day) ||
    (observed && observed.first > day) ||
    (line.valid && line.valid.from > day)
  ) {
    return 'future';
  }
  if (
    line.cut ||
    line.loc.cut ||
    line.valid?.cut ||
    !written ||
    (purpose === 'comparison' ? written.first !== written.last : written.last > day) ||
    (line.date !== undefined && !observed) ||
    (line.valid && !isDay(line.valid.from))
  ) {
    return 'unknown';
  }
  return 'visible';
}

function passage(ref: Reference, entry: Entry): Passage {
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

/** Review suggestions only. No state, writes, or choice of a winner by recency. */
export function buildFollowups({ project, asOf, work }: FollowupInput): Followup[] {
  if (!isDay(asOf)) return [];
  const entries = new Map<string, Entry>();
  for (const note of project.notes) {
    if (!inScope(project.scope, note.vault, note.path)) continue;
    for (const line of note.lines) {
      const loc = line.loc;
      if (loc.vault !== note.vault || loc.note !== note.path || !loc.line_id || !loc.lines) {
        continue;
      }
      const raw = note.text.get(loc.lines[0]);
      if (!raw) continue;
      const key = refKey({ vault: note.vault, note: note.path, line: loc.line_id });
      entries.set(key, { line, raw });
    }
  }

  function standing({ line, raw }: Entry) {
    const by = line.superseded_by ?? [];
    // valid.to can be derived from a *later writing*, even one backdated into
    // this view. Only an explicit end on the original is independent of that writing.
    if (line.valid?.to && line.valid.to <= asOf && (!by.length || parseLine(raw).effective?.to)) {
      return 'withdrawn';
    }
    let unknown = false;
    for (const loc of by) {
      const replacement =
        loc.line_id && entries.get(refKey({ vault: loc.vault, note: loc.note, line: loc.line_id }));
      if (!replacement || loc.cut || replacement.line.loc.checksum !== loc.checksum) {
        unknown = true;
        continue;
      }
      // A replacement needs no day gap. Once the entire stamp period has
      // passed we can tell that it was written by the cutoff.
      const when = timing(replacement.line, asOf, 'replacement');
      if (when === 'visible') return 'withdrawn';
      if (when === 'unknown') unknown = true;
    }
    return unknown ? 'unchecked' : 'current';
  }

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
