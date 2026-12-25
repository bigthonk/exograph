// The lines both halves of this folder look at, taken from one reading of a project
// (`Loaded`, ../load.ts), and where each line's words come from.

import type { ObsLine } from '../../api/generated';
import {
  identityName,
  isPerson,
  isSource,
  parseLine,
  standing,
  type Standing,
} from '../../provenance';
import { isNamed, principalOf, replacementStart } from '../../provenance/plain';
import type { Loaded } from '../load';
import { inScope, noteName, topFolder, type Scope } from '../scope';
import { daysOf } from '../time';
import { termOf, topicsOf, wordsOf, type Word } from './words';

/** A line as a link needs it (`evidenceHref`, `atlasHref` in ../links.ts). */
export interface LineAt {
  vault: string;
  note: string;
  line: string;
}

export interface Entry extends LineAt {
  /** The note's title. */
  title: string;
  /** The line's place in its note, from 1. */
  number: number;
  /** What the line says, without its tokens. */
  body: string;
  record: ObsLine;
  words: Word[];
  topics: ReadonlySet<string>;
  /**
   * The day it was said, else the day it was written down; undefined when neither names a
   * day. A month or a year is not made into a day.
   */
  day: string | undefined;
  /** Whether it is current on the day the view shows, as the Inspector says it. */
  standing: Standing['state'];
  /** Whether a newer line replaced it before the day it was to start, so it never held. */
  calledOff: boolean;
}

/** Where a line's words come from. Two origins with one `key` are the same origin. */
export type Origin =
  /** A note under `sources/` that the line cites and that the server found. */
  | { key: string; kind: 'source'; title: string }
  /** A source that a person cites and the server did not find: once, whoever cites it. */
  | { key: string; kind: 'lost'; title: string }
  /** What a person wrote on one day without a source, or said in one place an agent names. */
  | { key: string; kind: 'person' }
  /** Everything one agent wrote without citing a source, on any day and in any session. */
  | { key: string; kind: 'agent' }
  /** Everything that cites no source and names no writer. */
  | { key: string; kind: 'unnamed' }
  /** Code a line is anchored to, unchanged since. Only evidence counts it (gaps.ts). */
  | { key: string; kind: 'code'; title: string };

const isDay = (date: string | undefined): date is string => date?.length === 10;

/** The latest day a line may bear to be known on `day`: a later one is left out. */
function after(date: string | undefined, day: string): boolean {
  const days = date === undefined ? undefined : daysOf(date);
  return days !== undefined && days.first > day;
}

/** The last answer for a reading: the themes and the gaps are worked out from the same lines. */
const known = new WeakMap<Loaded, { day: string; entries: readonly Entry[] }>();

export function entriesOf(loaded: Loaded, day: string): readonly Entry[] {
  const last = known.get(loaded);
  if (last?.day === day) return last.entries;
  const entries = readEntries(loaded, day);
  known.set(loaded, { day, entries });
  return entries;
}

/**
 * The project's lines as of `day`, once each. A line written down or said after `day` is
 * left out. Sources are not notes with lines, and are not read.
 */
function readEntries(loaded: Loaded, day: string): Entry[] {
  const notes = loaded.notes.filter(
    (note) => inScope(loaded.scope, note.vault, note.path) && !isSource(note.path),
  );
  const starts = new Map<string, string>();
  const unknown = new Set<string>();
  const at = (note: string, line: string) => `${note}\n${line}`;
  for (const note of notes) {
    for (const { loc, valid, written, date } of note.lines) {
      if (loc.line_id === undefined) continue;
      if (valid) starts.set(at(note.path, loc.line_id), valid.from);
      if (after(written, day) || after(date, day)) unknown.add(at(note.path, loc.line_id));
    }
  }
  const startOf = (loc: { vault: string; note: string; line_id?: string }) =>
    loc.vault === loaded.scope.vault && loc.line_id !== undefined
      ? starts.get(at(loc.note, loc.line_id))
      : undefined;

  /**
   * A line without the replacements nobody had written by `day`. The server ends a line
   * where its replacement starts, so that end goes too, unless the line gives its own.
   */
  const asKnown = (record: ObsLine, ownEnd: boolean): ObsLine => {
    const by = (record.superseded_by ?? []).filter(
      (loc) => loc.vault !== loaded.scope.vault || !unknown.has(at(loc.note, loc.line_id ?? '')),
    );
    if (by.length === (record.superseded_by?.length ?? 0)) return record;
    const { valid, ...rest } = record;
    return {
      ...rest,
      superseded_by: by,
      ...(valid ? { valid: ownEnd ? valid : { from: valid.from } } : {}),
    };
  };

  const entries: Entry[] = [];
  for (const note of notes) {
    const met = new Set<string>();
    for (const record of note.lines) {
      const line = record.loc.line_id;
      const number = record.loc.lines?.[0];
      const raw = number === undefined ? undefined : note.text.get(number);
      // Identical lines of a note share an id (contract 4.4): the first stands for them.
      if (line === undefined || number === undefined || raw === undefined || met.has(line)) {
        continue;
      }
      if (after(record.written, day) || after(record.date, day)) continue;
      met.add(line);
      const { body, effective } = parseLine(raw);
      const words = wordsOf(body);
      const asOf = asKnown(record, effective?.to !== undefined);
      const { state } = standing(asOf, day, { raw, startOf });
      const replacedOn = replacementStart(asOf, { raw, startOf })?.day;
      entries.push({
        vault: note.vault,
        note: note.path,
        line,
        title: note.title,
        number,
        body,
        record,
        words,
        topics: topicsOf(words),
        day: isDay(record.date) ? record.date : isDay(record.written) ? record.written : undefined,
        standing: state,
        // As `standing` says "It was never current" in the Inspector.
        calledOff:
          state === 'replaced' && replacedOn !== undefined && replacedOn < (asOf.valid?.from ?? ''),
      });
    }
  }
  return entries;
}

