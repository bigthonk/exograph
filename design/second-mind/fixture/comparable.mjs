// @ts-check

/**
 * The capture with what changes from day to day or run to run made equal: a line's stamp
 * date is part of its id and of its note's checksum, and each write has a new write id.
 * Ids become numbers in the order they are met, so which id points at which is compared.
 *
 * @param {{ states: object }} story
 * @returns {unknown}
 */
export function comparable(story) {
  /** @type {Map<string, string>} */
  const names = new Map();
  /** @param {string} kind */
  const name = (kind) => (/** @type {string} */ id) => {
    const known = names.get(id) ?? `<${kind} ${names.size + 1}>`;
    names.set(id, known);
    return known;
  };
  const text = JSON.stringify(story.states)
    .replace(/sha256:[0-9a-f]{64}/g, name('checksum'))
    .replace(/(?<="line_id":"|#\^)[0-9a-f]{12}/g, name('line'))
    .replace(/(?<="write_id":")[^"]+/g, name('write'))
    .replace(/(?<="written":"|\\ncreated: )[0-9-]+/g, '<today>')
    .replace(/(\(by:[a-z]+@[0-9a-f]{8} )[0-9-]+\)/g, '$1<today>)');
  return JSON.parse(text);
}
