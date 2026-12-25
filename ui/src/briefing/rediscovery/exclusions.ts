// What must never be offered: the notes and folders the person excluded on the card, and
// whatever the caller passes besides, such as a list of sensitive subjects. An excluded
// line is neither offered nor given as the reason for another, and a line that cites an
// excluded source is excluded with it. Where a rule could be read two ways it excludes.

import { inFolder, noteName } from '../scope';

/** Exclusions for one vault. Words are matched in any case, also inside longer words. */
export interface Exclusions {
  /** Paths of notes or sources. */
  notes?: readonly string[] | undefined;
  /** Folders, `sources/people` for example: everything at or below them. */
  folders?: readonly string[] | undefined;
  /** Categories of lines, as between their brackets. */
  categories?: readonly string[] | undefined;
  /** Words in a line, its note's title or path, or the title of what it cites. */
  words?: readonly string[] | undefined;
}

/** Several exclusions as one, in a form to match against. Equal rules have equal `key`s. */
export interface Rules {
  key: string;
  notes: ReadonlySet<string>;
  folders: readonly string[];
  categories: ReadonlySet<string>;
  words: readonly string[];
}

/**
 * What the same word is written with or without: accents, the vowel marks of Arabic, Hebrew
 * and Syriac, the stroke that stretches an Arabic word, and what is there but not to be
 * seen, such as a soft hyphen. Marks that make another word, as the vowels of Hindi do,
 * are not among them.
 */
const OPTIONAL =
  /[\u0300-\u036f\u0640\p{Default_Ignorable_Code_Point}]|(?=\p{M})[\p{scx=Arab}\p{scx=Hebr}\p{scx=Syrc}]/gu;
const plain = (text: string) => text.normalize('NFKD').replace(OPTIONAL, '');
/**
 * Text to compare: in any case, without accents and vowel marks, and with any run of white
 * space as one space. In capitals by way of small letters, which gives the forms of one
 * letter (the two small sigmas, the two sharp s) the same outcome.
 */
const fold = (text: string) => plain(plain(text).toLowerCase().toUpperCase()).replace(/\s+/g, ' ');
/** A path as notes have it: no slash at either end, no `./` before it. */
const clean = (path: string) => path.trim().replace(/^(?:\.?\/)+|\/+$/g, '');
/** A path that may lack its ending, as a citation may write it. */
const bare = (path: string) => clean(path).replace(/\.md$/i, '');

export function rulesOf(...all: readonly Exclusions[]): Rules {
  const gather = (name: keyof Exclusions, form: (text: string) => string) =>
    [...new Set(all.flatMap((one) => one[name] ?? []).map(form))].filter((t) => t !== '').sort();
  const notes = gather('notes', bare);
  const folders = gather('folders', clean);
  const categories = gather('categories', (text) => fold(text.trim()));
  const words = gather('words', (text) => fold(text.trim()));
  return {
    key: JSON.stringify([notes, folders, categories, words]),
    notes: new Set(notes),
    folders,
    categories: new Set(categories),
    words,
  };
}

export function excludesText(rules: Rules, ...texts: readonly string[]): boolean {
  return rules.words.some((word) => texts.some((text) => fold(text).includes(word)));
}

/** Whether a note or a source, by its path in the vault, is excluded. */
export function excludesPath(rules: Rules, path: string): boolean {
  return (
    rules.notes.has(bare(path)) ||
    rules.folders.some((folder) => inFolder(clean(path), folder)) ||
    excludesText(rules, path)
  );
}

/**
 * Whether what a line cites is excluded, as far as the citation itself says. It may give a
 * title: that of an excluded note is taken to be its file's name. The path a citation leads
 * to is looked at when the server has said it (check.ts).
 */
export function excludesTarget(rules: Rules, target: string): boolean {
  return (
    excludesPath(rules, target) ||
    [...rules.notes].some((path) => fold(noteName(path)) === fold(target))
  );
}

export function excludesCategory(rules: Rules, category: string): boolean {
  return rules.categories.has(fold(category.trim()));
}
