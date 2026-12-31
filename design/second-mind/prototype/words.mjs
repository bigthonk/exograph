// @ts-check
// The plain-language wording both prototypes share. It says what the data says: who wrote
// a line, for whom, and what nobody has confirmed. It never offers one line as the cause
// of another.

import { standingOf, supportOf } from '../lib/decisions.mjs';

/** @import { ObsLine, Author } from '../../../ui/src/api/generated.ts' */
/** @import { Memory } from '../lib/memory.mjs' */

const MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' ');

/** `2026-12-16` as "16 Dec 2026". @param {string} day */
export function dateWords(day) {
  const [y, m, d] = day.slice(0, 10).split('-');
  return m && d ? `${Number(d)} ${MONTHS[Number(m) - 1]} ${y}` : day;
}

/** `person:alice` as "Alice". @param {string} identity */
export function nameOf(identity) {
  const name = identity.replace(/^[a-z]+:/, '');
  return name.charAt(0).toUpperCase() + name.slice(1);
}

/** The person an agent acted for. @param {Author} author */
const personOf = (author) =>
  author.chain.find((id) => id !== author.actor && id.startsWith('person:'));

/** "Alice", or "Scout, an AI agent acting for Alice". @param {Author} author */
export function whoLong(author) {
  if (author.kind === 'human') return nameOf(author.actor);
  const person = personOf(author);
  return `${nameOf(author.actor)}, an AI agent${person ? ` acting for ${nameOf(person)}` : ''}`;
}

/** "Alice" or "Scout, AI agent". @param {Author} author */
export const whoShort = (author) =>
  author.kind === 'human' ? nameOf(author.actor) : `${nameOf(author.actor)}, AI agent`;

/**
 * The state a line's badge shows: its class name and its word.
 *
 * @param {ObsLine} line @param {string} day @param {Memory} memory
 * @returns {{ state: 'current' | 'replaced' | 'unconfirmed' | 'ended' | 'later', word: string }}
 */
export function stateOf(line, day, memory) {
  const standing = standingOf(line, day, memory.lines);
  if (standing === 'replaced') return { state: 'replaced', word: 'Replaced' };
  if (standing === 'ended') return { state: 'ended', word: 'Ended' };
  if (standing === 'later') return { state: 'later', word: 'Not yet' };
  const support = supportOf(line, day, memory.lines, memory.title(line.loc.note), (review) =>
    memory.raw.get(memory.key(review)),
  );
  return support === 'unconfirmed'
    ? { state: 'unconfirmed', word: 'Not confirmed' }
    : { state: 'current', word: 'Current' };
}

/** One sentence: who wrote the line, how sure they were, and when. @param {ObsLine} line @param {string} day */
export function madeBy(line, day) {
  const who = whoLong(line.author);
  const on = dateWords(day);
  const comma = line.author.kind === 'human' ? '' : ',';
  if (line.provenance === 'inferred') return `${who}${comma} inferred this on ${on}.`;
  if (line.provenance === 'hunch') return `${who}${comma} noted this as a hunch on ${on}.`;
  if (line.provenance === 'stated') return `${who}${comma} stated this on ${on}.`;
  return `${who}${comma} wrote this on ${on}, without saying how sure it is.`;
}
