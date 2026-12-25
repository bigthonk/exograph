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

/** Lines that ask, dispute, want or agree: none of them answers a question. */
const NO_ANSWER = new Set(['question', 'contradiction', 'goal', 'endorsed']);

/** Whether a title or path in a wiki link is this note's. */
const names = (target: string, { note, title }: LineAt) =>
  target === title || target === note || `${target}.md` === note;

/** The lines a line names in its words: `[[Title#^id]]`. */
function named(raw: string): Array<{ target: string; id: string }> {
  return textParts(parseLine(raw).body).flatMap((part) => {
    if (part.kind !== 'link') return [];
    const match = /^(.*)#\^([0-9a-f]{12})$/.exec((part.target.split('|')[0] ?? '').trim());
    return match ? [{ target: match[1]?.trim() ?? '', id: match[2] ?? '' }] : [];
  });
}

const pointsAt = (from: LineAt, to: LineAt, type: 'supersedes' | 'contradicts') =>
  from.record.pointers.some(
    (p) => p.type === type && p.resolved && p.line_id === to.id && names(p.target, to),
  );

/**
 * What a dismissed follow-up is remembered by: the question with the lines that spoke to it
 * then. It is offered again when another one does. References only, no words.
 */
export function followupRef({ original, evidence }: Followup): LineRef {
  const lines = evidence.map((e) => `${e.note}#${e.line}`).sort();
  return { note: original.note, line: [original.line, ...lines].join(' ') };
}

/**
 * The questions to show in a reading as of `day`, each with the lines that speak to it.
 * `Followups` judges them by their dates; two passes over it find the conflicts here.
 */
export function followupsOf(
  loaded: Loaded,
  leftOut: LeftOut,
  day: string,
  dismissed: (ref: LineRef) => boolean,
): Unfinished[] {
  const { vault } = loaded.scope;
  const lines = linesOf(loaded);
  const shown = lines.filter((at) => !isLeftOut(at, leftOut));
  const refOf = ({ note, id }: LineAt): Reference => ({ vault, note, line: id });

  const work = shown.flatMap((question): Unfinished[] => {
    if (question.record.category !== 'question') return [];
    const answers = shown.filter(
      (at) =>
        !NO_ANSWER.has(at.record.category) &&
        (pointsAt(at, question, 'supersedes') ||
          named(at.raw).some(({ target, id }) => id === question.id && names(target, question))),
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
    const against = contradictions.filter((at) =>
      answered.some((answer) => pointsAt(at, answer, 'contradicts')),
    );
    // The answer would be shown as if nobody disputed it.
    if (against.some((at) => isLeftOut(at, leftOut))) return [];
    const unfinished: Unfinished = {
      original,
      kind,
      answers: [
        ...item.evidence.map((ref) => ({ ref, position: 'answer' })),
        ...against.map((at) => ({ ref: refOf(at), position: 'disputed' })),
      ],
    };
    const [settled] = buildFollowups({ project: loaded, asOf: day, work: [unfinished] });
    return settled && !dismissed(followupRef(settled)) ? [unfinished] : [];
  });
}
