// The open questions of a reading that a later line speaks to, for `../followups`. Only
// what the notes say themselves pairs the two: a line that replaces the question, or names
// it by its id. Likeness of words, age and silence pair nothing.

import { parseLine, textParts } from '../../provenance';
import {
  buildFollowups,
  type Evidence,
  type Followup,
  type Reference,
  type Unfinished,
} from '../followups';
import type { Loaded } from '../load';
import type { LineRef } from '../memory';
import { linesOf, type LineAt } from '../rediscovery/candidates';
import { isLater } from './connection';
import { isLeftOut, type LeftOut } from './leave-out';

const RANK = { resolution: 0, candidate: 0, unchecked: 1, withdrawn: 2 };

/**
 * One line of several with the same words, which a copy of a note has. A copy can be over
 * while another holds, so the ones that hold go first, and then the first written.
 */
function withoutCopies(evidence: readonly Evidence[]): Evidence[] {
  const byDay = (a: Evidence, b: Evidence) =>
    a.written.localeCompare(b.written) || (a.note < b.note ? -1 : a.note > b.note ? 1 : 0);
  const seen = new Set<string>();
  return [...evidence]
    .sort((a, b) => RANK[a.role] - RANK[b.role] || byDay(a, b))
    .filter(({ line }) => seen.size !== seen.add(line).size)
    .sort(byDay);
}

/** Lines that ask, dispute, want or agree: none of them answers a question. */
const NO_ANSWER = new Set(['question', 'contradiction', 'goal', 'endorsed']);

/** Whether a wiki link can mean this note: by its path, or by a title others may have too. */
const mayName = (target: string, { note, title }: LineAt) =>
  target === title || target === note || `${target}.md` === note;

/** The titles that more than one note or source has, as far as is known: also unread ones. */
function sharedTitles(loaded: Loaded, { places }: LeftOut): Set<string> {
  const titles = new Map([
    ...(places ?? []),
    ...loaded.listed.map(({ path, title }) => [path, title] as const),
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

/**
 * What a dismissed follow-up is remembered by: the question with the lines that spoke to it
 * then, by their ids: a copy in another note says nothing new. No words are kept.
 */
export function followupRef({ original, evidence }: Followup): LineRef {
  return {
    note: original.note,
    line: [original.line, ...evidence.map(({ line }) => line).sort()].join(' '),
  };
}

/** Whether a dismissal covers a follow-up: no line speaks to the question that did not then. */
export function isDismissed({ original, evidence }: Followup, dismissed: readonly LineRef[]) {
  return dismissed.some(({ note, line }) => {
    const [question, ...then] = line.split(' ');
    return (
      note === original.note &&
      question === original.line &&
      then.length > 0 &&
      evidence.every((one) => then.includes(one.line))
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
    const answers = shown.filter(
      (at) =>
        !NO_ANSWER.has(at.record.category) &&
        (replaces(at, question, surely) ||
          named(at.raw).some(({ target, id }) => id === question.id && surely(target, question))),
    );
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
    const answers = withoutCopies(item.evidence);
    const withDisputes = (some: readonly Reference[]): Unfinished => ({
      original,
      kind,
      answers: [
        ...answers.map((ref) => ({ ref, position: 'answer' })),
        ...some.map((ref) => ({ ref, position: 'disputed' })),
      ],
    });
    const build = (one: Unfinished) =>
      buildFollowups({ project: loaded, asOf: day, work: [one] })[0];
    // A dispute that is over by the day is history. One that holds and may not be shown
    // would leave the answer standing as if nobody disputed it.
    const all = build(withDisputes(against.map(refOf)))?.evidence ?? [];
    const isWithdrawn = (at: LineAt) =>
      all.some((e) => e.note === at.note && e.line === at.id && e.role === 'withdrawn');
    if (against.some((at) => isLeftOut(at, leftOut) && !isWithdrawn(at))) return [];
    // How each copy stands was judged above, so only now can one stand for the others.
    const visible = against.filter((at) => !isLeftOut(at, leftOut));
    const unfinished = withDisputes(
      withoutCopies(
        all.filter((e) => visible.some((at) => at.note === e.note && at.id === e.line)),
      ),
    );
    const settled = build(unfinished);
    return settled && !isDismissed(settled, dismissed) ? [unfinished] : [];
  });
}
