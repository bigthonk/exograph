import type { LinksResult, NoteLoc } from '../api/generated';

// One bounded breadth-first page. A note-level citation has no target line id,
// so asking links for just the corrected line would miss it (eval/impact).
export const DEPTH = 3;
export const LIMIT = 50;

interface Step {
  from: NoteLoc;
  relation: string;
}

export interface Dependent {
  key: string;
  text: string | undefined;
  path: Step[];
}

export function dependents(source: NoteLoc, corrected: string, answer: LinksResult) {
  const rows: Dependent[] = [];
  let incomplete = answer.cut || answer.more || (answer.edges?.length ?? 0) > LIMIT;
  const edges = (answer.edges ?? []).slice(0, LIMIT);
  // Prefer a citation if the same line also mentions its source at this hop.
  edges.sort((a, b) => a.depth - b.depth || Number(b.name === 'src') - Number(a.name === 'src'));
  const seen = new Set<string>();
  for (const { kind, from, to, name, depth, cut, text } of edges) {
    if (kind !== 'relation') continue;
    if (
      cut ||
      from.cut ||
      to.cut ||
      !('note' in from) ||
      !('note' in to) ||
      from.vault !== source.vault ||
      to.vault !== source.vault ||
      !name ||
      depth < 1 ||
      depth > DEPTH
    ) {
      incomplete = true;
      continue;
    }
    // The replacement itself and a cycle back to the original are not work to review.
    if (
      from.note === source.note &&
      (from.line_id === source.line_id || from.line_id === corrected)
    )
      continue;
    // Only extend an unbroken, visible path. A pointer to a different line
    // of the same note does not establish a dependency on this one.
    const matches = (loc: NoteLoc) =>
      to.note === loc.note &&
      to.checksum === loc.checksum &&
      (!to.line_id || to.line_id === loc.line_id);
    const previous =
      depth === 1
        ? matches(source)
          ? []
          : undefined
        : rows.find(
            (row) => row.path.length === depth - 1 && row.path[0] && matches(row.path[0].from),
          )?.path;
    if (!previous) {
      if (depth > 1 || to.checksum !== source.checksum || to.note !== source.note)
        incomplete = true;
      continue;
    }
    const key = JSON.stringify([from.note, from.line_id ?? from.lines]);
    if (seen.has(key)) continue;
    seen.add(key);
    if (depth === DEPTH) incomplete = true;
    rows.push({ key, text, path: [{ from, relation: name }, ...previous] });
  }
  return { rows, incomplete };
}