/**
 * The cited sources the server found, each once. The server lists no sources, so a title
 * and a path are held to name the same one when the file name reads like the title
 * (`Harbor sync 2026-02-02`, `sources/meetings/harbor-sync-2026-02-02.md`). Two sources of
 * one name count once: that can only lower a count.
 */
export function sourcesOf(record: ObsLine): Origin[] {
  return cited(record, true);
}

function cited(record: ObsLine, resolved: boolean): Origin[] {
  const kind = resolved ? 'source' : 'lost';
  const found = new Map<string, Origin>();
  for (const source of record.sources) {
    if (source.resolved !== resolved) continue;
    const title = noteName(source.target);
    const name = title
      .normalize('NFKC')
      .toLowerCase()
      .replace(/[^\p{L}\p{M}\p{N}]+/gu, ' ')
      .trim();
    // Found from one place and not from another, it is still one source.
    const key = `source\n${name || source.target}`;
    if (!found.has(key)) found.set(key, { key, kind, title });
  }
  return [...found.values()];
}

/**
 * Who a line without a source has its words from. A person's line counts for its day:
 * they said it again when they wrote it again. An agent's lines are one origin however
 * many days or sessions they span, because a loop opens a session for every run. What an
 * agent wrote down as a person's own words (`#stated`, with the marker that says where the
 * person said it) counts once for each place the marker names, not for each day: a loop
 * that always gives the same place is still one origin.
 */
export function writerOf(entry: Entry): Origin {
  const { author, provenance, unsourced } = entry.record;
  const day = entry.day ?? '';
  if (!isNamed(author)) return { key: 'unnamed', kind: 'unnamed' };
  if (isPerson(author.actor)) return { key: `person\n${author.actor}\n${day}`, kind: 'person' };
  const principal = principalOf(author);
  if (provenance === 'stated' && unsourced !== undefined && principal && isPerson(principal)) {
    return { key: `person\n${principal}\nat ${unsourced.toLowerCase()}`, kind: 'person' };
  }
  return { key: `agent\n${author.actor}`, kind: 'agent' };
}

/** Whose own words a line without a source is: its writer's, or those of whom an agent quotes. */
export function speakerOf(entry: Entry): string | undefined {
  if (writerOf(entry).kind !== 'person') return undefined;
  const { author } = entry.record;
  return isPerson(author.actor) ? author.actor : principalOf(author);
}

/**
 * Where a line's words come from: the sources it cites, else its writer. A person's line
 * whose sources were not found counts for those: citing one of them again on another day
 * is no new occasion. An agent's counts for the agent, which could name any source.
 */
export function originsOf(entry: Entry): Origin[] {
  const sources = sourcesOf(entry.record);
  if (sources.length > 0) return sources;
  const writer = writerOf(entry);
  const lost = writer.kind === 'person' ? cited(entry.record, false) : [];
  return lost.length > 0 ? lost : [writer];
}

/**
 * The names of the people the notes record as writers, or as whom an agent acted for.
 * They are never a topic: this is about the project, not about who is in it. A person
 * who is only mentioned in a line cannot be told from any other word.
 */
export function peopleIn(entries: readonly Entry[], scope: Scope): Set<string> {
  const names = new Set<string>();
  // A personal vault is named after its person.
  if (topFolder(scope.vault) === 'person') {
    for (const part of vaultName(scope).split('-')) names.add(termOf(part));
  }
  for (const { record } of entries) {
    const { actor, chain, owners } = record.author;
    for (const identity of [actor, ...chain, ...Object.values(owners)]) {
      if (!isPerson(identity) || !isNamed({ actor: identity })) continue;
      for (const part of identityName(identity).split('-')) names.add(termOf(part));
    }
  }
  return names;
}

/** The project's own name, which every line of it is about: vault and folder. */
export function projectWords(scope: Scope): Set<string> {
  const name = `${vaultName(scope)} ${(scope.folder ?? '').replaceAll('/', ' ')}`;
  return new Set(wordsOf(name.replace(/[-_]/g, ' ')).map((word) => word.term));
}

/** `team/harbor` as `harbor`. */
function vaultName({ vault }: Scope): string {
  const kind = topFolder(vault);
  return kind === '' ? vault : vault.slice(kind.length + 1);
}

/** File order, for a list that is the same on every reading. */
export function byPlace(a: Entry, b: Entry): number {
  return (a.note < b.note ? -1 : a.note > b.note ? 1 : 0) || a.number - b.number;
}
