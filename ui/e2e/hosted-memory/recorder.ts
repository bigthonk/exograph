// Watches a page from inside, before any of its scripts run: the server-sent events it
// receives, what the map's canvas paints, and when the document first holds something. It
// changes nothing: the page's own code reads the same stream and paints the same picture.
//
// An animation is watched where it is painted. A pulse is a circle stroked in the `--firing`
// colour, which nothing else on the map uses: on the canvas, or as a ring of the trails, which
// lie over it. Growth is the canvas's mark that counts new notes and links ("+1 note"). What is
// on the canvas counts only when its pixels show it, and a ring only where nothing hides it.

import type { Page } from '@playwright/test';

/** A server-sent event as the page received it. */
export interface Frame {
  /** When, in ms on this machine's clock, as every time here. */
  at: number;
  id: string;
  event: string;
  data: string;
}

/** Something to look for in the document: an element whose name or text holds `text`. */
export interface Marker {
  selector: string;
  text: string;
}

/** A circle seen on the map, by its centre in the canvas's own pixels. */
export interface Circle {
  at: number;
  x: number;
  y: number;
}

interface Recording {
  /** When the page was given an event stream. */
  streams: number[];
  /** All that the event streams said, fields and comments the page does not read included. */
  raw: string;
  frames: Frame[];
  pulses: Circle[];
  growth: Array<{ at: number; text: string }>;
  /** Every text the canvas was told to paint, seen or not, and when it last was. */
  words: Record<string, number>;
  /** The texts that were seen, looked for twice a second. */
  shown: Record<string, number>;
  seen: Record<string, number>;
}

interface RecordedWindow {
  __hosted?: Recording & { watch: (name: string, marker: Marker) => void };
}

