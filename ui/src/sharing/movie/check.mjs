// The movie in a real browser: `npm test` runs it through browser.test.mjs, and it runs by
// itself with
//
//   node src/sharing/movie/check.mjs            5 seconds at 320 by 180
//   node src/sharing/movie/check.mjs --full     the default movie, 30 seconds at 1280 by 720
//   node src/sharing/movie/check.mjs --browser firefox --keep <folder>
//
// It serves this folder with Vite on 127.0.0.1, makes the fictional movie, takes the file
// apart, decodes every picture and holds it against the one the renderer draws for that
// time. It ends with 1 when something is wrong, and with 3 when the browser is not installed.

import assert from 'node:assert/strict';
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import * as playwright from '@playwright/test';
import { createServer } from 'vite';

const ui = resolve(dirname(fileURLToPath(import.meta.url)), '../../..');
const argv = process.argv.slice(2);
const option = (name, fallback) => {
  const at = argv.indexOf(name);
  return at < 0 ? fallback : argv[at + 1];
};
const full = argv.includes('--full');
const keep = option('--keep', null);
const look = full ? {} : { durationMs: 5000, width: 320, height: 180 };
const { durationMs = 30_000, width = 1280, height = 720 } = look;
const pictures = (durationMs * 30) / 1000;

/** What must never reach a file. Each stands in the input where a careless caller puts it. */
const CANARIES = ['canary-node-id', 'canary-title', 'canary/path.md', 'canary-author'];

const type = playwright[option('--browser', 'chromium')];
let browser;
try {
  browser = await type.launch();
} catch (error) {
  if (!String(error).includes("Executable doesn't exist")) throw error;
  console.error(
    'Playwright has no such browser here: npx playwright install chromium-headless-shell',
  );
  process.exit(3);
}

const server = await createServer({
  root: ui,
  configFile: join(ui, 'vite.config.ts'),
  logLevel: 'error',
  // No watcher and no live reload: a file saved meanwhile must not restart the page.
  server: { host: '127.0.0.1', port: 0, strictPort: false, hmr: false, watch: null },
});

try {
  await server.listen();
  const origin = `http://127.0.0.1:${server.httpServer.address().port}`;
  const page = await browser.newPage();
  const elsewhere = [];
  page.on('request', (r) => {
    const url = new URL(r.url());
    if (r.method() !== 'GET' || (url.protocol !== 'blob:' && url.origin !== origin)) {
      elsewhere.push(`${r.method()} ${r.url()}`);
    }
  });
  const broken = [];
  page.on('pageerror', (e) => broken.push(String(e)));
  await page.goto(`${origin}/src/sharing/movie/demo/index.html`);
  await page.getByRole('button', { name: 'Make the video' }).waitFor();

  await page.evaluate(install);
  const made = await page.evaluate(makeMovie, { look, canaries: CANARIES });
  const bytes = Buffer.from(made.video, 'base64');
  const png = Buffer.from(made.still, 'base64');
  if (keep) {
    mkdirSync(keep, { recursive: true });
    writeFileSync(join(keep, 'graph-timelapse.webm'), bytes);
    writeFileSync(join(keep, 'graph-timelapse.png'), png);
  }

  // The file: one silent video track, its length, and nothing that names anything.
  const file = parseWebm(bytes);
  assert.deepEqual(file.unknown, [], 'elements the writer has no reason to write');
  assert.equal(file.duration, durationMs);
  assert.deepEqual([file.width, file.height], [width, height]);
  assert.deepEqual(file.trackTypes, [1], 'one track, and it is video');
  assert.deepEqual(file.names, ['Exograph', 'Exograph']);
  assert.equal(file.blocks.length, pictures);
  file.blocks.forEach((b, i) => assert.equal(b.ms, Math.round((i * 1000) / 30), `picture ${i}`));
  assert.ok(file.blocks[0].key);
  assert.deepEqual(file.cues, file.clusters, 'the index points at the clusters');

  // What a player makes of it.
  assert.ok(Math.abs(made.player.duration - durationMs / 1000) < 0.05, 'length in a player');
  assert.deepEqual([made.player.width, made.player.height], [width, height]);

  // Every picture is the one drawn for its time: mean difference of a channel, of 255.
  const decoded = await page.evaluate(decodeAll, {
    look,
    codec: file.codec === 'V_VP9' ? 'vp09.00.41.08' : 'vp8',
    video: made.video,
    blocks: file.blocks.map(({ ms, key, at, end }) => ({ ms, key, at, end })),
  });
  assert.equal(decoded.differences.length, pictures);
  const worst = Math.max(...decoded.differences);
  assert.ok(worst < 4, `a picture differs from its drawing by ${worst}`);
  assert.ok(decoded.change > 4 * worst, 'the first and last pictures differ by far more');
  assert.ok(decoded.last < 4 && decoded.lastToStill < 4, 'the last picture is the still');

  // The still: its pixels only.
  assert.deepEqual([png.readUInt32BE(16), png.readUInt32BE(20)], [width, height]);
  const allowed = ['IHDR', 'PLTE', 'tRNS', 'sRGB', 'gAMA', 'cHRM', 'IDAT', 'IEND'];
  assert.deepEqual(
    pngParts(png).filter((p) => !allowed.includes(p)),
    [],
  );
  for (const data of [bytes, png, Buffer.from(JSON.stringify(made.said))]) {
    for (const canary of CANARIES) assert.ok(!data.includes(canary), `${canary} got out`);
  }

  // Bounded, and let go of: one canvas, one picture at a time, a short queue.
  assert.deepEqual(made.use, { canvases: 2, sized: 0, open: 0, mostOpen: 1, encoders: 0 });
  assert.ok(made.mostQueued <= 4, `${made.mostQueued} pictures waited for the encoder`);

  const cancelled = await page.evaluate(cancelMovie, { look });
  assert.equal(cancelled.error, 'AbortError');
  assert.ok(cancelled.after < 1000, `a cancel took ${cancelled.after} ms`);
  assert.deepEqual(cancelled.use, { canvases: 1, sized: 0, open: 0, mostOpen: 1, encoders: 0 });

  assert.deepEqual(await page.evaluate(withoutEncoder, { look }), {
    kind: 'still',
    reason: 'no-encoder',
  });

  await byKeyboard(page);
  assert.deepEqual(elsewhere, [], 'requests that left the page, or sent something');
  assert.deepEqual(broken, []);
  console.log(
    `${type.name()} ${browser.version()}: ${pictures} pictures of ${width} by ${height} in ` +
      `${(made.took / 1000).toFixed(1)} s, ${(bytes.length / 1024).toFixed(0)} KiB of ` +
      `${file.codec}; worst picture ${worst.toFixed(2)} of 255 from its drawing; ` +
      `at most ${made.mostQueued} waiting; a cancel took ${cancelled.after.toFixed(0)} ms`,
  );
} finally {
  await browser.close();
  await server.close();
}

