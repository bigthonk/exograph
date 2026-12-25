import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { exportMovie } from './export';
import { fictionalProject } from './fixture';
import type { MovieOptions } from './types';

// jsdom has no canvas and no encoder. These stand-ins keep the rules of the real ones that
// an export can break: a picture is closed once, a closed encoder takes nothing, and what
// waits for the encoder is counted. check.mjs runs the export on the real ones.

const small: MovieOptions = { durationMs: 5000, fps: 10, width: 320, height: 180 };
const PICTURES = 50;

const PNG = [
  ...[0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a],
  ...[0, 0, 0, 0, 0x49, 0x45, 0x4e, 0x44, 0xae, 0x42, 0x60, 0x82],
];

let canvases: HTMLCanvasElement[];
let open: number;
let encoders: FakeEncoder[];
let mostQueued: number;
/** What the encoder does with the nth picture; by default it gives it out. */
let behave: (encoder: FakeEncoder, n: number) => 'give' | 'drop' | 'hang' | 'fail';
let chunkBytes: number;

class FakeFrame {
  readonly timestamp: number;
  #closed = false;
  constructor(_canvas: HTMLCanvasElement, init: { timestamp: number }) {
    this.timestamp = init.timestamp;
    open += 1;
  }
  close() {
    if (this.#closed) throw new Error('closed twice');
    this.#closed = true;
    open -= 1;
  }
}

class FakeEncoder extends EventTarget {
  static isConfigSupported = vi.fn((config: VideoEncoderConfig) =>
    Promise.resolve({ supported: true, config }),
  );
  state = 'unconfigured';
  encodeQueueSize = 0;
  keys: number[] = [];
  taken = 0;
  #waiting: Array<{ done: () => void; failed: (error: Error) => void }> = [];
  constructor(readonly init: VideoEncoderInit) {
    super();
    encoders.push(this);
  }
  configure() {
    this.state = 'configured';
  }
  encode(frame: FakeFrame, { keyFrame }: { keyFrame: boolean }) {
    if (this.state !== 'configured') throw new Error('not open');
    const n = this.taken++;
    const { timestamp } = frame;
    if (keyFrame) this.keys.push(n);
    this.encodeQueueSize += 1;
    mostQueued = Math.max(mostQueued, this.encodeQueueSize);
    const act = behave(this, n);
    if (act === 'hang') return;
    setTimeout(() => {
      if (this.state !== 'configured') return;
      this.encodeQueueSize -= 1;
      if (act === 'fail') {
        this.state = 'closed';
        const broken = new DOMException('broken', 'EncodingError');
        for (const { failed } of this.#waiting.splice(0)) failed(broken);
        this.init.error(broken);
        return;
      }
      if (act === 'give') {
        const chunk = {
          type: keyFrame ? 'key' : 'delta',
          timestamp,
          byteLength: chunkBytes,
          copyTo: (to: Uint8Array) => to.fill(7),
        };
        this.init.output(chunk as unknown as EncodedVideoChunk);
      }
      this.dispatchEvent(new Event('dequeue'));
      if (this.encodeQueueSize === 0) for (const { done } of this.#waiting.splice(0)) done();
    });
  }
  flush() {
    if (this.state !== 'configured') return Promise.reject(new Error('not open'));
    return this.encodeQueueSize === 0
      ? Promise.resolve()
      : new Promise<void>((done, failed) => this.#waiting.push({ done, failed }));
  }
  close() {
    if (this.state === 'closed') throw new Error('closed twice');
    this.state = 'closed';
  }
}

beforeEach(() => {
  canvases = [];
  encoders = [];
  open = 0;
  mostQueued = 0;
  chunkBytes = 20;
  behave = () => 'give';
  FakeEncoder.isConfigSupported.mockImplementation((config) =>
    Promise.resolve({ supported: true, config }),
  );
  vi.stubGlobal('VideoEncoder', FakeEncoder);
  vi.stubGlobal('VideoFrame', FakeFrame);
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(function (
    this: HTMLCanvasElement,
  ) {
    canvases.push(this);
    return new Proxy(
      {},
      {
        get: (_, name) => (name === 'measureText' ? () => ({ width: 1 }) : () => undefined),
        set: () => true,
      },
    ) as never;
  });
  vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation((done) => {
    done(new Blob([Uint8Array.from(PNG)]));
  });
});

afterEach(() => {
  // However an export ended, it holds nothing.
  expect(open).toBe(0);
  expect(encoders.filter((e) => e.state !== 'closed')).toEqual([]);
  expect(canvases.filter((c) => c.width > 0 || c.height > 0)).toEqual([]);
  vi.unstubAllGlobals();
});

describe('the video', () => {
  it('hands over every picture in order, a few at a time, and tells how far it is', async () => {
    const steps: number[] = [];
    const result = await exportMovie(fictionalProject(), {
      ...small,
      onProgress: ({ done, total }) => {
        expect(total).toBe(PICTURES);
        steps.push(done);
      },
    });
    expect(result).toMatchObject({
      kind: 'video',
      pictures: PICTURES,
      durationMs: 5000,
      width: 320,
      height: 180,
      fileName: 'graph-timelapse.webm',
    });
    expect(result.blob.type).toBe('video/webm');
    expect(steps).toEqual(Array.from({ length: PICTURES }, (_, i) => i + 1));
    expect(mostQueued).toBeLessThanOrEqual(4);
    // One that stands on its own every two seconds, to seek to.
    expect(encoders[0]?.keys).toEqual([0, 20, 40]);
    expect(canvases).toHaveLength(1);
  });

  it('takes VP8 where there is no VP9', async () => {
    FakeEncoder.isConfigSupported.mockImplementation((config) =>
      Promise.resolve({ supported: config.codec === 'vp8', config }),
    );
    const { blob } = await exportMovie(fictionalProject(), small);
    expect(await blob.text()).toContain('V_VP8');
  });
});

describe('the still in its place', () => {
  const still = async (options: MovieOptions = {}) => {
    const result = await exportMovie(fictionalProject(), { ...small, ...options });
    expect(result).toMatchObject({ kind: 'still', fileName: 'graph-timelapse.png' });
    expect(result.blob.type).toBe('image/png');
    expect(result.description).toMatch(/^Picture of a graph with 91 points/);
    return result.kind === 'still' ? result.reason : null;
  };

  it('is given when asked for, with no encoder touched', async () => {
    expect(await still({ format: 'still' })).toBe('asked-for');
    expect(encoders).toEqual([]);
  });

  it('is given where the browser has no encoder, or none for these codecs', async () => {
    FakeEncoder.isConfigSupported.mockImplementation((config) =>
      Promise.resolve({ supported: false, config }),
    );
    expect(await still()).toBe('no-encoder');
    FakeEncoder.isConfigSupported.mockRejectedValue(new TypeError('no such codec'));
    expect(await still()).toBe('no-encoder');
    vi.stubGlobal('VideoEncoder', undefined);
    expect(await still()).toBe('no-encoder');
  });

  it('is given on a device with little memory', async () => {
    vi.stubGlobal('navigator', { deviceMemory: 1 });
    expect(await still()).toBe('low-memory');
    expect(encoders).toEqual([]);
  });

  it('is given when the encoder breaks, at the first picture or later', async () => {
    for (const at of [0, 30, PICTURES - 1]) {
      behave = (_, n) => (n === at ? 'fail' : 'give');
      expect(await still()).toBe('encoder-failed');
    }
  });

  it('is given when the encoder loses a picture', async () => {
    behave = (_, n) => (n === 25 ? 'drop' : 'give');
    expect(await still()).toBe('encoder-failed');
  });

  it('is given when the browser has no memory for a picture', async () => {
    vi.stubGlobal('VideoFrame', function noMemory() {
      throw new RangeError('out of memory');
    });
    expect(await still()).toBe('encoder-failed');
  });

  it('is given when only what is around the pictures takes the file past its limit', async () => {
    const { blob } = await exportMovie(fictionalProject(), small);
    expect((await exportMovie(fictionalProject(), { ...small, maxBytes: blob.size })).kind).toBe(
      'video',
    );
    expect(await still({ maxBytes: blob.size - 1 })).toBe('too-large');
  });

  it('is given when the file grows past its limit, and the work stops there', async () => {
    chunkBytes = 1000;
    expect(await still({ maxBytes: 10_000 })).toBe('too-large');
    expect(encoders[0]?.taken).toBeLessThan(PICTURES / 2);
  });
});

describe('an end before the end', () => {
  it('rejects with the reason of the signal, before and during the work', async () => {
    const reason = new Error('changed my mind');
    await expect(
      exportMovie(fictionalProject(), { ...small, signal: AbortSignal.abort(reason) }),
    ).rejects.toBe(reason);
    expect(canvases).toEqual([]);

    const controller = new AbortController();
    await expect(
      exportMovie(fictionalProject(), {
        ...small,
        signal: controller.signal,
        onProgress: ({ done }) => {
          if (done === 7) controller.abort(reason);
        },
      }),
    ).rejects.toBe(reason);
    expect(encoders[0]?.taken).toBe(7);
  });

  it('stops while it waits for an encoder that hangs, at the queue or at the end', async () => {
    for (const from of [3, PICTURES - 1]) {
      behave = (_, n) => (n >= from ? 'hang' : 'give');
      const controller = new AbortController();
      const ended = exportMovie(fictionalProject(), { ...small, signal: controller.signal });
      await vi.waitFor(() => expect(encoders.at(-1)?.taken).toBeGreaterThan(from));
      controller.abort();
      await expect(ended).rejects.toMatchObject({ name: 'AbortError' });
    }
  });

  it('stops at once when cancelled as it tells how far it is, with the queue full', async () => {
    behave = () => 'hang';
    const timers = vi.spyOn(globalThis, 'setTimeout');
    const controller = new AbortController();
    const ended = exportMovie(fictionalProject(), {
      ...small,
      signal: controller.signal,
      onProgress: ({ done }) => {
        if (done === 4) controller.abort();
      },
    });
    await expect(ended).rejects.toMatchObject({ name: 'AbortError' });
    expect(encoders[0]?.encodeQueueSize).toBe(4);
    expect(timers).not.toHaveBeenCalled();
  });

  it('draws no still for an export cancelled while it looked for an encoder', async () => {
    const controller = new AbortController();
    FakeEncoder.isConfigSupported.mockImplementation((config) => {
      controller.abort();
      return Promise.resolve({ supported: false, config });
    });
    const toBlob = vi.spyOn(HTMLCanvasElement.prototype, 'toBlob');
    toBlob.mockClear();
    await expect(
      exportMovie(fictionalProject(), { ...small, signal: controller.signal }),
    ).rejects.toMatchObject({ name: 'AbortError' });
    expect(toBlob).not.toHaveBeenCalled();
  });

  it.each([null, new Blob([Uint8Array.from(PNG)])])(
    'is cancelled in the still as well, whatever the canvas gives: %s',
    async (given) => {
      const controller = new AbortController();
      vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation((done) => {
        controller.abort();
        done(given);
      });
      await expect(
        exportMovie(fictionalProject(), { ...small, format: 'still', signal: controller.signal }),
      ).rejects.toMatchObject({ name: 'AbortError' });
    },
  );

  it('passes on what the caller throws, and does not take it for a broken encoder', async () => {
    const mine = new Error('mine');
    await expect(
      exportMovie(fictionalProject(), {
        ...small,
        onProgress: () => {
          throw mine;
        },
      }),
    ).rejects.toBe(mine);
  });

  it('says so when there is no canvas, or it cannot be read', async () => {
    vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation((done) => done(null));
    await expect(
      exportMovie(fictionalProject(), { ...small, format: 'still' }),
    ).rejects.toMatchObject({ code: 'no-canvas' });
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
    await expect(exportMovie(fictionalProject(), small)).rejects.toMatchObject({
      code: 'no-canvas',
    });
  });

  it.each([NaN, 0, -1, Infinity])('refuses a limit of %d bytes', async (maxBytes) => {
    await expect(exportMovie(fictionalProject(), { ...small, maxBytes })).rejects.toMatchObject({
      code: 'bad-options',
    });
    expect(canvases).toEqual([]);
  });

  it('refuses an input before it takes a canvas', async () => {
    await expect(exportMovie({ frames: [] }, small)).rejects.toMatchObject({ code: 'bad-frames' });
    expect(canvases).toEqual([]);
  });
});
