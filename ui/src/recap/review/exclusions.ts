// What the viewer may see and wants to see, held against everything the private recap shows.
// A claim that names or rests on something excluded, or on a vault out of reach, goes as a
// whole. Where a rule could be read two ways it excludes.

import type { NoteLoc, ObsLine, Provenance } from '../../api/generated';
import type { History, NoteRecord, Topic } from '../../activity/milestones';
import {
  excludesCategory,
  excludesPath,
  excludesTarget,
  excludesText,
  type Rules,
} from '../../briefing/rediscovery/exclusions';
import type { ReviewInput } from '../periods';

/** One line behind a claim, with what the exclusions are held against. */
export interface SourceLine {
  excerpt: string;
  provenance: Provenance;
  /** The title of its note. */
  title: string;
  /** The category between its brackets: `ObsLine.category`. */
  category: string;
  /** All that it cites, points to (`ObsLine.sources` and `ObsLine.pointers`) or links to. */
  cites: readonly Cited[];
}

/**
 * What a line cites. Undefined is what the host does not know, and withholds the line when an
 * exclusion could be about it. What is no note of the memory, such as code, a web address or
 * a note that is gone, is given as it is written, for both.
 */
export interface Cited {
  /** The path of the note it leads to. */
  note: string | undefined;
  title: string | undefined;
}

export type Highlights = Pick<ReviewInput, 'evidence' | 'metrics' | 'readSource'>;

const any = (rules: Rules) =>
  rules.notes.size + rules.folders.length + rules.categories.size + rules.words.length > 0;

function excludesCited(rules: Rules, { note, title }: Cited): boolean {
  const byWord = rules.words.length > 0;
  // A path can hold an excluded word too.
  const byPath = byWord || rules.notes.size > 0 || rules.folders.length > 0;
  return (
    (note === undefined ? byPath : excludesTarget(rules, note)) ||
    (title === undefined ? byWord : excludesText(rules, title))
  );
}

const linksOf = (text: string) =>
  [...text.matchAll(/\[\[([^\]#|]+)/g)].map(([, target = '']) => target);

/** A line as it stands in a note: its category, and what it links to or cites. */
function excludesLine(rules: Rules, text: string): boolean {
  const category = /^\s*(?:[-*+]\s+)?\[([^[\]]+)\]/.exec(text)?.[1];
  return (
    excludesText(rules, text) ||
    (category !== undefined && excludesCategory(rules, category)) ||
    linksOf(text).some((target) => excludesTarget(rules, target))
  );
}

export function withoutExcluded(
  input: Omit<Highlights, 'readSource'> & {
    readSource: (loc: NoteLoc) => SourceLine | undefined;
  },
  rules: Rules,
  readable: readonly string[],
): Highlights {
  const { evidence, metrics = [], readSource } = input;
  return {
    evidence: evidence.filter((item) => !excludesText(rules, item.summary)),
    metrics: metrics.filter((record) => !excludesText(rules, record.measure)),
    // `../periods` drops a claim when any line behind it cannot be read.
    readSource: (loc) => {
      if (!readable.includes(loc.vault) || excludesPath(rules, loc.note)) return undefined;
      const line = readSource(loc);
      if (!line) return undefined;
      const { excerpt, provenance, title, category, cites } = line;
      const out =
        excludesText(rules, title) ||
        excludesCategory(rules, category) ||
        cites.some((cited) => excludesCited(rules, cited)) ||
        excludesLine(rules, excerpt);
      return out ? undefined : { excerpt, provenance };
    },
  };
}

/** Finds what a citation leads to among the notes that were given, by path or by title. */
function finder(records: readonly NoteRecord[]) {
  const bare = (path: string) => path.replace(/\.md$/i, '');
  const known = new Map<string, NoteRecord[]>();
  for (const note of records)
    for (const name of new Set([bare(note.path), note.title])) {
      const key = JSON.stringify([note.vault, name]);
      known.set(key, [...(known.get(key) ?? []), note]);
    }
  return (
    vault: string,
    { target, resolved }: { target: string; resolved: boolean },
  ): readonly Cited[] => {
    if (!resolved || target.includes('://')) return [{ note: target, title: target }];
    const found = [bare(target), target].flatMap(
      (name) => known.get(JSON.stringify([vault, name])) ?? [],
    );
    return found.length > 0
      ? found.map(({ path, title }) => ({ note: path, title }))
      : [{ note: undefined, title: undefined }];
  };
}

function keeps(
  rules: Rules,
  find: ReturnType<typeof finder>,
  note: NoteRecord,
  line: ObsLine,
): boolean {
  const number = line.loc.lines?.[0];
  const text = number === undefined ? undefined : note.text?.get(number);
  return !(
    excludesCategory(rules, line.category) ||
    [
      ...line.sources,
      ...line.pointers,
      ...linksOf(text ?? '').map((target) => ({ target, resolved: true })),
    ].some(
      (to) =>
        excludesTarget(rules, to.target) ||
        find(note.vault, to).some((cited) => excludesCited(rules, cited)),
    ) ||
    // A line whose words nobody told may hold an excluded one.
    (text === undefined ? rules.words.length > 0 : excludesLine(rules, text))
  );
}

/**
 * What is left counts as not whole, so no milestone claims to be a first over a gap. Notes
 * out of reach are taken out first, and no exclusion that they match tells of them.
 */
export function historyWithout(
  history: History,
  rules: Rules,
  readable: readonly string[],
): History {
  if (!any(rules)) return history;
  const { complete } = history.notes;
  const records = history.notes.records.filter((note) => readable.includes(note.vault));
  const find = finder(records);
  const total = (notes: readonly NoteRecord[]) =>
    notes.reduce((n, { lines }) => n + lines.length, 0);
  const kept = records
    .filter((note) => !excludesPath(rules, note.path) && !excludesText(rules, note.title))
    .map((note) => ({
      ...note,
      lines: note.lines.filter((line) => keeps(rules, find, note, line)),
    }));
  const whole = kept.length === records.length && total(kept) === total(records);
  return { ...history, notes: { ...history.notes, records: kept, complete: complete && whole } };
}

export function topicsWithout(topics: readonly Topic[], rules: Rules): readonly Topic[] {
  if (!any(rules)) return topics;
  return topics.filter(({ label }) => !excludesText(rules, label) && !excludesTarget(rules, label));
}
