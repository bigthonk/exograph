import { expect, it } from 'vitest';

import type { Hit, NoteLoc } from '../api/generated';
import { inspectHref } from './loc';

const checksum = `sha256:ab12cd34${'0'.repeat(56)}`;
const hit = (loc: Partial<NoteLoc>): Hit => ({
  scope: 'notes',
  score: 1,
  loc: { vault: 'org', note: 'sources/a.md', checksum, ...loc },
});

it('leads to the line of a source that matched, which has no id', () => {
  expect(inspectHref(hit({ lines: [12, 12] }), '')).toBe(
    '/inspect?vault=org&note=sources%2Fa.md&at=12.ab12cd34',
  );
});

it('leads to an observation by its id, and to a title by the note alone', () => {
  expect(inspectHref(hit({ lines: [12, 12], line_id: 'd7e2abc9b87a' }), '2026-01-01')).toBe(
    '/inspect?vault=org&note=sources%2Fa.md&line=d7e2abc9b87a&as_of=2026-01-01',
  );
  expect(inspectHref(hit({}), '')).toBe('/inspect?vault=org&note=sources%2Fa.md');
});
