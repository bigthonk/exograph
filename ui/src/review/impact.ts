import type { LinksResult, NoteLoc } from '../api/generated';

// A note-level citation has no target line id, so asking links for just the
// corrected line would miss it (eval/impact).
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

function sameNote(a: NoteLoc, b: NoteLoc) {
  return a.note === b.note && a.checksum === b.checksum;
}

export function dependents(source: NoteLoc, corrected: string, answer: LinksResult) {
  const rows: Dependent[] = [];
  const edges: (Step & { to: NoteLoc; text: string | undefined })[] = [];
  let incomplete = answer.cut || answer.more || !answer.edges || answer.edges.length > LIMIT;
  for (const { kind, from, to, name, depth, cut, text } of (answer.edges ?? []).slice(0, LIMIT)) {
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
    edges.push({ from, to, relation: name, text });
  }
  // A missing intermediate note or a changed source breaks the path. A
  // pointer to a different line of a visible note is simply unrelated.
  if (
    edges.some(({ to }) =>
      to.note === source.note
        ? !sameNote(to, source)
        : !edges.some(({ from }) => sameNote(to, from)),
    )
  )
    incomplete = true;

  // links expands whole notes. Two pointers in the same note can arrive at
  // the same server depth even when one points to the other. Walk the page
  // breadth first by line, preferring citations among equally short paths.
  edges.sort((a, b) => Number(b.relation === 'src') - Number(a.relation === 'src'));
  const seen = new Set<string>();
  let frontier: { loc: NoteLoc; path: Step[] }[] = [{ loc: source, path: [] }];
  for (let hop = 1; hop <= DEPTH && frontier.length; hop++) {
    const next: typeof frontier = [];
    for (const { from, to, relation, text } of edges) {
      // A replacement pointer records the correction itself.
      if (
        relation === 'supersedes' ||
        (from.note === source.note &&
          (from.line_id === source.line_id || from.line_id === corrected))
      )
        continue;
      const key = JSON.stringify([from.note, from.line_id ?? from.lines]);
      if (seen.has(key)) continue;
      const parent = frontier.find(
        ({ loc }) => sameNote(to, loc) && (!to.line_id || to.line_id === loc.line_id),
      );
      if (!parent) continue;
      seen.add(key);
      if (hop === DEPTH) incomplete = true;
      const path = [{ from, relation }, ...parent.path];
      rows.push({ key, text, path });
      next.push({ loc: from, path });
    }
    frontier = next;
  }
  return { rows, incomplete };
}
