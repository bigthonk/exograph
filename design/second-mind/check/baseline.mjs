// What the UI on this revision takes to answer the first-time visitor's questions about
// the launch story, before either prototype exists. BASELINE.md holds the result.
//
//   node design/second-mind/check/baseline.mjs
//
// It seeds the story into a temporary root, starts `exograph ui` on it and walks one
// written-down path with a real browser. A step is one click or one key press. For each
// question it reports the first step after which the page shows the answer. This
// measures the path. Whether people understand the page is a question for people.

import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

import { removeRoot, run, startUi, tempRoot } from '../../../ui/e2e/support/exograph.ts';
import { seed } from '../fixture/capture.mjs';

const { chromium } = createRequire(new URL('../../../ui/package.json', import.meta.url))(
  '@playwright/test',
);

/**
 * What answers each question: words that must stand together in one visible list item,
 * option, article or panel section. The page as a whole does not count: the signed-in
 * person's name is always somewhere on it.
 */
const QUESTIONS = [
  ['Which day is the launch?', [[/The launch is Friday/]]],
  ['Who decided that?', [[/The launch is Friday/, /\balice\b(?!\/)/i]]],
  ['What was it before?', [[/The launch is Friday/], [/The launch is Thursday/]]],
  ['Is the reason confirmed?', [[/accessibility review/, /inferred|not confirmed/i]]],
  ['What does the source say?', [[/Nobody gave a reason in this meeting/]]],
];

/** The visible text of each block of the page: that of its own, not of blocks inside it. */
const blocks = () => {
  const kinds = 'li, [role=option], article, section, aside, pre';
  // Whether the whole word is left after what cuts it off. What a list or a panel can
  // scroll to counts; the page is not scrolled here.
  const onScreen = (text, word, parent) => {
    const range = document.createRange();
    range.setStart(text, word.index);
    range.setEnd(text, word.index + word[0].length);
    const rects = [...range.getClientRects()];
    const whole = (rect) => {
      let { left, top, right, bottom } = rect;
      // Points over the word: its ends and middle, a quarter in from above and below.
      const over = [left + 1, (left + right) / 2, right - 1].flatMap((x) =>
        [1, 2, 3].map((n) => [x, top + ((bottom - top) * n) / 4]),
      );
      for (let el = parent; el && el !== document.body; el = el.parentElement) {
        const style = getComputedStyle(el);
        // A shape is the browser's to work out: is the text there to be pointed at?
        const shaped = style.clipPath !== 'none' || style.clip !== 'auto';
        if (shaped && !over.every((at) => document.elementsFromPoint(...at).includes(parent)))
          return false;
        const box = el.getBoundingClientRect();
        if (/auto|scroll/.test(style.overflow)) ({ left, top, right, bottom } = box);
        else if (style.overflow !== 'visible') {
          // A pixel for rounding; and a line's box is taller than its letters.
          const slack = (bottom - top) / 4;
          if (left < box.left - 1 || right > box.right + 1) return false;
          if (top < box.top - slack || bottom > box.bottom + slack) return false;
        }
        if (right - left <= 1 || bottom - top <= 1) return false;
      }
      return true;
    };
    return rects.length > 0 && rects.every(whole);
  };
  const texts = new Map();
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    const parent = walk.currentNode.parentElement;
    const block = parent?.closest(kinds);
    if (!block || !parent.checkVisibility({ opacityProperty: true, visibilityProperty: true }))
      continue;
    const text = walk.currentNode;
    const words = [...text.data.matchAll(/\S+/g)].filter((word) => onScreen(text, word, parent));
    texts.set(block, [texts.get(block) ?? '', ...words.map(([word]) => word)].join(' '));
  }
  return [...texts.values()].map((text) => text.replace(/\s+/g, ' '));
};

