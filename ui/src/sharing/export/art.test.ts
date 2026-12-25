import { expect, it } from 'vitest';

import type { GraphNote, Session } from '../../api/generated';
import { planMovie } from '../movie';
import { renderPortrait } from '../portrait';
import { buildGraphExport, type GraphExport } from '../privacy';
import { movieInput, portraitInput } from './art';

/** One of the boundary's own templates, from the boundary. */
function template(count: number): GraphExport {
  const session = { api: 1, caller: {}, vaults: { read: ['org'] } } as Session;
  const model = buildGraphExport({
    confirmed: true,
    viewer: { status: 'ready', session },
    selection: Array.from({ length: count }, (_, i) => ({
      note: { vault: 'org', path: `note-${i}.md` } as GraphNote,
      visible: true,
      selected: true,
    })),
  });
  if (!model) throw new Error('no template');
  return model;
}
const [small, medium, large] = [template(10), template(50), template(200)];
const all = [small, medium, large];
const pairs = all.flatMap((before) =>
  all.map((after) => [before.band, after.band, before, after] as const),
);

it('draws each template as one closed ring of its marks', () => {
  for (const model of all) {
    const input = portraitInput(model, null);
    if (!('snapshot' in input)) throw new Error('one picture');
    const { nodes, edges, source } = input.snapshot;
    expect(source).toBe('sanitized');
    expect(nodes).toHaveLength(model.marks);
    // Following the links from any mark comes round to it, through every other one.
    const next = new Map(edges.map(({ from, to }) => [from, to]));
    const seen = new Set<string>();
    for (let at = nodes[0]?.key; at !== undefined && !seen.has(at); at = next.get(at)) seen.add(at);
    expect(seen.size).toBe(model.marks);
    expect(edges).toHaveLength(model.marks);
    expect(next.get([...seen].at(-1) ?? '')).toBe(nodes[0]?.key);
    expect(renderPortrait(input).svg).not.toContain('mark');
  }
});

it.each(pairs)('goes from %s to %s in equal steps', (_from, _to, before, after) => {
  const { frames, captions } = movieInput(before, after);
  expect(frames[0]?.nodes).toHaveLength(before.marks);
  expect(frames.at(-1)?.nodes).toHaveLength(after.marks);
  expect(frames.map((frame) => frame.at)).toEqual(frames.map((_, i) => i));
  const sizes = frames.map((frame) => frame.nodes.length);
  const [least, most] = [before.marks, after.marks].sort((a, b) => a - b);
  expect(sizes.every((size) => size >= (least ?? 0) && size <= (most ?? 0))).toBe(true);
  // A mark keeps its place, and the closing ring is an even one.
  const places = new Map<string, string>();
  for (const { nodes } of frames)
    for (const { id, x, y } of nodes) {
      expect(places.get(id) ?? `${x} ${y}`).toBe(`${x} ${y}`);
      places.set(id, `${x} ${y}`);
    }
  const last = frames.at(-1)?.nodes ?? [];
  const gaps = last.map((node, i) => {
    const other = last[(i + 1) % last.length] ?? node;
    return Math.hypot(node.x - other.x, node.y - other.y);
  });
  expect(Math.max(...gaps) - Math.min(...gaps)).toBeLessThan(1e-9);
  // Only the three sizes are ever written on it, and the renderer takes the captions.
  expect(captions?.map(({ text }) => text)).toEqual(
    before === after
      ? [`Illustration: ${before.band} notes`]
      : [before, after].map(({ band }) => `Illustration: ${band} notes`),
  );
  expect(planMovie({ frames, captions }, { durationMs: 12_000 }).ending.points).toBe(after.marks);
});
