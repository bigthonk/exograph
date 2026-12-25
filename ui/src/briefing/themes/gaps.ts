// Where the evidence of a project is thin, held against what the project itself asks for:
// a goal it states (`[goal]`), a question it leaves open (`[question]`), or an item of a
// checklist the caller names. Nothing else is held to need evidence, so a project that
// asks for nothing has no gaps.
//
// A line is about an expectation when it has enough of its words, or points at its line.
// That is all it says: not that the line answers the question or meets the goal. And it
// speaks only of the notes in the reading. Where that was cut short, a missing thing is
// "unknown", never "missing"; what the reader may not read is not known here and is
// never hinted at. Pure functions.

import { isDefect, textParts, worstDrift } from '../../provenance';
import type { Loaded } from '../load';
import {
  byPlace,
  entriesOf,
  peopleIn,
  projectWords,
  sourcesOf,
  speakerOf,
  type Entry,
  type LineAt,
  type Origin,
} from './lines';
import { exampleOf, holds, type Example } from './themes';
import { topicsOf, wordsOf } from './words';

/** The separate sources an expectation needs when it does not say. */
export const NEEDED = 2;

/** A checklist somebody named, such as a release's. */
export interface Checklist {
  name: string;
  items: ReadonlyArray<{
    /** Unique in the checklist. */
    id: string;
    text: string;
    /** The separate sources it needs, at least 1; `NEEDED` when absent. */
    sources?: number;
  }>;
}

/** What asks for evidence. */
export interface Expectation {
  /** What it is remembered by when a person dismisses it. */
  key: string;
  /** The same for each copy of its line in another note. */
  also: string[];
  kind: 'goal' | 'question' | 'checklist';
  text: string;
  /** Where it is written: a line of the project, or the name of the checklist. */
  from: (LineAt & { title: string }) | { checklist: string };
  /** The separate sources it needs. */
  needs: number;
  /** The words looked for, and how many of them a line has to have. */
  words: string[];
  enough: number;
}

export type Verdict =
  /** Nothing in the project is about it. */
  | 'missing'
  /** Lines are about it, none counts, and at least one did before it went stale. */
  | 'stale'
  /** Lines are about it, from fewer separate sources than it needs. */
  | 'thin'
  /** Nothing is about it in what was read, and not everything was read. */
  | 'unknown';

/** What one line is worth as evidence. */
export type Worth =
  | 'counts'
  /** It was replaced, it ended, or what it cites changed or is not there. */
  | 'stale'
  /** A guess, a line that cites nothing, or one replaced before it applied. */
  | 'weak'
  /** It applies from a later day. */
  | 'later';

export interface Evidence extends Example {
  worth: Worth;
  /** Why it does not count, as words; empty when it does. */
  why: string;
}

export interface EvidenceGap {
  expectation: Expectation;
  verdict: Verdict;
  /** The separate sources of the lines that count. */
  sources: Origin[];
  /** The lines about it, those that count first, then the newest. */
  lines: Evidence[];
  /** Lines about it that hold a topic the person excluded: counted, and not shown. */
  unshown: number;
}

export interface Gaps {
  gaps: EvidenceGap[];
  /** Expectations with lines from enough separate sources. */
  covered: Expectation[];
  /** Expectations with no word to look for, and no line that points at them. */
  unchecked: Expectation[];
  /** How many hold a topic the person excluded, and are left out. */
  excluded: number;
  /** Not every note of the project was read to its end: more may be there. */
  partial: boolean;
}

export interface GapOptions {
  /** The day the view shows. A later line is left out. */
  day: string;
  checklists?: readonly Checklist[];
  /** Topics never to show, by key. An expectation that holds one is left out. */
  excluded?: readonly string[];
}

/** Whether the reading left out notes, or lines of them. */
export function isPartial(loaded: Loaded): boolean {
  return loaded.gaps.some(
    (gap) =>
      gap.kind === 'listing' ||
      gap.kind === 'unread' ||
      gap.kind === 'note' ||
      (gap.kind === 'cut' && (gap.what === 'listing' || gap.what === 'note')),
  );
}

