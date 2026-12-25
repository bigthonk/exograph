// The words of a note line that can name a topic. Plain rules, no model and no list of
// known topics: what a theme is called is a word or two adjacent words of the lines.

import { textParts } from '../../provenance';

/** One word of a line that can name a topic. */
export interface Word {
  /** The form words are compared in: lower case, without a plural ending. */
  term: string;
  /** As the line has it. */
  shown: string;
  /** It directly follows the word before it in the list, with a space or a hyphen between. */
  joined: boolean;
}

/**
 * Words that name no topic: English function words, and the verbs notes are full of. The
 * list is English only. In another language, `findThemes` drops a word that is in more
 * than half of the lines, and a person can exclude the rest.
 */
const STOP = new Set(
  `a about above after again against all almost already also although always am an and another
  any anybody anyone anything are aren around as ask asked asks at away back be became because
  become becomes been before being below best better between both but by came can cannot come
  comes could couldn current currently did didn do does doesn doing don done down due during each
  either else enough etc even ever every everybody everyone everything few first for from full
  get gets getting give given gives go goes going gone good got had hadn has hasn have haven
  having he hence her here hers him his how however i if in instead into is isn it its itself
  just keep keeps kept knew know known knows last later least less let like likely long made
  make makes many may maybe me mean means might mine more most much must my need needed needs
  neither never new next no nobody none nor not note noted notes nothing now of off often old on
  once one only onto or other others our ours out over own per perhaps please possible put
  quite rather really replace replaced replaces said same saw say says second see seem seems
  seen set several shall she should shouldn since so some somebody someone something soon still
  such take taken takes tell than that the their theirs them then there therefore these they
  thing things think third this those though three through thus to today together tomorrow too
  took toward two under unless until up upon us use used uses using very via want wanted wants
  was wasn way we well went were weren what whatever when where whether which while who whom
  whose why will with within without won would wouldn yes yesterday yet you your yours`
    .split(/\s+/)
    .filter((word) => word !== ''),
);

/**
 * A word without its plural ending: `boxes` and `box`, `caches` and `cache`, `cookies` and
 * `cookie`, `deliveries` and `delivery` have one stem. By the ending alone: `mice` stays.
 * Only a key (`cach`): a person is shown the word as written.
 */
function stem(word: string): string {
  const one =
    word.length > 3 && word.endsWith('s') && !/(?:ss|us|is)$/.test(word) ? word.slice(0, -1) : word;
  if (one.endsWith('ie')) return `${one.slice(0, -2)}y`;
  return /(?:s|x|z|ch|sh)e$/.test(one) ? one.slice(0, -1) : one;
}

/** A word's form for comparison. */
export function termOf(word: string): string {
  return stem(word.normalize('NFKC').toLowerCase());
}

/** Whether a word is a number, a date, a hash, an id: more than one digit, or a digit first. */
function isNumber(word: string): boolean {
  return /^\p{N}|\p{N}.*\p{N}/u.test(word);
}

/**
 * Whether a word can be part of a topic. Numbers, dates, hashes and ticket ids cannot; one
 * digit is allowed in a name (`S3`, `k8s`, `OAuth2`). Of two letters, only an abbreviation
 * in capitals is.
 */
function names(word: string): boolean {
  if (isNumber(word)) return false;
  if (STOP.has(word.toLowerCase()) || STOP.has(termOf(word))) return false;
  const length = Array.from(word).length;
  return length > 2 || (length === 2 && /^\p{L}\p{N}$|^\p{Lu}+$/u.test(word));
}

/**
 * What a line says, as plain text. A wiki link counts as the words it shows. Left out
 * whole: `code://` anchors, addresses, `@names`, and a pointer to a line
 * (`[[Title#^id]]`), which names the note a line replaces or endorses and is not something
 * the line says.
 */
function plain(body: string): string {
  const text = textParts(body)
    .map((part) => {
      if (part.kind === 'text') return part.text;
      if (part.kind === 'anchor' || /#\^[0-9a-f]{12}\s*(?:\||$)/.test(part.target)) return ' . ';
      const [target = '', alias] = part.target.split('|');
      return alias ?? target;
    })
    .join('')
    .normalize('NFKC');
  const address = text.includes('://')
    ? text.replace(/\p{L}[\p{L}\p{N}+.-]*:\/\/\S+/gu, ' . ')
    : text;
  return address.includes('@') ? address.replace(/[^\s@]*@\S+/g, ' . ') : address;
}

const WORD = /[\p{L}\p{N}][\p{L}\p{M}\p{N}]*/gu;

/**
 * Every word of a line, function words too, to tell whether two lines say the same: all
 * its numbers are one word, so a log line is the same line whatever it counted.
 */
export function sayingOf(body: string): Set<string> {
  return new Set(
    Array.from(plain(body).matchAll(WORD), ([word]) => (isNumber(word) ? '#' : termOf(word))),
  );
}

/** The topic words of a line's body (`parseLine(raw).body`), in order. */
export function wordsOf(body: string): Word[] {
  const text = plain(body);
  const words: Word[] = [];
  let end = -1;
  for (const match of text.matchAll(WORD)) {
    const shown = match[0];
    if (!names(shown)) continue;
    words.push({
      term: termOf(shown),
      shown,
      joined: end >= 0 && /^[ \t-]+$/.test(text.slice(end, match.index)),
    });
    end = match.index + shown.length;
  }
  return words;
}

/** The key of two adjacent words. A term holds no space, so it is never one word's key. */
export function phraseOf(first: string, second: string): string {
  return `${first} ${second}`;
}

/** Every topic a line's words name: each word, and each two adjacent ones. */
export function topicsOf(words: readonly Word[]): Set<string> {
  const topics = new Set<string>();
  let before: Word | undefined;
  for (const word of words) {
    topics.add(word.term);
    if (word.joined && before) topics.add(phraseOf(before.term, word.term));
    before = word;
  }
  return topics;
}

/** The way a topic is written in `words`, one entry for each place it is in. */
export function writtenIn(topic: string, words: readonly Word[]): string[] {
  return words.flatMap((word, i) => {
    if (word.term === topic) return [word.shown];
    const before = words[i - 1];
    return word.joined && before && phraseOf(before.term, word.term) === topic
      ? [`${before.shown} ${word.shown}`]
      : [];
  });
}
