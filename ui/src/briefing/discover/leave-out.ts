// What a person left out, held against everything the panel shows. Two modules remember
// such choices: the daily memory (notes and folders, with the caller's own exclusions) and
// Themes and gaps (topics). Each keeps to its own; here both count for every part.

import { parseLine } from '../../provenance';
import type { Loaded } from '../load';
import { isExcluded, type LineAt } from '../rediscovery/candidates';
import type { LineRef } from '../memory';
import { excludesPath, excludesText, type Rules } from '../rediscovery/exclusions';
import { topicsOf, wordsOf } from '../themes/words';

export interface LeftOut {
  /** The caller's exclusions and the person's notes and folders. */
  rules: Rules;
  /** The topics the person excluded, by key (`../themes/choices.ts`). */
  topics: readonly string[];
  /**
   * The notes and sources of the vault: title by path. A citation can give a title, and only
   * this list says which file that is. Without it a citation is judged by its words alone.
   */
  places?: ReadonlyMap<string, string> | undefined;
}

/** Whether a rule may turn on where a citation leads. */
export const needsPlaces = ({ rules }: LeftOut) =>
  rules.notes.size + rules.folders.length + rules.words.length > 0;

type Places = NonNullable<LeftOut['places']>;
const indexes = new WeakMap<Places, Map<string, Array<[path: string, title: string]>>>();

/** What a citation can mean: every path that has this title or is written so. */
function placesOf(places: Places, target: string): ReadonlyArray<[path: string, title: string]> {
  let index = indexes.get(places);
  if (!index) {
    index = new Map();
    for (const [path, title] of places) {
      const names = [path, path.replace(/\.md$/, ''), title].map((name) => name.toLowerCase());
      for (const name of new Set(names)) {
        const known = index.get(name);
        if (known) known.push([path, title]);
        else index.set(name, [[path, title]]);
      }
    }
    indexes.set(places, index);
  }
  return index.get(target.toLowerCase()) ?? [];
}

/** Whether a line cites what the rules exclude. A citation nobody can place counts as one. */
function citesLeftOut({ record }: LineAt, leftOut: LeftOut): boolean {
  const { rules, places } = leftOut;
  if (!places || !needsPlaces(leftOut)) return false;
  return record.sources.some(({ target }) => {
    const cited = placesOf(places, target);
    return (
      cited.length === 0 ||
      cited.some(([path, title]) => excludesPath(rules, path) || excludesText(rules, title))
    );
  });
}

const holdsTopic = (raw: string, topics: readonly string[]) => {
  if (topics.length === 0) return false;
  const held = topicsOf(wordsOf(parseLine(raw).body));
  return topics.some((topic) => held.has(topic));
};

/** Whether the rules exclude a line: by itself, or by what it cites. */
const isRuledOut = (at: LineAt, leftOut: LeftOut) =>
  isExcluded(at, leftOut.rules) || citesLeftOut(at, leftOut);

export function isLeftOut(at: LineAt, leftOut: LeftOut): boolean {
  return isRuledOut(at, leftOut) || holdsTopic(at.raw, leftOut.topics);
}

/** The reading with only the lines `keep` holds to. The same object when that is all of them. */
function keepLines(loaded: Loaded, keep: (at: LineAt) => boolean): Loaded {
  let touched = 0;
  const notes = loaded.notes.map((note) => {
    const lines = note.lines.filter((record) => {
      const number = record.loc.lines?.[0];
      const raw = number === undefined ? undefined : note.text.get(number);
      // A line that cannot be told whole cannot be held against anything: it goes too.
      if (number === undefined || raw === undefined) return false;
      const id = record.loc.line_id ?? '';
      return keep({ note: note.path, title: note.title, id, number, record, raw });
    });
    if (lines.length === note.lines.length) return note;
    touched += 1;
    return { ...note, lines };
  });
  if (touched === 0) return loaded;
  // The parts below say "missing" only of a whole reading. To them, this is not one.
  return {
    ...loaded,
    notes,
    gaps: [...loaded.gaps, { kind: 'unread', count: touched, watched: touched }],
  };
}

/** The reading without what the rules exclude. Themes and gaps leaves out the topics itself. */
export function withoutExcluded(loaded: Loaded, leftOut: LeftOut): Loaded {
  return keepLines(loaded, (at) => !isRuledOut(at, leftOut));
}

/** The reading without anything the person left out. */
export function withoutLeftOut(loaded: Loaded, leftOut: LeftOut): Loaded {
  return keepLines(loaded, (at) => !isLeftOut(at, leftOut));
}

/**
 * The reading for the daily memory, which knows the rules by what a citation says, but not
 * the topics nor where a citation leads. A contradiction stays in it whatever it holds: the
 * memory never quotes one, and has to know that a line is disputed. Without the day it was
 * written it is no reason to offer another line.
 */
export function forMemory(loaded: Loaded, leftOut: LeftOut): Loaded {
  const isOut = (at: LineAt) => holdsTopic(at.raw, leftOut.topics) || citesLeftOut(at, leftOut);
  const kept = keepLines(loaded, (at) => at.record.category === 'contradiction' || !isOut(at));
  return {
    ...kept,
    notes: kept.notes.map((note) => ({
      ...note,
      lines: note.lines.map((record) => {
        if (record.category !== 'contradiction') return record;
        const number = record.loc.lines?.[0] ?? 0;
        const raw = note.text.get(number) ?? '';
        const id = record.loc.line_id ?? '';
        if (!isOut({ note: note.path, title: note.title, id, number, record, raw })) return record;
        const undated = { ...record };
        delete undated.written;
        return undated;
      }),
    })),
  };
}

/** The reading without some lines, such as those found to be disputed since it was made. */
export function withoutLines(loaded: Loaded, refs: readonly LineRef[]): Loaded {
  if (refs.length === 0) return loaded;
  return keepLines(loaded, ({ note, id }) => !refs.some((r) => r.note === note && r.line === id));
}
