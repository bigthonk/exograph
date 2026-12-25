// The export: every picture of the plan is drawn on one canvas of its own, encoded by the
// browser (WebCodecs) and written to a WebM file in memory. Nothing is captured from the
// page, nothing is sent anywhere, and there is no sound track. Where no video can be made,
// the result is the closing picture as a PNG, and says why.

import { drawMovie } from './draw';
import { describePlan, planMovie, type MoviePlan } from './plan';
import { plainPng } from './png';
import {
  MovieError,
  type MovieInput,
  type MovieOptions,
  type MovieResult,
  type StillReason,
} from './types';
import { WebmWriter, type WebmCodec } from './webm';

/** Pictures the encoder may hold that it has not begun: the drawing waits for it. */
const QUEUE = 4;
/** A picture that stands on its own at least this often, to seek to. */
const KEY_MS = 2000;
/** How long the page goes without a turn for its clicks and keys. */
const TURN_MS = 12;
const MAX_BYTES = 48 * 1024 * 1024;

const CODECS: ReadonlyArray<{ codec: string; webm: WebmCodec }> = [
  // VP9, profile 0, level 4.1 (up to 1920 by 1080 at 60 pictures a second), 8 bits.
  { codec: 'vp09.00.41.08', webm: 'V_VP9' },
  { codec: 'vp8', webm: 'V_VP8' },
];

/** The video could not be made here: a still is given in its place. */
class NoVideo extends Error {
  readonly reason: StillReason;
  constructor(reason: StillReason) {
    super(reason);
    this.reason = reason;
  }
}

/**
 * Makes the movie, or its closing picture where the browser cannot encode one. Rejects
 * with a `MovieError` for an input it refuses, and with the signal's reason when cancelled.
 * Either way the canvas, the encoder and the pictures are let go before it settles.
 */
export async function exportMovie(
  input: MovieInput,
  options: MovieOptions = {},
): Promise<MovieResult> {
  const { signal, format = 'video', maxBytes = MAX_BYTES } = options;
  signal?.throwIfAborted();
  if (!(Number.isFinite(maxBytes) && maxBytes > 0)) {
    throw new MovieError('bad-options', 'The largest file has a number of bytes above 0.');
  }
  const plan = planMovie(input, options);
  const canvas = document.createElement('canvas');
  try {
    canvas.width = plan.width;
    canvas.height = plan.height;
    const ctx = canvas.getContext('2d', { alpha: false });
    if (!ctx) throw new MovieError('no-canvas', 'This browser gave no canvas to draw on.');
    let reason: StillReason = 'asked-for';
    if (format === 'video') {
      try {
        const blob = await encodeVideo(plan, canvas, ctx, { ...options, maxBytes });
        return {
          kind: 'video',
          blob,
          fileName: 'graph-timelapse.webm',
          width: plan.width,
          height: plan.height,
          durationMs: plan.durationMs,
          pictures: plan.pictures,
          description: describePlan(plan, 'video'),
        };
      } catch (error) {
        if (!(error instanceof NoVideo)) throw error;
        reason = error.reason;
      }
    }
    signal?.throwIfAborted();
    const blob = await still(plan, canvas, ctx);
    signal?.throwIfAborted();
    return {
      kind: 'still',
      reason,
      blob,
      fileName: 'graph-timelapse.png',
      width: plan.width,
      height: plan.height,
      description: describePlan(plan, 'still'),
    };
  } catch (error) {
    // What a cancelled export stumbled over on its way out is not the news.
    signal?.throwIfAborted();
    throw error;
  } finally {
    // A canvas with no size holds no pixels, also before it is collected.
    canvas.width = 0;
    canvas.height = 0;
  }
}

async function still(
  plan: MoviePlan,
  canvas: HTMLCanvasElement,
  ctx: CanvasRenderingContext2D,
): Promise<Blob> {
  drawMovie(ctx, plan, plan.durationMs);
  const drawn = await new Promise<Blob | null>((done) => {
    canvas.toBlob(done, 'image/png');
  });
  const blob = drawn && plainPng(new Uint8Array(await drawn.arrayBuffer()));
  if (!blob) throw new MovieError('no-canvas', 'This browser could not write the picture.');
  return blob;
}

