import { expect, it } from 'vitest';

import type { Hit, ObsLine } from '../api/generated';
import { hitWords } from './words';

const NOTE = { vault: 'org', note: 'a.md', checksum: `sha256:${'0'.repeat(64)}` };
const NONE: Hit = { scope: 'notes', score: 1, loc: NOTE };

const LINE = {
  loc: { ...NOTE, line_id: 'd7e2abc9b87a' },
  category: 'decision',
  provenance: 'stated',
  author: {
    id: 'abcd1234',
    kind: 'human',
    actor: 'person:dana',
    chain: ['person:dana'],
    owners: {},
    identity_trust: 'local',
    origin: 'record',
  },
  sources: [],
  pointers: [],
  anchors: [],
} satisfies ObsLine;

const AT = `@${'ab12'.repeat(10)}`;
const REPO = 'code://example.test/harbor/api';
const lines = (...texts: string[]) =>
  hitWords(texts.map((text) => ({ ...NONE, text: [text], line: LINE })));
const words = (...texts: string[]) => lines(...texts).map((hit) => hit.words);

it('gives the words of a line without its tokens, and an anchor in it by its file and place', () => {
  expect(
    words(
      '- [decision] Orchid opens on Monday. src:[[Rota]] #stated (by:dana 2026-10-01) (2026-10-01)',
      `- [fact] Use ${REPO}/src/retry.rs#spend${AT} here #stated`,
      `- [fact] Use ${REPO}/src/retry.rs${AT} here #stated`,
      // Two files may be cited at the same lines.
      `- [fact] Use ${REPO}/src/retry.rs#L42${AT} #stated`,
      `- [fact] Use ${REPO}/src/quota.rs#L42${AT} #stated`,
      // Nothing but tokens: the line as written.
      '- [fact] #stated',
    ),
  ).toEqual([
    'Orchid opens on Monday.',
    'Use retry.rs#spend here',
    'Use retry.rs here',
    'Use retry.rs#L42',
    'Use quota.rs#L42',
    '- [fact] #stated',
  ]);
});

it('keeps what only looks like a token until its spaces are drawn as one', () => {
  expect(
    words(
      '- [fact] Keep (by:alice  2026) visible #stated',
      '- [fact] Keep (by:bob  2026) visible #stated',
      // As the parser reads it: with one space it is a stamp.
      '- [fact] Keep (by:bob 2026) visible #stated',
    ),
  ).toEqual(['Keep (by:alice 2026) visible', 'Keep (by:bob 2026) visible', 'Keep visible']);
});

it('gives other text of a note as written but for its anchors, and none for a hit on the note itself', () => {
  const text = (...texts: string[]) => hitWords([{ ...NONE, text: texts }])[0]?.words;
  expect(text('# Orchid #stated')).toBe('# Orchid #stated');
  expect(text(`See ${REPO}/src/retry.rs#spend${AT}.`)).toBe('See retry.rs#spend.');
  expect(text('')).toBe('');
  expect(hitWords([NONE])).toEqual([{ words: '', whole: true }]);
});

it('keeps an anchor as written where another hit would read the same without it', () => {
  const client = `Use ${REPO}/client/index.ts#start${AT}`;
  const server = `Use ${REPO}/server/index.ts#start${AT}`;
  const later = `Use ${REPO}/server/index.ts#start@${'cd34'.repeat(10)}`;
  // A page draws two spaces as one.
  const spaced = ['retry%20policy.rs', 'retry%20%20policy.rs'].map((f) => `Use ${REPO}/${f}${AT}`);
  expect(words(...spaced)).toEqual(spaced);
  // Nor does it draw one at either end.
  for (const [plain, odd] of [
    ['retry.rs', 'retry.rs%20'],
    ['retry.rs', '%20retry.rs'],
  ]) {
    const ends = [plain, odd].map((f) => `${REPO}/${f ?? ''}${AT}`);
    expect(words(...ends)).toEqual(ends);
  }
  const all = lines(
    ...[client, server, later, server].map((line) => `- [fact] ${line} #stated`),
    `- [fact] See ${REPO}/server/index.ts#start${AT} #stated`,
  );
  expect(all.map((hit) => hit.words)).toEqual([
    client,
    server,
    later,
    server,
    'See index.ts#start',
  ]);
  expect(all.map((hit) => hit.whole)).toEqual([true, true, true, true, false]);
});

it('asks for a whole row where hits start alike for long, and only there', () => {
  const whole = (...texts: string[]) => lines(...texts).map((hit) => hit.whole);
  const start = 'Orchid opening times for the coming season begin on';
  expect(whole(`${start} Monday.`, 'Orchid is closed.', `${start} Tuesday.`)).toEqual([
    true,
    false,
    true,
  ]);
  // One that ends where the other goes on, at the limit.
  expect(whole('Orchids op', 'Orchids open')).toEqual([true, true]);
  expect(whole('Orchids o', 'Orchids open')).toEqual([false, false]);
  expect(whole(start, `${start} Monday.`)).toEqual([true, true]);
  // The same throughout, alone, or different early on.
  expect(whole(start, start)).toEqual([false, false]);
  expect(whole(start)).toEqual([false]);
  expect(
    whole('Orchid 1 is about the greenhouse rota.', 'Orchid 2 is about the greenhouse rota.'),
  ).toEqual([false, false]);
  // Eight lines that each differ from the rest in another place.
  const days = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
  const rota = [undefined, ...days].map(
    (seen) =>
      `The rota of the orchid greenhouse is: ${days
        .map((day) => `${day} ${day === seen ? 'inspection' : 'maintenance'}`)
        .join(', ')}.`,
  );
  expect(whole(...rota)).toEqual(rota.map(() => true));
});
