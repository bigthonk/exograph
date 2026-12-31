// Where the results of a search go on the map. Each connected group of matches gets two
// columns, matches on the left and what they connect to on the right, so every line runs
// between the columns and no card covers another. Groups are packed into the width the
// map has; a match with no connection stands on its own after them. Pure and
// deterministic: opening details or selecting moves nothing.

import type { FocusEdge, FocusNode } from './reader';

export interface PlacedCard {
  node: FocusNode;
  x: number;
  y: number;
}

export interface FocusLayout {
  cards: PlacedCard[];
  byKey: ReadonlyMap<string, PlacedCard>;
  card: { width: number; height: number };
  width: number;
  height: number;
  /** Where the matches with no connection start, when others do connect. */
  apart: { x: number; y: number } | null;
}

export const CARD_HEIGHT = 68;
const ROW_GAP = 28;
const GROUP_GAP = 32;
const PAD = 20;
/** Room for the name above the matches with no connection. */
const APART_LABEL = 28;
/** Its width, on one line. */
const APART_WIDTH = 200;
/** Room beside a column for the lines between two of its own cards. */
const BEND = 36;

function groupsOf(nodes: readonly FocusNode[], edges: readonly FocusEdge[]): FocusNode[][] {
  const root = new Map(nodes.map((n) => [n.key, n.key]));
  const find = (key: string): string => {
    let at = key;
    while (root.get(at) !== at) at = root.get(at) ?? at;
    return at;
  };
  for (const e of edges) if (root.has(e.from) && root.has(e.to)) root.set(find(e.to), find(e.from));
  const groups = new Map<string, FocusNode[]>();
  for (const node of nodes) {
    const key = find(node.key);
    const group = groups.get(key);
    if (group) group.push(node);
    else groups.set(key, [node]);
  }
  return [...groups.values()];
}

/** Lays the answer out for a map `room` CSS pixels wide. */
export function placeFocus(
  nodes: readonly FocusNode[],
  edges: readonly FocusEdge[],
  room: number,
  textScale = 1,
): FocusLayout {
  const compact = room < 560;
  const lane = compact ? 44 : 112;
  const cardHeight = Math.round(CARD_HEIGHT * textScale);
  const rowGap = Math.round(ROW_GAP * textScale);
  const apartLabel = Math.round(APART_LABEL * textScale);
  // Room for the bent lines is taken only when two matches connect to each other.
  const matches = new Set(nodes.filter((n) => n.kind === 'match').map((n) => n.key));
  const bent = edges.some((e) => matches.has(e.from) && matches.has(e.to)) ? BEND : 0;
  const width = compact ? Math.max(80, Math.min(200, (room - 2 * PAD - lane - bent) / 2)) : 200;
  const step = cardHeight + rowGap;
  const groups = groupsOf(nodes, edges);
  const joined = groups.filter((g) => g.length > 1);
  const alone = groups.filter((g) => g.length === 1).flat();

  const cards: PlacedCard[] = [];
  const inner = Math.max(room - 2 * PAD, width);
  let x = PAD;
  let y = PAD;
  let rowHeight = 0;
  const put = (w: number, h: number): { x: number; y: number } => {
    if (x > PAD && x + w > PAD + inner) {
      x = PAD;
      y += rowHeight + GROUP_GAP;
      rowHeight = 0;
    }
    const at = { x, y };
    x += w + GROUP_GAP;
    rowHeight = Math.max(rowHeight, h);
    return at;
  };

  for (const group of joined) {
    const left = group.filter((n) => n.kind === 'match');
    const rows = new Map(left.map((n, i) => [n.key, i]));
    const pull = (node: FocusNode) => {
      const at = edges.flatMap((e) => {
        const other = e.from === node.key ? e.to : e.to === node.key ? e.from : null;
        const row = other === null ? undefined : rows.get(other);
        return row === undefined ? [] : [row];
      });
      return at.length ? at.reduce((a, b) => a + b, 0) / at.length : 0;
    };
    const right = group
      .filter((n) => n.kind !== 'match')
      .map((node, i) => ({ node, pull: pull(node), i }))
      .sort((a, b) => a.pull - b.pull || a.i - b.i)
      .map(({ node }) => node);
    const bends = edges.some((e) => rows.has(e.from) && rows.has(e.to)) ? BEND : 0;
    const tallest = Math.max(left.length, right.length);
    const at = put(bends + width + (right.length ? lane + width : 0), tallest * step - rowGap);
    const column = (list: readonly FocusNode[], cx: number) => {
      const top = at.y + ((tallest - list.length) * step) / 2;
      list.forEach((node, i) => cards.push({ node, x: cx, y: top + i * step }));
    };
    column(left, at.x + bends);
    column(right, at.x + bends + width + lane);
  }

  let apart: FocusLayout['apart'] = null;
  if (alone.length > 0) {
    if (joined.length > 0) {
      x = PAD;
      y += rowHeight + GROUP_GAP;
      rowHeight = 0;
      apart = { x: PAD, y };
      y += apartLabel;
    }
    for (const node of alone) {
      const at = put(width, cardHeight);
      cards.push({ node, ...at });
    }
  }
  return {
    cards,
    byKey: new Map(cards.map((c) => [c.node.key, c])),
    card: { width, height: cardHeight },
    width: Math.max(...cards.map((c) => c.x + width), apart ? PAD + APART_WIDTH : 0) + PAD,
    height: Math.max(...cards.map((c) => c.y + cardHeight), 0) + PAD,
    apart,
  };
}

/** The line of an edge: across the lane, or bent beside a column its two ends share. */
export function edgePath(from: PlacedCard, to: PlacedCard, card: FocusLayout['card']): string {
  const middle = card.height / 2;
  const y1 = from.y + middle;
  const y2 = to.y + middle;
  if (from.x === to.x) {
    const bend = Math.min(BEND - 6, 14 + Math.abs(y2 - y1) / 12);
    return `M ${from.x} ${y1} C ${from.x - bend} ${y1}, ${to.x - bend} ${y2}, ${to.x} ${y2}`;
  }
  const right = from.x < to.x;
  const x1 = right ? from.x + card.width : from.x;
  const x2 = right ? to.x : to.x + card.width;
  const reach = (x2 - x1) / 2;
  return `M ${x1} ${y1} C ${x1 + reach} ${y1}, ${x2 - reach} ${y2}, ${x2} ${y2}`;
}
