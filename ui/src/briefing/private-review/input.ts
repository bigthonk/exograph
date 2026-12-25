// What the private review (../../recap/review) is given, worked out from the briefing's own
// reading of the project. Pure functions, no React, and no call to the server.
//
// Two kinds of claim come out of the notes themselves: a decision, and a line that replaced
// another. Each goes with every line behind it and every open objection to it, on the day it
// was written down. Milestones are worked out by their own module from the same notes.

import type { NoteLoc, ObsLine } from '../../api/generated';
import { folderTopics } from '../../activity/milestones';
import { plainText } from '../../compose/plain';
import { standing, textParts } from '../../provenance';
import type { RecapReviewProps, SourceLine } from '../../recap/review';
import { needsPlaces, placesOf, withoutLeftOut, type LeftOut } from '../discover/leave-out';
import type { Gap, Loaded, LoadedNote } from '../load';
import { excludesTarget, excludesText } from '../rediscovery/exclusions';
import { noteName } from '../scope';
import { addDays, daysOf, isDay } from '../time';

export type ReviewInput = Pick<
  RecapReviewProps,
  'coverage' | 'evidence' | 'readSource' | 'milestones'
>;

type Claims = RecapReviewProps['evidence'];

interface Entry {
  note: LoadedNote;
  line: ObsLine;
  id: string;
  /** The line as the file holds it, when that was read. */
  raw: string | undefined;
}

const keyOf = (note: string, id: string) => JSON.stringify([note, id]);

/** Every line of a reading that has an id. Of identical lines the first counts. */
function entriesOf(loaded: Loaded): Map<string, Entry> {
  const entries = new Map<string, Entry>();
  for (const note of loaded.notes) {
    for (const line of note.lines) {
      const id = line.loc.line_id;
      const number = line.loc.lines?.[0];
      if (id === undefined) continue;
      const key = keyOf(note.path, id);
      const raw = number === undefined ? undefined : note.text.get(number);
      if (!entries.has(key)) entries.set(key, { note, line, id, raw });
    }
  }
  return entries;
}