/** Runs in the page. */
function record() {
  const recording: Recording = {
    streams: [],
    raw: '',
    frames: [],
    pulses: [],
    growth: [],
    words: {},
    shown: {},
    seen: {},
  };
  const markers = new Map<string, Marker>();
  const look = () => {
    for (const [name, { selector, text }] of markers) {
      const found = [...document.querySelectorAll(selector)].some((el) =>
        `${el.getAttribute('aria-label') ?? ''}\n${el.textContent}`.includes(text),
      );
      if (!found) continue;
      recording.seen[name] = Date.now();
      markers.delete(name);
    }
  };
  new MutationObserver(look).observe(document, {
    subtree: true,
    childList: true,
    characterData: true,
    attributeFilter: ['aria-label'],
  });
  (window as RecordedWindow).__hosted = Object.assign(recording, {
    watch: (name: string, marker: Marker) => {
      markers.set(name, marker);
      look();
    },
  });

  const fetch = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const response = await fetch(input, init);
    const url = input instanceof Request ? input.url : String(input);
    if (new URL(url, location.href).pathname !== '/api/events') return response;
    if (!response.ok || !response.body) return response;
    recording.streams.push(Date.now());
    const decoder = new TextDecoder();
    let rest = '';
    const tap = new TransformStream<Uint8Array<ArrayBuffer>, Uint8Array<ArrayBuffer>>({
      transform(chunk, controller) {
        const text = decoder.decode(chunk, { stream: true });
        recording.raw += text;
        const blocks = (rest + text).split('\n\n');
        rest = blocks.pop() ?? '';
        for (const block of blocks) {
          const field = (name: string) =>
            block
              .split('\n')
              .find((line) => line.startsWith(`${name}: `))
              ?.slice(name.length + 2) ?? '';
          if (field('event') === '') continue;
          recording.frames.push({
            at: Date.now(),
            id: field('id'),
            event: field('event'),
            data: field('data'),
          });
        }
        controller.enqueue(chunk);
      },
    });
    const { status, headers } = response;
    return new Response(response.body.pipeThrough(tap), { status, headers });
  };

  const canvas = CanvasRenderingContext2D.prototype;
  // The proxies forward the original canvas receiver through Reflect.apply.
  /* eslint-disable @typescript-eslint/unbound-method */
  /**
   * Paints, and tells how many pixels of each box (in the canvas's own pixels) that changed for
   * good: they differ from before, and nothing painted over them by the end of the frame. The
   * map paints every frame from nothing, so what changes none is not seen: it is clear, clipped,
   * covered, without a size, or outside the view. Nor is anything on a canvas that is not shown.
   */
  type Box = [left: number, top: number, width: number, height: number];
  /** Whether the page shows it: a hidden or see-through canvas holds the same pixels. */
  const displayed = (shape: Element) => {
    if (!shape.checkVisibility({ visibilityProperty: true })) return false;
    let opacity = 1;
    for (let el: Element | null = shape; el; el = el.parentElement) {
      const { opacity: own, filter } = getComputedStyle(el);
      const filtered = /opacity\(([\d.]+)(%?)\)/.exec(filter);
      opacity *= Number(own) * (filtered ? Number(filtered[1]) / (filtered[2] ? 100 : 1) : 1);
    }
    return opacity > 0.1;
  };
  const paint = (
    context: CanvasRenderingContext2D,
    boxes: Box[],
    stroke: () => void,
    tell: (changed: number[]) => void,
  ) => {
    const { canvas } = context;
    if (!displayed(canvas)) {
      stroke();
      return;
    }
    const read = () => boxes.map((box) => context.getImageData(...box).data);
    const differ = (one: Uint8ClampedArray, other: Uint8ClampedArray, i: number) =>
      [0, 1, 2, 3].reduce((sum, k) => sum + Math.abs((one[i + k] ?? 0) - (other[i + k] ?? 0)), 0) >=
      12;
    const before = read();
    stroke();
    const after = read();
    // The map paints a frame in one go, so this runs when all of it is there.
    queueMicrotask(() => {
      if (!displayed(canvas)) return;
      tell(
        read().map((end, box) => {
          let changed = 0;
          for (let i = 0; i < end.length; i += 4) {
            const [was, is] = [before[box] ?? end, after[box] ?? end];
            if (differ(was, is, i) && !differ(is, end, i)) changed += 1;
          }
          return changed;
        }),
      );
    });
  };
  /** When each text was last looked for among the pixels. */
  const checked = new Map<string, number>();
  canvas.fillText = new Proxy(canvas.fillText, {
    apply(target, context: CanvasRenderingContext2D, args: [string, number, number, number?]) {
      const [text, x, y] = args;
      const at = Date.now();
      recording.words[text] = at;
      const growth = /\+\d+ (note|link)/.test(text);
      if (!growth && at - (checked.get(text) ?? 0) < 500) {
        Reflect.apply(target, context, args);
        return;
      }
      checked.set(text, at);
      const { a, d, e, f } = context.getTransform();
      const size = context.measureText(text);
      const left = Math.floor(a * (x - size.actualBoundingBoxLeft) + e);
      const top = Math.floor(d * (y - size.actualBoundingBoxAscent) + f);
      const width = Math.ceil(a * (size.actualBoundingBoxLeft + size.actualBoundingBoxRight));
      const height = Math.ceil(d * (size.actualBoundingBoxAscent + size.actualBoundingBoxDescent));
      paint(
        context,
        [[left, top, Math.max(width, 1), Math.max(height, 1)]],
        () => {
          Reflect.apply(target, context, args);
        },
        ([changed = 0]) => {
          if (changed < 20) return;
          recording.shown[text] = at;
          if (growth) recording.growth.push({ at, text });
        },
      );
    },
  });
  // The circle in each canvas's current path, if the last thing added to it was one, in the
  // canvas's own pixels.
  type Drawn = { x: number; y: number; r: number };
  const circles = new WeakMap<CanvasRenderingContext2D, Drawn>();
  canvas.beginPath = new Proxy(canvas.beginPath, {
    apply(target, context: CanvasRenderingContext2D, args: []) {
      circles.delete(context);
      Reflect.apply(target, context, args);
    },
  });
  canvas.arc = new Proxy(canvas.arc, {
    apply(target, context: CanvasRenderingContext2D, args: [number, number, number]) {
      // A path keeps the place its parts had when they were added to it.
      const { a, d, e, f } = context.getTransform();
      circles.set(context, { x: a * args[0] + e, y: d * args[1] + f, r: Math.abs(a) * args[2] });
      Reflect.apply(target, context, args);
    },
  });
  let firing = '';
  canvas.stroke = new Proxy(canvas.stroke, {
    apply(target, context: CanvasRenderingContext2D, args: [Path2D?]) {
      firing ||= getComputedStyle(document.documentElement).getPropertyValue('--firing').trim();
      const circle = circles.get(context);
      // A stroke of a path of its own is an outline, not the circle.
      if (context.strokeStyle !== firing || !circle || args.length > 0) {
        Reflect.apply(target, context, args);
        return;
      }
      const { x, y, r } = circle;
      // On a crowded map labels cover much of a small circle, so a quarter of it is enough: a
      // dot has one point.
      const points = new Map<string, Box>();
      for (let i = 0; i < 16; i += 1) {
        const [dx, dy] = [r * Math.cos((i * Math.PI) / 8), r * Math.sin((i * Math.PI) / 8)];
        const [left, top] = [Math.floor(x + dx), Math.floor(y + dy)];
        points.set(`${left} ${top}`, [left, top, 1, 1]);
      }
      const painted = { at: Date.now(), x: Math.round(x), y: Math.round(y) };
      paint(
        context,
        [...points.values()],
        () => {
          Reflect.apply(target, context, args);
        },
        (changed) => {
          if (changed.filter((count) => count > 0).length >= 4) recording.pulses.push(painted);
        },
      );
    },
  });
  /* eslint-enable @typescript-eslint/unbound-method */

  // The rings of the trails, looked at in every frame while there are any.
  const RINGS = '[data-testid="trail-overlay"] [data-shape="ring"] path[stroke]';
  /** Where each ring was seen: its numbers are rounded, so its middle moves by a hair. */
  const middles = new WeakMap<Element, { x: number; y: number }>();
  let tone = '';
  const toneOf = () => {
    const probe = document.body.appendChild(document.createElement('i'));
    probe.style.color = 'var(--firing)';
    const { color } = getComputedStyle(probe);
    probe.remove();
    return color;
  };
  const seeRing = (path: Element) => {
    const map = document.querySelector('canvas');
    if (!map || !displayed(path) || getComputedStyle(path).stroke !== (tone ||= toneOf())) return;
    const box = path.getBoundingClientRect();
    const middle = { x: box.left + box.width / 2, y: box.top + box.height / 2 };
    // Pointers go through the trails, so what is hit there is the map, unless something is over
    // it. A quarter of the ring is enough, as above.
    let clear = 0;
    for (let i = 0; i < 16; i += 1) {
      const angle = (i * Math.PI) / 8;
      const x = middle.x + (box.width / 2) * Math.cos(angle);
      const y = middle.y + (box.height / 2) * Math.sin(angle);
      if (document.elementFromPoint(x, y) === map) clear += 1;
    }
    if (box.width < 2 || clear < 4) return;
    const last = middles.get(path);
    const moved = !last || Math.hypot(last.x - middle.x, last.y - middle.y) > 1;
    const { x, y } = moved ? middle : last;
    middles.set(path, { x, y });
    const at = map.getBoundingClientRect();
    const scale = map.width / map.clientWidth;
    recording.pulses.push({
      at: Date.now(),
      x: Math.round((x - at.left) * scale),
      y: Math.round((y - at.top) * scale),
    });
  };
  let looking = false;
  const lookAtRings = () => {
    const rings = document.querySelectorAll(RINGS);
    looking = rings.length > 0;
    if (!looking) return;
    rings.forEach(seeRing);
    requestAnimationFrame(lookAtRings);
  };
  new MutationObserver(() => {
    if (!looking) lookAtRings();
  }).observe(document, { subtree: true, childList: true });
}

