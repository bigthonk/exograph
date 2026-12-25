// A milestone of the scope as one of the period's highlights. It goes in like any other
// claim: with the lines behind it, on its own day, and only when all that bears on it was
// read. The host's own milestones stand first, and `../periods` shows one.

import type { NoteLoc } from '../../api/generated';
import type { History, Milestone } from '../../activity/milestones';
import type { Evidence } from '../periods';

export function milestoneEvidence(milestones: readonly Milestone[], history: History): Evidence[] {
  const lines = new Map<string, NoteLoc>();
  for (const note of history.notes.records)
    for (const { loc } of note.lines)
      if (loc.line_id !== undefined)
        lines.set(JSON.stringify([note.vault, note.path, loc.line_id]), loc);
  return milestones
    .filter((milestone) => milestone.complete)
    .toReversed()
    .flatMap(({ day, title, explanation, evidence }): Evidence[] => {
      const sources = evidence.flatMap(
        ({ vault, note, line }) => lines.get(JSON.stringify([vault, note, line])) ?? [],
      );
      if (sources.length === 0 || sources.length < evidence.length) return [];
      return [
        {
          theme: 'milestone',
          origin: 'new',
          at: day,
          summary: `${title}. ${explanation}`,
          sources,
        },
      ];
    });
}
