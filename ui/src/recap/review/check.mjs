// The private recap and its export in a real browser, with the real renderers: `npm test`
// runs it through browser.test.mjs, and it runs by itself with
//
//   node src/recap/review/check.mjs                  about half a minute
//   node src/recap/review/check.mjs --keep <folder>  and keeps the files and screenshots
//
// It builds the demo as the app is built and serves it on 127.0.0.1 under the content
// security policy of the app's pages, read from the server's source. The invented memory is
// a hostile one: markup, addresses and planted names in every title and path. Each file is
// saved through the browser's own download and searched, with its metadata, for all of
// them. It ends with 1 when something is wrong, and with 3 when the browser is missing.

import assert from 'node:assert/strict';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { dirname, extname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import AxeBuilder from '@axe-core/playwright';
import { chromium } from '@playwright/test';
import { build } from 'vite';

const ui = resolve(dirname(fileURLToPath(import.meta.url)), '../../..');
const keepAt = process.argv.indexOf('--keep');
const keep = keepAt < 0 ? null : resolve(process.argv[keepAt + 1]);
const PLANTED =
  /canary|harbor|alice|leviathan|scout|juno|courier|refund|swift|onload|https?:\/\/(?!www\.w3\.org\/2000\/svg)|\.md|20\d\d-\d\d|#\^|sha256/i;
const PLANTED_LONG = /canary|harbor|alice|leviathan|scout|courier|refund|swift|onload|https?:/i;

let browser;
try {
  browser = await chromium.launch();
} catch (error) {
  if (!String(error).includes("Executable doesn't exist")) throw error;
  console.error('No browser here: npx playwright install chromium-headless-shell');
  process.exit(3);
}

// The policy as the server sends it: a file the app could not show must fail here too.
const rust = readFileSync(join(ui, '../rattle/rust/crates/exo_cli/src/api/assets.rs'), 'utf8');
const policy = /CONTENT_SECURITY_POLICY: &str = "([^;]+(?:;[^"]+)*)";/
  .exec(rust)?.[1]
  .replace(/\\\n\s*/g, '');
assert.match(policy ?? '', /^default-src 'self'; .*img-src 'self'/);

