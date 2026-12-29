import { describe, expect, it } from 'vitest';

import {
  anchorsOf,
  comparedBy,
  linesOfSymbol,
  notesOfSymbol,
  notesUnder,
  openAnchors,
} from './anchors';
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
/** The same anchor into another repository, which has the same paths and names. */
const FORK = 'larkspur/tidepool-fork';
const elsewhere = (link: ReturnType<typeof anchor>) => ({
  ...link,
  to: { ...link.to, repo: FORK },
});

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
    ['its name in another repository', elsewhere(anchor('n.md', 'src/a.rs', 'run')), 0],
    ['its lines in another repository', elsewhere(anchor('n.md', 'src/a.rs', [12, 13])), 0],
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

  it('take nothing from an anchor into another repository of the same path and name', () => {
    const here = anchor('both.md', 'src/a.rs', 'run');
    const there = drifted(elsewhere(anchor('both.md', 'src/a.rs', 'run')));
    const theirs = elsewhere(anchor('theirs.md', 'src/a.rs', 'run'));
    const whole = elsewhere(anchor('cited.md', 'src/a.rs'));
    const edges = [here, there, theirs, whole];
    expect(anchorsOf(edges, REPO).map((a) => a.link)).toEqual([here]);
    expect(anchorsOf(edges, FORK).map((a) => a.link)).toEqual([there, theirs, whole]);
    expect(anchorsOf(edges)).toHaveLength(4);
    // Also when the caller did not leave them out.
    if (!('note' in whole.from)) throw new Error('a note line');
    const lines = linesOfSymbol(anchorsOf(edges), run, [whole.from]);
    expect(lines.map((l) => l.anchor?.link ?? null)).toEqual([here, null]);
    expect(notesOfSymbol(anchorsOf(edges), run)).toBe(1);
  });

  it('take the comparison from the anchors that can be why they are there, in any order', () => {
    // The server says the line cites lines of `run`: by its range that moved, and not by
    // the one that has not moved and is outside it.
    const moved = drifted(anchor('n.md', 'src/a.rs', [12, 13]));
    const outside = anchor('n.md', 'src/a.rs', [50, 55]);
    const whole = anchor('n.md', 'src/a.rs');
    if (!('note' in moved.from)) throw new Error('a note line');
    const cited = moved.from;
    const of = (...edges: ReturnType<typeof anchor>[]) =>
      linesOfSymbol(anchorsOf(edges), run, [cited]);
    for (const edges of [
      [moved, outside],
      [outside, moved],
    ]) {
      const lines = of(...edges);
      expect(lines.map((l) => [l.loc, l.anchor?.link, l.compared])).toEqual([
        [cited, moved, moved.drift],
      ]);
    }
    // Two that may be it, with two results: no single comparison is shown.
    expect(of(moved, whole).map((l) => l.compared)).toEqual(['mixed']);
    expect(of(whole, moved).map((l) => l.compared)).toEqual(['mixed']);
    // Only the one outside: nothing tells how the cited lines compare.
    expect(of(outside)).toEqual([{ loc: cited, anchor: null, compared: undefined }]);
    expect(of()).toEqual([{ loc: cited, anchor: null, compared: undefined }]);
  });

  it('count a range that moved beside a name that did not, for a line the server lists', () => {
    // The line names `run`, unchanged, and cites lines that changed and are placed outside
    // it now. The server says the line cites lines of `run`: the range may be why.
    const named = anchor('n.md', 'src/a.rs', 'run');
    const moved = drifted(anchor('n.md', 'src/a.rs', [50, 55]));
    const still = anchor('n.md', 'src/a.rs', [50, 55]);
    const other = drifted(anchor('n.md', 'src/a.rs', 'build'));
    if (!('note' in named.from)) throw new Error('a note line');
    const cited = named.from;
    const of = (edges: ReturnType<typeof anchor>[], citedBy = [cited]) =>
      linesOfSymbol(anchorsOf(edges), run, citedBy).map((l) => [l.anchor?.link, l.compared]);
    for (const edges of [
      [named, moved],
      [moved, named],
    ]) {
      // The words come from the anchor that points at it, in either order.
      expect(of(edges)).toEqual([[named, 'mixed']]);
      // Not listed by the server: only the name is why the line is here.
      expect(of(edges, [])).toEqual([[named, named.drift]]);
    }
    // A range that has not moved and is outside the symbol is not about it, nor is the
    // name of another symbol.
    expect(of([named, still, other])).toEqual([[named, named.drift]]);
    expect(of([still, other, named])).toEqual([[named, named.drift]]);
  });

  it('are one row with no single comparison when they cite it twice with two results', () => {
    const then = anchor('n.md', 'src/a.rs', 'run');
    const since = drifted(anchor('n.md', 'src/a.rs', 'run'));
    for (const edges of [
      [then, since],
      [since, then],
    ]) {
      const lines = linesOfSymbol(anchorsOf(edges), run, []);
      expect(lines.map((l) => l.compared)).toEqual(['mixed']);
    }
    const again = anchor('n.md', 'src/a.rs', 'run');
    expect(linesOfSymbol(anchorsOf([then, again]), run, []).map((l) => l.compared)).toEqual([
      then.drift,
    ]);
    // What was compared counts too: the symbol in one, the whole file in the other.
    const blob = anchor('n.md', 'src/a.rs', 'run');
    if (blob.drift) blob.drift.basis = 'blob';
    expect(comparedBy(anchorsOf([then, blob]))).toBe('mixed');
    expect(comparedBy([])).toBeUndefined();
    // An anchor the server compared nothing for, beside one it did.
    const bare = { ...anchor('n.md', 'src/a.rs', 'run') };
    delete bare.drift;
    expect(comparedBy(anchorsOf([bare]))).toBeUndefined();
    expect(comparedBy(anchorsOf([bare, then]))).toBe('mixed');
  });
});
