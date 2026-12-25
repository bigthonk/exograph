// What a line's record says, in plain language: who wrote it and how it is known, when it
// is current, where in a source it points, and how its code compares (design spec 8.3).
// Pure functions, no React. Each sentence restates a field of the record and stops there:
// none of them says why the writer wrote the line, because no field does.

import type { Author, ObsLine, Provenance } from '../api/generated';
import {
  identityName,
  isPerson,
  parseLine,
  replacedCount,
  type DriftState,
  type KnownOfLine,
  type ReplacedFields,
} from './model';

type Writer = Pick<Author, 'actor' | 'chain' | 'kind' | 'origin'>;

/** The name of a line that names no one (`UNKNOWN`, src/vault/authors.rs). */
const UNNAMED = 'unknown';

/** Whether anything on the line or its note names a writer. */
export function isNamed(author: Pick<Author, 'actor'>): boolean {
  return identityName(author.actor) !== UNNAMED;
}

/**
 * An identity as a reader knows it: "you" for the signed-in person, else its name, with
 * "agent" before the name of one that is not a person.
 */
export function nameOf(identity: string, viewer?: string): string {
  if (identity === viewer && isPerson(identity)) return 'you';
  return isPerson(identity) ? identityName(identity) : `agent ${identityName(identity)}`;
}

/** Whom the writer acted for: the first identity of a chain of two or more (contract 7.3). */
export function principalOf(author: Pick<Author, 'actor' | 'chain'>): string | undefined {
  const first = author.chain[0];
  return author.chain.length > 1 && first !== author.actor ? first : undefined;
}

/** The agents between the principal and the writer, in the order the work was handed on. */
export function handedThrough(author: Pick<Author, 'chain'>): string[] {
  return author.chain.slice(1, -1);
}

/** What kind of writer the record names. */
export function writerKind(author: Pick<Author, 'actor' | 'kind'>): string {
  switch (author.kind) {
    case 'human':
      return 'a person';
    case 'ai':
      return 'an AI assistant';
    case 'mixed':
      // A `[legacy]` name can be `mixed` and is not a person (contract 7.1).
      return isPerson(author.actor)
        ? 'a person working through an AI tool'
        : 'recorded as part person, part AI';
    case 'unknown':
      return 'a person or an AI: not recorded which';
  }
}

/** The signed-in person wrote it, and an author record says so, not only the note's text. */
function wroteIt(author: Writer, viewer: string | undefined): boolean {
  return author.origin === 'record' && author.actor === viewer && isPerson(author.actor);
}

/** The signed-in person as the writer, with the AI tool the record says they used. */
function you(author: Writer): string {
  return author.kind === 'mixed' ? 'You, working through an AI tool,' : 'You';
}

/**
 * The answer to "was this a decision someone made, or an assistant's guess?", in one
 * sentence. Only a person "stated" a line: an AI, or a writer of unknown kind, "recorded
 * this as stated", since the tag alone does not make it the words of whoever it acted for.
 */
export function headline(
  line: { provenance: Provenance; author: Writer },
  viewer?: string,
): string {
  const { author, provenance } = line;
  const name = identityName(author.actor);
  const who = wroteIt(author, viewer)
    ? you(author)
    : !isNamed(author)
      ? 'An unnamed writer'
      : author.kind === 'ai' || author.kind === 'mixed'
        ? `${name}, ${writerKind(author)},`
        : name;
  switch (provenance) {
    case 'stated':
      return `${who} ${author.kind === 'human' ? 'stated this' : 'recorded this as stated'}`;
    case 'inferred':
      return `${who} inferred this`;
    case 'hunch':
      return `${who} wrote this as a hunch`;
    case null:
      return `${who} wrote this without saying how it is known`;
  }
}

const MARKED: Record<'stated' | 'inferred' | 'hunch' | 'none', string> = {
  stated: 'marked it as stated, not worked out or guessed',
  inferred: 'marked it as worked out, not stated',
  hunch: 'marked it as a guess',
  none: 'did not say whether it was stated, worked out or guessed',
};

/** "you" and "agent triage" at the start of a sentence; a person's name stays as it is. */
function sentence(name: string): string {
  return name.replace(/^(you$|agent )/, (word) => word.charAt(0).toUpperCase() + word.slice(1));
}

