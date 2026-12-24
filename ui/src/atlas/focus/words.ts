// The words the map and the list share, so both say the same of a node and an edge.

import type { FocusAnswer, FocusEdge, FocusNode, NodeKind, Rest } from './reader';

export const KIND_WORD: Record<NodeKind, string> = {
  match: 'Match',
  source: 'Source',
  code: 'Code',
  context: 'Context note',
};

export interface Connection {
  edge: FocusEdge;
  other: FocusNode;
  /** The relation as read from the node: `cites` before the other end, `cites this` after. */
  text: string;
  outward: boolean;
}

/** Both ways a connection is read: `cites Outage review`, `Outage review cites this`. */
function wordsOf(edge: FocusEdge, outward: boolean): string {
  if (outward) return edge.name;
  return edge.kind === 'anchor' ? 'points here' : `${edge.name} this`;
}

/** The shown edges of a node, each with its other end and its direction in words. */
export function connectionsOf(answer: FocusAnswer, key: string): Connection[] {
  const byKey = new Map(answer.nodes.map((n) => [n.key, n]));
  return answer.edges.flatMap((edge) => {
    const outward = edge.from === key;
    if (!outward && edge.to !== key) return [];
    const other = byKey.get(outward ? edge.to : edge.from);
    return other ? [{ edge, other, outward, text: wordsOf(edge, outward) }] : [];
  });
}

/** "Source of A, B, connected to C": what a connected node is to the matches beside it. */
export function roleOf(node: FocusNode, connections: readonly Connection[]): string {
  const names = (of: readonly Connection[]) => of.map((c) => c.other.title).join(', ');
  const cited = connections.filter((c) => c.edge.kind === 'citation' && !c.outward);
  const others = connections.filter((c) => !cited.includes(c));
  if (node.kind !== 'source' || others.length === 0)
    return `${KIND_WORD[node.kind]} of ${names(connections)}`;
  return `${KIND_WORD.source} of ${names(cited)}, connected to ${names(others)}`;
}

/** A connection to the chosen node, on the card at its other end: "cites it" under its title. */
export function cardWords({ edge, outward }: Connection): string {
  if (!outward) return `${edge.name} it`;
  return edge.kind === 'anchor' ? 'it points here' : `it ${edge.name} this`;
}

/** A matching note that is itself a source. */
export function isSource(node: FocusNode): boolean {
  return node.kind === 'match' && node.path?.startsWith('sources/') === true;
}

export function notesWord(n: number): string {
  return `${n.toLocaleString()} ${n === 1 ? 'note' : 'notes'}`;
}

/** "Showing 12 of 40 notes": how much of the search the map holds. */
export function countLine(answer: FocusAnswer): string {
  const shown = answer.nodes.filter((n) => n.kind === 'match').length;
  const total = `${answer.matched.toLocaleString()}${answer.moreMatches ? ' or more' : ''}`;
  const one = answer.matched === 1 && !answer.moreMatches;
  if (shown < answer.matched || answer.moreMatches)
    return `Showing ${shown.toLocaleString()} of ${total} matching notes`;
  return `${total} matching ${one ? 'note' : 'notes'}`;
}

/**
 * "4 more connections"; "up to 4 more" where the filters or the day may leave some out;
 * "4 or more" where the server has not listed them all.
 */
export function restWord({ count, exact, more }: Rest): string {
  if (count === 0 || (more && !exact)) return 'more connections';
  const n = count.toLocaleString();
  if (more) return `${n} or more connections`;
  return `${exact ? '' : 'up to '}${n} more ${count === 1 ? 'connection' : 'connections'}`;
}
