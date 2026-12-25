// Watches a page from inside, before any of its scripts run: the server-sent events it
// receives, what the map's canvas paints, and when the document first holds something. It
// changes nothing: the page's own code reads the same stream and paints the same picture.
//
// The canvas is the only place an animation exists, so it is watched where it is painted:
// a pulse is a stroke in the `--firing` colour, which nothing else on the map uses, and
// growth is the mark that counts new notes and links ("+1 note").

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

interface Recording {
  frames: Frame[];
  pulses: number[];
  growth: Array<{ at: number; text: string }>;
  /** Every text the canvas painted, and when it last did. */
  words: Record<string, number>;
  seen: Record<string, number>;
}

interface RecordedWindow {
  __hosted?: Recording & { watch: (name: string, marker: Marker) => void };
}

/** Runs in the page. */
function record() {
  const recording: Recording = { frames: [], pulses: [], growth: [], words: {}, seen: {} };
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
    const decoder = new TextDecoder();
    let rest = '';
    const tap = new TransformStream<Uint8Array<ArrayBuffer>, Uint8Array<ArrayBuffer>>({
      transform(chunk, controller) {
        const blocks = (rest + decoder.decode(chunk, { stream: true })).split('\n\n');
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
  canvas.fillText = new Proxy(canvas.fillText, {
    apply(target, context: CanvasRenderingContext2D, args: [string, number, number, number?]) {
      const [text] = args;
      recording.words[text] = Date.now();
      if (/\+\d+ (note|link)/.test(text)) recording.growth.push({ at: Date.now(), text });
      Reflect.apply(target, context, args);
    },
  });
  let firing = '';
  canvas.stroke = new Proxy(canvas.stroke, {
    apply(target, context: CanvasRenderingContext2D, args: []) {
      firing ||= getComputedStyle(document.documentElement).getPropertyValue('--firing').trim();
      if (firing !== '' && context.strokeStyle === firing) recording.pulses.push(Date.now());
      Reflect.apply(target, context, args);
    },
  });
  /* eslint-enable @typescript-eslint/unbound-method */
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
        frames: all.frames.filter((frame) => frame.at >= from),
        pulses: all.pulses.filter((at) => at >= from),
        growth: all.growth.filter(({ at }) => at >= from),
        words: Object.fromEntries(Object.entries(all.words).filter(([, at]) => at >= from)),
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

  /** When the document first held the marker `name`, or null when it has not yet. */
  async seenAt(name: string): Promise<number | null> {
    return (await this.read()).seen[name] ?? null;
  }
}
