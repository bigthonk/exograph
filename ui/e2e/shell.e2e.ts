// Issue 34: "Single binary (`exograph ui`) launches and serves the full UI with zero
// external runtime dependencies." Design spec sections 1, 12 and 14.

import { issue, startHosted } from './support/exograph.ts';
import { expect, open, test } from './support/classic.ts';

test.describe('the single binary', () => {
  test('serves every file of the UI itself, under its policy, and nothing from elsewhere', async ({
    page,
    world,
  }) => {
    const origins = new Set<string>();
    page.on('request', (request) => origins.add(new URL(request.url()).origin));
    const response = await page.goto(world.alice.link('/atlas'));
    expect(response?.status()).toBe(200);
    const headers = response?.headers() ?? {};
    expect(headers['content-security-policy']).toBe(
      "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'",
    );
    expect(headers['referrer-policy']).toBe('no-referrer');
    await expect(page.getByRole('heading', { level: 1, name: 'Atlas' })).toBeVisible();
    await expect(page.getByRole('tree', { name: 'Vaults you can read' })).toBeVisible();
    // Visit every view, so each lazily loaded chunk is fetched too.
    for (const name of ['Search', 'Inspector', 'Activity', 'Review', 'Status', 'Setup']) {
      await page.getByRole('navigation', { name: 'Views' }).getByRole('link', { name }).click();
      await expect(page.getByRole('heading', { level: 1, name })).toBeVisible();
    }
    expect([...origins]).toEqual([world.alice.origin]);
    const licences = await page.request.get(`${world.alice.origin}/licenses.txt`);
    expect(licences.status()).toBe(200);
    expect(await licences.text()).toContain('react');
  });

  test('takes the token out of the address bar and keeps it out of local storage', async ({
    page,
    world,
  }) => {
    await open(page, world.alice, '/status');
    expect(page.url()).not.toContain('token');
    const stored = await page.evaluate(() => ({
      session: Object.values(sessionStorage as Record<string, string>),
      local: Object.values(localStorage as Record<string, string>),
      cookie: document.cookie,
    }));
    expect(stored.session).toContain(world.alice.token);
    expect(stored.local.join(' ')).not.toContain(world.alice.token);
    expect(stored.cookie).not.toContain(world.alice.token);
    // A reload of the same tab keeps working from session storage.
    await page.reload();
    await expect(page.getByRole('heading', { level: 1, name: 'Status' })).toBeVisible();
    await expect(page.getByText('person:alice').first()).toBeVisible();
  });

  test('without the token a fresh tab gets the sign-in page and no data', async ({
    page,
    world,
  }) => {
    const requested = `${world.alice.origin}/atlas?vault=org`;
    await page.goto(requested);
    await expect(page.getByRole('textbox')).toBeVisible();
    await expect(page.getByRole('tree')).toHaveCount(0);
    const refused = await page.request.get(`${world.alice.origin}/api/session`);
    expect(refused.status()).toBe(401);
    await expect(page.getByText(/Each tab has its own sign-in/)).toBeVisible();
    await page.getByLabel('Token').fill(world.alice.link());
    await page.getByRole('button', { name: 'Sign in' }).click();
    await expect(page.getByRole('tree', { name: 'Vaults you can read' })).toBeVisible();
    await expect(page).toHaveURL(requested);
  });

  test('links open signed in only on the local server', async ({ page, world, mode }) => {
    await open(page, world.alice, '/search?q=Kestrelquill');
    // Observe the destination before the app can remove a token from its address.
    type NewTab = typeof window & { initial: { href: string; hasOpener: boolean } };
    await page.context().addInitScript(() => {
      (window as NewTab).initial = { href: location.href, hasOpener: window.opener !== null };
    });
    const hit = page.getByRole('link', { name: /Vendor shortlist|vendor-shortlist/ }).first();
    const status = page
      .getByRole('navigation', { name: 'Views' })
      .getByRole('link', { name: 'Status' });
    for (const [link, heading] of [
      [hit, 'Inspector'],
      [status, 'Status'],
    ] as const) {
      const href = await link.evaluate((a: HTMLAnchorElement) => a.href);
      expect(href).not.toContain(world.alice.token);
      for (const middle of [false, true]) {
        const count = page.context().pages().length;
        const opened = page.context().waitForEvent('page');
        await link.click(middle ? { button: 'middle' } : { modifiers: ['ControlOrMeta'] });
        const tab = await opened;
        await expect(
          tab.getByRole('heading', {
            level: 1,
            name: mode === 'local' ? heading : 'Sign in to the inspector',
            exact: true,
          }),
        ).toBeVisible();
        await expect(tab).toHaveURL(href);
        const initial = await tab.evaluate(() => (window as NewTab).initial);
        expect(initial.hasOpener).toBe(false);
        expect(initial.href).not.toContain(world.alice.token);
        if (mode === 'local') {
          expect(initial.href.slice(0, href.length)).toBe(href);
          expect(initial.href.slice(href.length)).toMatch(/^#exograph-tab=[a-f0-9-]{36}$/);
        } else {
          expect(initial.href).toBe(href);
        }
        expect(page.context().pages()).toHaveLength(count + 1);
        await tab.close();
        if (mode === 'local' && heading === 'Status' && middle) {
          // Even the temporary address cannot sign another tab in a second time.
          const replay = await page.context().newPage();
          await replay.goto(initial.href);
          await expect(
            replay.getByRole('heading', { name: 'Sign in to the inspector' }),
          ).toBeVisible();
          await expect(replay).toHaveURL(href);
          // A printed link can arrive while the tab waits for a missing sender.
          await replay.goto(initial.href);
          await replay.reload();
          await expect(replay.getByText('Opening the inspector')).toBeVisible();
          await replay.evaluate((token) => {
            location.hash = `token=${token}`;
          }, world.alice.token);
          await expect(replay.getByRole('heading', { level: 1, name: 'Status' })).toBeVisible();
          await expect(replay).toHaveURL(href);
          await replay.close();
        }
      }
    }
    await expect(page.getByRole('heading', { level: 1, name: 'Search' })).toBeVisible();

    if (mode === 'local') {
      // A tab can have visited another origin before opening the local inspector.
      // Its hosted credential must not follow the local link into another tab.
      const hosted = await startHosted(world.root);
      try {
        await page.goto(`${hosted.origin}/status#token=${issue(world.root, 'person:alice')}`);
        await expect(page.getByRole('heading', { level: 1, name: 'Status' })).toBeVisible();
        await open(page, world.alice, '/search');
        const opened = page.context().waitForEvent('page');
        await status.click({ button: 'middle' });
        const tab = await opened;
        await expect(tab.getByRole('heading', { level: 1, name: 'Status' })).toBeVisible();
        await tab.goto(`${hosted.origin}/status`);
        await expect(tab.getByRole('heading', { name: 'Sign in to the inspector' })).toBeVisible();
        await tab.close();
      } finally {
        await hosted.stop();
      }

      // First disable the channel in a new tab alone. Then try both ways in
      // which the browser can refuse the source tab access to the API.
      for (const blocked of ['destination', 'missing', 'denied']) {
        function disableChannel(denied: boolean) {
          function BlockedChannel() {
            throw new DOMException('Channel blocked', 'SecurityError');
          }
          Object.defineProperty(window, 'BroadcastChannel', {
            value: denied ? BlockedChannel : undefined,
            configurable: true,
          });
        }
        if (blocked === 'destination') await page.context().addInitScript(disableChannel, true);
        else await page.evaluate(disableChannel, blocked === 'denied');
        const opened = page.context().waitForEvent('page');
        await status.click({ modifiers: ['ControlOrMeta'] });
        const tab = await opened;
        await tab.getByLabel('Token').fill(world.alice.link());
        const initial = await tab.evaluate(() => (window as NewTab).initial);
        expect(initial.href.includes('#exograph-tab=')).toBe(blocked === 'destination');
        await expect(tab).toHaveURL(`${world.alice.origin}/status`);
        await tab.getByRole('button', { name: 'Sign in' }).click();
        await expect(tab.getByRole('heading', { level: 1, name: 'Status' })).toBeVisible();
        await expect(tab).toHaveURL(`${world.alice.origin}/status`);
        await tab.close();
      }
    }
  });

  test('first load: the shell answers the palette chord within 1.5s, the 1,200-note fit view within 3s', async ({
    page,
    world,
  }) => {
    const started = Date.now();
    // The atlas's frame probe (perf=1) says when the canvas has drawn a frame.
    await page.goto(world.alice.link('/atlas?perf=1'));
    await expect(page.getByRole('heading', { level: 1, name: 'Atlas' })).toBeVisible();
    await page.keyboard.press('ControlOrMeta+k');
    await expect(
      page.getByRole('combobox', { name: 'Search commands, views and notes' }),
    ).toBeFocused();
    const shell = Date.now() - started;
    await page.keyboard.press('Escape');
    // The fit view: the 1,200-note vault is in the page, and the canvas has drawn.
    await expect(
      page.getByRole('treeitem', { name: /^team\/platform, 1,?200 notes/ }),
    ).toBeVisible();
    await page.waitForFunction(
      () =>
        ((window as { __exographAtlasPerf?: { frames: number[] } }).__exographAtlasPerf?.frames
          .length ?? 0) > 0,
      undefined,
      { polling: 'raf' },
    );
    const fit = Date.now() - started;
    test
      .info()
      .annotations.push({ type: 'timing', description: `shell ${shell} ms, fit view ${fit} ms` });
    expect(shell).toBeLessThan(1500);
    expect(fit).toBeLessThan(3000);
  });

  test('JavaScript as sent: the shell within 180 KiB and the atlas chunk within 120 KiB, compressed', async ({
    page,
    world,
  }) => {
    const scripts: Array<{ name: string; bytes: Promise<number>; encoding: string }> = [];
    page.on('response', (response) => {
      const url = new URL(response.url());
      if (!/^text\/javascript\b/i.test(response.headers()['content-type'] ?? '')) return;
      scripts.push({
        name: url.pathname.split('/').pop() ?? '',
        encoding: response.headers()['content-encoding'] ?? 'identity',
        bytes: response
          .request()
          .sizes()
          .then((sizes) => sizes.responseBodySize),
      });
    });
    await page.goto(world.alice.link('/atlas'));
    await expect(page.getByRole('tree', { name: 'Vaults you can read' })).toBeVisible();
    const sized = await Promise.all(scripts.map(async (s) => ({ ...s, bytes: await s.bytes })));
    const atlas = sized.filter((s) => s.name.startsWith('AtlasPage'));
    const shell = sized.filter((s) => !s.name.startsWith('AtlasPage'));
    const kib = (list: typeof sized) => list.reduce((n, s) => n + s.bytes, 0) / 1024;
    test.info().annotations.push({
      type: 'bytes',
      description: `shell ${kib(shell).toFixed(1)} KiB, atlas ${kib(atlas).toFixed(1)} KiB, as sent (${sized.map((s) => `${s.name} ${s.encoding}`).join(', ')})`,
    });
    expect(atlas.length).toBeGreaterThan(0);
    // The build keeps a gzip copy of every file of 1 KiB or more (scripts/postbuild.mjs).
    for (const s of sized.filter((f) => f.bytes >= 1024)) expect(s.encoding, s.name).toBe('gzip');
    expect(kib(shell)).toBeLessThanOrEqual(180);
    expect(kib(atlas)).toBeLessThanOrEqual(120);
  });
});