/** What the headline means for a reader, from the same fields, in a sentence or three. */
export function meaning(line: { provenance: Provenance; author: Writer }, viewer?: string): string {
  const { author, provenance } = line;
  const principal = principalOf(author);
  const acting = principal ? ` while acting for ${nameOf(principal, viewer)}` : '';
  const who = wroteIt(author, viewer)
    ? you(author)
    : author.kind === 'human'
      ? 'A person'
      : author.kind === 'ai'
        ? 'An AI assistant'
        : author.kind === 'mixed'
          ? isPerson(author.actor)
            ? 'A person working through an AI tool'
            : 'A writer recorded as part person, part AI'
          : 'The writer';
  const said = [`${who} wrote this${acting} and ${MARKED[provenance ?? 'none']}.`];
  if (author.kind === 'ai') {
    said.push(
      principal
        ? `${sentence(nameOf(principal, viewer))} did not write it.`
        : 'Nothing names whom it was acting for.',
    );
  }
  if (author.kind === 'unknown') {
    said.push('Nothing records whether that was a person or an AI.');
  }
  if (author.origin === 'implicit' && isNamed(author)) {
    said.push('The name comes from the text of the note; no author record backs it.');
  }
  return said.join(' ');
}

// ---- when ----

/** Whether a line is current on a day, and the sentence that says so. */
export interface Standing {
  state: 'current' | 'replaced' | 'ended' | 'later' | 'undated';
  text: string;
}

type Known = KnownOfLine;

/**
 * The first day a newer line replaces `line`, where it is known. `valid.to` is that day
 * unless it is, or with the text unread may be, the line's own end (contract 4.2). It is
 * `latest` when another replacement, whose start is not known, may have come sooner.
 */
export function replacementStart(
  line: ReplacedFields,
  { raw, startOf }: Known,
): { day: string; latest: boolean } | undefined {
  const by = line.superseded_by ?? [];
  if (by.length === 0) return undefined;
  const { from, to } = line.valid ?? {};
  const ownEnd = raw !== undefined && parseLine(raw).effective?.to !== undefined;
  if (to && !ownEnd && (raw !== undefined || (from && to <= from))) {
    return { day: to, latest: false };
  }
  const starts = by.flatMap((loc) => startOf?.(loc) ?? []).sort();
  return starts[0] ? { day: starts[0], latest: starts.length < by.length } : undefined;
}

/**
 * The first day a newer line replaces `line`, while none has by `day`: the line still holds
 * until then. Undefined when nothing replaces it, and when something already has.
 */
export function replacedLater(
  line: ReplacedFields,
  day: string,
  known: Known = {},
): string | undefined {
  return replacedCount(line, day, known) > 0 ? undefined : replacementStart(line, known)?.day;
}

/**
 * Whether `line` is current on `day`. A replacement dated later than `day` has not
 * happened yet, so the line is still current and the sentence names the coming date.
 * `known` is as for `replacedCount`.
 */
export function standing(
  line: Pick<ObsLine, 'valid' | 'superseded_by'>,
  day: string,
  known: Known = {},
): Standing {
  const { from, to } = line.valid ?? {};
  // An end of the line's own is not the day a replacement started (contract 4.2). Without
  // the line's text, nothing tells which of the two `to` is.
  const unread = known.raw === undefined;
  const ownEnd = known.raw !== undefined && parseLine(known.raw).effective?.to !== undefined;
  const span = from && to && from < to ? ` It was current from ${from} until then.` : '';
  const starts = (line.superseded_by ?? []).flatMap((loc) => known.startOf?.(loc) ?? []).sort();
  const started = starts.find((s) => s <= day);
  const coming = (line.superseded_by?.length ?? 0) > 0;
  const { day: replacedOn, latest = false } = replacementStart(line, known) ?? {};
  const atLatest = latest ? ' at the latest' : '';
  const holds = unread && to !== undefined && day < to && started === undefined;
  if (replacedCount(line, day, known) > 0 && !holds) {
    if (replacedOn && replacedOn <= day) {
      const rest =
        from && replacedOn < from
          ? ` It was never current: it would have started on ${from}.`
          : to === replacedOn && !latest
            ? span
            : ownEnd && to && to < replacedOn
              ? ` Its own dates had ended on ${to}.`
              : '';
      return {
        state: 'replaced',
        text: `Replaced on ${replacedOn}${atLatest}${replacedOn === from ? ', the day it started' : ''}.${rest}`,
      };
    }
    // The replacement is in a note not read here, or has no date: claim none.
    const own = from
      ? ` ${unread ? 'Its' : 'This line’s own'} dates run from ${from}${to ? ` until ${to}` : ''}.`
      : '';
    return {
      state: 'replaced',
      text: `A newer line replaces this one: see Replacement.${own}`,
    };
  }
  if (!from) {
    const later = starts[0] ? ` A newer line replaces it from ${starts[0]}.` : '';
    return { state: 'undated', text: `No date says when this became current.${later}` };
  }
  if (day < from) {
    let text = `Not current yet. It starts on ${from}.`;
    if (replacedOn && replacedOn < from) {
      text = `Not current, and not going to be: a newer line replaces it from ${replacedOn}, and it would start on ${from}.`;
    } else if (replacedOn && (!to || replacedOn <= to)) {
      text += ` A newer line replaces it from ${replacedOn}${atLatest}.`;
    }
    return { state: 'later', text };
  }
  if (to && day >= to) return { state: 'ended', text: `Ended on ${to}.${span}` };
  // The next replacement this note knows the start of, when it comes before the line's own end.
  const start = starts.find((s) => s > day && (!to || s < to));
  const next = start
    ? latest
      ? ` It is current until ${start} at the latest: a newer line replaces it.`
      : ` A newer line replaces it from ${start}.`
    : !to
      ? coming
        ? ' A newer line replaces it later.'
        : ''
      : !coming || ownEnd
        ? ` It ends on ${to}.`
        : unread
          ? ` It is current until ${to} at the latest: a newer line replaces it.`
          : ` A newer line replaces it from ${to}.`;
  return { state: 'current', text: `Current since ${from}.${next}` };
}

