// The topics a project keeps coming back to, and why each is called one.
//
// A topic is a word, or two adjacent words. It recurs when it is in lines from at least
// three separate days, each day with a source of its own:
//
// 1. Lines that share two thirds of their words are one line, whatever their numbers and dates:
//    a copy in another note, a templated log, an agent that says the same every night.
// 2. A source counts once, on the day of its first line, however many lines cite it. All
//    an agent writes without citing a source counts once too (`writerOf`, lines.ts).
//
// So neither a loop nor one meeting mined for a week makes a topic. Pure functions.

import type { Loaded } from '../load';
import {
  byPlace,
  entriesOf,
  originsOf,
  peopleIn,
  projectWords,
  type Entry,
  type LineAt,
  type Origin,
} from './lines';
import { sayingOf, writtenIn } from './words';

/** The separate days a topic has to be on. */
export const MIN_DAYS = 3;
/** The share of all their words two lines have in common when they count as one. */
export const ALIKE = 2 / 3;
/** From this many lines on, a word in more than half of them tells nothing apart. */
const COMMON_FROM = 30;
const COMMON_SHARE = 1 / 2;
/** The most topics named beside a theme. */
const NEAR = 4;
/** The fewest lines alike that are listed as a repeat. */
const REPEAT_FROM = 3;

/** One line, as a person can check it. */
export interface Example extends LineAt {
  title: string;
  words: string;
  day: string | undefined;
  /** Newer lines replace it: it is part of the history of the topic. */
  replaced: boolean;
}

/** One source of a topic, on the day of its first line. */
export interface Occasion {
  day: string;
  origin: Origin;
  /** Its lines about the topic, oldest first. */
  lines: Example[];
}

export interface Theme {
  /** What it is remembered by when a person dismisses or excludes it. */
  key: string;
  /** The topic as the lines most often write it. */
  label: string;
  /** Other topics found mostly in the same lines, by key. */
  also: string[];
  /** The first few of them, as the lines write them. */
  near: string[];
  /** How many separate days, and the first and the last of them. */
  days: number;
  first: string;
  last: string;
  /** The day something was last said about it that no earlier line had said (`ALIKE`). */
  latest: string;
  /** Newest first. Each is a separate source, so their number is the number of sources. */
  occasions: Occasion[];
  /** Lines counted, and lines that only repeat one of those. */
  lines: number;
  repeats: number;
}

/** Lines that say nearly the same, counted as the one shown. */
export interface Repeat {
  example: Example;
  lines: number;
  first: string | undefined;
  last: string | undefined;
}

export interface Themes {
  /** Those on the most days first. */
  themes: Theme[];
  /** Lines counted once, most repeated first. */
  repeats: Repeat[];
  /** Words left out because most lines have them, as the lines write them. */
  common: string[];
  /** The different lines of the project that were read. */
  read: number;
  /** Lines with a word that can name a topic, and those among them that name no day. */
  lines: number;
  undated: number;
  /** The separate days those lines name. */
  days: number;
  /** Lines left out because they hold a topic the person excluded. */
  excluded: number;
}

export interface ThemeOptions {
  /** The day the view shows. A later line is left out. */
  day: string;
  /** Topics never to offer, by key: no line that holds one is counted or shown. */
  excluded?: readonly string[];
}

/** Lines alike, and the one that stands for them, with its words. */
interface Cluster {
  entry: Entry;
  terms: ReadonlySet<string>;
  /**
   * Its origins, each with the line that has it: those of the line that stands for the
   * group, and of the lines like it of the same day that are as well sourced.
   */
  said: Array<{ entry: Entry; origin: Origin }>;
  members: Entry[];
}

/** How well a line is sourced: a source before a person's word, and that before the rest. */
function rankOf(origins: readonly Origin[]): number {
  const kind = origins[0]?.kind;
  return kind === 'source' ? 0 : kind === 'person' ? 1 : 2;
}

export function exampleOf(entry: Entry): Example {
  const { vault, note, line, title, body, day, standing } = entry;
  return { vault, note, line, title, words: body, day, replaced: standing === 'replaced' };
}

/** Whether a line holds a topic of the list. */
export function holds(entry: Pick<Entry, 'topics'>, topics: readonly string[]): boolean {
  return topics.some((topic) => entry.topics.has(topic));
}

/** How many words two lines share, out of all the words of both. */
function alike(a: ReadonlySet<string>, b: ReadonlySet<string>): number {
  const [small, large] = a.size <= b.size ? [a, b] : [b, a];
  let shared = 0;
  for (const term of small) if (large.has(term)) shared += 1;
  return shared / (a.size + b.size - shared);
}

/**
 * Puts together lines that say the same (`ALIKE`). The line that stands for a group is its
 * earliest, and of that day the best sourced one: so a later repeat adds no day. Of
 * several as good, their words decide and not the names of their notes, and what each of
 * them cites counts. A line joins the first group it is like, by that group's one line, so
 * groups do not grow from neighbour to neighbour.
 */