const page = 'src/recap/review/demo/index.html';
const { output } = await build({
  root: ui,
  configFile: join(ui, 'vite.config.ts'),
  logLevel: 'error',
  build: { write: false, rollupOptions: { input: join(ui, page) } },
});
const files = new Map(
  output.map((f) => [`/${f.fileName}`, f.type === 'chunk' ? f.code : f.source]),
);
const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css' };
const server = createServer((request, response) => {
  const body = files.get(request.url);
  response.writeHead(body === undefined ? 404 : 200, {
    'content-type': TYPES[extname(request.url)] ?? 'application/octet-stream',
    'content-security-policy': policy,
  });
  response.end(body);
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const origin = `http://127.0.0.1:${server.address().port}`;

const APPROVE = 'Approve these notes and make the preview';
const saved = {};
const took = [];

/** One person at one page. Whatever leaves the page, or breaks in it, is held against it. */
async function visit(name, options, steps) {
  const started = performance.now();
  const context = await browser.newContext({ viewport: { width: 1000, height: 900 }, ...options });
  const tab = await context.newPage();
  const wrong = [];
  tab.on('pageerror', (e) => wrong.push(`error ${e}`));
  tab.on('console', (m) => wrong.push(`console ${m.text()}`));
  tab.on('download', () => (tab.downloads = (tab.downloads ?? 0) + 1));
  await tab.addInitScript(count);
  await tab.goto(`${origin}/${page}`);
  await tab.getByRole('button', { name: /Make a public picture/ }).waitFor();
  tab.on('request', (r) => {
    if (!r.url().startsWith('blob:')) wrong.push(`request ${r.method()} ${r.url()}`);
  });
  await steps(tab);
  assert.deepEqual(wrong, [], name);
  await context.close();
  took.push(`${name} ${((performance.now() - started) / 1000).toFixed(1)} s`);
}

/** Runs in the page: counts what an export holds, in front of the browser's own classes. */
function count() {
  const canvases = [];
  const make = Document.prototype.createElement;
  Document.prototype.createElement = function (name, ...rest) {
    const made = make.call(this, name, ...rest);
    if (name === 'canvas') canvases.push(made);
    return made;
  };
  const held = { urls: 0, encoders: 0, bitmaps: 0 };
  const { createObjectURL, revokeObjectURL } = URL;
  URL.createObjectURL = (blob) => ((held.urls += 1), createObjectURL.call(URL, blob));
  URL.revokeObjectURL = (url) => ((held.urls -= 1), revokeObjectURL.call(URL, url));
  const bitmap = window.createImageBitmap;
  window.createImageBitmap = async (...args) => {
    const image = await bitmap(...args);
    held.bitmaps += 1;
    const close = image.close.bind(image);
    image.close = () => ((held.bitmaps -= 1), close());
    return image;
  };
  const Encoder = window.VideoEncoder;
  if (Encoder) {
    window.VideoEncoder = class extends Encoder {
      constructor(...args) {
        super(...args);
        held.encoders += 1;
      }
      close() {
        held.encoders -= 1;
        super.close();
      }
    };
  }
  window.held = () => ({
    ...held,
    canvases: canvases.filter((c) => c.width * c.height > 0).length,
  });
}
const NOTHING = { urls: 0, encoders: 0, bitmaps: 0, canvases: 0 };

const open = async (tab) => {
  await tab.getByRole('button', { name: /Make a public picture/ }).click();
  await tab.getByRole('checkbox', { name: /team\/harbor/ }).check();
};
const make = async (tab) => {
  await tab.getByRole('button', { name: APPROVE }).click();
  await tab.getByRole('heading', { name: 'This is all that others will see' }).waitFor();
};
const save = async (tab) => {
  const download = tab.waitForEvent('download');
  await tab.getByRole('button', { name: 'Save to this device' }).click();
  const file = await download;
  const bytes = readFileSync(await file.path());
  saved[file.suggestedFilename()] = bytes;
  return bytes;
};
const shot = async (tab, name) => {
  if (!keep) return;
  mkdirSync(keep, { recursive: true });
  await tab.screenshot({ path: join(keep, `${name}.png`), fullPage: true });
};
/** The file as the page shows it: its drawing, its words and its name. */
const shown = (tab) => tab.locator('section[aria-labelledby$="-preview"]');

function pngParts(png) {
  assert.equal(png.toString('latin1', 1, 4), 'PNG');
  const parts = [];
  for (let at = 8; at < png.length; at += 12 + png.readUInt32BE(at)) {
    parts.push(png.toString('latin1', at + 4, at + 8));
  }
  return parts;
}
const PIXELS = ['IHDR', 'PLTE', 'tRNS', 'sRGB', 'gAMA', 'cHRM', 'IDAT', 'IEND'];
const plain = (png) =>
  assert.deepEqual(
    pngParts(png).filter((p) => !PIXELS.includes(p)),
    [],
  );
const size = (png) => [png.readUInt32BE(16), png.readUInt32BE(20)];

try {
  await Promise.all([
    visit('pictures', {}, async (tab) => {
      await shot(tab, 'recap');
      await open(tab);
      await shot(tab, 'choose');
      for (const [kind, name, width] of [
        ['One picture', 'graph-portrait', 2400],
        ['Before and after', 'graph-before-after', 4800],
      ]) {
        await tab.getByRole('radio', { name: kind }).check();
        await tab.getByRole('radio', { name: /^PNG/ }).check();
        await make(tab);
        // The canvas on the page holds the file's own pixels, scaled down.
        const same = await tab.evaluate(sameAsFile, (await save(tab)).toString('base64'));
        assert.ok(same < 1, `${name}: the preview differs from the file by ${same} of 255`);
        assert.deepEqual(size(saved[`${name}.png`]), [width, 3000]);
        plain(saved[`${name}.png`]);
        assert.doesNotMatch(await shown(tab).innerHTML(), PLANTED);
        await shot(tab, name);
        await tab.getByRole('button', { name: 'Discard the preview' }).click();

        await tab.getByRole('radio', { name: /^SVG/ }).check();
        await make(tab);
        const svg = (await save(tab)).toString('utf8');
        const drawn = await shown(tab).locator('svg').innerHTML();
        assert.equal(
          drawn,
          svg.replace(/^<svg[^>]*>|<\/svg>$/g, '').replace(/<(\w+)([^>]*)\/>/g, '<$1$2></$1>'),
        );
        assert.doesNotMatch(
          svg,
          /<(?!\/?(?:svg|g|rect|path|circle|text)\b)|\son\w+=|href|style|data-|<!--/i,
        );
        await tab.getByRole('button', { name: 'Discard the preview' }).click();
      }
      const audit = await new AxeBuilder({ page: tab }).analyze();
      assert.deepEqual(
        audit.violations.map((v) => v.id),
        [],
      );
    }),

    visit('movie', {}, async (tab) => {
      await open(tab);
      await tab.getByRole('radio', { name: 'Short silent movie' }).check();
      // Cancelled half-way: the encoder and every canvas are let go.
      await tab.getByRole('button', { name: APPROVE }).click();
      await tab.getByRole('progressbar').waitFor();
      await tab.getByRole('button', { name: 'Cancel' }).click();
      await tab.getByText('Cancelled. Nothing was kept.').first().waitFor();
      await tab.waitForFunction(() => window.held().encoders === 0);
      await tab.waitForFunction(() => window.held().canvases === 0);
      assert.deepEqual(await tab.evaluate(() => window.held()), NOTHING);
      assert.equal(tab.downloads, undefined);

      await make(tab);
      const slider = tab.getByRole('slider');
      await slider.focus();
      const look = () => tab.evaluate(() => document.querySelector('canvas').toDataURL());
      const preview = [];
      for (const [part, key] of [
        [0, 'Home'],
        [0.5, null],
        [1, 'End'],
      ]) {
        if (key) await tab.keyboard.press(key);
        else await slider.fill('50');
        assert.match(
          await slider.getAttribute('aria-valuetext'),
          new RegExp(`^${12 * part} of 12`),
        );
        preview.push({ part, picture: await look() });
      }
      const webm = await save(tab);
      assert.equal(webm.toString('hex', 0, 4), '1a45dfa3');
      // The movie that was saved, played in a page without the app's policy: at each of the
      // three moments it shows the picture of the preview, and not that of another one.
      const cinema = await tab.context().newPage();
      const apart = await cinema.evaluate(playAgainst, {
        base64: webm.toString('base64'),
        preview,
      });
      await cinema.close();
      if (keep) console.log('movie against preview', JSON.stringify(apart));
      apart.forEach((row, i) => {
        assert.ok(row[i] < 0.2, `the movie differs from its preview by ${row[i]} of 255`);
        row.forEach((far, j) => assert.ok(i === j || far > 2 * row[i], 'the movie stands still'));
      });
      await shot(tab, 'movie');
      assert.doesNotMatch(await shown(tab).innerHTML(), PLANTED);
      await tab.getByRole('button', { name: 'Back to the recap' }).click();
      await tab.getByRole('heading', { name: 'Weekly recap' }).waitFor();
      await tab.waitForFunction(() => window.held().canvases === 0);
      // The file is held for the browser's download for ten seconds, and then let go.
      await tab.waitForFunction(() => window.held().urls === 0, null, { timeout: 15_000 });
      assert.deepEqual(await tab.evaluate(() => window.held()), NOTHING);
    }),

    visit('no encoder', {}, async (tab) => {
      await tab.evaluate(() => {
        window.VideoEncoder = undefined;
      });
      await open(tab);
      await tab.getByRole('radio', { name: 'Short silent movie' }).check();
      await make(tab);
      await tab.getByText('This browser cannot make a video').waitFor();
      const png = await save(tab);
      assert.doesNotMatch(await shown(tab).innerText(), /10–49/, 'words for an end not shown');
      const same = await tab.evaluate(sameAsFile, png.toString('base64'));
      assert.ok(same < 1, `the closing picture differs from its preview by ${same} of 255`);
      assert.deepEqual(size(png), [1280, 720]);
      plain(png);
    }),

    visit('revoked', {}, async (tab) => {
      await open(tab);
      await make(tab);
      await tab.getByRole('button', { name: 'Take away team/harbor' }).click();
      await tab.getByRole('button', { name: 'Save to this device' }).click();
      await tab
        .getByText(/access changed, so nothing was kept/)
        .first()
        .waitFor();
      assert.equal(await tab.getByRole('checkbox', { name: /team\/harbor/ }).count(), 0);
      assert.equal(await tab.getByRole('button', { name: APPROVE }).isDisabled(), true);
      assert.deepEqual(await tab.evaluate(() => window.held()), NOTHING);
      assert.equal(tab.downloads, undefined, 'nothing was saved after the access ended');
      await shot(tab, 'revoked');
      // The page has not heard yet, but its own export has: the recap goes by that.
      const recap = tab.getByRole('region', { name: 'Private recap' });
      const holdsNothing = async () => {
        await recap.getByRole('heading', { name: 'Weekly recap' }).waitFor();
        assert.doesNotMatch(await recap.innerText(), /swift|courier|refund|harbor/i);
      };
      await tab.getByRole('button', { name: 'Back to the recap' }).click();
      await recap.getByText(/Your access changed/).waitFor();
      await holdsNothing();
      await tab.getByRole('button', { name: /Make a public picture/ }).click();
      // The page hears of it: the panel starts again, and the recap without the vault.
      await tab.getByRole('button', { name: 'Refresh the session' }).click();
      await holdsNothing();
    }),

    visit(
      'keyboard',
      { reducedMotion: 'reduce', viewport: { width: 360, height: 740 } },
      async (tab) => {
        const focused = () =>
          tab.evaluate(() => document.activeElement?.textContent || document.activeElement?.value);
        const tabTo = async (name) => {
          for (let i = 0; i < 40; i++) {
            await tab.keyboard.press('Tab');
            if ((await focused())?.startsWith(name)) return;
          }
          assert.fail(`Tab never reached ${name}`);
        };
        await tabTo('Make a public picture');
        await tab.keyboard.press('Enter');
        await tab.getByRole('checkbox', { name: /team\/harbor/ }).waitFor();
        assert.equal(await focused(), 'Make a public picture');
        await tabTo('single');
        await tab.keyboard.press('ArrowRight');
        await tab.keyboard.press('ArrowRight');
        // The app's reduced motion is where the movie starts from.
        assert.equal(await tab.getByRole('checkbox', { name: /only fades/ }).isChecked(), true);
        await tab.getByRole('checkbox', { name: /only fades/ }).focus();
        await tab.keyboard.press('Tab');
        await tab.keyboard.press('Tab');
        await tab.keyboard.press('Space');
        assert.equal(await tab.getByRole('checkbox', { name: /team\/harbor/ }).isChecked(), true);
        await tabTo('Approve');
        await tab.keyboard.press('Enter');
        await tab.getByRole('button', { name: 'Cancel' }).waitFor();
        assert.equal(await focused(), 'Cancel');
        await tab.getByRole('heading', { name: 'This is all that others will see' }).waitFor();
        assert.equal(await focused(), 'This is all that others will see');
        const wide = await tab.evaluate(() => document.documentElement.scrollWidth);
        assert.ok(wide <= 360, `the page is ${wide} pixels wide on a phone`);
        await shot(tab, 'phone');
        await tabTo('Save to this device');
        const download = tab.waitForEvent('download');
        await tab.keyboard.press('Enter');
        assert.equal((await download).suggestedFilename(), 'graph-timelapse.webm');
        const audit = await new AxeBuilder({ page: tab }).analyze();
        assert.deepEqual(
          audit.violations.map((v) => v.id),
          [],
        );
      },
    ),
  ]);

  assert.deepEqual(Object.keys(saved).sort(), [
    'graph-before-after.png',
    'graph-before-after.svg',
    'graph-portrait.png',
    'graph-portrait.svg',
    'graph-timelapse.png',
    'graph-timelapse.webm',
  ]);
  for (const [name, bytes] of Object.entries(saved)) {
    if (keep) writeFileSync(join(keep, name), bytes);
    // Compressed pictures hold any two or three letters by chance: long names only there.
    const planted = name.endsWith('.svg') ? PLANTED : PLANTED_LONG;
    for (const text of [bytes.toString('latin1'), bytes.toString('utf16le')]) {
      assert.equal(planted.exec(text)?.[0], undefined, `${name} holds a planted name`);
    }
  }
  // All that the movie says before its first picture.
  const webm = saved['graph-timelapse.webm'];
  const head = webm.toString('latin1', 0, webm.indexOf('1f43b675', 'hex'));
  const said = head.match(/[\x20-\x7e]{4,}/g) ?? [];
  assert.deepEqual(
    said.filter((text) => !/^(?:webm|Exograph|V_VP9).{0,2}$/.test(text)),
    [],
  );
  console.log(
    `${Object.keys(saved).length} files without a planted name in Chromium ${browser.version()}: ` +
      took.join(', '),
  );
} finally {
  await browser.close();
  server.close();
}

/** Runs in the page: the mean difference of a channel between the preview and the file. */
async function sameAsFile(base64) {
  const canvas = document.querySelector('canvas');
  const { width, height } = canvas;
  const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
  const image = await createImageBitmap(new Blob([bytes]), {
    resizeWidth: width,
    resizeQuality: 'high',
  });
  const own = new OffscreenCanvas(width, height).getContext('2d');
  own.drawImage(image, 0, 0);
  image.close();
  const a = canvas.getContext('2d').getImageData(0, 0, width, height).data;
  const b = own.getImageData(0, 0, width, height).data;
  let sum = 0;
  let ink = 0;
  for (let i = 0; i < a.length; i++) {
    sum += Math.abs(a[i] - b[i]);
    if (Math.abs(a[i] - a[i % 4]) > 100) ink += 1;
  }
  return ink > 500 ? sum / a.length : Infinity;
}

/**
 * Runs in a page: the mean difference of a channel between the movie at each moment (rows)
 * and the preview's picture of every moment (columns).
 */
async function playAgainst({ base64, preview }) {
  const video = document.createElement('video');
  const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
  video.src = URL.createObjectURL(new Blob([bytes], { type: 'video/webm' }));
  video.muted = true;
  await new Promise((done, fail) => {
    video.onloadeddata = done;
    video.onerror = () => fail(new Error(`no movie: ${video.error?.message}`));
  });
  const [width, height] = [video.videoWidth, video.videoHeight];
  const pixels = (image) => {
    const ctx = new OffscreenCanvas(width, height).getContext('2d');
    ctx.drawImage(image, 0, 0, width, height);
    return ctx.getImageData(0, 0, width, height).data;
  };
  const pictures = [];
  for (const { picture } of preview) {
    const image = new Image();
    image.src = picture;
    await image.decode();
    pictures.push(pixels(image));
  }
  const rows = [];
  for (const { part } of preview) {
    // Just inside the last frame, not after it.
    const at = Math.min(12 * part + 0.01, 11.98);
    // A seek can be over before its picture is there: wait for the picture of that time.
    await new Promise((done) => {
      const look = (_now, { mediaTime }) => {
        if (Math.abs(mediaTime - at) < 0.1) done();
        else video.requestVideoFrameCallback(look);
      };
      video.requestVideoFrameCallback(look);
      video.currentTime = at;
    });
    const frame = pixels(video);
    rows.push(
      pictures.map((picture) => {
        let sum = 0;
        for (let i = 0; i < frame.length; i++) sum += Math.abs(frame[i] - picture[i]);
        return sum / frame.length;
      }),
    );
  }
  return rows;
}
