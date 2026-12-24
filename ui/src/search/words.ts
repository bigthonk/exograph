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

/** The place of each opening bracket of one kind, with that of the one that closes it. */
function pairs(chars: string[], open: string, close: string): Map<number, number> {
  const waiting: number[] = [];
  const found = new Map<number, number>();
  chars.forEach((c, at) => {
    if (c === open) waiting.push(at);
    else if (c === close) {
      const from = waiting.pop();
      if (from !== undefined) found.set(from, at);
    }
  });
  return found;
}

function lastGoes(chars: string[], last: string): boolean {
  const open = OPENS.get(last);
  if (open === undefined) return ENDS.includes(last) || QUOTES.includes(last);
  return ![...pairs(chars, open, last).values()].includes(chars.length - 1);
}

function firstGoes(chars: string[], first: string): boolean {
  const close = CLOSES.get(first);
  if (close === undefined) return QUOTES.includes(first) || '¿¡'.includes(first);
  const end = chars.length - 1;
  return (pairs(chars, first, close).get(0) ?? end) === end;
}

/** A word without the punctuation that a sentence puts around it: `launch` for `launch?`.
 *  The dot of `.env` and the brackets of `f()` belong to a name and stay. */
export function bareWord(word: string): string {
  let chars = Array.from(word);
  for (;;) {
    const first = chars[0];
    const last = chars[chars.length - 1];
    if (first === undefined || last === undefined) return '';
    if (lastGoes(chars, last)) chars = chars.slice(0, -1);
    else if (firstGoes(chars, first)) chars = chars.slice(1);
    else return chars.join('');
  }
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
