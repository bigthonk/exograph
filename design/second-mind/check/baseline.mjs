// What the UI on this revision takes to answer the first-time visitor's questions about
// the launch story, before either prototype exists. BASELINE.md holds the result.
//
//   node design/second-mind/check/baseline.mjs
//
// It seeds the story into a temporary root, starts `exograph ui` on it and walks one
// written-down path with a real browser. A step is one click or one key press. For each
// question it reports the first step after which the page's visible text answers it. This
// measures the path. Whether people understand the page is a question for people.

import { createRequire } from 'node:module';

import { removeRoot, run, startUi, tempRoot } from '../../../ui/e2e/support/exograph.ts';
import { seed } from '../fixture/capture.mjs';

const { chromium } = createRequire(new URL('../../../ui/package.json', import.meta.url))(
  '@playwright/test',
);

/** What the page must show, in its visible text, to answer each question. */
const QUESTIONS = [
  ['Which day is the launch?', (t) => t.includes('The launch is Friday')],
  [
    'Who decided that?',
    (t) => t.includes('The launch is Friday') && /\balice\b/i.test(t.replace(/person\/alice/g, '')),
  ],
  [
    'What was it before?',
    (t) => t.includes('The launch is Friday') && t.includes('The launch is Thursday'),
  ],
  ['Is the reason confirmed?', (t) => t.includes('accessibility review') && /inferred/i.test(t)],
  ['What does the source say?', (t) => t.includes('Nobody gave a reason in this meeting')],
];

const root = tempRoot('second-mind-baseline');
let server;
let browser;
try {
  await seed(root);
  server = await startUi(root, 'person:alice');
  browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  await page.goto(server.link('/'));
  await page.getByRole('tree').waitFor();

  const answered = new Map();
  let steps = 0;
  const look = async () => {
    await page.waitForTimeout(700); // the answers of the reads a step starts
    const text = await page.evaluate(() => document.body.innerText);
    for (const [question, shows] of QUESTIONS) {
      if (!answered.has(question) && shows(text)) answered.set(question, steps);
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