/** The demo page, with the keyboard alone: make, cancel, then a picture to save. */
async function byKeyboard(page) {
  const focused = () => page.evaluate(() => document.activeElement?.textContent);
  await page.getByRole('slider').focus();
  await page.keyboard.press('Tab');
  assert.equal(await focused(), 'Make the video');
  await page.keyboard.press('Enter');
  await page.getByRole('button', { name: 'Cancel' }).waitFor();
  assert.equal(await focused(), 'Cancel');
  await page.keyboard.press('Enter');
  await page.getByText('Cancelled. Nothing was kept.').waitFor();
  assert.equal(await focused(), 'Make the video');
  await page.keyboard.press('Tab');
  await page.keyboard.press('Enter');
  await page.getByText('You asked for the closing picture.').waitFor();
  assert.equal(await focused(), 'Save graph-timelapse.png');
  const saved = page.waitForEvent('download');
  await page.keyboard.press('Enter');
  assert.equal((await saved).suggestedFilename(), 'graph-timelapse.png');
}

// --- In the page ---

/** Counts what an export holds, by standing in front of the browser's own classes. */
function install() {
  const use = { canvases: 0, sized: 0, open: 0, mostOpen: 0, encoders: 0 };
  const canvases = [];
  const make = document.createElement.bind(document);
  document.createElement = (name, ...rest) => {
    const made = make(name, ...rest);
    if (name === 'canvas') canvases.push(made);
    return made;
  };
  const Frame = window.VideoFrame;
  window.VideoFrame = class extends Frame {
    constructor(...args) {
      super(...args);
      use.open += 1;
      use.mostOpen = Math.max(use.mostOpen, use.open);
    }
    close() {
      use.open -= 1;
      super.close();
    }
  };
  const Encoder = window.VideoEncoder;
  let mostQueued = 0;
  window.VideoEncoder = class extends Encoder {
    constructor(...args) {
      super(...args);
      use.encoders += 1;
    }
    encode(...args) {
      super.encode(...args);
      mostQueued = Math.max(mostQueued, this.encodeQueueSize);
    }
    close() {
      use.encoders -= 1;
      super.close();
    }
  };
  window.counted = () => {
    const now = {
      ...use,
      canvases: canvases.length,
      sized: canvases.filter((c) => c.width * c.height > 0).length,
    };
    canvases.length = 0;
    use.mostOpen = 0;
    return { use: now, mostQueued };
  };
  window.base64 = async (blob) => {
    const url = await new Promise((done) => {
      const reader = new FileReader();
      reader.onload = () => done(reader.result);
      reader.readAsDataURL(blob);
    });
    return url.slice(url.indexOf(',') + 1);
  };
}