/** A page that is being recorded. */
export class Recorder {
  readonly page: Page;

  private constructor(page: Page) {
    this.page = page;
  }

  /** Records `page` from its next document on. */
  static async on(page: Page): Promise<Recorder> {
    await page.addInitScript(record);
    return new Recorder(page);
  }

  /** What was recorded so far, at `since` or later. */
  async read(since = 0): Promise<Recording> {
    return this.page.evaluate((from) => {
      const all = (window as RecordedWindow).__hosted;
      if (!all) throw new Error('this page is not recorded');
      return {
        streams: all.streams.filter((at) => at >= from),
        raw: all.raw,
        frames: all.frames.filter(({ at }) => at >= from),
        pulses: all.pulses.filter(({ at }) => at >= from),
        growth: all.growth.filter(({ at }) => at >= from),
        words: Object.fromEntries(Object.entries(all.words).filter(([, at]) => at >= from)),
        shown: Object.fromEntries(Object.entries(all.shown).filter(([, at]) => at >= from)),
        seen: all.seen,
      };
    }, since);
  }

  /** Notes, from now on, when the document first holds `marker`; `seenAt` tells it. */
  async watch(name: string, marker: Marker): Promise<void> {
    await this.page.evaluate(
      ([key, what]) => {
        const all = (window as RecordedWindow).__hosted;
        if (!all) throw new Error('this page is not recorded');
        all.watch(key, what);
      },
      [name, marker] as const,
    );
  }

  /** Clicks the map where a circle was seen. The camera must not have moved since. */
  async click(circle: Circle | undefined): Promise<void> {
    const canvas = this.page.locator('canvas');
    const scale = await canvas.evaluate((el: HTMLCanvasElement) => el.clientWidth / el.width);
    const { x = NaN, y = NaN } = circle ?? {};
    await canvas.click({ position: { x: x * scale, y: y * scale } });
  }

  /** When the document first held the marker `name`, or null when it has not yet. */
  async seenAt(name: string): Promise<number | null> {
    return (await this.read()).seen[name] ?? null;
  }
}
