import { describe, expect, it } from 'vitest';

import { markParts } from './highlight';

describe('search hit marks', () => {
  it('marks each query word', () => {
    expect(markParts('The refund window is 30 days', 'refund window', 'words')).toEqual([
      { text: 'The ', hit: false },
      { text: 'refund', hit: true },
      { text: ' ', hit: false },
      { text: 'window', hit: true },
      { text: ' is 30 days', hit: false },
    ]);
  });

  it('marks a literal substring and leaves a bad regex unmarked', () => {
    expect(markParts('Refund window', 'fund', 'literal').some((part) => part.hit)).toBe(true);
    expect(markParts('Refund window', '(', 'regex')).toEqual([
      { text: 'Refund window', hit: false },
    ]);
  });
});
