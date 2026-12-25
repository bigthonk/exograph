// What Chromium shows of the upgraded memory: the note with its correction and its link, a
// search, and the map. `run.py --browser <directory>` runs it, with the UI's sign-in link in
// UI_LINK. It needs `npm ci` in ui/ and Playwright's chromium-headless-shell.
import { createRequire } from 'node:module';
import { join } from 'node:path';

const { chromium } = createRequire(new URL('../../ui/package.json', import.meta.url))('@playwright/test');
const [origin, token] = process.env.UI_LINK.split('/#');
const pictures = process.argv[2];
const problems = [];

function need(ok, what) {
  if (!ok) throw new Error(what);
}

const browser = await chromium.launch();
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 860 } });
  page.on('pageerror', (e) => problems.push(e.message));
  page.on('console', (m) => m.type() === 'error' && problems.push(m.text()));

  await page.goto(`${origin}/inspect?vault=person%2Falice&note=projects%2Fferry.md#${token}`);
  const list = page.getByRole('listbox').first();
  await list.getByText('The ferry sails at ten, not at nine').first().waitFor();
  const options = await list.getByRole('option').allInnerTexts();
  const row = (text) => options.filter((o) => o.includes(text));
  const [nine, hour, ten] = ['The ferry sails at nine', 'The timetable has the hour', 'The ferry sails at ten'].map(row);
  need(nine.length === 1 && hour.length === 1 && ten.length === 1, `each line once: ${JSON.stringify(options)}`);
  need(/superseded/i.test(nine[0]) && !/superseded/i.test(ten[0]), `only the old line is marked: ${nine[0]} | ${ten[0]}`);
  need(row('Harbour plan').some((o) => o.includes('part_of')), `the link to the plan: ${JSON.stringify(options)}`);
  await page.screenshot({ path: join(pictures, 'note.png') });

  await page.goto(`${origin}/search?q=ferry#${token}`);
  await page.getByRole('main').getByRole('link', { name: /The ferry sails at ten/ }).first().waitFor();

  await page.goto(`${origin}/atlas#${token}`);
  await page.locator('canvas').first().waitFor();
  await page.getByText('4 of 4 notes loaded').waitFor();
  await page.waitForTimeout(1500); // for the picture only: the map glides into place
  await page.screenshot({ path: join(pictures, 'map.png') });
  need(problems.length === 0, `the page reported: ${problems.join('; ')}`);
  console.log(JSON.stringify({ chromium: browser.version(), lines: 3, replaced_line_marked: true, search: true, map: true }));
} finally {
  await browser.close();
}