function clustersOf(entries: readonly Entry[]): Cluster[] {
  const origins = new Map(entries.map((entry) => [entry, originsOf(entry)]));
  const rank = (entry: Entry) => rankOf(origins.get(entry) ?? []);
  const order = [...entries].sort(
    (a, b) =>
      compare(a.day ?? '', b.day ?? '') ||
      rank(a) - rank(b) ||
      compare(a.body, b.body) ||
      byPlace(a, b),
  );
  // Two lines alike share one of their rarest words, so only lines found under those are
  // compared: `rarest` keeps as many as two sets this alike cannot both leave out.
  const uses = new Map<string, number>();
  const termsOf = new Map(order.map((entry) => [entry, sayingOf(entry.body)]));
  for (const terms of termsOf.values()) {
    for (const term of terms) uses.set(term, (uses.get(term) ?? 0) + 1);
  }
  const rarest = (terms: ReadonlySet<string>) =>
    [...terms]
      .sort((a, b) => (uses.get(a) ?? 0) - (uses.get(b) ?? 0) || compare(a, b))
      .slice(0, terms.size - Math.ceil(ALIKE * terms.size - 1e-9) + 1);

  const clusters: Cluster[] = [];
  const under = new Map<string, Cluster[]>();
  for (const entry of order) {
    const terms = termsOf.get(entry) ?? new Set<string>();
    const keys = rarest(terms);
    const joined = keys
      .flatMap((key) => under.get(key) ?? [])
      .find((cluster) => alike(cluster.terms, terms) >= ALIKE);
    const said = (origins.get(entry) ?? []).map((origin) => ({ entry, origin }));
    if (joined) {
      joined.members.push(entry);
      if (joined.entry.day === entry.day && rank(joined.entry) === rank(entry)) {
        const known = new Set(joined.said.map(({ origin }) => origin.key));
        joined.said.push(...said.filter(({ origin }) => !known.has(origin.key)));
      }
      continue;
    }
    const cluster: Cluster = { entry, terms, said, members: [entry] };
    clusters.push(cluster);
    for (const key of keys) {
      const held = under.get(key);
      if (held) held.push(cluster);
      else under.set(key, [cluster]);
    }
  }
  // By day, so that whoever walks them meets each origin on its first day.
  return clusters.sort(
    (a, b) => compare(a.entry.day ?? '', b.entry.day ?? '') || byPlace(a.entry, b.entry),
  );
}

function compare(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0;
}

/** What a line says, on a day. */
interface Said {
  day: string;
  terms: ReadonlySet<string>;
}

/** What was said of each of these topics, in order of day. */
function sayingsOf(
  dated: readonly Entry[],
  topics: ReadonlySet<string>,
): ReadonlyMap<string, Said[]> {
  const found = new Map<string, Said[]>();
  for (const entry of [...dated].sort((a, b) => compare(a.day ?? '', b.day ?? ''))) {
    const said = { day: entry.day ?? '', terms: sayingOf(entry.body) };
    for (const topic of entry.topics) {
      if (!topics.has(topic)) continue;
      const held = found.get(topic);
      if (held) held.push(said);
      else found.set(topic, [said]);
    }
  }
  return found;
}

/**
 * The last day a line said something new of a topic: something like no line of an earlier
 * day. Held against every earlier line and not against the groups, which a later line can
 * rearrange: so only a new line moves this day on, and never a repeat.
 */
function lastNews(said: readonly Said[]): string {
  const isNews = ({ day, terms }: Said) => {
    for (const earlier of said) {
      if (earlier.day >= day) break;
      if (alike(earlier.terms, terms) >= ALIKE) return false;
    }
    return true;
  };
  for (let i = said.length - 1; i >= 0; i -= 1) {
    const one = said[i];
    if (one && isNews(one)) return one.day;
  }
  return '';
}

/** The origins of a topic. A line that is like another can still lack its topic. */
function saidOf(clusters: readonly Cluster[], topic: string): Cluster['said'] {
  return clusters.flatMap(({ said }) => said.filter(({ entry }) => entry.topics.has(topic)));
}

/** The first day of each separate source of these lines, which are in order of day. */
function firstDays(clusters: readonly Cluster[], topic: string): Map<string, string> {
  const days = new Map<string, string>();
  for (const { entry, origin } of saidOf(clusters, topic)) {
    if (entry.day !== undefined && !days.has(origin.key)) days.set(origin.key, entry.day);
  }
  return days;
}

/** The same with their lines, newest first. */
function occasionsOf(clusters: readonly Cluster[], topic: string): Occasion[] {
  const found = new Map<string, Occasion>();
  for (const { entry, origin } of saidOf(clusters, topic)) {
    if (entry.day === undefined) continue;
    const occasion = found.get(origin.key);
    if (occasion) occasion.lines.push(exampleOf(entry));
    else found.set(origin.key, { day: entry.day, origin, lines: [exampleOf(entry)] });
  }
  return [...found.values()].sort(
    (a, b) => compare(b.day, a.day) || compare(a.origin.key, b.origin.key),
  );
}

