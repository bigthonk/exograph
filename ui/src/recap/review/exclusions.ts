// The viewer's exclusions, held against everything the private recap shows. A claim that
// names or rests on something excluded goes as a whole, as one whose source is out of reach
// does. Where a rule could be read two ways it excludes.

import type { ObsLine } from '../../api/generated';
import type { History, NoteRecord, Topic } from '../../activity/milestones';
import {
  excludesCategory,
  excludesPath,
  excludesTarget,
  excludesText,
  type Rules,
} from '../../briefing/rediscovery/exclusions';
import type { ReviewInput } from '../periods';

export type Highlights = Pick<ReviewInput, 'evidence' | 'metrics' | 'readSource'>;

const any = (rules: Rules) =>
  rules.notes.size + rules.folders.length + rules.categories.size + rules.words.length > 0;

/** A line as it stands in a note: its category, and what it links to or cites. */
function excludesLine(rules: Rules, text: string): boolean {
  const category = /^\s*(?:[-*+]\s+)?\[([^[\]]+)\]/.exec(text)?.[1];
  return (
    excludesText(rules, text) ||
    (category !== undefined && excludesCategory(rules, category)) ||
    [...text.matchAll(/\[\[([^\]#|]+)/g)].some(([, target = '']) => excludesTarget(rules, target))
  );
}

export function withoutExcluded(input: Highlights, rules: Rules): Highlights {
  if (!any(rules)) return input;
  const { evidence, metrics = [], readSource } = input;
  return {
    evidence: evidence.filter((item) => !excludesText(rules, item.summary)),
    metrics: metrics.filter((record) => !excludesText(rules, record.measure)),
    // `../periods` drops a claim when any line behind it cannot be read.
    readSource: (loc) => {
      if (excludesPath(rules, loc.note)) return undefined;
      const line = readSource(loc);
      return line && !excludesLine(rules, line.excerpt) ? line : undefined;
    },
  };
}

function keeps(rules: Rules, note: NoteRecord, line: ObsLine): boolean {
  const number = line.loc.lines?.[0];
  const text = number === undefined ? undefined : note.text?.get(number);
  return !(
    excludesCategory(rules, line.category) ||
    line.sources.some((source) => excludesTarget(rules, source.target)) ||
    line.pointers.some((pointer) => excludesTarget(rules, pointer.target)) ||
    (text !== undefined && excludesLine(rules, text))
  );
}

/** What is left counts as not whole, so no milestone claims to be a first over a gap. */
export function historyWithout(history: History, rules: Rules): History {
  if (!any(rules)) return history;
  const { records, complete } = history.notes;
  const total = (notes: readonly NoteRecord[]) =>
    notes.reduce((n, { lines }) => n + lines.length, 0);
  const kept = records
    .filter((note) => !excludesPath(rules, note.path) && !excludesText(rules, note.title))
    .map((note) => ({ ...note, lines: note.lines.filter((line) => keeps(rules, note, line)) }));
  const whole = kept.length === records.length && total(kept) === total(records);
  return { ...history, notes: { ...history.notes, records: kept, complete: complete && whole } };
}

export function topicsWithout(topics: readonly Topic[], rules: Rules): readonly Topic[] {
  if (!any(rules)) return topics;
  return topics.filter(({ label }) => !excludesText(rules, label) && !excludesTarget(rules, label));
}
