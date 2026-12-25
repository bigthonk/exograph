// Walk the Pages export. Map even absolute social URLs to local bytes.
import assert from 'node:assert/strict';
import { readdirSync } from 'node:fs';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { test } from 'node:test';

const require = createRequire(new URL('../../../ui/package.json', import.meta.url));
const { chromium, expect } = require('@playwright/test');
const site = join(process.env.REHEARSAL, 'site');
const home = 'https://exograph.ai/';
const repo = 'https://github.com/bigthonk/exograph';
const files = new Map(readdirSync(site, { recursive: true, withFileTypes: true })
  .filter(entry => entry.isFile()).map(entry => {
    const path = join(entry.parentPath, entry.name);
    return [new URL(path.slice(site.length + 1), home).href, path];
  }));
files.set(home, files.get(home + 'index.html'));

for (const mobile of [true, false]) {
  const viewport = mobile ? { width: 390, height: 844 } : { width: 1280, height: 800 };
  for (const scripts of [true, false]) {
    test(`from the social card at ${viewport.width}px, scripts ${scripts}`, async t => {
      const browser = await chromium.launch();
      t.after(() => browser.close());
      const context = await browser.newContext({
        viewport, isMobile: mobile, hasTouch: mobile, javaScriptEnabled: scripts,
        reducedMotion: 'reduce', serviceWorkers: 'block', offline: true,
      });
      const errors = [];
      await context.route('**/*', route => {
        const request = route.request();
        const path = files.get(request.url());
        if (path && request.method() === 'GET') return route.fulfill({ path });
        errors.push(request.resourceType());
        return route.abort();
      });
      const page = await context.newPage();
      page.setDefaultTimeout(5000);
      page.on('pageerror', () => errors.push('script'));
      const link = name => page.getByRole('link', { name, exact: true });
      const button = name => page.getByRole('button', { name, exact: true });
      async function activate(control) {
        await expect(control).toBeVisible();
        if (mobile) await control.tap();
        else await control.press('Enter');
      }

      // Simulate a shared link using the actual Open Graph fields, without a social account.
      const crawler = await context.newPage();
      await crawler.goto(home);
      const meta = key => crawler.locator(`meta[property="og:${key}"]`).getAttribute('content');
      assert.equal(await meta('url'), home);
      assert.match(await meta('description'), /fictional handoff.*explicitly record/);
      assert.equal(await meta('image'), home + 'social/card.png');
      assert.equal(await meta('image:alt'), 'The model is one node.');
      await page.setContent('<a><img></a>');
      await page.evaluate(({ url, image, alt }) => {
        document.querySelector('a').href = url;
        const img = document.querySelector('img');
        img.src = image;
        img.alt = alt;
        img.style.maxWidth = '100%';
      }, { url: await meta('url'), image: await meta('image'), alt: await meta('image:alt') });
      await crawler.close();
      await page.locator('img').evaluate(img => img.decode());
      await activate(link('The model is one node.'));
      await expect(page).toHaveURL(home);

      await expect(page.getByText(/Fictional launch with a simulated reader/)).toBeVisible();
      await expect(page.getByText(/Managed hosting is proposed. Sign-ups are closed./)).toBeVisible();
      await activate(link('Explore the demo'));
      await expect(page.getByText('Fictional replay')).toBeVisible();
      await expect(page.getByText(/Release 0.1.0 doesn’t include Atlas/)).toBeVisible();
      if (scripts) {
        await activate(button('Correction'));
        await expect(page.getByRole('status')).toContainText('Alice · stated');
        await activate(button('Handoff'));
        await expect(page.locator('#summary')).toContainText('in a new session');
        await activate(button('Launch on Friday'));
        await expect(page.getByRole('status')).toContainText('Launch on Friday replaces Launch on Thursday');
        await activate(button('Rollout call'));
        await expect(page.locator('#excerpt')).toContainText(/Theo:.*Thursday evening.*Alice:.*Friday/s);
        await activate(link('Try the original demo'));
        await activate(button('Move launch to Friday'));
        // Inspect before the next tap. The same button ignores double clicks.
        await activate(page.getByText('Inspect evidence'));
        await expect(page.locator('#evidence')).toBeVisible();
        await expect(page.locator('#evidence')).toContainText('Review checklist');
        await activate(button('Switch reader'));
        await expect(page.locator('#complete')).toBeVisible();
        await expect(page.getByRole('status')).toContainText(/Friday.*Alice.*Unconfirmed.*Handoff complete/s);
      } else {
        await expect(page.locator('#fallback')).toBeVisible();
        await expect(page.locator('#fallback')).toContainText(/rollout call.*Friday.*Relay.*Thursday as history/s);
      }
      await activate(link('Install Exograph'));
      await expect(page.locator('#install')).toBeInViewport();
      await expect(page.getByText(/For Atlas, build the candidate/)).toBeVisible();
      await expect(page.locator('#install')).toContainText(`curl -fsSL ${repo}/releases/latest/download/install.sh | sh`);
      await activate(page.locator('#install').getByRole('link', { name: 'quickstart' }));
      await expect(link('release installer')).toHaveAttribute('href', repo + '/releases/download/v0.1.0/install.sh');
      await expect(page.locator('#recall .answer')).toContainText(/Friday.*Alice.*Thursday/s);
      await expect(page.getByText('Candidate only.', { exact: true })).toBeVisible();
      await activate(link('Exograph'));
      await expect(link('Report a problem')).toBeVisible();
      await expect(link('Report a problem')).toHaveAttribute('href', repo + '/issues');
      await expect(link('Security')).toBeVisible();
      await expect(link('Security')).toHaveAttribute('href', repo + '/blob/main/SECURITY.md');
      await activate(page.locator('footer').getByRole('link', { name: 'Early access' }));
      await expect(page.getByText(/This is only an idea/)).toBeVisible();
      await expect(page.locator('#closed')).toBeVisible();
      await expect(page.locator('form :is(input, textarea, select, button):enabled')).toHaveCount(0);
      await expect(page.getByRole('textbox', { name: /Email address/ })).toBeDisabled();
      await expect(page.locator('form button[type=submit]')).toBeDisabled();
      await expect(page.locator('meta[http-equiv="Content-Security-Policy"]'))
        .toHaveAttribute('content', /connect-src 'none'/);
      assert.deepEqual(errors, []);
    });
  }
}
