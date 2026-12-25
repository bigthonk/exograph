// The open questions of a reading that a later line speaks to, for `../followups`. Only
// what the notes say themselves pairs the two: a line that replaces the question, or names
// it by its id. Likeness of words, age and silence pair nothing.

import { parseLine, textParts } from '../../provenance';
import { buildFollowups, type Followup, type Reference, type Unfinished } from '../followups';
import type { Loaded } from '../load';
import type { LineRef } from '../memory';
import { linesOf, type LineAt } from '../rediscovery/candidates';
import { isLater } from './connection';
import { isLeftOut, type LeftOut } from './leave-out';

/** One line of several with the same words, which a copy of a note has: the first written. */
function withoutCopies(lines: readonly LineAt[]): LineAt[] {
  const written = ({ record }: LineAt) => record.written ?? '~';
  const sorted = [...lines].sort(
    (a, b) =>
      (written(a) < written(b) ? -1 : written(a) > written(b) ? 1 : 0) ||
      (a.note < b.note ? -1 : a.note > b.note ? 1 : 0),
  );
  const seen = new Set<string>();
  return sorted.filter(({ id }) => seen.size !== seen.add(id).size);
}

/** Lines that ask, dispute, want or agree: none of them answers a question. */
const NO_ANSWER = new Set(['question', 'contradiction', 'goal', 'endorsed']);

/** Whether a wiki link can mean this note: by its path, or by a title others may have too. */
const mayName = (target: string, { note, title }: LineAt) =>
  target === title || target === note || `${target}.md` === note;

/** The titles that more than one note or source has, as far as is known. */
function sharedTitles(loaded: Loaded, { places }: LeftOut): Set<string> {
  const titles = new Map([
    ...(places ?? []),
    ...loaded.notes.map(({ path, title }) => [path, title] as const),
  ]);
  const seen = new Set<string>();
  return new Set([...titles.values()].filter((title) => seen.size === seen.add(title).size));
}

/** The lines a line names in its words: `[[Title#^id]]`. */
function named(raw: string): Array<{ target: string; id: string }> {
  return textParts(parseLine(raw).body).flatMap((part) => {
    if (part.kind !== 'link') return [];
    const match = /^(.*)#\^([0-9a-f]{12})$/.exec((part.target.split('|')[0] ?? '').trim());
    return match ? [{ target: match[1]?.trim() ?? '', id: match[2] ?? '' }] : [];
  });
}

/** Whether a line replaces this one. */
const replaces = (
  { record }: LineAt,
  to: LineAt,
  means: (target: string, at: LineAt) => boolean,
): boolean =>
  record.pointers.some(
    (p) => p.type === 'supersedes' && p.resolved && p.line_id === to.id && means(p.target, to),
  );

/** By the id alone, as the daily memory: a line with the same words is disputed with it. */
const disputes = ({ record }: LineAt, { id }: LineAt): boolean =>
  record.pointers.some((p) => p.type === 'contradicts' && p.line_id === id);

const tokenOf = ({ note, line }: { note: string; line: string }) =>
  `${encodeURIComponent(note)}#${line}`;

/**
 * What a dismissed follow-up is remembered by: the question with the lines that spoke to it
 * then. References only, no words.
 */
export function followupRef({ original, evidence }: Followup): LineRef {
  return { note: original.note, line: [original.line, ...evidence.map(tokenOf).sort()].join(' ') };
}

/** Whether a dismissal covers a follow-up: no line speaks to the question that did not then. */
export function isDismissed({ original, evidence }: Followup, dismissed: readonly LineRef[]) {
  return dismissed.some(({ note, line }) => {
    const [question, ...then] = line.split(' ');
    return (
      note === original.note &&
      question === original.line &&
      then.length > 0 &&
      evidence.every((one) => then.includes(tokenOf(one)))
    );
  });
}

/**
 * The questions to show in a reading as of `day`, each with the lines that speak to it.
 * `Followups` judges them by their dates; two passes over it find the conflicts here.
 */
export function followupsOf(
  loaded: Loaded,
  leftOut: LeftOut,
  day: string,
  dismissed: readonly LineRef[],
): Unfinished[] {
  const { vault } = loaded.scope;
  const lines = linesOf(loaded);
  const shown = lines.filter((at) => !isLeftOut(at, leftOut));
  // A title that two notes share tells of neither.
  const shared = sharedTitles(loaded, leftOut);
  const surely = (target: string, at: LineAt) =>
    mayName(target, at) && !(target === at.title && shared.has(target));
  const refOf = ({ note, id }: LineAt): Reference => ({ vault, note, line: id });

  const work = shown.flatMap((question): Unfinished[] => {
    if (question.record.category !== 'question') return [];
    const speaking = shown.filter(
      (at) =>
        !NO_ANSWER.has(at.record.category) &&
        (replaces(at, question, surely) ||
          named(at.raw).some(({ target, id }) => id === question.id && surely(target, question))),
    );
    const answers = withoutCopies(speaking);
    // Whether two answers exclude each other is not known from them: one position. That a
    // line resolves the question is not either: a replacement can be a withdrawal.
    return answers.length === 0
      ? []
      : [
          {
            original: refOf(question),
            kind: 'question',
            answers: answers.map((at) => ({ ref: refOf(at), position: 'answer' })),
          },
        ];
  });

  const contradictions = lines.filter(
    (at) => at.record.category === 'contradiction' && !isLater(at.record, day),
  );
  return buildFollowups({ project: loaded, asOf: day, work }).flatMap((item): Unfinished[] => {
    if (item.evidence.length === 0) return [];
    const { original, kind } = item;
    const current = item.evidence.filter((e) => e.role === 'candidate' || e.role === 'resolution');
    const answered = lines.filter((at) =>
      current.some((e) => e.note === at.note && e.line === at.id),
    );
    const against = contradictions.filter((at) => answered.some((answer) => disputes(at, answer)));
    const withDisputes = (some: readonly LineAt[]): Unfinished => ({
      original,
      kind,
      answers: [
        ...item.evidence.map((ref) => ({ ref, position: 'answer' })),
        ...some.map((at) => ({ ref: refOf(at), position: 'disputed' })),
      ],
    });
    const build = (one: Unfinished) =>
      buildFollowups({ project: loaded, asOf: day, work: [one] })[0];
    // A dispute that is over by the day is history. One that holds and may not be shown
    // would leave the answer standing as if nobody disputed it.
    const all = build(withDisputes(against))?.evidence ?? [];
    const isWithdrawn = (at: LineAt) =>
      all.some((e) => e.note === at.note && e.line === at.id && e.role === 'withdrawn');
    if (against.some((at) => isLeftOut(at, leftOut) && !isWithdrawn(at))) return [];
    const unfinished = withDisputes(withoutCopies(against.filter((at) => !isLeftOut(at, leftOut))));
    const settled = build(unfinished);
    return settled && !isDismissed(settled, dismissed) ? [unfinished] : [];
  });
}
