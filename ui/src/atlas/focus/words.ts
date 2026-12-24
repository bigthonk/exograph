// The words the map and the list share, so both say the same of a node and an edge.

import type { FocusAnswer, FocusEdge, FocusNode, NodeKind } from './reader';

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

/** "4 more connections", or "up to 4 more" where the filters or the day may leave some out. */
export function restWord(rest: { count: number; exact: boolean }): string {
  if (rest.count === 0) return 'More connections than the server lists';
  const n = rest.count.toLocaleString();
  return `${rest.exact ? '' : 'up to '}${n} more ${rest.count === 1 ? 'connection' : 'connections'}`;
}