/** What a line says, a link by the words it shows: a summary is plain text. */
function wordsOf({ raw }: Entry): string {
  return textParts(plainText(raw ?? ''))
    .map((part) => {
      if (part.kind !== 'link') return part.text;
      const [target = '', alias] = part.target.split('|');
      return alias ?? target.replace(/#\^.*$/, '');
    })
    .join('')
    .trim();
}

/** The day a line was written down; undefined when its stamp names none, or one to come. */
function dayOf({ line }: Entry, today: string): string | undefined {
  const { written } = line;
  return written !== undefined && isDay(written) && written <= today ? written : undefined;
}

/** A line about something 30 days or more before it was written down is material brought in. */
function originOf({ line }: Entry, day: string): 'new' | 'import' {
  const about = line.date === undefined ? undefined : daysOf(line.date);
  return about !== undefined && about.last <= addDays(day, -30) ? 'import' : 'new';
}

/** Whether a gap can leave a line out of the reading. The review queue holds none of its own. */
const losesLines = (gap: Gap) =>
  gap.kind !== 'queue' &&
  !(gap.kind === 'cut' && (gap.what === 'inference' || gap.what === 'drift'));

const isOpenTalk = ({ line }: Entry) =>
  line.category === 'question' || line.category === 'contradiction';

interface Claim {
  entry: Entry;
  /** The lines it replaced: none for a plain decision. */
  replaced: Entry[];
}

/**
 * The strongest first: what other lines endorse, then what cites something, then the newest.
 * The place in the vault decides between equals, so that every reading gives one order.
 */
function byStrength(endorsed: ReadonlyMap<string, number>) {
  const rank = ({ note, line, id }: Entry) => [
    endorsed.get(keyOf(note.path, id)) ?? 0,
    line.sources.some((source) => source.resolved) || line.anchors.length > 0 ? 1 : 0,
  ];
  return ({ entry: a }: Claim, { entry: b }: Claim): number => {
    const [endorsedA = 0, citesA = 0] = rank(a);
    const [endorsedB = 0, citesB = 0] = rank(b);
    if (endorsedA !== endorsedB) return endorsedB - endorsedA;
    if (citesA !== citesB) return citesB - citesA;
    const [dayA = '', dayB = ''] = [a.line.written, b.line.written];
    if (dayA !== dayB) return dayA < dayB ? 1 : -1;
    return keyOf(a.note.path, a.id) < keyOf(b.note.path, b.id) ? -1 : 1;
  };
}

/**
 * The claims of a reading, and whether each line that could make one has a day. They are
 * worked out from all that was read, also what the person left out: a claim that a line left
 * out bears on is then withheld by `readSource`, and not shown as if nothing spoke against it.
 */
function claimsOf(loaded: Loaded, today: string): { claims: Claims; placed: boolean } {
  const entries = entriesOf(loaded);
  const { vault } = loaded.scope;
  const at = (loc: Pick<NoteLoc, 'vault' | 'note' | 'line_id'>) =>
    loc.vault === vault && loc.line_id !== undefined
      ? entries.get(keyOf(loc.note, loc.line_id))
      : undefined;
  const startOf = (loc: NoteLoc) => at(loc)?.line.valid?.from;
  const stateOf = ({ line, raw }: Entry) => standing(line, today, { raw, startOf }).state;
  // A pointer names a note by its title or its path; two notes can share a title.
  const named = new Map<string, Set<string>>();
  for (const { title, path } of loaded.notes) {
    for (const name of [title, path, path.replace(/\.md$/i, '')]) {
      const key = name.toLowerCase();
      named.set(key, (named.get(key) ?? new Set()).add(path));
    }
  }
  const pointedAt = ({ target, line_id }: ObsLine['pointers'][number]) =>
    [...(named.get(target.toLowerCase()) ?? [])].flatMap(
      (path) => entries.get(keyOf(path, line_id)) ?? [],
    );

  const objections = new Map<string, NoteLoc[]>();
  const endorsed = new Map<string, number>();
  const replaced = new Map<string, Entry[]>();
  for (const entry of entries.values()) {
    for (const by of entry.line.superseded_by ?? []) {
      const later = at(by);
      if (!later) continue;
      const key = keyOf(later.note.path, later.id);
      replaced.set(key, [...(replaced.get(key) ?? []), entry]);
    }
    for (const pointer of entry.line.pointers) {
      for (const target of pointedAt(pointer)) {
        const key = keyOf(target.note.path, target.id);
        if (pointer.type === 'endorses') endorsed.set(key, (endorsed.get(key) ?? 0) + 1);
        // An objection that was replaced is over. One that starts later is known already.
        if (pointer.type === 'contradicts' && !['replaced', 'ended'].includes(stateOf(entry)))
          objections.set(key, [...(objections.get(key) ?? []), entry.line.loc]);
      }
    }
  }

  const found = [...entries.values()].flatMap((entry): Claim[] => {
    const { line, note, id } = entry;
    const state = stateOf(entry);
    if (line.provenance !== 'stated' || isOpenTalk(entry)) return [];
    if (state === 'replaced' || state === 'ended') return [];
    // To answer a question is not to change a position, and what starts on a later day has
    // replaced nothing yet.
    const before =
      state === 'later'
        ? []
        : (replaced.get(keyOf(note.path, id)) ?? []).filter((one) => !isOpenTalk(one));
    if (before.length === 0 && line.category !== 'decision') return [];
    return wordsOf(entry) === '' ? [] : [{ entry, replaced: before }];
  });
  const claims = found.sort(byStrength(endorsed)).flatMap(({ entry, replaced: before }): Claims => {
    const day = dayOf(entry, today);
    if (day === undefined) return [];
    const [first, ...more] = before;
    const now = wordsOf(entry);
    return [
      {
        // A line that replaced another is told once, as the change it is.
        theme: first ? 'view' : 'decision',
        origin: originOf(entry, day),
        at: day,
        summary: !first
          ? now
          : more.length === 0
            ? `“${wordsOf(first)}” was replaced by “${now}”`
            : `“${now}” replaced ${String(before.length)} earlier lines`,
        sources: [...before, entry].map(({ line }) => line.loc),
        conflicts: objections.get(keyOf(entry.note.path, entry.id)) ?? [],
      },
    ];
  });
  return { claims, placed: claims.length === found.length };
}

/** What a line cites, points to or links to, each by the notes it can mean. */
function citesOf({ line, raw }: Entry, places: LeftOut['places']): SourceLine['cites'] {
  // The server says of its own sources and pointers whether they lead to a note.
  const known = [...line.sources, ...line.pointers];
  const told = new Set(known.map(({ target }) => target));
  const links = [...(raw ?? '').matchAll(/\[\[([^\]#|]+)/g)].flatMap(([, target = '']) =>
    told.has(target) ? [] : [{ target, resolved: true }],
  );
  return [...known, ...links].flatMap(({ target, resolved }): SourceLine['cites'] => {
    // Not a note of the vault: it is given as it is written.
    if (!resolved || target.includes('://')) return [{ note: target, title: target }];
    const meant = places ? placesOf(places, target) : [];
    return meant.length > 0
      ? meant.map(([note, title]) => ({ note, title }))
      : [{ note: undefined, title: undefined }];
  });
}

/** The lines the review may quote: `kept` is the reading without what the person left out. */
function sourceReader(kept: Loaded, places: LeftOut['places']): ReviewInput['readSource'] {
  const entries = entriesOf(kept);
  return ({ vault, note, line_id: id, checksum }) => {
    const entry =
      vault === kept.scope.vault && id !== undefined ? entries.get(keyOf(note, id)) : undefined;
    // The very version of the note that was read.
    if (entry?.raw === undefined || entry.line.loc.checksum !== checksum) return undefined;
    const { line, raw } = entry;
    return {
      excerpt: raw.trim(),
      provenance: line.provenance,
      title: entry.note.title,
      category: line.category,
      cites: citesOf(entry, places),
    };
  };
}

export interface ReviewOptions {
  /** What the person left out, with the vault's `places` when a rule needs them. */
  leftOut: LeftOut;
  /** The reader's day. */
  today: string;
  /** False when the project could not be read again, so that `loaded` is an earlier reading. */
  fresh: boolean;
}

export function reviewInput(loaded: Loaded, { leftOut, today, fresh }: ReviewOptions): ReviewInput {
  const { places } = leftOut;
  const kept = withoutLeftOut(loaded, leftOut);
  const { claims, placed } = claimsOf(loaded, today);
  // The review also leaves out what only links to something left out.
  const linked =
    needsPlaces(leftOut) &&
    [...entriesOf(kept).values()].some((entry) =>
      citesOf(entry, places).some(
        ({ note, title }) =>
          note === undefined ||
          excludesTarget(leftOut.rules, note) ||
          excludesText(leftOut.rules, title ?? ''),
      ),
    );
  const whole = fresh && !linked && !kept.gaps.some(losesLines);
  const days = kept.notes.flatMap(({ lines }) =>
    lines.flatMap(({ written }) =>
      written !== undefined && isDay(written) && written <= today ? [written] : [],
    ),
  );
  // The notes and sources that are only cited have no lines here. Their titles and paths say
  // what a citation leads to, which the exclusions are held against.
  const read = new Set(kept.notes.map(({ path }) => path));
  const { vault } = loaded.scope;
  const cited = [...(places ?? [])]
    .filter(([path]) => !read.has(path))
    .map(([path, title]) => ({ vault, path, title: title || noteName(path), lines: [] }));
  return {
    // Nothing is known of a day before the first line that is still here.
    coverage: { from: days.sort()[0] ?? today, through: today, complete: whole && placed },
    evidence: claims,
    readSource: sourceReader(kept, places),
    milestones: {
      history: {
        scope: loaded.scope,
        notes: { records: [...kept.notes, ...cited], complete: whole },
      },
      topics: folderTopics(kept.notes.filter(({ lines }) => lines.length > 0)),
      now: new Date(`${today}T12:00:00Z`),
    },
  };
}