async function makeMovie({ look, canaries }) {
  const { exportMovie } = await import('/src/sharing/movie/index.ts');
  const { fictionalProject } = await import('/src/sharing/movie/fixture.ts');
  const [id, title, path, author] = canaries;
  const input = fictionalProject();
  // The same graph, named and dressed as a careless caller's own objects would be.
  const named = (name) => `${id} ${name}`;
  const frames = input.frames.map((f) => ({
    ...f,
    title,
    nodes: f.nodes.map((n) => ({ ...n, id: named(n.id), title, path, author })),
    edges: f.edges.map((e) => ({ from: named(e.from), to: named(e.to), name: title, author })),
  }));
  const steps = [];
  const started = performance.now();
  const video = await exportMovie(
    { ...input, frames, author },
    { ...look, onProgress: (p) => steps.push(p) },
  );
  const took = performance.now() - started;
  if (video.kind !== 'video') throw new Error(`no video: ${video.reason}`);
  if (steps.some((s, i) => s.done !== i + 1 || s.total !== video.pictures)) {
    throw new Error('the progress is out of order');
  }
  const still = await exportMovie({ ...input, frames }, { ...look, format: 'still' });
  const { use, mostQueued } = window.counted();

  const element = document.createElement('video');
  element.muted = true;
  element.src = URL.createObjectURL(video.blob);
  await new Promise((done, failed) => {
    element.onloadeddata = done;
    element.onerror = () => failed(new Error('the player refused the file'));
  });
  const player = {
    duration: element.duration,
    width: element.videoWidth,
    height: element.videoHeight,
  };
  URL.revokeObjectURL(element.src);
  const said = [video, still].map(({ fileName, description, blob }) => ({
    fileName,
    description,
    type: blob.type,
  }));
  return {
    video: await window.base64(video.blob),
    still: await window.base64(still.blob),
    ...{ said, took, use, mostQueued, player },
  };
}

async function decodeAll({ look, codec, video, blocks }) {
  const { planMovie, drawMovie, exportMovie } = await import('/src/sharing/movie/index.ts');
  const { fictionalProject } = await import('/src/sharing/movie/fixture.ts');
  const input = fictionalProject();
  const plan = planMovie(input, look);
  const { width, height } = plan;
  const bytes = Uint8Array.from(atob(video), (c) => c.charCodeAt(0));
  const canvas = new OffscreenCanvas(width, height);
  const ctx = canvas.getContext('2d', { alpha: false, willReadFrequently: true });
  const pixels = () => ctx.getImageData(0, 0, width, height).data;
  const difference = (a, b) => {
    let sum = 0;
    // Red, green and blue: the fourth is always full.
    for (let i = 0; i < a.length; i++) sum += Math.abs(a[i] - b[i]);
    return sum / ((a.length / 4) * 3);
  };
  const drawn = (ms) => {
    drawMovie(ctx, plan, ms);
    return pixels();
  };
  const closing = drawn(plan.durationMs);
  const change = difference(drawn(0), closing);
  const still = await createImageBitmap(
    (await exportMovie(input, { ...look, format: 'still' })).blob,
  );
  ctx.drawImage(still, 0, 0);
  still.close();
  const stillPixels = pixels();

  const differences = [];
  let last = null;
  let failed = null;
  const decoder = new VideoDecoder({
    output(frame) {
      const i = differences.length;
      if (Math.round(frame.timestamp / 1000) !== blocks[i].ms) failed ??= `picture ${i} is late`;
      ctx.drawImage(frame, 0, 0);
      frame.close();
      last = pixels();
      differences.push(difference(last, drawn((i * 1000) / plan.fps)));
    },
    error: (e) => (failed ??= String(e)),
  });
  decoder.configure({ codec, codedWidth: width, codedHeight: height });
  for (const { ms, key, at, end } of blocks) {
    decoder.decode(
      new EncodedVideoChunk({
        type: key ? 'key' : 'delta',
        timestamp: ms * 1000,
        data: bytes.subarray(at, end),
      }),
    );
    while (decoder.decodeQueueSize > 8) await new Promise((done) => setTimeout(done, 1));
  }
  await decoder.flush();
  decoder.close();
  if (failed) throw new Error(failed);
  return {
    differences,
    change,
    last: difference(last, closing),
    lastToStill: difference(last, stillPixels),
  };
}