/** How the lines most often write a topic; in small letters where that is as common. */
function labelOf(topic: string, clusters: readonly Cluster[]): string {
  const counts = new Map<string, number>();
  for (const { entry } of clusters) {
    for (const shown of writtenIn(topic, entry.words)) {
      counts.set(shown, (counts.get(shown) ?? 0) + 1);
    }
  }
  const small = (text: string) => Number(text !== text.toLowerCase());
  const [first] = [...counts].sort(
    ([a, x], [b, y]) => y - x || small(a) - small(b) || compare(a, b),
  );
  return first?.[0] ?? topic;
}

interface Candidate {
  key: string;
  clusters: Cluster[];
  sources: number;
  days: number;
}

/** The topics a project keeps coming back to. */
export function findThemes(loaded: Loaded, { day, excluded = [] }: ThemeOptions): Themes {
  const read = entriesOf(loaded, day);
  const all = read.filter((entry) => entry.words.length > 0);
  const entries = all.filter((entry) => !holds(entry, excluded));
  // A line without a day is on no day, and has no say in what is common either.
  const dated = entries.filter((entry) => entry.day !== undefined);
  const clusters = clustersOf(dated);

  const people = peopleIn(read, loaded.scope);
  const project = projectWords(loaded.scope);
  const isTopic = (topic: string) => {
    const terms = topic.split(' ');
    return !terms.some((t) => people.has(t)) && !terms.every((t) => project.has(t));
  };
  const holders = new Map<string, Cluster[]>();
  for (const cluster of clusters) {
    for (const topic of cluster.entry.topics) {
      const held = holders.get(topic);
      if (held) held.push(cluster);
      else if (isTopic(topic)) holders.set(topic, [cluster]);
    }
  }

  const common: string[] = [];
  const candidates: Candidate[] = [];
  for (const [key, held] of holders) {
    if (held.length < MIN_DAYS) continue;
    if (clusters.length >= COMMON_FROM && held.length > clusters.length * COMMON_SHARE) {
      common.push(labelOf(key, held));
      continue;
    }
    const first = firstDays(held, key);
    const days = new Set(first.values()).size;
    if (days >= MIN_DAYS) candidates.push({ key, clusters: held, sources: first.size, days });
  }
  candidates.sort(
    (a, b) =>
      b.days - a.days ||
      b.sources - a.sources ||
      b.clusters.length - a.clusters.length ||
      // Of two topics in the same lines, the phrase says more.
      Number(b.key.includes(' ')) - Number(a.key.includes(' ')) ||
      compare(a.key, b.key),
  );

  // From the top, a topic with most of its lines in one theme already is not another
  // topic: it is named with that one.
  const taken: Array<{ candidate: Candidate; also: Candidate[] }> = [];
  // Each line told, with the themes that tell it.
  const told = new Map<Cluster, Array<(typeof taken)[number]>>();
  for (const candidate of candidates) {
    const counts = new Map<(typeof taken)[number], number>();
    for (const theme of candidate.clusters.flatMap((cluster) => told.get(cluster) ?? [])) {
      counts.set(theme, (counts.get(theme) ?? 0) + 1);
    }
    // Of as many, the one listed first.
    const [closest] = [...counts].sort(
      ([a, x], [b, y]) => y - x || taken.indexOf(a) - taken.indexOf(b),
    );
    if (closest && closest[1] * 2 > candidate.clusters.length) {
      closest[0].also.push(candidate);
      continue;
    }
    const theme = { candidate, also: [] };
    taken.push(theme);
    for (const cluster of candidate.clusters) {
      told.set(cluster, [...(told.get(cluster) ?? []), theme]);
    }
  }

  const sayings = sayingsOf(dated, new Set(taken.map(({ candidate }) => candidate.key)));
  return {
    themes: taken.map(({ candidate, also }) => {
      const { key, clusters: held, days } = candidate;
      const occasions = occasionsOf(held, key);
      return {
        key,
        label: labelOf(key, held),
        also: also.map((other) => other.key),
        near: also.slice(0, NEAR).map((other) => labelOf(other.key, other.clusters)),
        days,
        first: occasions[occasions.length - 1]?.day ?? '',
        last: occasions[0]?.day ?? '',
        latest: lastNews(sayings.get(key) ?? []),
        occasions,
        lines: held.length,
        repeats: held.reduce((sum, cluster) => sum + cluster.members.length - 1, 0),
      };
    }),
    repeats: clusters
      .filter((cluster) => cluster.members.length >= REPEAT_FROM)
      .sort((a, b) => b.members.length - a.members.length || byPlace(a.entry, b.entry))
      .map(({ entry, members }) => {
        const days = members.flatMap((member) => member.day ?? []).sort();
        return {
          example: exampleOf(entry),
          lines: members.length,
          first: days[0],
          last: days[days.length - 1],
        };
      }),
    common: common.sort(compare),
    read: read.length,
    lines: entries.length,
    undated: entries.length - dated.length,
    days: new Set(dated.map((entry) => entry.day)).size,
    excluded: all.length - entries.length,
  };
}
