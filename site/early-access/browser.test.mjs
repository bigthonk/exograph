// Is the closed form honest, does the open one send what the visitor agreed to and nothing
// else, and can every answer be read with a keyboard, on a phone and in both themes?
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { after, before, describe, test } from 'node:test';
import { agreement, committed, example, faults, startEndpoint, startSite } from './tests/mock.mjs';

const require = createRequire(new URL('../../ui/package.json', import.meta.url));
const { chromium } = require('@playwright/test');
const { default: AxeBuilder } = require('@axe-core/playwright');

const phone = { width: 390, height: 844 };
const closed = { ...committed, endpoint: null, operator: null, deletionContact: null, keepDays: null };
let browser;
before(async () => { browser = await chromium.launch(); });
after(() => browser.close());

/** The page with these settings. At the end, it must have asked for its own files and the
 *  endpoint only, and have left nothing typed in an address, the console or storage. */
async function visit(t, { settings, options = {}, policy, block, noisy = false, agreedTo } = {}) {
  const opened = [];
  let check = () => {};
  // One hook, so that nothing stays open when a check fails.
  t.after(async () => {
    try {
      await check();
    } finally {
      for (const each of opened.reverse()) await each.close();
    }
  });
  const endpoint = await startEndpoint(agreedTo);
  opened.push(endpoint);
  const site = await startSite(settings ?? { ...example, endpoint: endpoint.endpoint }, policy);
  opened.push(site);
  const context = await browser.newContext({ viewport: phone, reducedMotion: 'reduce', ...options });
  opened.push(context);
  const page = await context.newPage();
  page.setDefaultTimeout(5_000);
  const [asked, printed] = [[], []];
  page.on('request', request => asked.push(request.url()));
  page.on('console', message => printed.push(message.text()));
  page.on('pageerror', error => printed.push(String(error)));
  if (block) await context.route(block, route => route.abort());
  const address = `${site.origin}/early-access/`;
  await page.goto(address);
  check = async () => {
    const kept = await page.evaluate(() => [localStorage.length, sessionStorage.length, document.cookie]);
    const { cookies } = await context.storageState();
    assert.deepEqual(kept.concat(cookies), [0, 0, '']);
    for (const url of asked) {
      assert.ok(url.startsWith(site.origin) || url === endpoint.endpoint, url);
      assert.doesNotMatch(url, /[?#@]|%40/);
    }
    // The browser itself reports a failed request, by its address. Those tests say so.
    if (!noisy) assert.deepEqual(printed, []);
    assert.doesNotMatch(printed.join('\n'), /@example|incident/);
  };
  return { page, endpoint, site, address };
}

const posts = endpoint => endpoint.seen.filter(({ method }) => method === 'POST').map(({ body }) => JSON.parse(body));
const text = async locator => (await locator.innerText()).replace(/\s+/g, ' ').trim();
const outcome = (page, words) => page.locator('#outcome').filter({ hasText: words }).waitFor();
const press = async page => {
  await page.locator('#send').focus();
  await page.keyboard.press('Enter');
};
const inFocus = page => page.evaluate(() => document.activeElement.id);
async function answer(page, email = 'reader@example.test') {
  await page.getByLabel('Email address').fill(email);
  await page.getByRole('checkbox').check();
}

async function isClosed(page, address) {
  assert.ok(await page.getByText('This form isn’t open.').isVisible());
  assert.ok(await page.locator('#terms').isHidden());
  const controls = page.locator('form').locator('input, textarea, button');
  assert.equal(await controls.count(), 8);
  for (const control of await controls.all()) assert.ok(await control.isDisabled());
  await page.locator('#send').click({ force: true });
  await page.locator('#email').click({ force: true });
  await page.keyboard.type('reader@example.test');
  await page.keyboard.press('Enter');
  // A form can be sent without its button. Neither the script nor the policy lets it out.
  await page.locator('form').evaluate(form => form.requestSubmit());
  assert.equal(await page.locator('#email').inputValue(), '');
  assert.equal(page.url(), address);
}

// Each test has a browser context and servers of its own.
describe('the early-access page', { concurrency: 8 }, () => {
  test('without an endpoint the form is closed, says so and connects to nothing', async t => {
    const { page, endpoint, address } = await visit(t, { settings: closed, noisy: true });
    await isClosed(page, address);
    assert.ok(await page.getByText(/^Before it opens, this page will name/).isVisible());
    assert.deepEqual(endpoint.seen, []);
  });

  test('a form that is closed again still says how long answers are kept and who deletes them', async t => {
    // The words are in the page itself, so that no script has to work.
    for (const block of [undefined, '**/*.js']) {
      const { page, address } = await visit(t, { settings: { ...example, endpoint: null }, block, noisy: true });
      await isClosed(page, address);
      assert.equal(await text(page.locator('#kept')), 'If you sent us your answers while it was open, Example Operator '
        + 'keeps them for 90 days at most. To have them deleted sooner, write to privacy@example.test.');
      assert.equal(await page.locator('#kept a').getAttribute('href'), 'mailto:privacy@example.test');
    }
  });

  test('consent and answers do not come back with the page, where the terms may have changed', async t => {
    const { page, site, address } = await visit(t);
    const back = async () => {
      await page.goto(`${site.origin}/`);
      await page.goBack();
    };
    for (const way of [() => page.reload(), back]) {
      await answer(page);
      await page.getByLabel('Yes').check();
      await way();
      assert.equal(page.url(), address);
      assert.equal(await page.getByRole('checkbox').isChecked(), false);
      assert.ok(await page.getByLabel('I’d rather not say').isChecked());
      assert.equal(await page.getByLabel('Email address').inputValue(), '');
    }
  });

  test('half-made settings, a policy that does not fit and a missing script keep it closed', async t => {
    const real = { ...example, endpoint: 'https://interest.example.test/' };
    for (const how of [
      { settings: { ...real, deletionContact: null } },
      { settings: { ...real, deletionTested: null } },
      { settings: { ...real, apiKey: 'x' } },
      { settings: { ...real, endpoint: 'interest' } },
      { policy: "'none'" },
      { block: '**/settings.js' },
      { block: '**/interest.js' },
    ]) {
      const { page, address } = await visit(t, { ...how, noisy: true });
      await isClosed(page, address);
    }
  });

  test('without JavaScript the page can be read, and says that the form needs it', async t => {
    const context = await browser.newContext({ javaScriptEnabled: false, viewport: phone });
    const site = await startSite(closed);
    t.after(() => Promise.all([context.close(), site.close()]));
    const page = await context.newPage();
    await page.goto(`${site.origin}/early-access/`);
    assert.ok(await page.getByText('This form isn’t open.').isVisible());
    assert.ok(await page.getByText(/will also need JavaScript/).isVisible());
    assert.ok(await page.getByLabel('Email address').isDisabled());
    assert.ok(await page.locator('#send').isDisabled());
    for (const way of ['On your computer', 'On a server you run', 'On a server we run']) {
      assert.ok(await page.getByText(way, { exact: true }).isVisible());
    }
  });

  test('free use today and the idea of hosting are told apart', async t => {
    const { page } = await visit(t, { settings: closed });
    const [local, own, hosted] = await Promise.all((await page.locator('.ways > div').all()).map(text));
    assert.match(local, /^On your computer Available now, as a pre-alpha release\..*free.*no account or invitation/);
    assert.match(own, /^On a server you run Available now as a preview, also free\./);
    assert.match(hosted, /^On a server we run This is only an idea\. There is nothing to buy, no date/);
    // No amount of money, and nothing to buy with.
    assert.doesNotMatch(await text(page.locator('main')), /[$€£]|\bUSD|checkout|card number/i);
    assert.equal(await page.locator('a[href*="issues"]').count(), 0);
  });

  test('the open form sends the answers and the words agreed to, once and in the body only', async t => {
    const { page, endpoint, address } = await visit(t);
    assert.ok(await page.locator('#closed').isHidden());
    const terms = await text(page.locator('#terms'));
    for (const said of ['Example Operator, through 127.0.0.1.', '90 days at most', 'privacy@example.test', 'Nothing else.']) {
      assert.ok(terms.includes(said), said);
    }
    assert.equal(await page.locator('#terms a').getAttribute('href'), 'mailto:privacy@example.test');
    assert.match(await text(page.locator('#price')), /^Suppose it cost US\$10 per person a month\. .*It isn’t a price or an offer\.$/);
    assert.equal(await page.getByRole('checkbox').isChecked(), false);

    await answer(page, ' reader@example.test ');
    await page.getByLabel('What would you use it for?').fill('  Our incident notes  ');
    await page.getByLabel('Maybe').check();
    // Sent twice in a row, before the page can answer.
    await page.locator('form').evaluate(form => { form.requestSubmit(); form.requestSubmit(); });
    await outcome(page, 'We have your request. Thank you.');
    const [sent, ...more] = posts(endpoint);
    assert.deepEqual(more, []);
    assert.match(sent.id, /^[0-9a-f-]{36}$/);
    const agreedTo = `${terms} ${await page.locator('#agreement').evaluate(el => el.textContent.replace(/\s+/g, ' '))}`;
    assert.deepEqual(sent, {
      id: sent.id, email: 'reader@example.test', workflow: 'Our incident notes', wouldPay: 'maybe',
      askedAbout: 'US$10 per person a month', agreedTo,
    });
    const post = endpoint.seen.find(({ method }) => method === 'POST');
    assert.equal(post.url, '/interest');
    assert.equal(post.headers.referer, undefined);
    assert.equal(post.headers.cookie, undefined);

    const told = await text(page.locator('#outcome'));
    assert.match(told, /We keep it for 90 days at most\. To have it deleted sooner, write to privacy@example\.test\./);
    assert.match(told, /doesn’t reserve a place/);
    assert.equal(await inFocus(page), 'outcome');
    assert.ok(await page.locator('#questions').isHidden() && await page.locator('#send').isHidden());
    // Nothing typed is left in the page.
    assert.equal(await page.locator('#email').inputValue() + await page.locator('#workflow').inputValue(), '');
    assert.equal(page.url(), address);
  });

  test('an address and the consent are enough, and a question left alone is not sent', async t => {
    const { page, endpoint } = await visit(t);
    await answer(page);
    await page.keyboard.press('Tab');
    await page.keyboard.press('Enter');
    await outcome(page, 'We have your request.');
    assert.deepEqual(Object.keys(posts(endpoint)[0]), ['id', 'email', 'agreedTo']);
  });

  test('the page sends the same words of consent as the check of an endpoint', async t => {
    const agreedTo = agreement({ ...example, endpoint: 'http://127.0.0.1/' });
    const { page, endpoint } = await visit(t, { agreedTo });
    await answer(page);
    await page.locator('#send').click();
    await outcome(page, 'We have your request.');
    assert.equal(endpoint.saved[0].agreedTo, agreedTo);
  });

  test('without an amount to ask about, the page names none', async t => {
    const { page } = await visit(t, { settings: { ...example, endpoint: 'https://interest.example.test/', priceToAskAbout: null } });
    assert.ok(await page.locator('#terms').isVisible());
    assert.match(await text(page.locator('#price')), /^There is no price\./);
    assert.doesNotMatch(await text(page.locator('main')), /[$€£]/);
  });

  test('what is missing is said beside the field, which gets the focus', async t => {
    const { page, endpoint } = await visit(t);
    const [email, agree] = [page.getByLabel('Email address'), page.getByRole('checkbox')];
    await page.locator('#send').click();
    assert.equal(await inFocus(page), 'email');
    for (const [field, said] of [[email, /Enter an email address/], [agree, /Tick this box if you agree/]]) {
      assert.equal(await field.getAttribute('aria-invalid'), 'true');
      const notes = (await field.getAttribute('aria-describedby')).split(' ');
      assert.match(await text(page.locator('#' + notes.at(-1))), said);
    }
    await email.fill('reader@');
    await agree.check();
    await page.keyboard.press('Tab');
    await page.keyboard.press('Enter');
    assert.equal(await inFocus(page), 'email');
    assert.equal(await agree.getAttribute('aria-invalid'), null);
    await email.fill('reader@example.test');
    await agree.uncheck();
    await page.locator('#send').click();
    assert.equal(await inFocus(page), 'agree');
    assert.deepEqual(endpoint.seen, []);
    await agree.check();
    await page.locator('#send').click();
    await outcome(page, 'We have your request.');
    assert.equal(posts(endpoint).length, 1);
  });

  test('a request whose answer got lost is a duplicate when it is sent again', async t => {
    const { page, endpoint } = await visit(t, { noisy: true });
    await answer(page, 'lost@example.test');
    await page.locator('#send').click();
    await outcome(page, 'We can’t tell whether your request arrived.');
    assert.equal(await page.getByLabel('Email address').inputValue(), 'lost@example.test');
    await page.locator('#send').click();
    await outcome(page, 'We already had this request, so it is saved once.');
    assert.equal(await inFocus(page), 'outcome');
    assert.ok(await page.locator('#questions').isHidden());
    assert.equal(endpoint.saved.length, 1);
    const [first, second] = posts(endpoint);
    assert.deepEqual(second, first);
  });

  test('the promise to save once ends with a reload, and the page says so', async t => {
    const { page, endpoint } = await visit(t, { noisy: true });
    for (const tries of [1, 2]) {
      await answer(page, 'lost@example.test');
      await page.locator('#send').click();
      await outcome(page, 'If you send them again now, without changing them or reloading this page, they can’t be saved twice.');
      assert.equal(endpoint.saved.length, tries);
      await page.reload();
    }
  });

  test('changed answers are a new request, and an address that is known already is not given away', async t => {
    const { page, endpoint } = await visit(t, { noisy: true });
    await answer(page, 'lost@example.test');
    await page.locator('#send').click();
    await outcome(page, 'We can’t tell whether your request arrived.');
    await page.getByLabel('Yes').check();
    await page.locator('#send').click();
    // The mock loses the first answer to each request.
    await page.waitForFunction(() => !document.getElementById('send').disabled);
    const [first, second] = posts(endpoint);
    assert.notEqual(second.id, first.id);

    await page.reload();
    await answer(page);
    await page.locator('#send').click();
    await outcome(page, 'We have your request.');
    await page.reload();
    await answer(page);
    await page.locator('#send').click();
    await outcome(page, 'We have your request.');
  });

  test('the other status that a word may come with counts too', async t => {
    for (const [name, words] of [['stored', 'We have your request.'], ['conflict', 'We already had this request']]) {
      const { page, endpoint } = await visit(t, { noisy: true });
      await answer(page, `${name}@example.test`);
      await page.locator('#send').click();
      if (name === 'conflict') {
        await outcome(page, 'We can’t tell whether your request arrived.');
        await page.locator('#send').click();
      }
      await outcome(page, words);
      assert.ok(await page.locator('#questions').isHidden());
      assert.equal(endpoint.saved.length, 1);
    }
  });

  const told = {
    refused: 'The email address or another answer was refused.',
    unfit: 'The email address or another answer was refused.',
    unavailable: 'We can’t take requests right now.',
    busy: 'We can’t take requests right now.',
  };
  for (const name of Object.keys(faults)) {
    test(`the endpoint's answer "${name}" is told as it is, and the answers stay`, async t => {
      const { page, endpoint } = await visit(t, { noisy: true });
      // The page waits 15 seconds for an answer. The test does not.
      const waits = await page.evaluateHandle(() => {
        const asked = [];
        const wait = AbortSignal.timeout.bind(AbortSignal);
        AbortSignal.timeout = ms => { asked.push(ms); return wait(1_000); };
        return asked;
      });
      await answer(page, `${name}@example.test`);
      await page.getByLabel('What would you use it for?').fill('incident notes');
      await page.locator('#send').click();
      if (name === 'silent') {
        await outcome(page, 'Sending your request…');
        assert.equal(await inFocus(page), 'outcome');
        assert.ok(await page.locator('#send').isDisabled());
      }
      await page.locator('#outcome').filter({ hasText: told[name] ?? 'We can’t tell whether your request arrived.' })
        .waitFor();
      assert.deepEqual(await waits.jsonValue(), [15_000]);
      assert.equal(await inFocus(page), 'outcome');
      assert.equal(await page.getByLabel('What would you use it for?').inputValue(), 'incident notes');
      assert.ok(await page.getByRole('checkbox').isChecked());
      assert.ok(await page.locator('#send').isEnabled());
      // Redirects are not followed: the answers stay with the host that the page names.
      assert.ok(endpoint.seen.every(({ url }) => url === '/interest'));
      await page.keyboard.press('Tab');
      assert.equal(await inFocus(page), 'send');
    });
  }

  test('an endpoint that cannot be reached is an unclear answer too', async t => {
    const { page, endpoint } = await visit(t, { noisy: true });
    await endpoint.close();
    await answer(page);
    await page.locator('#send').click();
    await outcome(page, 'We can’t tell whether your request arrived.');
  });

  // Every state a reader can meet, in both themes.
  const states = {
    closed: { settings: closed, reach: async () => {} },
    'closed again': { settings: { ...example, endpoint: null }, reach: async () => {} },
    open: { reach: async () => {} },
    missing: { reach: press },
    received: {
      reach: async page => {
        await answer(page);
        await press(page);
        await outcome(page, 'We have your request.');
      },
    },
    duplicate: {
      noisy: true,
      reach: async page => {
        await answer(page, 'lost@example.test');
        await press(page);
        await outcome(page, 'We can’t tell whether your request arrived.');
        await press(page);
        await outcome(page, 'We already had this request');
      },
    },
    ...Object.fromEntries(Object.entries({
      broken: 'We can’t tell whether your request arrived.',
      refused: 'This try wasn’t saved.',
      unavailable: 'We can’t take requests right now.',
    }).map(([fault, words]) => [fault, {
      noisy: true,
      reach: async page => {
        await answer(page, `${fault}@example.test`);
        await press(page);
        await outcome(page, words);
      },
    }])),
    sending: {
      reach: async page => {
        await answer(page, 'silent@example.test');
        await press(page);
        await outcome(page, 'Sending your request…');
      },
    },
  };
  for (const [name, { reach, ...how }] of Object.entries(states)) {
    for (const colorScheme of ['light', 'dark']) {
      test(`${name}, ${colorScheme}: nothing is cut off, axe finds nothing and the focus can be seen`, async t => {
        const { page } = await visit(t, { ...how, options: { colorScheme } });
        await reach(page);
        if (await inFocus(page)) await seesFocus(page);
        for (const size of ['100%', '200%']) {
          await page.evaluate(size => { document.documentElement.style.fontSize = size; }, size);
          for (const width of [320, 390, 768, 1280]) {
            await page.setViewportSize({ width, height: 844 });
            assert.deepEqual(await spills(page), [], `at ${width}, text ${size}`);
          }
        }
        await page.evaluate(() => { document.documentElement.style.fontSize = ''; });
        for (const width of [390, 1280]) {
          await page.setViewportSize({ width, height: 844 });
          const { violations } = await new AxeBuilder({ page }).analyze();
          assert.deepEqual(violations.map(v => [v.id, v.nodes.map(n => n.target.join(' '))]), []);
        }
        // Radio buttons of one question are one stop.
        const stops = await page.evaluate(() => [...document.querySelectorAll('a[href], input, textarea, button')]
          .filter(el => el.checkVisibility() && !el.matches(':disabled') && !(el.type === 'radio' && !el.checked)).length);
        assert.ok(stops >= 6);
        const reached = new Set();
        // Start at the first stop, wherever the focus was.
        await page.locator('.skip').focus();
        await page.keyboard.press('Tab');
        await page.keyboard.press('Shift+Tab');
        for (let i = 0; i < stops; i++) {
          reached.add(await seesFocus(page));
          await page.keyboard.press('Tab');
        }
        assert.equal(reached.size, stops);
      });
    }
  }

  test('the edges of the fields stand out from the page', async t => {
    for (const colorScheme of ['light', 'dark']) {
      const { page } = await visit(t, { options: { colorScheme } });
      for (const id of ['email', 'workflow']) {
        const ratio = await page.locator('#' + id).evaluate(el => {
          const light = color => color.match(/[\d.]+/g).slice(0, 3).map(part => part / 255)
            .map(part => (part <= 0.04045 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4))
            .reduce((sum, part, i) => sum + part * [0.2126, 0.7152, 0.0722][i], 0);
          const [low, high] = [getComputedStyle(el).borderTopColor, getComputedStyle(document.body).backgroundColor]
            .map(light).sort((x, y) => x - y);
          return (high + 0.05) / (low + 0.05);
        });
        assert.ok(ratio >= 3, `${id}, ${colorScheme}: ${ratio.toFixed(1)}:1`);
      }
    }
  });
});

// Text and boxes that reach past the sides of the screen, or text wider than its box. The style
// sheet clips the body, so the page's scroll width would not show them.
const spills = page => page.evaluate(() => {
  const out = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode;
    const element = node.nodeType === Node.TEXT_NODE ? node.parentElement : node;
    if (!element.checkVisibility() || element.closest('.skip, .hidden')) continue;
    let rects = [element.getBoundingClientRect()];
    const box = element.closest('.notice, #outcome, button, label')?.getBoundingClientRect();
    const [left, right] = [Math.max(0, box?.left ?? 0), Math.min(innerWidth, box?.right ?? innerWidth)];
    if (node !== element) {
      const range = document.createRange();
      range.selectNodeContents(node);
      rects = [...range.getClientRects()];
    }
    if (rects.some(r => r.width > 0 && (r.left < left - 1 || r.right > right + 1))) {
      out.push(`${element.tagName}: ${element.textContent.trim().slice(0, 40)}`);
    }
  }
  return out;
});

// The element with the focus is on the screen, uncovered, with a ring that stands out.
async function seesFocus(page) {
  const { name, ring, shown, where } = await page.evaluate(() => {
    const el = document.activeElement;
    const [line] = el.getClientRects();
    const { outlineStyle, outlineWidth, outlineColor } = getComputedStyle(el);
    let around = el.parentElement;
    const ground = () => getComputedStyle(around).backgroundColor;
    while (around.parentElement && ground() === 'rgba(0, 0, 0, 0)') around = around.parentElement;
    const light = color => color.match(/[\d.]+/g).slice(0, 3).map(part => part / 255)
      .map(part => (part <= 0.04045 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4))
      .reduce((sum, part, i) => sum + part * [0.2126, 0.7152, 0.0722][i], 0);
    const [low, high] = [light(outlineColor), light(ground())].sort((x, y) => x - y);
    return {
      name: `${[...document.querySelectorAll('*')].indexOf(el)} ${el.id || el.outerHTML.slice(0, 80)}`,
      ring: outlineStyle === 'solid' && outlineColor.startsWith('rgb(') && parseFloat(outlineWidth) >= 3
        ? (high + 0.05) / (low + 0.05) : 0,
      where: `${Math.round(line.top)} to ${Math.round(line.bottom)} of ${innerHeight}`,
      shown: line.top >= 0 && line.bottom <= innerHeight
        && el.contains(document.elementFromPoint((line.left + line.right) / 2, (line.top + line.bottom) / 2)),
    };
  });
  assert.ok(shown, `${name}: out of sight, ${where}`);
  assert.ok(ring >= 3, `${name}: a ring of ${ring.toFixed(1)}:1`);
  return name;
}