async function cancelMovie({ look }) {
  const { exportMovie } = await import('/src/sharing/movie/index.ts');
  const { fictionalProject } = await import('/src/sharing/movie/fixture.ts');
  window.counted();
  const controller = new AbortController();
  let at = 0;
  const onProgress = ({ done }) => {
    if (done !== 20) return;
    // As a click would: in a turn of its own, while the export is under way.
    setTimeout(() => {
      at = performance.now();
      controller.abort();
    });
  };
  const error = await exportMovie(fictionalProject(), {
    ...look,
    signal: controller.signal,
    onProgress,
  }).then(
    () => 'it finished',
    (e) => e.name,
  );
  return { error, after: performance.now() - at, use: window.counted().use };
}

async function withoutEncoder({ look }) {
  const { exportMovie } = await import('/src/sharing/movie/index.ts');
  const { fictionalProject } = await import('/src/sharing/movie/fixture.ts');
  const { VideoEncoder } = window;
  delete window.VideoEncoder;
  window.VideoEncoder = undefined;
  try {
    const { kind, reason } = await exportMovie(fictionalProject(), look);
    return { kind, reason };
  } finally {
    window.VideoEncoder = VideoEncoder;
  }
}

// --- The files, read without the writer's code ---

/** The parts of a WebM file, by the element ids of RFC 9559. */
function parseWebm(bytes) {
  const file = { unknown: [], names: [], trackTypes: [], blocks: [], cues: [], clusters: [] };
  const containers = [
    0x1a45dfa3, 0x18538067, 0x1549a966, 0x1654ae6b, 0xae, 0xe0, 0x1c53bb6b, 0xbb, 0xb7, 0x1f43b675,
  ];
  // EBML's own header, the time scale, track number and id, lacing, picture length, cue track.
  const plain = [
    0x4286, 0x42f7, 0x42f2, 0x42f3, 0x4282, 0x4287, 0x4285, 0x2ad7b1, 0xd7, 0x73c5, 0x9c, 0x23e383,
    0x22b59c, 0xf7,
  ];
  let segment = 0;
  let cluster = 0;
  let cue = 0;
  const vint = (at, keepMark) => {
    const size = Math.clz32(bytes[at]) - 23;
    let value = keepMark ? bytes[at] : bytes[at] & ((1 << (8 - size)) - 1);
    for (let i = 1; i < size; i++) value = value * 256 + bytes[at + i];
    return { value, next: at + size };
  };
  const number = (at, end) => {
    let value = 0;
    for (let i = at; i < end; i++) value = value * 256 + bytes[i];
    return value;
  };
  const walk = (from, to) => {
    let at = from;
    while (at < to) {
      const start = at;
      const tag = vint(at, true);
      const size = vint(tag.next, false);
      at = size.next + size.value;
      assert.ok(at <= to, 'an element ends inside the one around it');
      const text = () => bytes.toString('latin1', size.next, at);
      const id = tag.value;
      if (id === 0x18538067) segment = size.next;
      if (id === 0x1f43b675) file.clusters.push({ position: start - segment });
      if (containers.includes(id)) walk(size.next, at);
      else if (id === 0x4489) file.duration = bytes.readDoubleBE(size.next);
      else if (id === 0x4d80 || id === 0x5741) file.names.push(text());
      else if (id === 0x86) file.codec = text();
      else if (id === 0x83) file.trackTypes.push(number(size.next, at));
      else if (id === 0xb0) file.width = number(size.next, at);
      else if (id === 0xba) file.height = number(size.next, at);
      else if (id === 0xb3) cue = number(size.next, at);
      else if (id === 0xf1) file.cues.push({ position: number(size.next, at), ms: cue });
      else if (id === 0xe7) {
        cluster = number(size.next, at);
        file.clusters.at(-1).ms = cluster;
      } else if (id === 0xa3) {
        file.blocks.push({
          ms: cluster + bytes.readInt16BE(size.next + 1),
          key: (bytes[size.next + 3] & 0x80) !== 0,
          at: size.next + 4,
          end: at,
        });
      } else if (!plain.includes(id)) file.unknown.push(id.toString(16));
    }
  };
  walk(0, bytes.length);
  return file;
}

function pngParts(png) {
  const parts = [];
  for (let at = 8; at < png.length; at += 12 + png.readUInt32BE(at)) {
    parts.push(png.toString('latin1', at + 4, at + 8));
  }
  return parts;
}
