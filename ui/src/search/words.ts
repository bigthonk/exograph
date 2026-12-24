// The words that notes are searched for, as the server takes them from a query (contract 3.1).
// fixtures/note-words.json holds both to the same table.

/** What ends a word of a sentence, or a part of the sentence. */
const ENDS = '.,;:?!…–—。，、；：？！؟،؛';
const QUOTES = '"\'`“”„‘’‚«»‹›';
const CLOSES = new Map([
  ['(', ')'],
  ['[', ']'],
  ['{', '}'],
  ['（', '）'],
  ['「', '」'],
]);
const OPENS = new Map([...CLOSES].map(([open, close]) => [close, open]));

/** For the place of each bracket in a word, that of the one it belongs to, if there is one. */
function partners(chars: string[]): Map<number, number> {
  const waiting = new Map<string, number[]>([...CLOSES.keys()].map((open) => [open, []]));
  const found = new Map<number, number>();
  chars.forEach((c, at) => {
    waiting.get(c)?.push(at);
    const open = waiting.get(OPENS.get(c) ?? '')?.pop();
    if (open !== undefined) found.set(at, open).set(open, at);
  });
  return found;
}

/** A word without the punctuation that a sentence puts around it: `launch` for `launch?`.
 *  The dot of `.env` and the brackets of `f()` belong to a name and stay. */
export function bareWord(word: string): string {
  const chars = Array.from(word);
  const partner = partners(chars);
  // What is left is from `low` to `high`, both included.
  let low = 0;
  let high = chars.length - 1;
  while (low <= high) {
    const first = chars[low] ?? '';
    const last = chars[high] ?? '';
    if (OPENS.has(last) ? (partner.get(high) ?? -1) < low : (ENDS + QUOTES).includes(last)) high--;
    else if (
      CLOSES.has(first) ? (partner.get(low) ?? high) >= high : (QUOTES + '¿¡').includes(first)
    )
      low++;
    else break;
  }
  return chars.slice(low, high + 1).join('');
}

/** The words of a query, as they are written. */
export function queryWords(query: string): string[] {
  // Not \s, which has U+FEFF too.
  return query.split(/[\p{White_Space}\p{Cc}]+/u).filter(Boolean);
}

/** The words of a query without the punctuation of a sentence, unless there is nothing else. */
export function noteWords(query: string): string[] {
  const words = queryWords(query);
  const bare = words.map(bareWord).filter(Boolean);
  return bare.length > 0 ? bare : words;
}