/** Lines that ask, dispute or point at a line, and give no evidence themselves. */
const NO_EVIDENCE = new Set(['goal', 'question', 'contradiction', 'endorsed']);

const DRIFTED = {
  changed: 'the code it cites changed',
  gone: 'the code it cites is gone',
  unresolved: 'the code it cites cannot be compared',
} as const;

interface Weight {
  worth: Worth;
  why: string;
  from: Origin[];
}

const no = (worth: Worth, why: string): Weight => ({ worth, why, from: [] });

function judge(entry: Entry): Weight {
  const own = weigh(entry);
  // What never was evidence did not stop being it.
  if (own.worth === 'weak') return own;
  if (entry.calledOff) return no('weak', 'a newer line replaced it before it applied');
  if (entry.standing === 'replaced') return no('stale', 'a newer line replaces it');
  if (entry.standing === 'ended') return no('stale', 'it no longer applies');
  if (entry.standing === 'later') return no('later', 'it applies from a later day');
  return own;
}

/** What a line is worth by what it cites, whenever it applies. */
function weigh(entry: Entry): Weight {
  const { record } = entry;
  if (record.provenance === 'hunch') return no('weak', 'it is a hunch');
  // Each source that was found and each piece of code that still holds counts by itself.
  const code = record.anchors.flatMap<Origin>(({ anchor, drift }) => {
    if (drift !== 'none') return [];
    const title = anchor.replace(/^code:\/\//, '').replace(/(?:#.*)?@[0-9a-f]+$/, '');
    return [{ key: `code\n${title}`, kind: 'code', title }];
  });
  const from = [...sourcesOf(record), ...code];
  if (from.length > 0) return { worth: 'counts', why: '', from };
  const drift = worstDrift(record.anchors);
  if (drift !== undefined && drift !== 'none') return no('stale', DRIFTED[drift]);
  if (record.sources.length > 0) return no('stale', 'the source it cites was not found');
  if (record.provenance === null) return no('weak', 'it does not say how it is known');
  if (isDefect(record)) return no('weak', 'it cites nothing and does not say where it was said');
  // What is left has the marker that stands for a source: a person's own word for it.
  // However often they said it, and whoever wrote it down, one person is one source.
  const speaker = speakerOf(entry);
  return record.provenance === 'stated' && speaker !== undefined
    ? { worth: 'counts', why: '', from: [{ key: `person\n${speaker}`, kind: 'person' }] }
    : no('weak', 'it cites nothing and is not a person’s own statement');
}

/** An expectation, and what a wiki link to its line, or to a copy of it, names. */
interface Asked {
  expectation: Expectation;
  pointers: readonly string[];
}

/** What the project and the checklists ask for, each once. */
function expectationsOf(
  entries: readonly Entry[],
  checklists: readonly Checklist[],
  leave: ReadonlySet<string>,
): Asked[] {
  const asked: Array<{
    expectation: Omit<Expectation, 'words' | 'enough'>;
    pointers: string[];
  }> = [];
  for (const kind of ['goal', 'question'] as const) {
    const met = new Map<string, { also: string[]; pointers: string[] }>();
    for (const entry of [...entries].sort(byPlace)) {
      const { vault, note, line, title, body: text } = entry;
      if (entry.record.category !== kind) continue;
      // Settled or withdrawn, or not asked yet.
      if (['replaced', 'ended', 'later'].includes(entry.standing)) continue;
      // The same question copied to another note is asked once, and pointed at in both.
      const pointer = `${title}#^${line}`;
      const key = JSON.stringify([kind, note, line]);
      const first = met.get(text.toLowerCase());
      if (first) {
        first.also.push(key);
        first.pointers.push(pointer);
        continue;
      }
      const also: string[] = [];
      const pointers = [pointer];
      met.set(text.toLowerCase(), { also, pointers });
      const from = { vault, note, line, title };
      asked.push({ expectation: { key, also, kind, text, from, needs: NEEDED }, pointers });
    }
  }
  for (const { name, items } of checklists) {
    for (const { id, text, sources } of items) {
      const needs = Math.max(1, Math.ceil(sources ?? NEEDED));
      const key = JSON.stringify(['checklist', name, id]);
      asked.push({
        expectation: { key, also: [], kind: 'checklist', text, from: { checklist: name }, needs },
        pointers: [],
      });
    }
  }
  return asked.map(({ expectation: one, pointers }) => {
    const terms = new Map(
      wordsOf(one.text).flatMap(({ term, shown }) => (leave.has(term) ? [] : [[term, shown]])),
    );
    // One or two words are all needed; of more, half, and never fewer than two.
    const enough = terms.size <= 2 ? terms.size : Math.max(2, Math.ceil(terms.size / 2));
    return { expectation: { ...one, words: [...terms.values()], enough }, pointers };
  });
}

/** Where the project's evidence is missing, stale or thin for what it asks for. */
export function findGaps(
  loaded: Loaded,
  { day, checklists = [], excluded = [] }: GapOptions,
): Gaps {
  const entries = entriesOf(loaded, day);
  const partial = isPartial(loaded);
  // Neither a person's name nor the project's own tells what a line is about.
  const leave = new Set([...peopleIn(entries, loaded.scope), ...projectWords(loaded.scope)]);
  const lines = entries.filter((entry) => !NO_EVIDENCE.has(entry.record.category));
  const holders = new Map<string, Entry[]>();
  for (const entry of lines) {
    for (const term of new Set(entry.words.map((word) => word.term))) {
      const held = holders.get(term);
      if (held) held.push(entry);
      else holders.set(term, [entry]);
    }
  }
  const pointing = new Map<string, Entry[]>();
  for (const entry of lines) {
    if (!entry.body.includes('#^')) continue;
    for (const part of textParts(entry.body)) {
      if (part.kind !== 'link') continue;
      // `[[Title#^id|shown]]` points at the same line as `[[Title#^id]]`.
      const target = (part.target.split('|')[0] ?? '').trim();
      pointing.set(target, [...(pointing.get(target) ?? []), entry]);
    }
  }

  const result: Gaps = { gaps: [], covered: [], unchecked: [], excluded: 0, partial };
  for (const { expectation, pointers } of expectationsOf(entries, checklists, leave)) {
    const { enough, needs } = expectation;
    const asked = wordsOf(expectation.text);
    if (holds({ topics: topicsOf(asked) }, excluded)) {
      result.excluded += 1;
      continue;
    }
    const terms = new Set(asked.map((word) => word.term).filter((term) => !leave.has(term)));
    const shared = new Map<Entry, number>();
    for (const entry of [...terms].flatMap((term) => holders.get(term) ?? [])) {
      shared.set(entry, (shared.get(entry) ?? 0) + 1);
    }
    const found = new Set([...shared].flatMap(([entry, n]) => (n >= enough ? [entry] : [])));
    for (const entry of pointers.flatMap((pointer) => pointing.get(pointer) ?? [])) {
      found.add(entry);
    }
    if (enough === 0 && found.size === 0) {
      result.unchecked.push(expectation);
      continue;
    }
    const about = [...found].map((entry) => ({ entry, ...judge(entry) }));
    const sources = new Map(about.flatMap((a) => a.from).map((origin) => [origin.key, origin]));
    if (sources.size >= needs) {
      result.covered.push(expectation);
      continue;
    }
    const shown = about
      .filter(({ entry }) => !holds(entry, excluded))
      .sort(
        (a, b) =>
          Number(b.worth === 'counts') - Number(a.worth === 'counts') ||
          ((a.entry.day ?? '') < (b.entry.day ?? '') ? 1 : -1) *
            Number(a.entry.day !== b.entry.day) ||
          byPlace(a.entry, b.entry),
      );
    result.gaps.push({
      expectation,
      verdict:
        about.length === 0
          ? partial
            ? 'unknown'
            : 'missing'
          : sources.size === 0 && about.some((a) => a.worth === 'stale')
            ? 'stale'
            : 'thin',
      sources: [...sources.values()],
      lines: shown.map(({ entry, worth, why }) => ({ ...exampleOf(entry), worth, why })),
      unshown: about.length - shown.length,
    });
  }
  return result;
}
