import { describe, expect, it } from 'vitest';

import { EMPTY_STATE } from '../../search/grammar';
import { CARD_HEIGHT, placeFocus, type FocusLayout } from './place';
import { FocusReader, type FocusNode } from './reader';
import { FakeMemory, threeHits, type FakeNote } from './testing';

async function answerOf(notes: FakeNote[]) {
  const reader = new FocusReader(
    new FakeMemory(notes) as never,
    { ...EMPTY_STATE, scope: ['notes'], q: 'retry budget' },
    null,
  );
  return reader.load({ hits: 24, more: {} }, new AbortController().signal);
}

function overlaps(layout: FocusLayout): string[] {
  const { width, height } = layout.card;
  return layout.cards.flatMap((a, i) =>
    layout.cards
      .slice(i + 1)
      .filter((b) => Math.abs(a.x - b.x) < width && Math.abs(a.y - b.y) < height)
      .map((b) => `${a.node.title} / ${b.node.title}`),
  );
}

/** Matches in chains and stars, some alone. */
function tangle(): FakeNote[] {
  return Array.from({ length: 24 }, (_, i) => i).flatMap((i): FakeNote[] => [
    {
      path: `m${i}.md`,
      title: `Match ${i}`,
      lines: [{ text: 'retry budget', cites: i % 3 ? [`Log ${i % 4}`] : [] }],
      relations: i % 5 === 1 ? [['uses', `Match ${i - 1}`]] : [],
    },
    ...(i < 4 ? [{ path: `s/${i}.md`, title: `Log ${i}`, lines: [] }] : []),
  ]);
}

describe('the places of the results', () => {
  it.each([286, 326, 390, 700, 1100])(
    'keeps every card clear of the others at %i px',
    async (room) => {
      for (const notes of [threeHits(), tangle()]) {
        const answer = await answerOf(notes);
        const layout = placeFocus(answer.nodes, answer.edges, room);
        expect(layout.cards).toHaveLength(answer.nodes.length);
        expect(overlaps(layout)).toEqual([]);
        for (const c of layout.cards) expect(c.x).toBeGreaterThanOrEqual(0);
        expect(layout.width).toBeLessThanOrEqual(room);
      }
    },
  );

  it('sets the match with no connection apart, below the connected ones', async () => {
    const answer = await answerOf(threeHits());
    const layout = placeFocus(answer.nodes, answer.edges, 700);
    const y = (title: string) => layout.cards.find((c) => c.node.title === title)?.y ?? NaN;
    expect(layout.apart).not.toBeNull();
    expect(y('Batch import rules')).toBeGreaterThan(
      Math.max(y('Gateway limits'), y('Outage review')),
    );
  });

  it('scales card heights and keeps cards clear when textScale grows', async () => {
    const answer = await answerOf(tangle());
    const layout = placeFocus(answer.nodes, answer.edges, 700, 1.5);
    expect(layout.card.height).toBe(Math.round(CARD_HEIGHT * 1.5));
    expect(overlaps(layout)).toEqual([]);
  });
});

it('keeps room for the words above the matches that stand alone', () => {
  const match = (key: string): FocusNode => ({
    key,
    kind: 'match',
    title: key,
    place: 'org',
    repo: null,
    vault: 'org',
    path: `${key}.md`,
    anchor: null,
    drift: null,
    lines: [],
    alsoMatches: false,
  });
  const uses = { key: 'e', kind: 'relation', name: 'uses', from: 'a', to: 'b' } as const;
  // A narrow map on which nothing beside the words is as wide as they are.
  const layout = placeFocus([match('a'), match('b'), match('c')], [uses], 286);
  expect(layout.width).toBeGreaterThanOrEqual((layout.apart?.x ?? Infinity) + 190);
  expect(layout.width).toBeLessThanOrEqual(286);
});
