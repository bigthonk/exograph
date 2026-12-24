import { describe, expect, it } from 'vitest';

import { markParts } from './highlight';

describe('search hit marks', () => {
  it('marks each query word', () => {
    expect(markParts('The refund window is 30 days', 'refund window', 'words', 'notes')).toEqual([
      { text: 'The ', hit: false },
      { text: 'refund', hit: true },
      { text: ' ', hit: false },
      { text: 'window', hit: true },
      { text: ' is 30 days', hit: false },
    ]);
  });

  it('marks in notes the words of a question without its punctuation, and code as written', () => {
    const marked = (text: string, query: string, scope: 'notes' | 'code') =>
      markParts(text, query, 'words', scope)
        .filter((part) => part.hit)
        .map((part) => part.text);
    expect(marked('Will Kestrel launch? It launches.', '"Kestrel" launch?', 'notes')).toEqual([
      'Kestrel',
      'launch',
      'launch',
    ]);
    expect(marked('call f(); then f()', 'f();', 'code')).toEqual(['f();']);
    expect(marked('f() and f', 'f? f()', 'notes')).toEqual(['f()', 'f']);
    expect(marked('call foo.bar()', 'foo.bar? bar()', 'notes')).toEqual(['foo.bar()']);
    // The server takes U+FEFF for no white space.
    expect(marked('a\uFEFFb', '\uFEFF', 'notes')).toEqual(['\uFEFF']);
  });

  it('marks the full span of words that overlap themselves and each other', () => {
    expect(markParts('banana', 'ban ana', 'words', 'notes')).toEqual([
      { text: 'banana', hit: true },
    ]);
    expect(markParts('banana', 'ana', 'words', 'code')).toEqual([
      { text: 'b', hit: false },
      { text: 'anana', hit: true },
    ]);
  });

  it('marks a literal substring and leaves a bad regex unmarked', () => {
    expect(markParts('Refund window', 'fund', 'literal', 'notes').some((part) => part.hit)).toBe(
      true,
    );
    expect(markParts('Refund window', '(', 'regex', 'notes')).toEqual([
      { text: 'Refund window', hit: false },
    ]);
  });

  it('skips overlaps outside words mode and steps past empty regex matches', () => {
    const firstOnly = [
      { text: 'b', hit: false },
      { text: 'ana', hit: true },
      { text: 'na', hit: false },
    ];
    expect(markParts('banana', 'ana', 'literal', 'notes')).toEqual(firstOnly);
    expect(markParts('banana', '^|ana', 'regex', 'notes')).toEqual(firstOnly);
  });
});
