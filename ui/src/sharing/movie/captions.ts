// Which captions may be drawn. A caption is the one text that reaches the file, so a text
// that looks like an address, a file, an account, an id or a clock time is refused. These
// rules catch a slip. They do not know a private name when they see one: whoever passes a
// caption answers for its words.

import { MovieError } from './types';

export const MAX_CAPTION = 80;

const REFUSED: ReadonlyArray<readonly [RegExp, string]> = [
  [/[/\\]/, 'a slash, as in an address or a path'],
  [/@/, 'an @, as in an account or an email address'],
  // Not "3.5", "e.g." or "Ph.D.".
  [
    /[\p{L}\p{N}]\.\p{L}{2}|[\p{L}\p{N}]{3}\.\p{L}/u,
    'a dot inside a word, as in a host or a file name',
  ],
  [/[\p{L}\p{N}]_|_[\p{L}\p{N}]/u, 'an underscore, as in an identifier'],
  [/\d:\d/, 'a clock time'],
  [/\d{4}-\d{2}-\d{2}/, 'a full date'],
  [/(?=[a-z\d]*\d)(?=[a-z\d]*[a-z])[a-z\d]{8,}/i, 'a run of letters and digits, as in an id'],
  [/\d+\.\d+\.\d/, 'numbers joined by dots, as in a network address or a full date'],
  [/\d{7,}/, 'a long number'],
];

/** The caption as it is drawn, or a refusal that names its place and not its words. */
export function safeCaption(text: string, index: number): string {
  const refuse = (why: string) =>
    new MovieError('bad-caption', `Caption ${index + 1} cannot be drawn: it has ${why}.`);
  if (typeof text !== 'string') throw refuse('no text');
  const line = text.normalize('NFC').trim().replace(/ +/g, ' ');
  if (line === '') throw refuse('no text');
  if (Array.from(line).length > MAX_CAPTION) throw refuse(`more than ${MAX_CAPTION} characters`);
  // Line breaks, controls, and marks that hide text or turn its direction.
  if (/[\p{C}\p{Zl}\p{Zp}]/u.test(line)) throw refuse('a character that is not shown');
  // Full-width and other look-alike forms are read as the plain ones.
  const plain = line.normalize('NFKC');
  for (const [pattern, why] of REFUSED) if (pattern.test(plain)) throw refuse(why);
  return line;
}
