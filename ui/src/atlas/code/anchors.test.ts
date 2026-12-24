import { describe, expect, it } from 'vitest';

import { anchorsOf, linesOfSymbol, notesOfSymbol, notesUnder, openAnchors } from './anchors';
import { anchor, HEAD, REPO } from './test-server';

const loc = (symbol: string, lines: [number, number], path = 'src/a.rs') => ({
  repo: REPO,
  path,
  commit: HEAD,
  symbol,
  lines,
});
const drifted = (link: ReturnType<typeof anchor>) => {
  if (link.drift) link.drift.drift = 'changed';
  return link;
};

describe('the notes of a symbol', () => {
  const run = loc('run', [10, 20]);
  it.each([
    ['its name', anchor('n.md', 'src/a.rs', 'run'), 1],
    ['another name', anchor('n.md', 'src/a.rs', 'runner'), 0],
    ['its name in another file', anchor('n.md', 'src/b.rs', 'run'), 0],
    ['its first line', anchor('n.md', 'src/a.rs', [1, 10]), 1],
    ['its last line', anchor('n.md', 'src/a.rs', [20, 30]), 1],
    ['the line after it', anchor('n.md', 'src/a.rs', [21, 30]), 0],
    ['lines that have moved', drifted(anchor('n.md', 'src/a.rs', [12, 13])), 0],
    ['the whole file', anchor('n.md', 'src/a.rs'), 0],
  ])('are those with an anchor to %s: %#', (_, link, notes) => {
    expect(notesOfSymbol(anchorsOf([link]), run)).toBe(notes);
  });

  it('are counted once, however many of their lines point there', () => {
    const links = [anchor('n.md', 'src/a.rs', 'run'), anchor('n.md', 'src/a.rs', [12, 13])];
    expect(notesOfSymbol(anchorsOf(links), run)).toBe(1);
    expect(notesUnder(anchorsOf(links), 'src')).toBe(1);
    expect(notesUnder(anchorsOf(links), 'sr')).toBe(0);
  });

  it('show the anchor that brings them there, not another of the same line', () => {
    const whole = anchor('n.md', 'src/a.rs');
    const other = drifted(anchor('n.md', 'src/a.rs', 'gone'));
    const anchors = anchorsOf([whole, other]);
    if (!('note' in whole.from)) throw new Error('a note line');
    expect(openAnchors(anchors, linesOfSymbol(anchors, run, []))).toBe(true);
    const lines = linesOfSymbol(anchors, run, [whole.from]);
    expect(lines.map((l) => l.anchor?.link)).toEqual([whole]);
    expect(openAnchors(anchors, lines)).toBe(false);
  });
});
