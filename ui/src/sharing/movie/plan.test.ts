import { describe, expect, it } from 'vitest';

import { fictionalProject } from './fixture';
import { describePlan, LIMITS, planMovie, type MoviePlan } from './plan';
import { MovieError, type MovieFrame, type MovieInput, type MovieLook } from './types';

const node = (id: string, x: number, y: number) => ({ id, x, y });
const A = node('a', 0, 0);
const B = node('b', 100, 0);
const C = node('c', 100, 50);
const ab = { from: 'a', to: 'b' };
const frame = (at: number, nodes: MovieFrame['nodes'], edges: MovieFrame['edges'] = []) => ({
  at,
  nodes,
  edges,
});

/** The refusal of an input: its code and message. */
function refusal(input: MovieInput, look?: MovieLook): MovieError {
  try {
    planMovie(input, look);
  } catch (error) {
    if (error instanceof MovieError) return error;
    throw error;
  }
  throw new Error('the input was taken');
}

describe('time', () => {
  it('lasts 30 seconds by default, in whole pictures', () => {
    expect(planMovie(fictionalProject())).toMatchObject({
      durationMs: 30_000,
      pictures: 900,
      width: 1280,
      height: 720,
    });
  });

  it('spreads the frames over the movie as they lie in the period, in order', () => {
    const plan = planMovie({
      frames: [frame(0, [A]), frame(10, [A, B]), frame(40, [A, B, C])],
    });
    const starts = plan.nodes.map((n) => n.spans[0]?.start ?? NaN);
    expect(starts[0]).toBe(-Infinity);
    // 1.5 s of opening, and all of it settled at the last tenth.
    expect(starts[2]).toBeCloseTo(27_000 - plan.settleMs);
    expect(((starts[1] ?? 0) - 1500) / ((starts[2] ?? 0) - 1500)).toBeCloseTo(0.25);
  });

  it('opens on the last frame at or before the period and leaves out all others', () => {
    const inside = [frame(3, [A, B], [ab]), frame(6, [A, B, C], [ab])];
    const period = { from: 4, to: 8 };
    const plan = planMovie({ frames: inside, period });
    expect(plan.opening).toEqual({ points: 2, links: 1 });
    expect(plan.ending).toEqual({ points: 3, links: 1 });
    // A point far off, before and after, moves nothing and leaves no trace.
    const far = node('far', 9000, 9000);
    expect(
      planMovie({ frames: [frame(1, [A, far]), ...inside, frame(9, [A, B, C, far])], period }),
    ).toEqual(plan);
  });

  it('opens empty when nothing stands before the period', () => {
    const plan = planMovie({ frames: [frame(5, [A])], period: { from: 0, to: 10 } });
    expect(plan.opening).toEqual({ points: 0, links: 0 });
    expect(plan.nodes[0]?.spans[0]?.start).toBeGreaterThan(0);
  });

  it('stands still for a single frame', () => {
    const plan = planMovie({ frames: [frame(5, [A, B], [ab])] });
    expect(plan.opening).toEqual(plan.ending);
    expect(plan.nodes.every((n) => n.spans[0]?.start === -Infinity)).toBe(true);
  });

  it('knows a point that leaves and comes back', () => {
    const plan = planMovie({
      frames: [frame(0, [A, B], [ab]), frame(1, [A]), frame(2, [A, B], [ab])],
    });
    const [gone, back] = plan.nodes[1]?.spans ?? [];
    expect(gone?.start).toBe(-Infinity);
    expect(gone?.end).toBeLessThan(back?.start ?? 0);
    expect(back?.end).toBe(Infinity);
    expect(plan.edges[0]?.spans).toEqual(plan.nodes[1]?.spans);
  });
});

