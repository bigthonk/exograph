import { describe, expect, it } from 'vitest';

import { drawMovie } from './draw';
import { fictionalProject } from './fixture';
import { planMovie, type MoviePlan } from './plan';

/** A canvas context that keeps what was asked of it, with the alpha it was asked at. */
function recorder(charWidth = 0.5) {
  const calls: Array<{ name: string; args: unknown[]; alpha: number }> = [];
  const state: Record<string, unknown> = { globalAlpha: 1, font: '' };
  const saved: Array<Record<string, unknown>> = [];
  const ctx = new Proxy(state, {
    get(target, name: string) {
      if (name in target) return target[name];
      if (name === 'measureText') {
        const size = Number(/([\d.]+)px/.exec(String(target['font']))?.[1]);
        return (text: string) => ({ width: text.length * size * charWidth });
      }
      return (...args: unknown[]) => {
        if (name === 'save') saved.push({ ...target });
        if (name === 'restore') Object.assign(target, saved.pop());
        calls.push({ name, args, alpha: Number(target['globalAlpha']) });
      };
    },
  }) as unknown as CanvasRenderingContext2D;
  const of = (name: string) => calls.filter((c) => c.name === name);
  return { ctx, calls, of };
}

function at(plan: MoviePlan, ms: number, charWidth?: number) {
  const seen = recorder(charWidth);
  drawMovie(seen.ctx, plan, ms);
  return seen;
}

describe('drawMovie', () => {
  const plan = planMovie(fictionalProject());

  it('opens on the opening frame and closes on the last one', () => {
    // Two discs for a point: its rim and itself.
    expect(at(plan, 0).of('arc')).toHaveLength(plan.opening.points * 2);
    expect(at(plan, 0).of('quadraticCurveTo')).toHaveLength(plan.opening.links);
    expect(at(plan, plan.durationMs).of('arc')).toHaveLength(plan.ending.points * 2);
    expect(at(plan, plan.durationMs).of('quadraticCurveTo')).toHaveLength(plan.ending.links);
  });

  it('stands complete and still for the last tenth', () => {
    const closing = at(plan, plan.durationMs).calls;
    for (const part of [0.9, 0.95, 0.999]) {
      expect(at(plan, plan.durationMs * part).calls).toEqual(closing);
    }
  });

  it('gives the same picture for the same time, in whatever order', () => {
    const middle = at(plan, 12_345).calls;
    at(plan, 29_000);
    expect(at(plan, 12_345).calls).toEqual(middle);
  });

  it('never moves a point or the view', () => {
    const places = new Set(plan.nodes.map((n) => `${n.x},${n.y}`));
    for (let ms = 0; ms <= plan.durationMs; ms += 250) {
      const { of } = at(plan, ms);
      for (const { args } of of('arc')) expect(places).toContain(args.slice(0, 2).join());
      expect(of('setTransform').map((c) => c.args)).toEqual([[1, 0, 0, 1, 0, 0]]);
      expect([...of('rotate'), ...of('scale'), ...of('translate')]).toEqual([]);
    }
  });

  it('writes the captions and no other text', () => {
    const texts = new Set<unknown>();
    for (let ms = 0; ms <= plan.durationMs; ms += 250) {
      for (const { args } of at(plan, ms).of('fillText')) texts.add(args[0]);
    }
    expect([...texts]).toEqual(plan.captions.map((c) => c.text));
  });

  it('only fades with reduced motion: no ring, no growing, no line under way', () => {
    const gentle = planMovie(fictionalProject(), { motion: 'reduced' });
    const settled = at(gentle, gentle.durationMs);
    const key = ({ args }: { args: unknown[] }) => args.join();
    // What the movie draws at any time is drawn just so once settled, or belongs to the one
    // point that leaves.
    const discs = new Set(settled.of('arc').map(key));
    const curves = new Set(settled.of('quadraticCurveTo').map(key));
    const leaves = gentle.nodes.find((n) => n.spans[0]?.end !== Infinity);
    let faded = 0;
    for (let ms = 0; ms <= gentle.durationMs; ms += 100) {
      const { of } = at(gentle, ms);
      const moving = of('arc').filter((c) => !discs.has(key(c)) && c.args[0] !== leaves?.x);
      expect(moving).toEqual([]);
      for (const c of of('quadraticCurveTo')) if (!curves.has(key(c))) faded += 1;
      expect(of('stroke').every((c) => c.alpha > 0)).toBe(true);
    }
    // The lines of the point that leaves are the only others.
    const own = gentle.edges.filter((e) => e.spans[0]?.end !== Infinity).length;
    expect(faded).toBeLessThanOrEqual(own * 200);
  });

  it('puts a long caption on two lines, or smaller, and never cuts it', () => {
    const text = 'a caption that is as long as one may be and goes on until it has eighty letters';
    const input = { ...fictionalProject(), captions: [{ at: 0, text }] };
    for (const [width, height] of [
      [1280, 720],
      [320, 1280],
      [160, 160],
    ] as const) {
      const small = planMovie(input, { width, height });
      const rows = at(small, 0, 0.7).of('fillText');
      expect(rows.map((r) => r.args[0]).join(' ')).toBe(text);
      expect(rows.length).toBeLessThanOrEqual(2);
      for (const { args } of rows) {
        expect(args[2]).toBeGreaterThan(height - small.captionBand);
        expect(args[2]).toBeLessThan(height);
      }
    }
  });
});
