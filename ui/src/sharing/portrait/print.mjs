// Run from ui/. Exercise the browser encoders offline, with no app or server.
import assert from 'node:assert/strict';
import { mkdir, writeFile } from 'node:fs/promises';
import { chromium } from '@playwright/test';
import { build } from 'vite';

const [bundle] = await build({
  configFile: false,
  build: {
    write: false,
    lib: { entry: 'src/sharing/portrait/examples.ts', name: 'prints', formats: ['iife'] },
  },
});
const dir = '../target/portraits';
await mkdir(dir, { recursive: true });
const browser = await chromium.launch();
try {
  const page = await browser.newPage({ offline: true, reducedMotion: 'reduce' });
  await page.addScriptTag({ content: bundle.output[0].code });
  for (const [name, width, paper] of [
    ['snapshot', 2400, 250],
    ['pair', 4800, 24],
  ]) {
    const { svg, summary, bytes, pixel } = await page.evaluate(async (name) => {
      const portrait = window.prints[name];
      const canvas = document.createElement('canvas');
      portrait.paint(canvas);
      if (
        canvas.getAttribute('role') !== 'img' ||
        canvas.getAttribute('aria-label') !== portrait.summary
      )
        throw Error('Missing accessible preview');
      const blob = await portrait.png();
      const image = await createImageBitmap(blob);
      const ctx = canvas.getContext('2d');
      if (image.width !== canvas.width || image.height !== canvas.height)
        throw Error('Size mismatch');
      ctx.resetTransform();
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(image, 0, 0);
      image.close();
      const pixel = Array.from(ctx.getImageData(0, 0, 1, 1).data);
      for (let x = 0; x < canvas.width; x += 2400) {
        const corner = ctx.getImageData(x, 0, 1, 1).data;
        if (corner[3] !== 255 || corner[0] !== pixel[0])
          throw Error('Inconsistent plate background');
      }
      // Check every dot, including the offset of the right-hand plate.
      const svg = new DOMParser().parseFromString(portrait.svg, 'image/svg+xml');
      const dots = svg.querySelectorAll('circle');
      if (!dots.length) throw Error('Empty example');
      for (const dot of dots) {
        const transform = dot.parentElement.transform.baseVal.getItem(0).matrix;
        const x = (transform.e + dot.cx.baseVal.value) * 3;
        const y = dot.cy.baseVal.value * 3;
        const ink = ctx.getImageData(x, y, 1, 1).data[0];
        if (Math.abs(ink - pixel[0]) < 150) throw Error('PNG and SVG positions differ');
      }
      return {
        svg: portrait.svg,
        summary: portrait.summary,
        bytes: new Uint8Array(await blob.arrayBuffer()).toBase64(),
        pixel,
      };
    }, name);
    assert.deepEqual(pixel, [paper, paper, paper, 255]);
    const png = Buffer.from(bytes, 'base64');
    assert.equal(png.subarray(0, 8).toString('hex'), '89504e470d0a1a0a');
    assert.equal(png.readUInt32BE(16), width);
    assert.equal(png.readUInt32BE(20), 3000);
    for (let i = 8; i < png.length; i += png.readUInt32BE(i) + 12) {
      const chunk = png.toString('ascii', i + 4, i + 8);
      assert.ok(['IHDR', 'IDAT', 'IEND', 'sRGB', 'pHYs', 'gAMA', 'cHRM'].includes(chunk), chunk);
    }
    await writeFile(`${dir}/${name}.svg`, svg);
    await writeFile(`${dir}/${name}.png`, png);
    await writeFile(`${dir}/${name}.txt`, summary + '\n');
    console.log(name, width, 3000, summary);
  }
} finally {
  await browser.close();
}
