import { expect, it } from 'vitest';

import table from '../../../fixtures/note-words.json';
import { noteWords } from './words';

it('takes the words of a question as the server does', () => {
  expect(table.length).toBeGreaterThan(10);
  for (const [query, words] of table as [string, string[]][]) {
    expect(noteWords(query), query).toEqual(words);
  }
});
