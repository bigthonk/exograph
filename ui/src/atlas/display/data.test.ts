import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { pulseFor } from '../live/pulse';
import { syntheticScene } from './example/synthetic';
import { activityFromPulse, frameFromScene } from './from-atlas';
import { illustration } from './illustration';
import { compose, fit, MAX_LINKS, MAX_PIXELS, paintPicture, pixelScale } from './paint';
import { paperCanvases } from './testing';
import { renderWallpaper, saveWallpaper } from './wallpaper';

describe('the illustration', () => {
  it('is one picture, with every link between two of its dots', () => {
    const { nodes, links } = illustration();
    const ids = new Set(nodes.map((n) => n.id));
    expect(ids.size).toBe(nodes.length);
    expect(links.every((l) => ids.has(l.from) && ids.has(l.to))).toBe(true);
    expect(illustration()).toBe(illustration());
  });
});

describe('from the Atlas', () => {
  const scene = syntheticScene();

  it('takes places and links, and no word of a note', () => {
    const frame = frameFromScene(scene);
    expect(frame.nodes).toHaveLength(scene.notes.size);
    expect(frame.links.length).toBeGreaterThan(0);
    for (const node of frame.nodes) expect(Object.keys(node).sort()).toEqual(['id', 'r', 'x', 'y']);
    for (const link of frame.links) expect(Object.keys(link).sort()).toEqual(['from', 'to']);
  });

  it('leaves out a hidden note and every link to it', () => {
    const { nodes, links } = frameFromScene(scene, (n) => n.note.vault !== 'person/alex');
    const left = [...nodes.map((n) => n.id), ...links.flatMap((l) => [l.from, l.to])];
    expect(left.length).toBeGreaterThan(0);
    expect(left.some((id) => id.startsWith('person/alex'))).toBe(false);
  });

  it('turns a live event into activity on the notes it names', () => {
    const event = {
      seq: 1,
      t: '2026-12-25T00:00:00Z',
      session: 's',
      tool: 'links',
      ok: true,
      ms: 1,
      subject: { kind: 'note', vault: 'org', note: 'a.md' },
      touched: [
        { kind: 'note', vault: 'org', note: 'b.md' },
        { kind: 'repo', repo: 'example.test/acme/web' },
      ],
    };
    const pulse = pulseFor(event);
    expect(pulse && activityFromPulse(pulse)).toEqual({
      kind: 'traverse',
      from: 'org\u0000a.md',
      nodes: ['org\u0000b.md'],
    });
    expect(activityFromPulse({ kind: 'refused', places: [{ vault: 'org', note: 'a.md' }] })).toBe(
      null,
    );
    expect(activityFromPulse({ kind: 'read', places: [{ repo: 'example.test/acme/web' }] })).toBe(
      null,
    );
  });
});

describe('a picture', () => {
  it('drops what cannot be drawn, and links to nothing', () => {
    const picture = compose({
      nodes: [
        { id: 'a', x: 0, y: 0, r: 1 },
        { id: 'b', x: 10, y: 0, r: 1 },
        { id: 'c', x: Number.NaN, y: 0, r: 1 },
      ],
      links: [
        { from: 'a', to: 'b' },
        { from: 'b', to: 'a' },
        { from: 'a', to: 'c' },
        { from: 'a', to: 'gone' },
      ],
    });
    expect([...picture.dots.keys()]).toEqual(['a', 'b']);
    expect(picture.links.size).toBe(1);
  });

  it('reads only so far into a frame', () => {
    const nodes = Array.from({ length: 10_000 }, (_, i) => ({ id: String(i), x: i, y: 0, r: 1 }));
    // Every link is between notes past those drawn, so none of them counts as one.
    const links = Array.from({ length: 100_000 }, () => ({ from: '9998', to: '9999' }));
    let read = 0;
    const counted = links.map((link) => ({
      get from() {
        read += 1;
        return link.from;
      },
      to: link.to,
    }));
    const picture = compose({ nodes, links: counted });
    expect(picture.links.size).toBe(0);
    expect(read).toBe(MAX_LINKS * 5);
    const broken = nodes.map((n) => ({ ...n, r: Number.NaN }));
    const late = { id: 'late', x: 0, y: 0, r: 1 };
    expect(compose({ nodes: [...broken, late], links: [] }).dots.size).toBe(0);
  });

  it('leaves nothing of the last one, whatever the ground lets through', () => {
    const done: string[] = [];
    const note = (name: string) => () => done.push(name);
    const ctx = {
      setTransform: () => undefined,
      clearRect: note('clear'),
      fillRect: note('fill'),
    } as unknown as CanvasRenderingContext2D;
    const ink = { ground: 'rgb(0 0 0 / 0.5)', ink: 'white' };
    paintPicture(ctx, null, { width: 10, height: 10 }, 1, ink);
    expect(done).toEqual(['clear', 'fill']);
  });

  it.each([
    [3840, 2160],
    [900, 1600],
    [320, 240],
  ])('fits whole in %i by %i', (width, height) => {
    const { bounds, ...rest } = compose(illustration());
    const { x, y, zoom } = fit({ bounds, ...rest }, { width, height });
    expect(width / 2 + (bounds.minX - x) * zoom).toBeGreaterThan(0);
    expect(width / 2 + (bounds.maxX - x) * zoom).toBeLessThan(width);
    expect(height / 2 + (bounds.minY - y) * zoom).toBeGreaterThan(0);
    expect(height / 2 + (bounds.maxY - y) * zoom).toBeLessThan(height);
  });

  it('keeps a canvas within the pixels of a 4K screen', () => {
    const view = { width: 5120, height: 2880 };
    const scale = pixelScale(view, 2);
    expect(view.width * scale * view.height * scale).toBeLessThanOrEqual(MAX_PIXELS + 1);
    expect(pixelScale({ width: 1600, height: 900 }, 1)).toBe(1);
  });
});

describe('the wallpaper', () => {
  let papers: ReturnType<typeof paperCanvases>;
  const made: HTMLCanvasElement[] = [];

  beforeEach(() => {
    papers = paperCanvases();
    made.length = 0;
    vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation(function (
      this: HTMLCanvasElement,
      done,
    ) {
      made.push(this);
      done(new Blob(['png'], { type: 'image/png' }));
    });
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('draws the illustration at the size asked for, and no larger than 4K', async () => {
    await renderWallpaper({ width: 1920, height: 1080 });
    await renderWallpaper({ width: 15360, height: 8640 });
    const [small, large] = made;
    if (!small || !large) throw new Error('two images were asked for');
    expect([small.width, small.height]).toEqual([1920, 1080]);
    expect([large.width, large.height]).toEqual([3840, 2160]);
    expect(papers.paper(small).arcs).toHaveLength(illustration().nodes.length);
    await expect(renderWallpaper({ width: 0, height: 10 })).rejects.toThrow('width');
  });

  it('is saved under a fixed name, and its address is given back', async () => {
    vi.useFakeTimers();
    const revoke = vi.fn();
    vi.stubGlobal(
      'URL',
      class extends URL {
        static override createObjectURL = () => 'blob:x';
        static override revokeObjectURL = revoke;
      },
    );
    const names: string[] = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      names.push(this.download);
    });
    await saveWallpaper();
    expect(names).toEqual(['exograph-wallpaper.png']);
    vi.runAllTimers();
    expect(revoke).toHaveBeenCalledWith('blob:x');
    vi.useRealTimers();
  });
});