async function encodeVideo(
  plan: MoviePlan,
  canvas: HTMLCanvasElement,
  ctx: CanvasRenderingContext2D,
  options: MovieOptions & { maxBytes: number },
): Promise<Blob> {
  const { signal, onProgress, maxBytes } = options;
  // Browsers that say how much memory the device has round it to a power of two.
  const { deviceMemory } = navigator as Navigator & { deviceMemory?: number };
  if (deviceMemory !== undefined && deviceMemory < 2) throw new NoVideo('low-memory');
  const { config, webm } = await supported(plan);
  signal?.throwIfAborted();

  const { width, height, fps, pictures } = plan;
  const writer = new WebmWriter({ codec: webm, width, height, fps });
  let failed: NoVideo | null = null;
  const check = () => {
    signal?.throwIfAborted();
    // Read through a function: the encoder's callbacks set it between two turns.
    const stop = ((): NoVideo | null => failed)();
    if (stop) throw stop;
  };
  let encoder: VideoEncoder | null = null;
  try {
    encoder = attempt(
      () =>
        new VideoEncoder({
          output(chunk) {
            if (failed) return;
            if (writer.bytes + chunk.byteLength > maxBytes) {
              failed = new NoVideo('too-large');
              return;
            }
            try {
              const data = new Uint8Array(chunk.byteLength);
              chunk.copyTo(data);
              const ms = Math.round(chunk.timestamp / 1000);
              writer.add({ ms, key: chunk.type === 'key', data });
            } catch {
              failed = new NoVideo('encoder-failed');
            }
          },
          error() {
            failed ??= new NoVideo('encoder-failed');
          },
        }),
    );
    const running = encoder;
    attempt(() => running.configure(config));

    const keyEvery = Math.max(1, Math.round((KEY_MS * fps) / 1000));
    let turn = performance.now();
    for (let i = 0; i < pictures; i++) {
      check();
      drawMovie(ctx, plan, (i * 1000) / fps);
      attempt(() => {
        const picture = new VideoFrame(canvas, {
          timestamp: Math.round((i * 1_000_000) / fps),
          duration: Math.round(1_000_000 / fps),
        });
        try {
          running.encode(picture, { keyFrame: i % keyEvery === 0 });
        } finally {
          picture.close();
        }
      });
      onProgress?.({ done: i + 1, total: pictures });
      check();
      while (running.encodeQueueSize >= QUEUE) {
        await room(running, signal);
        check();
        turn = performance.now();
      }
      if (performance.now() - turn > TURN_MS) {
        await nextTask();
        turn = performance.now();
      }
    }
    check();
    await finished(running, signal);
    check();
    if (writer.pictures !== pictures) throw new NoVideo('encoder-failed');
    const file = writer.finish(plan.durationMs);
    // The pictures were held to the limit as they came: this counts what is around them.
    if (file.size > maxBytes) throw new NoVideo('too-large');
    return file;
  } finally {
    if (encoder && encoder.state !== 'closed') encoder.close();
  }
}

/** The first codec this browser encodes the plan with. */
async function supported(
  plan: MoviePlan,
): Promise<{ config: VideoEncoderConfig; webm: WebmCodec }> {
  if (typeof VideoEncoder !== 'function' || typeof VideoFrame !== 'function') {
    throw new NoVideo('no-encoder');
  }
  const { width, height, fps } = plan;
  for (const { codec, webm } of CODECS) {
    const config: VideoEncoderConfig = {
      codec,
      width,
      height,
      framerate: fps,
      bitrate: Math.round(width * height * fps * 0.12),
      // Every picture comes out, in order: none is dropped to keep up with a clock.
      latencyMode: 'quality',
    };
    const answer = await VideoEncoder.isConfigSupported(config).catch(() => null);
    if (answer?.supported) return { config, webm };
  }
  throw new NoVideo('no-encoder');
}

/** What the encoder refuses to do is a movie that cannot be made here, not a crash. */
function attempt<T>(step: () => T): T {
  try {
    return step();
  } catch {
    throw new NoVideo('encoder-failed');
  }
}

/** Until the encoder has begun a picture it held, a cancel, or some time has passed. */
function room(encoder: VideoEncoder, signal: AbortSignal | undefined): Promise<void> {
  return new Promise((done) => {
    const end = () => {
      clearTimeout(timer);
      encoder.removeEventListener('dequeue', end);
      signal?.removeEventListener('abort', end);
      done();
    };
    const timer = setTimeout(end, 50);
    encoder.addEventListener('dequeue', end);
    signal?.addEventListener('abort', end);
  });
}

/** Until the encoder has given out all it holds, or the export is cancelled. */
async function finished(encoder: VideoEncoder, signal: AbortSignal | undefined): Promise<void> {
  let stop = () => {};
  const cancelled = new Promise<void>((done) => {
    stop = done;
    signal?.addEventListener('abort', stop);
  });
  const flushed = encoder.flush().catch(() => {
    // Closed by a cancel, which is reported as such, or broken.
    if (!signal?.aborted) throw new NoVideo('encoder-failed');
  });
  try {
    await Promise.race([flushed, cancelled]);
  } finally {
    signal?.removeEventListener('abort', stop);
  }
}

/** Lets the page's own events run. A timer would be held back in a tab out of view. */
function nextTask(): Promise<void> {
  return new Promise((done) => {
    const { port1, port2 } = new MessageChannel();
    port1.onmessage = () => {
      port1.close();
      port2.close();
      done();
    };
    port2.postMessage(null);
  });
}