/** A date range as words: "2026-06-10 until 2026-07-27", "from 2026-06-10, with no end". */
export function rangeText(range: { from: string; to?: string | undefined }): string {
  return range.to ? `${range.from} until ${range.to}` : `from ${range.from}, with no end`;
}

/**
 * When a line is current, as words, from the same dates as `standing`. When the day of a
 * replacement is not known, the first day that is known, of another replacement or the
 * line's own end, is the latest it can be. With no such day, none is claimed.
 */
export function currentText(
  line: Pick<ObsLine, 'valid' | 'superseded_by'>,
  known: Known = {},
): string {
  const { valid } = line;
  if (!valid) return 'no date known';
  const { from, to } = valid;
  if ((line.superseded_by?.length ?? 0) === 0) return rangeText(valid);
  const { day: start, latest = true } = replacementStart(line, known) ?? {};
  if (start && start < from) {
    return `never: a newer line replaces it from ${start}, and it would start on ${from}`;
  }
  if (start === from) {
    return `on ${from} ${latest ? 'at most' : 'only'}: a newer line replaces it that day`;
  }
  const end = start && !(to && to < start) ? start : to;
  if (!end) return `from ${from}, until a newer line replaces it`;
  const range = rangeText({ from, to: end });
  return latest ? `${range} at the latest: a newer line replaces it` : range;
}

/** The same range where there is no separate "Current" label. */
export function currentSentence(
  line: Pick<ObsLine, 'valid' | 'superseded_by'>,
  known: Known,
): string {
  return `Current ${currentText(line, known)}`.replace(/^Current never/, 'Never current');
}

/** Today where the reader is, as a note writes a day. */
export function today(now = new Date()): string {
  const two = (n: number) => String(n).padStart(2, '0');
  return `${String(now.getFullYear())}-${two(now.getMonth() + 1)}-${two(now.getDate())}`;
}

/**
 * The day "now" is for a note. The server dates lines by its own clock and zone (contract
 * 4.2), so a line it has already dated tomorrow, as the reader counts, says that its day is
 * ahead. A date further off is no time zone, and is left out.
 */
export function currentDay(written: readonly (string | undefined)[], now = new Date()): string {
  const day = today(now);
  const tomorrow = today(new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1));
  return written.includes(tomorrow) ? tomorrow : day;
}

// ---- evidence ----

/** Where in a source a citation points: `m4` a message, `p.7` a page, else a date. */
export function locatorText(at: string): string {
  const message = /^m(\d+)$/.exec(at);
  if (message?.[1]) return `message ${message[1]}`;
  const page = /^p\.(\d+)$/.exec(at);
  if (page?.[1]) return `page ${page[1]}`;
  return `dated ${at}`;
}

/** How the cited code compares with the newest version the server has indexed. */
export function driftText(drift: DriftState): string {
  switch (drift) {
    case 'none':
      return 'This code has not changed since the version cited.';
    case 'changed':
      return 'This code has changed since the version cited.';
    case 'gone':
      return 'This code no longer exists in the newest version.';
    case 'unresolved':
      return 'This code is not available here, so it cannot be compared.';
  }
}