describe('places', () => {
  it('gives a point one place, that of the last frame of the period that has it', () => {
    const moving = planMovie({
      frames: [frame(0, [node('a', 70, 9), C]), frame(1, [A, B, C]), frame(2, [A, B])],
    });
    const settled = planMovie({
      frames: [frame(0, [A, C]), frame(1, [A, B, C]), frame(2, [A, B])],
    });
    expect(moving).toEqual(settled);
  });

  it('keeps left, right, up and down, and one scale for both', () => {
    const [a, b, c] = planMovie({ frames: [frame(0, [A, B, C])] }).nodes;
    if (!a || !b || !c) throw new Error('three points went in');
    expect(b.x - a.x).toBeGreaterThan(0);
    expect(c.y - b.y).toBeCloseTo((b.x - a.x) / 2);
    expect(a.y).toBeCloseTo(b.y);
  });

  it.each([
    [1280, 720],
    [720, 1280],
    [160, 160],
  ])('holds points, rings and curves in a picture of %i by %i', (width, height) => {
    // Lines round a box of the picture's own shape bow out past every point there is.
    const [r, b] = [width, height];
    const box = [node('a', 0, 0), node('b', r, 0), node('c', r, b), node('d', 0, b)];
    const round = ['ab', 'bc', 'cd', 'da', 'ba', 'cb', 'dc', 'ad'].map(([from = '', to = '']) => ({
      from,
      to,
    }));
    for (const input of [fictionalProject(), { frames: [frame(0, box, round)] }]) {
      const plan = planMovie(input, { width, height });
      const room = Math.min(width, height - plan.captionBand) * 0.09 - 0.01;
      const inside = (x: number, y: number) =>
        x >= room && x <= width - room && y >= room && y <= height - plan.captionBand - room;
      expect(plan.nodes.filter((n) => !inside(n.x, n.y))).toEqual([]);
      const outside = plan.edges.filter((e) =>
        Array.from({ length: 21 }, (_, i) => i / 20).some((t) => {
          const at = (a: number, c: number, b: number) =>
            (1 - t) ** 2 * a + 2 * t * (1 - t) * c + t * t * b;
          return !inside(at(e.ax, e.cx, e.bx), at(e.ay, e.cy, e.by));
        }),
      );
      expect(outside).toEqual([]);
    }
  });

  it('draws one point, or a row of them, at finite places', () => {
    for (const nodes of [[A], [A, B], [A, node('d', 0, 80)]]) {
      const plan = planMovie({ frames: [frame(0, nodes)] });
      for (const n of plan.nodes) {
        expect([n.x, n.y, n.r].every(Number.isFinite)).toBe(true);
      }
    }
  });
});

describe('what stays out', () => {
  it('holds no id, no time of the input and no field it was not asked for', () => {
    const extra = { title: 'canary-title', path: 'canary-path', author: 'canary-author' };
    const frames = [
      frame(1735100123456, [{ ...A, id: 'canary-a', ...extra }]),
      frame(1735200123456, [
        { ...A, id: 'canary-a', ...extra },
        { ...B, id: 'canary-b', ...extra },
      ]),
    ];
    const plan = JSON.stringify(planMovie({ frames }));
    expect(plan).not.toContain('canary');
    expect(plan).not.toContain('1735');
  });

  it.each<[string, MovieInput]>([
    ['bad-frames', { frames: [] }],
    ['bad-frames', { frames: [frame(1, [A]), frame(1, [A])] }],
    ['bad-frames', { frames: [frame(NaN, [A])] }],
    ['bad-frames', { frames: [frame(0, [node('canary', NaN, 0)])] }],
    ['bad-frames', { frames: [frame(0, [node('canary', 1e300, 0)])] }],
    ['bad-frames', { frames: [frame(0, [{ ...A, r: -1 }])] }],
    ['bad-frames', { frames: [frame(0, [node('canary', 0, 0), node('canary', 1, 1)])] }],
    // A line that says a point is there that is not shown, now or any more.
    ['bad-frames', { frames: [frame(0, [A], [{ from: 'a', to: 'canary' }])] }],
    ['bad-frames', { frames: [frame(0, [A, B]), frame(1, [A], [ab])] }],
    ['bad-period', { frames: [frame(0, [A])], period: { from: 2, to: 2 } }],
    ['bad-period', { frames: [frame(9, [A])], period: { from: 0, to: 2 } }],
    ['bad-period', { frames: [frame(0, [A])], period: { from: NaN, to: 2 } }],
    // Each time is a number, and the time between them is not.
    ['bad-period', { frames: [frame(-1e308, [A]), frame(1e308, [A])] }],
    ['too-many', { frames: Array.from({ length: LIMITS.frames + 1 }, (_, i) => frame(i, [])) }],
    [
      'too-many',
      {
        frames: [
          frame(
            0,
            Array.from({ length: LIMITS.nodes + 1 }, (_, i) => node(`canary ${i}`, i, 0)),
          ),
        ],
      },
    ],
  ])('refuses with %s, and repeats nothing of the input', (code, input) => {
    const error = refusal(input);
    expect(error.code).toBe(code);
    expect(error.message).not.toContain('canary');
  });

  it('refuses more lines than it draws', () => {
    const nodes = Array.from({ length: 102 }, (_, i) => node(`n${i}`, i, i % 7));
    const edges = nodes.flatMap((a) =>
      nodes.filter((b) => a !== b).map((b) => ({ from: a.id, to: b.id })),
    );
    expect(edges.length).toBeGreaterThan(LIMITS.edges);
    expect(refusal({ frames: [frame(0, nodes, edges)] }).code).toBe('too-many');
  });

  it.each<MovieLook>([
    { durationMs: 4999 },
    { durationMs: 60_001 },
    { durationMs: NaN },
    { fps: 9 },
    { fps: 29.97 },
    { width: 1281 },
    { height: 100 },
    { width: 1920, height: 1920 },
    { width: 1920, height: 1088 },
  ])('refuses the look %o', (look) => {
    expect(refusal(fictionalProject(), look).code).toBe('bad-options');
  });

  it('counts a line once, and a line from a point to itself not at all', () => {
    const plan = planMovie({ frames: [frame(0, [A, B], [ab, ab, { from: 'a', to: 'a' }])] });
    expect(plan.ending).toEqual({ points: 2, links: 1 });
  });
});

