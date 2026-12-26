// Scratch, never merged. What this machine's Chromium costs with no Exograph in it: a page with one
// field and one canvas, timed as ui/e2e/budgets.e2e.ts and the atlas time theirs.
//   node control.mjs <folder with node_modules/@playwright/test>
import { createRequire } from 'node:module';
import { cpus } from 'node:os';
import { resolve } from 'node:path';
const { chromium } = createRequire(resolve(process.argv[2], 'package.json'))('@playwright/test');
const browser = await chromium.launch();
const page = await (await browser.newContext({ viewport: { width: 1440, height: 900 } })).newPage();
await page.setContent('<body style="margin:0"><input id=i autofocus><canvas id=c width=1100 height=800></canvas>');
const q = (v, p) => { const s = [...v].sort((a, b) => a - b); return s[Math.min(s.length - 1, Math.floor(p * s.length))].toFixed(1); };
const said = (what, v) => console.log(`control, ${what}: median ${q(v, 0.5)}, p95 ${q(v, 0.95)}, max ${q(v, 1)} ms (${v.length})`);
console.log(`control: ${cpus().length} cores, ${cpus()[0]?.model}`);
said('time between frames, idle', await page.evaluate(() => new Promise((done) => {
  const at = []; const f = (t) => { at.push(t); if (at.length < 121) requestAnimationFrame(f); else done(at.slice(1).map((x, i) => x - at[i])); };
  requestAnimationFrame(f);
})));
await page.evaluate(() => {
  window.ms = [];
  addEventListener('keydown', (e) => { const from = e.timeStamp; requestAnimationFrame(() => setTimeout(() => ms.push(performance.now() - from), 0)); }, true);
});
await page.focus('#i');
for (let i = 0; i < 40; i++) { await page.keyboard.press('a'); await page.waitForFunction((n) => ms.length > n, i); await page.waitForTimeout(30); }
said('key to after the next paint, one plain field', await page.evaluate(() => ms));
// 1,200 dots, 1,800 lines and 200 labels a frame, for 120 frames: the calls alone, and the time between frames.
const drawn = await page.evaluate(() => new Promise((done) => {
  const g = document.getElementById('c').getContext('2d'); const cost = []; const at = [];
  const f = (t) => {
    at.push(t); const from = performance.now(); g.clearRect(0, 0, 1100, 800);
    const p = (i) => [(i * 7919 + at.length * 3) % 1100, (i * 104729 + at.length) % 800];
    g.beginPath(); for (let i = 0; i < 1800; i++) { g.moveTo(...p(i)); g.lineTo(...p(i + 37)); } g.stroke();
    for (let i = 0; i < 1200; i++) { g.beginPath(); g.arc(...p(i), 4, 0, 7); g.fill(); }
    for (let i = 0; i < 200; i++) g.fillText('Platform note', ...p(i));
    cost.push(performance.now() - from);
    if (at.length < 121) requestAnimationFrame(f); else done({ cost, gaps: at.slice(1).map((x, i) => x - at[i]) });
  };
  requestAnimationFrame(f);
}));
said('drawing a plain canvas of 1,200 dots', drawn.cost);
said('time between those frames', drawn.gaps);
await browser.close();