/** What `blocks` must read, and must not, before it is trusted with the product. */
async function checkBlocks(browser) {
  const page = await browser.newPage();
  const hidden = [
    'visibility:hidden',
    'opacity:0',
    'display:none',
    'position:absolute;clip-path:inset(50%)',
    'position:absolute;clip:rect(0,0,0,0)',
    'position:absolute;width:1px;height:1px;overflow:hidden',
  ];
  const seen = [
    '<span style="clip-path:inset(0)">Alice</span>',
    '<div style="height:20px;overflow:auto"><p style="height:90px">-</p>Alice</div>',
  ];
  const item = (inside) => `<li>Friday ${inside}</li>`;
  await page.setContent(
    `<section>Friday, Alice<ul><li>Friday</li></ul></section>` +
      hidden.map((css) => item(`<span style="${css}">Alice</span>`)).join('') +
      item(
        '<div style="height:20px;overflow:hidden"><div style="transform:translateY(40px)">Alice</div></div>',
      ) +
      '<li style="white-space:pre;line-height:20px;height:20px;overflow:hidden">Friday\nAlice</li>' +
      item('<span style="display:inline-block;clip-path:inset(0 40% 0 0)">Alice</span>') +
      '<li style="font:16px monospace;width:10ch;white-space:nowrap;overflow:hidden">Friday Alice</li>' +
      seen.map(item).join(''),
  );
  const read = (await page.evaluate(blocks)).map((text) => text.trim()).filter(Boolean);
  assert.deepEqual(
    read.map((text) => /Alice/.test(text)),
    [true, false, ...hidden.map(() => false), false, false, false, false, ...seen.map(() => true)],
  );
  await page.close();
}

const root = tempRoot('second-mind-baseline');
let server;
let browser;
try {
  await seed(root);
  server = await startUi(root, 'person:alice');
  browser = await chromium.launch();
  await checkBlocks(browser);
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  // The reads a step starts, but not the stream of live events, which never ends.
  const reads = new Set();
  page.on('request', (r) => /\/api\/(?!events)/.test(r.url()) && reads.add(r));
  for (const end of ['requestfinished', 'requestfailed']) page.on(end, (r) => reads.delete(r));
  await page.goto(server.link('/'));
  await page.getByRole('tree').waitFor();

  const answered = new Map();
  let steps = 0;
  const look = async () => {
    // Settled: no read is waiting and the text has stopped changing.
    let last = '';
    for (let same = 0; same < 6;) {
      const text = await page.evaluate(() => document.body.innerText);
      same = text === last && reads.size === 0 ? same + 1 : 0;
      last = text;
      await page.waitForTimeout(100);
    }
    const read = await page.evaluate(blocks);
    for (const [question, needs] of QUESTIONS) {
      const shown = needs.every((words) => read.some((t) => words.every((w) => w.test(t))));
      if (!answered.has(question) && shown) answered.set(question, steps);
    }
  };
  const path = [];
  const click = async (what, locator) => {
    await locator.click();
    steps += 1;
    path.push(what);
    await look();
  };
  await look();

  const row = (name) => page.getByRole('treeitem', { name }).first();
  await click('the vault', row(/^person\/alice/));
  if (!(await row(/^projects/).isVisible()))
    await click('the vault again, to open it', row(/^person\/alice/));
  await click('the folder projects', row(/^projects/));
  if (!(await row(/^Launch,/).isVisible()))
    await click('the folder again, to open it', row(/^projects/));
  await click('the note Launch', row(/^Launch,/));
  await click('the line Friday', page.getByRole('option', { name: /launch is Friday/ }));
  const main = page.getByRole('main');
  await click('Open in Inspector', main.getByRole('button', { name: /Open in Inspector/ }));
  const friday = page.getByRole('option', { name: /launch is Friday/ });
  if ((await friday.getAttribute('aria-selected')) !== 'true')
    await click('the line Friday', friday);
  const source = main.getByRole('link', { name: /Release check/ }).first();
  if (await source.count()) await click('the source Release check', source);

  console.log(`${run(['--version']).trim()}, ${browser.version()}, 1440 by 900`);
  console.log(`Path: ${path.map((p, i) => `${i + 1}. ${p}`).join('; ')}.`);
  for (const [question] of QUESTIONS) {
    console.log(`${question}\t${answered.has(question) ? answered.get(question) : 'not shown'}`);
  }
  console.log(`Address at the end: ${new URL(page.url()).pathname}${new URL(page.url()).search}`);
  if (process.argv[2]) await page.screenshot({ path: process.argv[2] });
} finally {
  await browser?.close();
  await server?.stop();
  removeRoot(root);
}