describe('captions', () => {
  const frames = [frame(0, [A]), frame(10, [A, B])];
  const shown = (captions: MovieInput['captions'], more: Partial<MovieInput> = {}): MoviePlan =>
    planMovie({ frames, captions, ...more });

  it('follow each other, and the last one stays to the end', () => {
    const plan = shown([
      { at: -5, text: 'Never seen' },
      { at: 0, text: 'The start' },
      { at: 5, text: 'The middle' },
      { at: 11, text: 'Too late' },
    ]);
    expect(plan.captions.map((c) => c.text)).toEqual(['The start', 'The middle']);
    expect(plan.captions[0]).toMatchObject({ start: -Infinity, end: plan.captions[1]?.start });
    expect(plan.captions[1]?.end).toBe(Infinity);
  });

  it.each([
    '',
    '   ',
    'two\nlines',
    'turned \u202Eround',
    'hid\u200Bden',
    'x'.repeat(81),
    'see https://example.test',
    'notes/plan',
    'C:\\notes',
    'plan.md',
    'draft1.md',
    'a.md',
    'main.c',
    'example.test',
    'ｅｘａｍｐｌｅ．ｔｅｓｔ',
    'mail someone@example',
    'fix parse_header',
    'at 09:41',
    'on 2026-12-25',
    'on 25.12.2026',
    'Host 192.0.2.10',
    'commit 57d5d5685a',
    'ticket 12345678',
  ])('refuses %j without repeating it', (text) => {
    const error = (() => {
      try {
        shown([{ at: 0, text }]);
      } catch (e) {
        return e;
      }
      return null;
    })();
    expect(error).toMatchObject({ code: 'bad-caption' });
    if (text.trim() !== '') expect(String(error)).not.toContain(text);
  });

  it.each([
    'Week 12 of 2026: 3.5 times as many links',
    'Été, 夏, лето',
    'What we knew by June',
    'e.g. a Ph.D. in 3.5 years',
  ])('draws %j', (text) => expect(shown([{ at: 0, text }]).captions[0]?.text).toBe(text));

  it('open on the last one at or before the period, and drop the others before it', () => {
    const plan = shown(
      [
        { at: 1, text: 'Long over' },
        { at: 2, text: 'Still true at the start' },
        { at: 7, text: 'Inside' },
      ],
      { period: { from: 4, to: 10 } },
    );
    expect(plan.captions.map((c) => c.text)).toEqual(['Still true at the start', 'Inside']);
    expect(plan.captions[0]?.start).toBe(-Infinity);
  });

  it('checks a caption outside the period too', () => {
    expect(refusal({ frames, captions: [{ at: 99, text: 'a@b' }] }).code).toBe('bad-caption');
  });

  it('refuses captions too short to read', () => {
    const captions = [0, 5, 5.1].map((at) => ({ at, text: 'Quick' }));
    expect(refusal({ frames, captions }).code).toBe('bad-caption');
    // At the end of the shortest movie the last one still has its second.
    expect(
      planMovie({ frames, captions: [{ at: 10, text: 'End' }] }, { durationMs: 5000 }),
    ).toBeTruthy();
  });
});

it('says in words what is shown', () => {
  const plan = planMovie(fictionalProject());
  expect(describePlan(plan, 'video')).toBe(
    'Silent video, 30 seconds. A graph goes from 5 points and 4 links to 91 points and ' +
      `${plan.ending.links} links, and every point keeps its place.`,
  );
  expect(describePlan(planMovie({ frames: [frame(0, [A])] }), 'still')).toBe(
    'Picture of a graph with 1 point and 0 links.',
  );
});
