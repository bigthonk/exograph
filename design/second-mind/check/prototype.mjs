// The acceptance of issue 371, walked in a real browser: the same correction, source and
// way back in both prototypes, by pointer and by keyboard, with motion and without, wide
// and on a phone. Run with
//
//   node design/second-mind/check/prototype.mjs [directory for stills]

import assert from 'node:assert/strict';
import { createReadStream, existsSync, readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { extname, join, normalize } from 'node:path';
import { fileURLToPath } from 'node:url';

const require = createRequire(new URL('../../../ui/package.json', import.meta.url));
const { chromium } = require('@playwright/test');
const { AxeBuilder } = require('@axe-core/playwright');

const REPO = fileURLToPath(new URL('../../../', import.meta.url));
const TYPES = { '.html': 'text/html', '.css': 'text/css', '.json': 'application/json' };
const server = createServer((request, response) => {
  const path = join(REPO, normalize(new URL(request.url, 'http://x').pathname));
  if (!path.startsWith(REPO) || !existsSync(path)) return void response.writeHead(404).end();
  response.writeHead(200, { 'content-type': TYPES[extname(path)] ?? 'text/javascript' });
  createReadStream(path).pipe(response);
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const BASE = `http://127.0.0.1:${server.address().port}/design/second-mind/prototype/`;
const stills = process.argv[2];

const WIDE = { width: 1440, height: 900 };
const PHONE = { width: 390, height: 844 };
const FRIDAY = /The launch is Friday/;
const THURSDAY = /The launch is Thursday/;
/** What the text of a line that replaces one in Launch ends with. */
const POINTER = ' [[Launch#^000000000000]]'.length;

const browser = await chromium.launch();

/** Runs `walk` on a fresh page; any error the page reports fails it. */
async function visit(view, query, options, walk) {
  const context = await browser.newContext({ viewport: WIDE, ...options });
  const page = await context.newPage();
  page.setDefaultTimeout(5000);
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('console', (m) => m.type() === 'error' && errors.push(m.text()));
  try {
    await page.goto(`${BASE}${view}.html${query}`);
    await page.locator('html[data-ready]').waitFor();
    await walk(page);
    assert.deepEqual(errors, []);
  } catch (error) {
    // What the page said of itself tells more than what it then did not do.
    throw errors.length ? new Error(`the page reports: ${errors.join('; ')}`) : error;
  } finally {
    await context.close();
  }
}

const panel = (page) => page.locator('.panel');
const heading = (page) => panel(page).getByRole('heading', { level: 2 });
const surface = (page) => page.locator('.surface');
const level = (page) => page.evaluate(() => document.body.dataset.level);
const focused = (page) =>
  page.evaluate(() => document.activeElement.dataset.item ?? document.activeElement.id);
const until = async (what, probe) => {
  for (let i = 0; i < 50; i++) {
    if (await probe()) return;
    await new Promise((r) => setTimeout(r, 40));
  }
  assert.fail(what);
};
/** Tabs until the focused element's text matches; the count of presses is the answer. */
async function tabTo(page, text, most = 40) {
  for (let i = 1; i <= most; i++) {
    await page.keyboard.press('Tab');
    const now = await page.evaluate(() => document.activeElement.innerText ?? '');
    if (text.test(now)) return i;
  }
  assert.fail(`Tab does not reach ${text}`);
}
/** Appends a correction of the open line by pointer, and waits for the new line. */
async function correct(page, words, source) {
  await panel(page)
    .getByRole('button', { name: /^(Correct|Supersede)$/ })
    .click();
  await page.locator('#draft-text').fill(words);
  await page.locator('#draft-source').selectOption({ label: source });
  await panel(page).getByRole('button', { name: 'Append' }).click();
  await until('the new line is open', async () =>
    (await heading(page).innerText()).includes(words),
  );
}
async function axe(page, what) {
  const { violations } = await new AxeBuilder({ page }).analyze();
  assert.deepEqual(
    violations.map((v) => `${what}: ${v.id} ${v.nodes[0].target}`),
    [],
  );
}
const still = async (page, name) => {
  if (!stills) return;
  await page.waitForTimeout(600); // the camera has arrived
  await page.screenshot({ path: join(stills, `${name}.png`) });
};

const checks = [];
const check = (name, run) => checks.push([name, run]);

for (const view of ['map', 'list']) {
  check(`${view}: the opening page says what holds, who decided it and what it was`, () =>
    visit(view, '', {}, async (page) => {
      const card = surface(page).getByRole('button', { name: FRIDAY });
      const text = await card.innerText();
      assert.match(text, FRIDAY);
      assert.match(text, /Alice/);
      assert.match(text, THURSDAY);
      await still(page, `${view}-overview`);
      await axe(page, 'overview');
    }),
  );

  check(`${view}: pointer: inspect the source and return, one step at a time and at once`, () =>
    visit(view, '', {}, async (page) => {
      const friday = surface(page).getByRole('button', { name: FRIDAY }).last();
      await friday.click();
      assert.equal(await level(page), 'decision');
      await still(page, `${view}-decision`);
      await axe(page, 'decision');
      await panel(page).getByRole('button', { name: FRIDAY }).click();
      assert.equal(await level(page), 'line');
      await panel(page)
        .getByRole('button', { name: /Release check/ })
        .click();
      assert.match(await heading(page).innerText(), /^Source:\s+Release check$/);
      await panel(page).getByText('Nobody gave a reason in this meeting.').waitFor();
      await still(page, `${view}-source`);
      await axe(page, 'source');
      const deep = page.url();
      await panel(page)
        .getByRole('button', { name: /Back to the line/ })
        .click();
      assert.equal(await focused(page), 'source:sources/release-check.md');
      await page.goBack();
      assert.equal(page.url(), deep);
      assert.equal(await level(page), 'source');
      await page.getByRole('button', { name: 'Overview' }).click();
      assert.equal(await level(page), 'overview');
      assert.match(await focused(page), /^decision:/);
      // The address alone brings the same thing back.
      await page.goto(deep);
      await panel(page).getByText('Nobody gave a reason in this meeting.').waitFor();
    }),
  );

  for (const [size, motion] of [
    ['wide', 'reduce'],
    ['wide', 'no-preference'],
    ['phone', 'reduce'],
  ]) {
    const viewport = size === 'wide' ? WIDE : PHONE;
    check(
      `${view}: keyboard alone, ${size}, motion ${motion}: correct Thursday to Friday, and back`,
      () =>
        visit(view, '?story=before', { viewport, reducedMotion: motion }, async (page) => {
          const press = (key) => page.keyboard.press(key);
          await tabTo(page, THURSDAY);
          const decision = await focused(page);
          await press('Enter');
          assert.equal(await level(page), 'decision');
          // Beside the surface, focus stays; Enter again goes in.
          const stayed = await page.evaluate(() =>
            Boolean(document.activeElement.closest('.surface')),
          );
          assert.ok(stayed);
          await press('Enter');
          if ((await level(page)) === 'decision') {
            assert.equal(await focused(page), 'panel-heading');
            await tabTo(page, THURSDAY);
            await press('Enter');
          }
          assert.equal(await level(page), 'line');
          if (!(await page.evaluate(() => document.activeElement.closest('.panel')))) {
            await press('Enter');
          }
          await tabTo(page, /^Correct$/);
          await press('Enter');
          assert.equal(await focused(page), 'draft-text');
          // Nothing is written without a source; the error takes the person to the field.
          await page.keyboard.type('The launch is Friday.');
          await press('Control+Enter');
          assert.equal(await focused(page), 'draft-source');
          await page.keyboard.type('Release');
          await press('Control+Enter');
          await until('the new line is open', async () =>
            /Friday/.test(await heading(page).innerText()),
          );
          assert.equal(await focused(page), 'panel-heading');
          assert.equal(await level(page), 'line');
          await panel(page).getByText('Replaces', { exact: true }).waitFor();
          await still(page, `${view}-corrected-${size}-${motion}`);
          // The new line's own source, and back to the line.
          await tabTo(page, /Release check/);
          await press('Enter');
          assert.equal(await level(page), 'source');
          await panel(page).getByText('Nobody gave a reason in this meeting.').waitFor();
          await press('Escape');
          assert.equal(await level(page), 'line');
          assert.equal(await focused(page), 'source:sources/release-check.md');
          // The way back: the line, the decision, the overview.
          await press('Escape');
          assert.equal(await level(page), 'decision');
          await press('Escape');
          assert.equal(await level(page), 'overview');
          assert.equal(await focused(page), decision);
          const card = await surface(page).getByRole('button', { name: FRIDAY }).innerText();
          assert.match(card, /Was: The launch is Thursday/);
        }),
    );
  }

  check(`${view}: phone: the panel covers the page, holds focus and gives it back`, () =>
    visit(view, '', { viewport: PHONE, reducedMotion: 'reduce' }, async (page) => {
      await still(page, `${view}-phone-overview`);
      await surface(page).getByRole('button', { name: FRIDAY }).click();
      assert.equal(await page.evaluate(() => scrollY), 0);
      const top = await surface(page).getByRole('button', { name: THURSDAY }).boundingBox();
      assert.ok(top && top.y < PHONE.height);
      await still(page, `${view}-phone-decision`);
      const line = surface(page).getByRole('button', { name: FRIDAY });
      await line.click();
      assert.equal(await level(page), 'line');
      assert.equal(await focused(page), 'panel-heading');
      assert.equal(await panel(page).getAttribute('aria-modal'), 'true');
      await still(page, `${view}-phone-line`);
      await axe(page, 'phone line');
      const held = async () => {
        for (const key of ['Tab', 'Shift+Tab']) {
          for (let i = 0; i < 12; i++) {
            await page.keyboard.press(key);
            const inside = await page.evaluate(() =>
              Boolean(document.activeElement.closest('.panel')),
            );
            assert.ok(inside, `${key} left the drawer`);
          }
        }
      };
      await held();
      await panel(page)
        .getByRole('button', { name: /Release check/ })
        .click();
      assert.equal(await focused(page), 'panel-heading');
      await held();
      // From plain text, where a press leaves focus nowhere.
      for (const key of ['Tab', 'Shift+Tab']) {
        await panel(page).locator('p').last().click();
        await page.keyboard.press(key);
        assert.ok(
          await page.evaluate(() => !!document.activeElement.closest('.panel')),
          `${key} after a press on text left the drawer`,
        );
      }
      await page.keyboard.press('Escape');
      assert.equal(await level(page), 'line');
      await page.keyboard.press('Escape');
      assert.equal(await level(page), 'decision');
      assert.match(await focused(page), /^line:/);
      const wide = await page.evaluate(() => document.documentElement.scrollWidth);
      assert.ok(wide <= PHONE.width, `the page is ${wide}px wide`);
    }),
  );

  for (const [size, viewport] of Object.entries({ wide: WIDE, phone: PHONE })) {
    check(`${view}: pointer, ${size}: correct, open the new source, and return`, () =>
      visit(view, '?story=before', { viewport }, async (page) => {
        await surface(page).getByRole('button', { name: THURSDAY }).last().click();
        await panel(page).getByRole('button', { name: THURSDAY }).last().click();
        await correct(page, 'The launch is Friday.', 'Release check');
        await panel(page)
          .getByRole('button', { name: /Release check/ })
          .click();
        await panel(page).getByText('Nobody gave a reason in this meeting.').waitFor();
        await panel(page)
          .getByRole('button', { name: /Back to the line/ })
          .click();
        await panel(page)
          .getByRole('button', { name: /Back to the decision/ })
          .click();
        assert.equal(await level(page), 'decision');
        assert.match(await heading(page).innerText(), FRIDAY);
        await page.getByRole('button', { name: 'Overview' }).click();
        const card = await surface(page).getByRole('button', { name: FRIDAY }).innerText();
        assert.match(card, /Was: The launch is Thursday/);
      }),
    );
  }

  check(`${view}: corrected again: the evidence and the history are those of each line`, () =>
    visit(view, '?story=before', {}, async (page) => {
      await surface(page).getByRole('button', { name: THURSDAY }).last().click();
      await panel(page).getByRole('button', { name: THURSDAY }).last().click();
      await correct(page, 'The launch is Friday.', 'I am stating it myself');
      await panel(page)
        .getByText(/No source: Alice/)
        .waitFor();
      await correct(page, 'The launch is Saturday.', 'Release check');
      assert.equal(
        await panel(page)
          .getByText(/No source/)
          .count(),
        0,
      );
      await panel(page)
        .getByRole('button', { name: /Back to the decision/ })
        .click();
      // The decision's own card is marked as what is open.
      const main = page.locator('.graph').getByRole('button', { name: /Saturday/ });
      assert.equal(await main.getAttribute('aria-pressed'), 'true');
      await panel(page).getByRole('button', { name: THURSDAY }).click();
      await page.locator('.graph').getByText('2 changes later').waitFor();
      await still(page, `${view}-later`);
      const said = await page.locator('.graph .card-slot > span').allTextContents();
      assert.ok(said.some((s) => s.includes('2 changes before “The launch is Saturday.”')));
      assert.ok(said.some((s) => s.includes('2 changes after “The launch is Thursday.”')));
      assert.ok(!said.some((s) => /Replaced (by )?“/.test(s)), said.join(' | '));
      assert.equal(await page.locator('.graph').getByText('replaced by').count(), 0);
    }),
  );

  check(`${view}: every source card in the graph opens`, () =>
    visit(view, '?story=before', {}, async (page) => {
      await surface(page).getByRole('button', { name: THURSDAY }).last().click();
      await panel(page)
        .getByRole('button', { name: /accessibility review/ })
        .click();
      await correct(page, 'The launch does not depend on the review.', 'Release check');
      await page.keyboard.press('Escape');
      const cards = page.locator('.graph [data-item^="source:"]');
      const count = await cards.count();
      assert.ok(count > 0);
      for (let i = 0; i < count; i++) {
        await cards.nth(i).click();
        assert.equal(await level(page), 'source');
        await page.goBack();
      }
    }),
  );

  check(`${view}: a source opened on an earlier day is cited by a line of that day`, () =>
    visit(view, '', {}, async (page) => {
      await surface(page).getByRole('button', { name: FRIDAY }).last().click();
      await panel(page).getByRole('button', { name: FRIDAY }).last().click();
      await correct(page, 'The launch is Saturday.', 'Launch plan');
      await page.getByLabel('View as of').selectOption('2026-12-16');
      // With Saturday still open in the panel, the graph's card is Thursday's source.
      await page
        .locator('.graph')
        .getByRole('button', { name: /Launch plan/ })
        .click();
      await panel(page)
        .getByText('Cited by “The launch is Thursday.” (Replaced: Alice, 14 Dec 2026)')
        .waitFor();
      await page.getByRole('button', { name: 'Overview' }).click();
      await surface(page).getByRole('button', { name: FRIDAY }).last().click();
      await page
        .locator('.graph')
        .getByRole('button', { name: /Launch plan/ })
        .click();
      await panel(page)
        .getByText('Cited by “The launch is Thursday.” (Replaced: Alice, 14 Dec 2026)')
        .waitFor();
    }),
  );

  check(`${view}: what was typed is what is shown, and no source hides another`, () =>
    visit(view, '', {}, async (page) => {
      await surface(page).getByRole('button', { name: FRIDAY }).last().click();
      await panel(page).getByRole('button', { name: FRIDAY }).last().click();
      const words = 'The launch is Friday, as in [[Release check]] (see there).';
      await correct(page, words, 'Release check');
      await panel(page)
        .getByRole('button', { name: /Back to the decision/ })
        .click();
      await panel(page)
        .getByRole('button', { name: /accessibility review/ })
        .click();
      const cards = page.locator('.graph [data-item^="source:"]');
      const boxes = await Promise.all((await cards.all()).map((c) => c.boundingBox()));
      assert.ok(boxes.length >= 2);
      const at = boxes.map((b) => `${Math.round(b.x)},${Math.round(b.y)}`);
      assert.equal(new Set(at).size, at.length, at.join(' '));
    }),
  );

  check(`${view}: no line runs through a card, and no card lies on another`, () =>
    visit(view, '', { reducedMotion: 'reduce' }, async (page) => {
      const clear = async (what) => {
        const faults = await page.evaluate(() => {
          const cards = [...document.querySelectorAll('.graph .card')]
            .filter((c) => c.checkVisibility())
            .map((c) => ({
              name: c.innerText.split('\n').join(' '),
              r: c.getBoundingClientRect(),
            }));
          const out = [];
          cards.forEach(({ name, r }, i) => {
            for (const { name: other, r: s } of cards.slice(i + 1)) {
              const apart =
                r.right <= s.left || s.right <= r.left || r.bottom <= s.top || s.bottom <= r.top;
              if (!apart) out.push(`${name} lies on ${other}`);
            }
          });
          const words = [...document.querySelectorAll('.edge-word')].map((w) => ({
            name: `the word ${w.innerText}`,
            r: w.getBoundingClientRect(),
          }));
          words.forEach(({ name, r }, i) => {
            for (const { name: other, r: s } of [...cards, ...words.slice(i + 1)]) {
              const apart =
                r.right <= s.left + 1 ||
                s.right <= r.left + 1 ||
                r.bottom <= s.top + 1 ||
                s.bottom <= r.top + 1;
              if (!apart) out.push(`${name} lies on ${other}`);
            }
          });
          const svg = document.querySelector('.edges').getBoundingClientRect();
          for (const edge of document.querySelectorAll('.edges .edge')) {
            const length = edge.getTotalLength();
            for (let at = 0; at <= length; at += 4) {
              const p = edge.getPointAtLength(at);
              const [x, y] = [svg.left + p.x, svg.top + p.y];
              const hit = cards.find(
                ({ r }) => x > r.left && x < r.right && y > r.top && y < r.bottom,
              );
              if (!hit) continue;
              out.push(`${edge.getAttribute('class')} runs through ${hit.name}`);
              break;
            }
          }
          return out;
        });
        assert.deepEqual(faults, [], what);
      };
      await surface(page).getByRole('button', { name: FRIDAY }).last().click();
      await clear('the decision');
      for (const width of [1425, 1391, 1100]) {
        await page.setViewportSize({ width, height: 900 });
        await page.waitForTimeout(100);
        await clear(`${width}px wide`);
      }
      await page.setViewportSize(WIDE);
      await panel(page)
        .getByRole('button', { name: /accessibility review/ })
        .click();
      await clear('the line beside it');
      await still(page, `${view}-beside`);
      const atLength = (n) =>
        `It is settled, take ${n}. ${'It took a long while. '.repeat(20)}`.trim();
      await correct(page, atLength(1), 'Release check');
      await clear('the line beside it, corrected at length');
      await still(page, `${view}-long`);
      await page.setViewportSize({ width: 1440, height: 640 });
      await page.waitForTimeout(100);
      await clear('a lower window');
      await still(page, `${view}-low`);
      await page
        .locator('.graph')
        .getByRole('button', { name: /Release check/ })
        .last()
        .click();
      assert.equal(await level(page), 'source');
      await page.setViewportSize(WIDE);
      await page.getByRole('button', { name: 'Overview' }).click();
      await surface(page)
        .getByRole('button', { name: /starter plan/ })
        .click();
      await panel(page)
        .getByRole('button', { name: /starter plan/ })
        .click();
      await correct(page, 'The starter plan costs £5.', 'Launch plan');
      await clear('Pricing, corrected');
      // However long it is, it keeps its place in the overview.
      const long = `The starter plan costs £6. ${'It was announced at length. '.repeat(60)}`.trim();
      await correct(page, long, 'Launch plan');
      await clear('a long line');
      await page.getByRole('button', { name: 'Overview' }).click();
      await surface(page)
        .getByRole('button', { name: /costs £6/ })
        .waitFor();
      await surface(page)
        .getByRole('button', { name: /Weekly returning/ })
        .click();
      await panel(page)
        .getByRole('button', { name: /Weekly returning/ })
        .click();
      for (const n of [1, 2]) await correct(page, atLength(n), 'Launch plan');
      await page.getByRole('button', { name: 'Overview' }).click();
      await clear('the overview of long decisions');
      await surface(page)
        .getByRole('button', { name: /take 2/ })
        .waitFor();
      await surface(page).getByRole('button', { name: FRIDAY }).waitFor();
    }),
  );

  check(`${view}: a drawer has focus when its address is opened, and when the window narrows`, () =>
    visit(
      view,
      '?note=projects%2Flaunch.md&line=fdc49d371ac7',
      { viewport: PHONE },
      async (page) => {
        assert.equal(await focused(page), 'panel-heading');
        await page.setViewportSize(WIDE);
        await panel(page).getByRole('button', { name: 'Correct' }).click();
        assert.equal(await focused(page), 'draft-text');
        await page.setViewportSize(PHONE);
        await until('focus stays in the draft', async () => (await focused(page)) === 'draft-text');
        // The words were selected to be replaced, and still are.
        await page.keyboard.type('Saturday.');
        assert.equal(await page.locator('#draft-text').inputValue(), 'Saturday.');
        await page.setViewportSize(WIDE);
        await panel(page).getByRole('button', { name: 'Cancel' }).click();
        await page.getByRole('button', { name: 'Overview' }).focus();
        await page.setViewportSize(PHONE);
        await until('the drawer takes it', async () => (await focused(page)) === 'panel-heading');
      },
    ),
  );

  check(`${view}: in a low window each decision chosen by keyboard stays in sight`, () =>
    visit(view, '', { viewport: { width: 844, height: 390 } }, async (page) => {
      const items = await surface(page)
        .locator('[data-item^="decision:"]:visible')
        .evaluateAll((all) => all.map((el) => el.dataset.item));
      assert.ok(items.length >= 3);
      for (const item of items) {
        await page.goto(`${BASE}${view}.html`);
        await page.locator('html[data-ready]').waitFor();
        await surface(page).locator(`[data-item="${item}"]:visible`).first().focus();
        await page.keyboard.press('Enter');
        assert.equal(await level(page), 'decision');
        await until(`${item} in sight`, () =>
          page.evaluate(() => {
            const r = document.activeElement.getBoundingClientRect();
            return (
              document.activeElement !== document.body && r.top >= 0 && r.top < innerHeight - 20
            );
          }),
        );
      }
    }),
  );

  check(`${view}: turning the phone keeps the drawer's focus in sight`, () =>
    visit(
      view,
      '?note=projects%2Flaunch.md&line=fdc49d371ac7',
      { viewport: PHONE },
      async (page) => {
        const names = ['Correct', /Release check/, /Back to the decision/];
        for (const name of names) {
          await page.setViewportSize(PHONE);
          await panel(page).getByRole('button', { name }).first().focus();
          await page.setViewportSize({ width: 844, height: 390 });
          await until(`${name} in sight`, () =>
            page.evaluate(() => {
              const [f, p] = [document.activeElement, document.querySelector('.panel')].map((el) =>
                el.getBoundingClientRect(),
              );
              return (
                innerWidth === 844 &&
                f.top >= p.top &&
                f.bottom <= p.bottom &&
                f.bottom <= innerHeight
              );
            }),
          );
        }
      },
    ),
  );

  check(`${view}: a phone's description never quotes the guess as a fact`, () =>
    visit(view, '', { viewport: PHONE }, async (page) => {
      await surface(page).getByRole('button', { name: FRIDAY }).last().click();
      const said = await page.evaluate(() => {
        const card = [...document.querySelectorAll('.graph .card')].find((c) =>
          /The launch is Friday/.test(c.querySelector('.text').textContent),
        );
        return document.getElementById(card.getAttribute('aria-describedby')).textContent;
      });
      assert.match(
        said,
        /“The launch may depend on the accessibility review\.” \(Not confirmed: Scout, AI agent, 15 Dec 2026\)\./,
      );
    }),
  );

  check(`${view}: a guess that was replaced is said to be, and whose it was`, () =>
    visit(view, '', { viewport: PHONE }, async (page) => {
      await surface(page).getByRole('button', { name: FRIDAY }).last().click();
      await panel(page)
        .getByRole('button', { name: /accessibility review/ })
        .click();
      await correct(page, 'The launch does not depend on the review.', 'Launch plan');
      await page.keyboard.press('Escape');
      await until('the decision', async () => (await level(page)) === 'decision');
      const said = await page.evaluate(() => {
        const card = [...document.querySelectorAll('.graph .card')].find((c) =>
          /The launch is Friday/.test(c.querySelector('.text').textContent),
        );
        return document.getElementById(card.getAttribute('aria-describedby')).textContent;
      });
      assert.match(
        said,
        /“The launch may depend on the accessibility review\.” \(Replaced: Scout, AI agent, 15 Dec 2026\)\./,
      );
    }),
  );

  check(`${view}: the panel's heading keeps focus in sight in a low window`, () =>
    visit(view, '', {}, async (page) => {
      await surface(page).getByRole('button', { name: FRIDAY }).last().focus();
      await page.keyboard.press('Enter');
      await page.evaluate(() => document.querySelector('#panel-heading').focus());
      await page.setViewportSize({ width: 1050, height: 390 });
      await until('the heading in sight', () =>
        page.evaluate(() => {
          const r = document.activeElement.getBoundingClientRect();
          return (
            document.activeElement.id === 'panel-heading' && r.top >= 0 && r.bottom <= innerHeight
          );
        }),
      );
    }),
  );

  check(`${view}: every control in the panel keeps focus when the window narrows or widens`, () =>
    visit(view, '?note=projects%2Flaunch.md&line=fdc49d371ac7', {}, async (page) => {
      const drawer = page.locator('.panel[role=dialog]');
      const turn = async () => {
        const count = await page.evaluate(() => {
          window.controls = [
            ...document.querySelectorAll('.panel :is(button, a[href], select, textarea, summary)'),
          ].filter((el) => el.checkVisibility());
          return window.controls.length;
        });
        assert.ok(count > 0);
        for (let i = 0; i < count; i++) {
          await page.evaluate((n) => window.controls[n].focus(), i);
          for (const [size, over] of [
            [PHONE, true],
            [WIDE, false],
          ]) {
            await page.setViewportSize(size);
            await until('drawer', async () => (await drawer.count()) === (over ? 1 : 0));
            const kept = await page.evaluate((n) => {
              return window.controls[n] === document.activeElement;
            }, i);
            assert.ok(kept, `control ${i} at ${size.width}px`);
          }
        }
      };
      await turn();
      await panel(page).getByRole('button', { name: 'Correct' }).click();
      await turn();
      await panel(page).getByRole('button', { name: 'Cancel' }).click();
      await panel(page)
        .getByRole('button', { name: /Release check/ })
        .click();
      await turn();
    }),
  );

  check(`${view}: a jump back from the drawer to an empty day leaves the page in reach`, () =>
    visit(view, '?as_of=2020-01-01', { viewport: PHONE }, async (page) => {
      await surface(page).getByRole('button', { name: 'Return to now' }).click();
      const steps = await page.evaluate(() => history.length);
      await surface(page).getByRole('button', { name: FRIDAY }).last().click();
      await panel(page).getByRole('button', { name: FRIDAY }).last().click();
      assert.equal(await level(page), 'line');
      await page.evaluate((n) => history.go(n - history.length - 1), steps);
      await page.getByRole('heading', { name: 'No decisions by 1 Jan 2020' }).waitFor();
      assert.equal(await page.locator('[inert]').count(), 0);
      await surface(page).getByRole('button', { name: 'Return to now' }).click();
      await surface(page).getByRole('button', { name: FRIDAY }).last().waitFor();
    }),
  );

  check(`${view}: a phone that is turned keeps focus on the decision`, () =>
    visit(view, '', { viewport: { width: 844, height: 390 } }, async (page) => {
      await tabTo(page, FRIDAY);
      await page.keyboard.press('Enter');
      await page.setViewportSize(PHONE);
      await until('the card of the decision has focus', () =>
        page.evaluate(() => document.activeElement.matches('.card[aria-pressed="true"]')),
      );
      await page.keyboard.press('Enter');
      assert.equal(await level(page), 'line');
    }),
  );

  // Beside the list the graph has room for its sources only in a wider window.
  const before = view === 'map' ? { width: 844, height: 390 } : { width: 1090, height: 700 };
  check(`${view}: a card hidden by a narrower graph hands focus on`, () =>
    visit(view, '', { viewport: before }, async (page) => {
      await surface(page).getByRole('button', { name: FRIDAY }).last().click();
      await page
        .locator('.graph')
        .getByRole('button', { name: /Release check/ })
        .focus();
      await page.setViewportSize(PHONE);
      await until('a card in sight has focus', () =>
        page.evaluate(() => {
          const el = document.activeElement;
          return el.matches('.card') && el.checkVisibility();
        }),
      );
    }),
  );

  check(`${view}: the way back ends on something in sight`, () =>
    visit(view, '', { reducedMotion: 'reduce' }, async (page) => {
      await surface(page).getByRole('button', { name: FRIDAY }).last().click();
      await panel(page).getByRole('button', { name: FRIDAY }).last().click();
      await correct(page, 'W'.repeat(1900), 'Release check');
      await page.getByRole('button', { name: 'Overview' }).click();
      await surface(page)
        .getByRole('button', { name: /starter plan/ })
        .click();
      await page.evaluate(() => {
        for (const el of document.querySelectorAll('.surface, .surface *')) el.scrollTop = 0;
      });
      await page.keyboard.press('Escape');
      assert.match(await focused(page), /^decision:/);
      const seen = await page.evaluate(() => {
        const r = document.activeElement.getBoundingClientRect();
        const at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
        return document.activeElement.contains(at);
      });
      assert.ok(seen);
    }),
  );

  check(`${view}: Alt and Left in the graph is the browser's Back`, () =>
    visit(view, '', {}, async (page) => {
      await surface(page).getByRole('button', { name: FRIDAY }).last().click();
      const card = page.locator('.graph').getByRole('button', { name: FRIDAY }).last();
      await card.focus();
      const taken = await card.evaluate((el) => {
        const key = (init) => {
          const event = new KeyboardEvent('keydown', {
            key: 'ArrowLeft',
            bubbles: true,
            cancelable: true,
            ...init,
          });
          el.focus();
          el.dispatchEvent(event);
          return event.defaultPrevented;
        };
        return [key({ altKey: true }), key({})];
      });
      assert.deepEqual(taken, [false, true]);
    }),
  );

  check(`${view}: a new line is marked until it is indexed, in the panel and the graph`, () =>
    visit(view, '?story=before', {}, async (page) => {
      await surface(page).getByRole('button', { name: THURSDAY }).last().click();
      await panel(page).getByRole('button', { name: THURSDAY }).last().click();
      await correct(page, 'The launch is Friday.', 'Release check');
      const marks = page.locator('.badge.new, .badge.pending');
      assert.equal(await marks.count(), 2);
      await until('both marks go', async () => (await marks.count()) === 0);
      assert.equal(await focused(page), 'panel-heading');
    }),
  );

  check(
    `${view}: what the server writes itself is refused, and an error goes when its field changes`,
    () =>
      visit(view, '', {}, async (page) => {
        await surface(page).getByRole('button', { name: FRIDAY }).last().click();
        await panel(page).getByRole('button', { name: FRIDAY }).last().click();
        const correctIt = panel(page).getByRole('button', { name: 'Correct' });
        const [text, source] = [page.locator('#draft-text'), page.locator('#draft-source')];
        const appendIt = panel(page).getByRole('button', { name: 'Append' });
        await correctIt.click();
        for (const held of [
          'It is Saturday. #stated Early.',
          'It is Saturday (by:alice@8f5c015b)',
          'It is Saturday src:[[Launch plan]]',
          'It is Saturday (unsourced - said)',
          'It is Saturday @effective(2026-12-19)',
          'It is Saturday (2026-12-19)',
        ]) {
          await text.fill(held);
          await appendIt.click();
          await panel(page)
            .getByText(/^Leave out .* It is added for you\.$/)
            .waitFor();
          assert.equal(await focused(page), 'draft-text');
        }
        const clean = async () => {
          assert.equal(await page.locator('#draft-error, [aria-invalid]').count(), 0);
          await panel(page).getByRole('button', { name: 'Cancel' }).click();
          await correctIt.click();
          assert.equal(await page.locator('#draft-error, [aria-invalid]').count(), 0);
        };
        await text.fill('The launch is Saturday.');
        await clean();
        await appendIt.click();
        await panel(page).getByText('Choose a source').waitFor();
        await source.selectOption({ label: 'Launch plan' });
        await clean();
      }),
  );

  check(`${view}: what the graph's lines show is said on its cards`, () =>
    visit(view, '', {}, async (page) => {
      await surface(page).getByRole('button', { name: FRIDAY }).last().click();
      const said = (item) =>
        page.locator(`.graph .card${item}`).evaluateAll((cards) =>
          cards
            .map((c) => {
              const of = c.getAttribute('aria-describedby');
              return `${c.querySelector('.text').textContent}: ${of ? document.getElementById(of).textContent : ''}`;
            })
            .join('\n'),
        );
      const sources = await said('[data-item^="source:"]');
      assert.match(
        sources,
        /^Launch plan: Cited by “The launch is Thursday\.” \(Replaced: Alice, 14 Dec 2026\)\.$/m,
      );
      assert.match(
        sources,
        /^Release check: Cited by “The launch is Friday\.” \(Current: Alice, 16 Dec 2026\)\.$/m,
      );
      assert.match(
        await said(''),
        /^The launch is Thursday\.: Replaced by “The launch is Friday\.”/m,
      );
      assert.match(await said(''), /^Launch announcement: Depends on “The launch is Friday\.”/m);
    }),
  );

  check(`${view}: what is opened next is read from its top`, () =>
    visit(view, '', { viewport: { width: 1440, height: 600 } }, async (page) => {
      const long = 'It took a long while. '.repeat(60).trim();
      for (const [name, was] of [
        [/starter plan/, /starter plan/],
        [FRIDAY, FRIDAY],
      ]) {
        if ((await level(page)) !== 'overview') {
          await page.getByRole('button', { name: 'Overview' }).click();
        }
        await surface(page).getByRole('button', { name }).last().click();
        await panel(page).getByRole('button', { name: was }).last().click();
        await correct(page, `${long} ${name.source}`, 'Release check');
      }
      const top = () => page.evaluate(() => document.querySelector('.panel').scrollTop);
      await page.evaluate(() => document.querySelector('.panel').scrollTo(0, 9999));
      assert.ok((await top()) > 0, 'the panel scrolls');
      await page.evaluate(() => {
        const id = document.querySelector(
          '.surface [data-item^="decision:"][aria-pressed="false"]',
        );
        id.click();
      });
      assert.equal(await top(), 0);
    }),
  );

  check(`${view}: 2,000 characters are taken, and one more is refused`, () =>
    visit(view, '?story=before', {}, async (page) => {
      await surface(page).getByRole('button', { name: THURSDAY }).last().click();
      await panel(page).getByRole('button', { name: THURSDAY }).last().click();
      await panel(page).getByRole('button', { name: 'Correct' }).click();
      await page.locator('#draft-text').fill('a'.repeat(2000 - POINTER + 1));
      await page.locator('#draft-source').selectOption({ label: 'Release check' });
      await panel(page).getByRole('button', { name: 'Append' }).click();
      await panel(page).getByText('Shorten it by 1 character.').waitFor();
      assert.equal(await focused(page), 'draft-text');
      // Counted as the line will hold it, with single spaces.
      await page.locator('#draft-text').fill(`${'a'.repeat(2000 - POINTER - 2)}   😀`);
      await panel(page).getByRole('button', { name: 'Append' }).click();
      await panel(page).getByText('Replaces', { exact: true }).waitFor();
      // One word that long stays inside the panel, and the way back to it is in sight.
      const fits = () =>
        page.evaluate(() => {
          const p = document.querySelector('.panel');
          return p.scrollWidth <= p.clientWidth;
        });
      const inSight = () =>
        page.evaluate(() => {
          const [f, p] = [document.activeElement, document.querySelector('.panel')].map((el) =>
            el.getBoundingClientRect(),
          );
          return f.top >= p.top && f.bottom <= p.bottom;
        });
      for (const viewport of [WIDE, PHONE]) {
        await page.setViewportSize(viewport);
        assert.ok(await fits(), 'the line fits');
        await panel(page)
          .getByRole('button', { name: /Release check/ })
          .click();
        assert.ok(await fits(), 'the source fits');
        await page.evaluate(() => document.querySelector('.panel').scrollTo(0, 0));
        await panel(page)
          .getByRole('button', { name: /Back to the line/ })
          .click();
        assert.equal(await focused(page), 'source:sources/release-check.md');
        assert.ok(await inSight(), 'the item that takes focus is in sight');
      }
    }),
  );

  check(`${view}: a change of day is announced`, () =>
    visit(view, '', {}, async (page) => {
      const status = page.locator('p[role=status]');
      for (const [day, words] of [
        ['2026-12-15', /valid on 15 Dec 2026\. Edges are current\. Writes are off\./],
        ['2026-12-14', /valid on 14 Dec 2026\. Edges are current\. Writes are off\./],
        ['', /^Overview\.$/],
      ]) {
        await page.getByLabel('View as of').selectOption(day);
        assert.match(await status.innerText(), words);
      }
    }),
  );

  check(`${view}: with a person taking the test, nothing names or leads to the other one`, () =>
    visit(view, '?test=1', {}, async (page) => {
      const clean = async () => {
        assert.equal(await page.getByRole('link', { name: /first|Prototype/ }).count(), 0);
        assert.doesNotMatch(await page.locator('.bar').innerText(), /first|correction/i);
        assert.equal(await page.getByLabel('Story').count(), 0);
        assert.equal(await page.title(), 'Decisions');
      };
      await clean();
      await page.goto(`${BASE}${view}.html?story=before&test=1`);
      await page.locator('html[data-ready]').waitFor();
      await surface(page).getByRole('button', { name: THURSDAY }).last().click();
      await clean();
      await page.getByRole('button', { name: 'Start again' }).click();
      await page.waitForURL('**?story=before&test=1');
      await page.locator('html[data-ready]').waitFor();
      await clean();
      await page.goto(`${BASE}${view}.html?story=empty&test=1`);
      await page.getByRole('button', { name: 'See an example' }).click();
      await page.waitForURL('**?story=after&test=1');
      await page.locator('html[data-ready]').waitFor();
      await clean();
    }),
  );

  check(`${view}: phone: the drawer says that a day was refused`, () =>
    visit(
      view,
      '?note=projects%2Flaunch.md&line=fdc49d371ac7&as_of=2026-02-30',
      { viewport: PHONE },
      async (page) => {
        await panel(page).getByText('“2026-02-30” is not a date.').waitFor();
        await panel(page).getByRole('button', { name: 'Back to the decision' }).click();
        assert.equal(await page.locator('main .notices').count(), 1);
      },
    ),
  );

  check(`${view}: a source keeps the warning of a line that is still to start`, () =>
    visit(view, '', {}, async (page) => {
      await surface(page).getByRole('button', { name: FRIDAY }).last().click();
      await panel(page).getByRole('button', { name: FRIDAY }).last().click();
      await panel(page)
        .getByRole('button', { name: /Release check/ })
        .click();
      await page.getByLabel('View as of').selectOption('2026-12-15');
      await panel(page).getByText('The line starts on 16 Dec 2026, after the day shown.').waitFor();
    }),
  );

  check(`${view}: Start again forgets the corrections of every story`, () =>
    visit(view, '?story=before', {}, async (page) => {
      await surface(page).getByRole('button', { name: THURSDAY }).last().click();
      await panel(page).getByRole('button', { name: THURSDAY }).last().click();
      await correct(page, 'The launch is Friday.', 'Release check');
      const to = async (story) => {
        await page.getByLabel('Story').selectOption(story);
        await page.waitForURL(`**?story=${story}`);
        await page.locator('html[data-ready]').waitFor();
      };
      await page.getByLabel('Motion').selectOption('reduce');
      await to('after');
      await page.getByRole('button', { name: 'Start again' }).click();
      await page.waitForLoadState();
      await page.locator('html[data-ready]').waitFor();
      assert.equal(await page.getByLabel('Motion').inputValue(), 'system');
      await to('before');
      await surface(page).getByRole('button', { name: THURSDAY }).first().waitFor();
      assert.equal(await surface(page).getByRole('button', { name: FRIDAY }).count(), 0);
    }),
  );

  check(`${view}: an earlier day shows Thursday and writes nothing`, () =>
    visit(view, '?as_of=2026-12-15', {}, async (page) => {
      await surface(page).getByRole('button', { name: THURSDAY }).click();
      await panel(page).getByRole('button', { name: THURSDAY }).click();
      const correct = panel(page).getByRole('button', { name: 'Correct' });
      assert.equal(await correct.getAttribute('aria-disabled'), 'true');
      await correct.click({ force: true });
      assert.equal(await panel(page).locator('form').count(), 0);
      await page.getByRole('button', { name: 'Return to now' }).click();
      await panel(page).getByText('Replaced by').waitFor();
    }),
  );

  for (const bad of ['2026-02-30', '2026-12-15garbage', '2026-12-15T24:00:00Z'])
    check(`${view}: ${bad} is not a day, and leaves the last good one in place`, () =>
      visit(view, `?as_of=${bad}`, {}, async (page) => {
        await page.locator('.notice').getByText(`“${bad}” is not a date.`).waitFor();
        await surface(page).getByRole('button', { name: FRIDAY }).waitFor();
        // Back from an earlier day is Now again, not that day.
        await page.getByLabel('View as of').selectOption('2026-12-14');
        await page.getByRole('button', { name: 'Return to now' }).waitFor();
        assert.equal(await surface(page).getByRole('button', { name: FRIDAY }).count(), 0);
        await page.goBack();
        await surface(page).getByRole('button', { name: FRIDAY }).waitFor();
      }),
    );

  check(`${view}: empty, missing and unavailable are each said in words`, async () => {
    await visit(view, '?story=empty', {}, async (page) => {
      await page.getByRole('heading', { name: 'No decisions yet' }).waitFor();
      await still(page, `${view}-empty`);
      await axe(page, 'empty');
    });
    const at = 'vault=person%2Falice&note=';
    await visit(view, `?${at}nowhere.md`, {}, async (page) => {
      await page.locator('.notice').getByText('That is not in a vault you can read.').waitFor();
      assert.equal(await level(page), 'overview');
    });
    await visit(view, `?${at}business%2Fpricing.md`, {}, async (page) => {
      await panel(page)
        .getByRole('button', { name: /starter plan/ })
        .click();
      await panel(page).getByText('This source is not available').waitFor();
    });
  });

  check(`${view}: a day before the first decision says so, and leads back`, () =>
    visit(view, '?as_of=2020-01-01', {}, async (page) => {
      await page.getByRole('heading', { name: 'No decisions by 1 Jan 2020' }).waitFor();
      assert.equal(await panel(page).isVisible(), false);
      assert.equal(await page.getByRole('button', { name: 'See an example' }).count(), 0);
      await axe(page, 'too early');
      await surface(page).getByRole('button', { name: 'Return to now' }).click();
      await surface(page).getByRole('button', { name: FRIDAY }).last().click();
      assert.match(await panel(page).innerText(), FRIDAY);
    }),
  );

  check(`${view}: a note without a decision leaves no empty graph`, () =>
    visit(view, '', { viewport: PHONE }, async (page) => {
      await surface(page).getByRole('button', { name: FRIDAY }).last().click();
      await panel(page)
        .getByRole('button', { name: /Launch announcement/ })
        .click();
      assert.equal(await level(page), 'note');
      const empty = await page.evaluate(() => {
        const graph = document.querySelector('.graph');
        return graph.checkVisibility() && !graph.querySelector('li:not([hidden])');
      });
      assert.equal(empty, false);
      await still(page, `${view}-note`);
    }),
  );

  check(`${view}: an inference is never told as the reason`, () =>
    visit(view, '', {}, async (page) => {
      await surface(page).getByRole('button', { name: FRIDAY }).last().click();
      await panel(page)
        .getByRole('button', { name: /accessibility review/ })
        .click();
      const text = await panel(page).innerText();
      assert.match(text, /Scout, an AI agent acting for Alice, inferred this/);
      assert.match(text, /No person has confirmed it/);
      assert.doesNotMatch(await page.locator('body').innerText(), /because/i);
      // In the graph it stands in the same note, and nothing says more than that.
      const words = await page.locator('.graph .edge-word').allInnerTexts();
      assert.ok(words.includes('same note'));
      for (const word of words) {
        assert.match(word, /^(same note|cites|depends on|replaced by)$/);
      }
      const said = await page
        .locator('.graph .card-slot:has(.card .text:text("accessibility review"))')
        .locator('> span')
        .textContent();
      assert.match(
        said,
        /^In the same note as “The launch is Friday\.” \(Current: Alice, 16 Dec 2026\)\.( Cites “[^”]*”\.)*$/,
      );
    }),
  );
}

check('the page that opens the prototypes does not give the answers away', async () => {
  const html = readFileSync(new URL('../prototype/index.html', import.meta.url), 'utf8');
  assert.doesNotMatch(html, /Thursday|Friday|Alice|Scout|launch/i);
});

check('both: the other view keeps the story, also the empty one', async () => {
  for (const [view, other] of [
    ['map', 'List first'],
    ['list', 'Map first'],
  ]) {
    await visit(view, '?story=empty', {}, async (page) => {
      await page.getByRole('link', { name: other }).click();
      await page.locator('html[data-ready]').waitFor();
      assert.equal(new URL(page.url()).search, '?story=empty');
      await page.getByRole('button', { name: 'See an example' }).waitFor();
    });
  }
});

check('map: a window has one layout, whatever its size was before', () =>
  visit('map', '', { viewport: { width: 740, height: 844 } }, async (page) => {
    const plane = () => page.evaluate(() => !!document.querySelector('.graph.plane'));
    for (const width of [700, 719, 720, 740, 752, 767]) {
      const seen = [];
      for (const from of [390, 1000]) {
        await page.setViewportSize({ width: from, height: 844 });
        await until('laid out', async () => (await plane()) === from > 720);
        await page.setViewportSize({ width, height: 844 });
        await page.waitForTimeout(150);
        seen.push(await plane());
      }
      assert.deepEqual(seen, [width >= 720, width >= 720], `${width}px`);
    }
  }),
);

check('both: the other view opens on the same selection', () =>
  visit('map', '', {}, async (page) => {
    await surface(page).getByRole('button', { name: FRIDAY }).click();
    const query = new URL(page.url()).search;
    // In a new tab too, which no click handler sees.
    const other = page.getByRole('link', { name: 'List first' });
    assert.equal(await other.getAttribute('href'), `list.html${query}`);
    await page.goBack();
    assert.equal(await other.getAttribute('href'), 'list.html');
    await page.goForward();
    await page.getByRole('link', { name: 'List first' }).click();
    await page.locator('html[data-ready]').waitFor();
    assert.equal(new URL(page.url()).search, query);
    assert.match(await heading(page).innerText(), FRIDAY);
  }),
);

// By the system, and by the page's own Motion control against the system.
const MOTION = [
  { system: 'reduce', chosen: null, moves: false },
  { system: 'no-preference', chosen: null, moves: true },
  { system: 'no-preference', chosen: 'reduce', moves: false },
  { system: 'reduce', chosen: 'full', moves: true },
];
for (const { system, chosen, moves } of MOTION) {
  const name = `system ${system}, chosen ${chosen ?? 'nothing'}`;
  check(`map: ${name}: the camera and a new card ${moves ? 'move' : 'do not move'}`, () =>
    visit('map', '?story=before', { reducedMotion: system }, async (page) => {
      if (chosen) await page.getByLabel('Motion').selectOption(chosen);
      const places = await page.evaluate(async () => {
        const card = [...document.querySelectorAll('.card')].find((c) =>
          c.innerText.includes('Thursday'),
        );
        const seen = new Set([card.parentElement.style.transform]);
        card.click();
        const end = performance.now() + 600;
        while (performance.now() < end) {
          await new Promise(requestAnimationFrame);
          seen.add(card.parentElement.style.transform);
        }
        return seen.size;
      });
      if (moves) assert.ok(places > 3, 'the camera travels');
      else assert.equal(places, 2, 'a jump: before and after');
      await panel(page).getByRole('button', { name: THURSDAY }).last().click();
      await correct(page, 'The launch is Friday.', 'Release check');
      const fades = await page
        .locator('.card.fresh')
        .evaluate((el) => getComputedStyle(el).animationName !== 'none');
      assert.equal(fades, moves, 'the new card fades in');
    }),
  );
}

check('tokens: every state is readable, light and dark', async () => {
  for (const colorScheme of ['light', 'dark']) {
    await visit('map', '', { colorScheme }, async (page) => {
      const low = await page.evaluate(() => {
        const probe = document.body.appendChild(document.createElement('i'));
        const rgb = (token) => {
          probe.style.color = `var(${token})`;
          return getComputedStyle(probe).color.match(/\d+/g).slice(0, 3).map(Number);
        };
        const light = (c) => {
          const [r, g, b] = c.map((v) =>
            v / 255 <= 0.04045 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4,
          );
          return 0.2126 * r + 0.7152 * g + 0.0722 * b;
        };
        const ratio = (a, b) => {
          const [x, y] = [light(rgb(a)), light(rgb(b))].sort((p, q) => q - p);
          return (x + 0.05) / (y + 0.05);
        };
        const out = [];
        for (const s of ['current', 'replaced', 'unconfirmed', 'pending', 'quiet']) {
          const text = ratio(`--state-${s}`, `--state-${s}-fill`);
          if (text < 4.5) out.push(`${s} text ${text.toFixed(2)}`);
        }
        for (const s of ['current', 'replaced', 'unconfirmed', 'pending', 'chosen']) {
          const edge = ratio(`--state-${s}-border`, '--surface');
          if (edge < 3) out.push(`${s} border ${edge.toFixed(2)}`);
        }
        return out;
      });
      assert.deepEqual(low, [], colorScheme);
      await axe(page, colorScheme);
      if (colorScheme === 'dark') await still(page, 'map-dark');
    });
  }
});

check('tokens: the proposal names no colour of its own', () => {
  const css = readFileSync(new URL('../prototype/state.css', import.meta.url), 'utf8');
  assert.doesNotMatch(css.replace(/\/\*[\s\S]*?\*\//g, ''), /#[0-9a-f]{3}|rgb|hsl/i);
});

let failed = 0;
const queue = [...checks];
await Promise.all(
  Array.from({ length: 6 }, async () => {
    for (let next = queue.shift(); next; next = queue.shift()) {
      const [name, run] = next;
      try {
        await run();
        console.log(`ok    ${name}`);
      } catch (error) {
        failed += 1;
        console.log(
          `FAIL  ${name}\n      ${String(error.message).split('\n').slice(0, 8).join('\n      ')}`,
        );
      }
    }
  }),
);
await browser.close();
server.close();
console.log(`${checks.length - failed} of ${checks.length} checks pass`);
process.exitCode = failed ? 1 : 0;
