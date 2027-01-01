// Render the homepage at rest with the public graph at a fixed replay position. Run from the repo root.
import { createRequire } from 'node:module';
import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync } from 'node:fs';
const { chromium } = createRequire(new URL('../../../ui/package.json', import.meta.url))(
  '@playwright/test',
);
const browser = await chromium.launch();
try {
  const page = await browser.newPage({
    viewport: { width: 1200, height: 630 },
    offline: true,
    reducedMotion: 'reduce',
  });
  await page.goto(new URL('../../index.html', import.meta.url).href);
  await page.evaluate(async () => {
    const position = (selector, styles) =>
      Object.assign(document.querySelector(selector).style, styles);
    const range = document.querySelector('#slider');
    range.value = '620';
    range.dispatchEvent(new Event('input'));
    const strap = document.querySelector('.intro p');
    strap.textContent = 'Open-source shared memory for people and AI agents.';
    document.body.replaceChildren(
      document.querySelector('.name'),
      document.querySelector('#promise'),
      strap,
      document.querySelector('#sky'),
    );
    position('body', { background: '#08090a', color: '#fafafa', margin: '0', overflow: 'hidden' });
    position('.name', {
      position: 'absolute',
      top: '68px',
      left: '70px',
      display: 'flex',
      alignItems: 'center',
      gap: '14px',
      font: 'bold 36px Arial',
      letterSpacing: '-1.6px',
      color: 'white',
      textDecoration: 'none',
    });
    position('.name img', { width: '44px', height: '44px', filter: 'invert(1)' });
    position('#promise', {
      position: 'absolute',
      top: '195px',
      left: '67px',
      font: 'bold 86px/1.08 Arial',
      letterSpacing: '-5.3px',
      margin: '0',
      whiteSpace: 'nowrap',
      zIndex: '1',
    });
    position('em', {
      color: '#fafafa',
      font: 'italic 108px/1 Georgia, serif',
      letterSpacing: '-6px',
    });
    position('p', {
      position: 'absolute',
      top: '469px',
      left: '72px',
      font: '30px/1.28 Arial',
      letterSpacing: '-.7px',
      width: '445px',
      color: '#c3c7cd',
      margin: '0',
    });
    position('#sky', {
      position: 'absolute',
      top: '26px',
      left: '491px',
      width: '650px',
      height: '578px',
      maskImage: 'none',
      filter: 'grayscale(1)',
    });
    await document.fonts.ready;
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    const canvas = document.querySelector('#sky');
    if (!canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data.some(Boolean))
      throw Error('Empty graph');
  });
  const png = await page.screenshot();
  const id = createHash('sha256').update(png).digest('hex').slice(0, 10);
  console.log(id, png.length);
  if (png.length > 300000) throw Error('Card exceeds 300 kB');
  writeFileSync('site/social/card.png', png);
  writeFileSync(`site/social/card-${id}.png`, png);
  for (const route of [
    '',
    'agents/',
    'atlas/',
    'demo/',
    'engineering/',
    'experience/',
    'mission/',
    'scenarios/',
    'start/',
  ]) {
    const file = `site/${route}index.html`;
    const html = readFileSync(file, 'utf8');
    writeFileSync(
      file,
      html.replaceAll(
        /https:\/\/exograph\.ai\/social\/card-[a-f0-9]+\.png/g,
        `https://exograph.ai/social/card-${id}.png`,
      ),
    );
  }
} finally {
  await browser.close();
}
