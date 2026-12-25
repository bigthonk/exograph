import { describe, expect, it } from 'vitest';
import { renderPortrait, type PortraitSnapshot } from './index';

function snapshot(keys: string[], pairs: [string, string][] = []): PortraitSnapshot {
  return {
    source: 'fictional',
    nodes: keys.map((key) => ({ key })),
    edges: pairs.map(([from, to]) => ({ from, to })),
  };
}

function parse(svg: string) {
  const doc = new DOMParser().parseFromString(svg, 'image/svg+xml');
  expect(doc.documentElement.localName).toBe('svg');
  return doc;
}

describe('printable graph portraits', () => {
  it('keeps a shared node and link in place at the same scale when the graph grows', () => {
    const before = snapshot(['a', 'b', 'c'], [['a', 'b']]);
    const after = snapshot(
      ['a', 'b', 'd', 'e'],
      [
        ['a', 'b'],
        ['b', 'd'],
      ],
    );
    const { svg, summary } = renderPortrait({ before, after });
    const [left, right] = parse(svg).querySelectorAll('g');
    expect(left?.getAttribute('transform')).toBe('translate(0 0)');
    expect(right?.getAttribute('transform')).toBe('translate(800 0)');
    const dots = (group: Element | undefined) =>
      Array.from(group?.querySelectorAll('circle') ?? [], (c) =>
        [c.getAttribute('cx'), c.getAttribute('cy')].join(','),
      );
    expect(dots(left)).toHaveLength(3);
    expect(dots(right)).toHaveLength(4);
    expect(dots(left).filter((p) => dots(right).includes(p))).toHaveLength(2);
    const curve = left?.querySelector('path[d*="Q"]')?.getAttribute('d');
    expect(curve).toBeTruthy();
    expect(Array.from(right?.querySelectorAll('path') ?? [], (p) => p.getAttribute('d'))).toContain(
      curve,
    );
    expect(summary).toContain('Before: 3 nodes, 1 link.');
    expect(summary).toContain('After: 4 nodes, 2 links.');
    expect(summary).toContain('2 nodes in common');
    expect(left?.textContent).toContain('Before');
    expect(right?.textContent).toContain('After');
  });

  it('ignores dangling endpoints even if present in the other frame and coalesces undirected links', () => {
    const before = snapshot(
      ['a', 'b', 'c'],
      [
        ['a', 'b'],
        ['b', 'c'],
      ],
    );
    const noisy = snapshot(
      ['c', 'b', 'a'],
      [
        ['c', 'b'],
        ['b', 'a'],
        ['a', 'b'],
        ['a', 'a'],
        ['a', 'd'],
        ['z', 'a'],
      ],
    );
    const after = snapshot(['d']);
    const expected = renderPortrait({ before, after });
    const actual = renderPortrait({ before: noisy, after });
    expect(actual.svg).toBe(expected.svg);
    expect(actual.summary).toBe(expected.summary);
    expect(actual.summary).toContain('0 nodes in common');
  });

  it('typesets only fixed captions and counts, regardless of identifiers, labels or metadata', () => {
    const key = 'secret://a?" /><script>alert(1)</script>\u0000\ud800';
    const label = 'secret-\u202epath.md'.repeat(1000);
    const graph = {
      ...snapshot([key, 'secret-two'], [[key, 'secret-two']]),
      nodes: [
        { key, label, title: label, x: 424242 },
        { key: 'secret-two', label: { key } },
      ],
      metadata: { author: label },
    };
    const portrait = renderPortrait({ snapshot: graph });
    expect(JSON.stringify(portrait)).not.toMatch(/secret|script|424242|path\.md/);
    const doc = parse(portrait.svg);
    expect(Array.from(doc.querySelectorAll('text'), (t) => t.textContent)).toEqual([
      'E X O G R A P H',
      'Illustrative layout',
      'Snapshot',
      '2 nodes / 1 link',
    ]);
    for (const element of doc.querySelectorAll('*')) {
      expect(['svg', 'g', 'rect', 'path', 'circle', 'text']).toContain(element.localName);
      for (const attr of element.attributes) {
        expect(attr.name).not.toMatch(/^(?:on|id|style|class|href|data-|aria-)|:href/i);
        if (attr.name !== 'xmlns') expect(attr.value).not.toMatch(/url\(|:|#secret/i);
      }
    }
    expect(portrait.svg).not.toMatch(/<!--|<!DOCTYPE|<\?/);
  });

  it('requires explicit provenance and distinct keys without echoing rejected input', () => {
    const rejected = snapshot(['secret', 'secret']);
    expect(() => renderPortrait({ snapshot: rejected })).toThrow(
      /^Expected distinct, nonempty portrait keys\.$/,
    );
    // @ts-expect-error An unmarked listing is not a portrait snapshot.
    expect(() => renderPortrait({ snapshot: { nodes: [], edges: [] } })).toThrow(
      /fictional or sanitized/,
    );
    expect(() =>
      renderPortrait({ snapshot: { ...snapshot([]), source: 'sanitized' } }),
    ).not.toThrow();
    expect(() =>
      renderPortrait({ snapshot: snapshot(Array.from({ length: 2049 }, (_, i) => String(i))) }),
    ).toThrow(RangeError);
  });

  it('applies the edge budget before merging repeated links', () => {
    const pairs = Array.from({ length: 16384 }, (): [string, string] => ['a', 'b']);
    const print = () => renderPortrait({ snapshot: snapshot(['a', 'b'], pairs) });
    expect(print().summary).toContain('2 nodes, 1 link.');
    pairs.push(['a', 'b']);
    expect(print).toThrow(RangeError);
  });

  it.each(['dark', 'light'] as const)(
    'draws empty and one-node plates on opaque %s paper',
    (theme) => {
      for (const keys of [[], ['only']]) {
        const { width, height, svg, summary } = renderPortrait({ snapshot: snapshot(keys) }, theme);
        expect([width, height]).toEqual([2400, 3000]);
        const doc = parse(svg);
        expect(doc.querySelector('rect')?.getAttribute('fill')).toBe(
          theme === 'light' ? '#fafafa' : '#181818',
        );
        expect(doc.querySelector('text')?.getAttribute('fill')).toBe(
          theme === 'light' ? '#181818' : '#fafafa',
        );
        expect(doc.querySelectorAll('circle')).toHaveLength(keys.length);
        expect(doc.querySelector('path[d*="Q"]')).toBeNull();
        expect(summary).toContain(keys.length ? '1 node, 0 links' : '0 nodes, 0 links');
        if (keys.length) expect(doc.querySelector('circle')?.getAttribute('cx')).toBe('400');
      }
    },
  );

  it.each([300, 2048, 4096])(
    'separates both hubs and their neighbours in a %i-node print',
    (size) => {
      const keys = Array.from({ length: Math.min(size, 2048) }, (_, i) => String(i));
      const pairs = keys.slice(2).flatMap((key): [string, string][] => [
        ['0', key],
        ['1', key],
      ]);
      const before = snapshot(keys, pairs);
      // A disjoint second frame fills the 4,096-place union. Keep the
      // closely spaced ranks 0 and 3 together on the first plate.
      const { svg } =
        size === 4096
          ? renderPortrait({ before, after: snapshot(keys.map((key) => 'new-' + key)) })
          : renderPortrait({ snapshot: before });
      const dots = Array.from(parse(svg).querySelectorAll('g:first-of-type circle'), (c) => ({
        x: Number(c.getAttribute('cx')),
        y: Number(c.getAttribute('cy')),
        r: Number(c.getAttribute('r')) + 0.8, // include half the paper stroke
      })).sort((a, b) => a.x - b.x);
      expect(dots).toHaveLength(keys.length);
      // Check only nearby centres. The maximum diameter including the stroke is 21.6.
      for (const [i, a] of dots.entries()) {
        for (let j = i + 1; j < dots.length; j++) {
          const b = dots[j];
          if (!b || b.x - a.x > 22) break;
          if (Math.abs(b.y - a.y) <= a.r + b.r) {
            expect(Math.hypot(a.x - b.x, a.y - b.y)).toBeGreaterThan(a.r + b.r);
          }
        }
      }
    },
  );

  it('keeps the same link weight when the second graph is much denser', () => {
    const keys = Array.from({ length: 24 }, (_, i) => String(i));
    const pairs = keys.flatMap((a, i) => keys.slice(i + 1).map((b): [string, string] => [a, b]));
    const { svg } = renderPortrait({
      before: snapshot(['0', '1'], [['0', '1']]),
      after: snapshot(keys, pairs),
    });
    const curves = parse(svg).querySelectorAll('path[d*="Q"]');
    expect(curves).toHaveLength(277);
    expect(new Set(Array.from(curves, (p) => p.getAttribute('opacity'))).size).toBe(1);
  });

  it('fits a complete graph between the rules with distinct positions and unclipped Béziers', () => {
    const keys = Array.from({ length: 90 }, (_, i) => String(i));
    const pairs = keys.flatMap((a, i) => keys.slice(i + 1).map((b): [string, string] => [a, b]));
    const { svg, summary } = renderPortrait({ snapshot: snapshot(keys, pairs) });
    expect(summary).toContain('90 nodes, 4005 links');
    const doc = parse(svg);
    const circles = doc.querySelectorAll('circle');
    expect(
      new Set(Array.from(circles, (c) => [c.getAttribute('cx'), c.getAttribute('cy')].join(',')))
        .size,
    ).toBe(90);
    for (const c of circles) {
      const x = Number(c.getAttribute('cx')),
        y = Number(c.getAttribute('cy')),
        r = Number(c.getAttribute('r')) + 1;
      expect(Math.min(x, 800 - x, y - 99, 837 - y)).toBeGreaterThan(r);
    }
    // A quadratic lies in the convex hull of these three points.
    const curves = doc.querySelectorAll('path[d*="Q"]');
    expect(curves).toHaveLength(pairs.length);
    const clipped = Array.from(curves, (p) => p.getAttribute('d') ?? '').filter((d) => {
      const coords = d.slice(1).split(/[ Q]/).map(Number);
      return (
        coords.length !== 6 ||
        !coords.every((n, i) => (i % 2 === 0 ? n > 1 && n < 799 : n > 100 && n < 836))
      );
    });
    expect(clipped).toEqual([]);
  });
});
