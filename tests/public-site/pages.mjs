// What every page owes a visitor, whichever page it is: links that lead somewhere, the
// section a link names, a readable layout in both colours, and the keyboard.
import { modes, settle, visit } from './browser.mjs';
import { judge, look, production } from './links.mjs';

const [, , desktop] = modes;

/** The address of `url` on the site under test, for a link that names the real site. */
export const onSite = (site, url) =>
  url.startsWith(production) ? site.base + url.slice(production.length) : url;

/** `scenarios/` for any way to write that page's address, or undefined for another site. */
export function routeOf(site, url) {
  const { origin, pathname } = new URL(url);
  const address = origin + pathname;
  if (!address.startsWith(site.base)) return undefined;
  return address.slice(site.base.length).replace(/(^|\/)index\.html$/, '$1');
}

const read = () => {
  const all = (selector) => [...document.querySelectorAll(selector)];
  const name = (node) => (node.innerText || node.getAttribute('aria-label') || '').trim();
  const meta = (key) =>
    all(`meta[property="${key}"], meta[name="${key}"]`).map((node) => node.content);
  return {
    links: all('a[href], area[href]').map((node) => ({ url: node.href, name: name(node) })),
    // Files named in the head, such as the icon, that the browser may not ask for.
    files: all('link[href]:not([rel~=canonical])').map((node) => node.href),
    // The script that a printed command would download and run. It is looked up, never run.
    // Other printed addresses are examples, such as a server the reader has yet to start.
    commands: all('pre').flatMap((node) =>
      [
        ...node.textContent.matchAll(
          /\bcurl\s[^\n|]*?(https?:\/\/[^\s"'|]+)[^\n|]*\|\s*(?:sudo\s+)?(?:ba|z)?sh\b/g,
        ),
      ].map(([, url]) => url),
    ),
    canonical: all('link[rel~=canonical]').map((node) => node.href),
    address: meta('og:url'),
    image: [...meta('og:image'), ...meta('twitter:image')],
    social: ['og:title', 'og:description'].filter((key) => !meta(key).some(Boolean)),
    data: all('script[type="application/ld+json"]').map((node) => node.textContent),
  };
};

async function checkAddresses(site, route, page) {
  const url = site.base + route;
  const own = production + route;
  const same = (what, found) => {
    if (found !== own) site.report.fail('canonical', url, `${what} ${own}`, found);
  };
  for (const found of page.canonical) same('a canonical link to', found);
  for (const found of page.address) same('an og:url of', found);
  for (const text of page.data) {
    try {
      const data = JSON.parse(text);
      if (data.url) same('structured data that gives', data.url);
    } catch {
      site.report.fail('canonical', url, 'structured data that parses', 'invalid JSON');
    }
  }
  for (const image of page.image) {
    const expected = `a picture at ${production}`;
    if (!image.startsWith(production)) {
      site.report.fail('canonical', url, expected, image);
      continue;
    }
    const { problem, status, type } = await look(onSite(site, image), site.options);
    if (problem || status !== 200 || !type.startsWith('image/')) {
      const observed = problem ?? `HTTP ${status}, ${type || 'no type'}`;
      site.report.fail('canonical', url, expected, `${observed} for ${image}`);
    }
  }
  if (route !== '') return;
  const missing = [...page.social];
  if (!page.canonical.length) missing.push('a canonical link');
  if (!page.address.length) missing.push('og:url');
  if (!page.image.length) missing.push('og:image');
  if (missing.length) {
    site.report.fail('canonical', url, 'what a shared link shows', `no ${missing.join(', no ')}`);
  }
}

/**
 * Follows the links from the pages every visitor is promised, the sitemap and `extra`.
 * Returns the pages found, each with its links, by route.
 */
export async function crawl(site, extra = []) {
  const { base, report, options } = site;
  const absent = await look(`${base}a-page-that-is-not-there/`, options);
  if (absent.status !== 404) {
    const observed = absent.problem ?? `HTTP ${absent.status}`;
    report.fail(
      'link',
      `${base}a-page-that-is-not-there/`,
      'HTTP 404 for a wrong address',
      observed,
    );
  }
  const queue = ['', 'demo/', 'scenarios/', ...extra].map((r) => ({
    url: base + r,
    from: 'the site',
  }));

  const sitemap = await look(`${base}sitemap.xml`, options);
  if (sitemap.status === 200) {
    const listed = [...sitemap.body.matchAll(/<loc>\s*([^<]*?)\s*<\/loc>/g)].map(([, url]) => url);
    if (!listed.length) report.fail('sitemap', sitemap.url, 'pages', 'no <loc> in it');
    for (const url of listed) {
      if (url.startsWith(production)) queue.push({ url: onSite(site, url), from: 'sitemap.xml' });
      else report.fail('sitemap', sitemap.url, `addresses at ${production}`, url);
    }
  } else if (sitemap.status === 404) {
    report.notes.push('there is no sitemap.xml yet, so an unlinked page is not looked for');
  } else {
    const observed = sitemap.problem ?? `HTTP ${sitemap.status}`;
    report.fail('sitemap', `${base}sitemap.xml`, 'a sitemap or HTTP 404', observed);
  }

  const pages = new Map();
  const others = new Map();
  const seen = new Set();
  for (const { url: link, from, why } of queue) {
    const source = why ? `${from} (${why.replace(/\s+/g, ' ')})` : from;
    if (/^(mailto|tel):/.test(link)) continue;
    if (!/^https?:\/\/./.test(link) || !URL.canParse(link)) {
      report.fail('link', base, 'links a browser can open', `${link}, linked from ${source}`);
      continue;
    }
    const url = onSite(site, link);
    const route = routeOf(site, url);
    if (route === undefined) {
      if (!others.has(link)) others.set(link, source);
      continue;
    }
    const address = url.split('#')[0];
    if (seen.has(address)) continue;
    seen.add(address);
    const found = await look(address, options);
    const landed = found.url && routeOf(site, found.url);
    if (found.problem || found.status !== 200 || landed === undefined) {
      const left = found.status === 200 ? `it leaves the site for ${found.url}` : undefined;
      const observed = found.problem ?? left ?? `HTTP ${found.status}`;
      report.fail('link', address, `HTTP 200, for the link from ${source}`, observed);
      continue;
    }
    if (!found.type.startsWith('text/html') || pages.has(landed)) continue;
    pages.set(landed, { links: [] });
    await visit(site, desktop, 'page', base + landed, async (page) => {
      const contents = await page.evaluate(read);
      pages.set(landed, contents);
      const add = (next, why) => queue.push({ url: next, from: base + landed, why });
      for (const { url: next, name } of contents.links) add(next, `"${name}"`);
      for (const file of contents.files) add(file, 'a file its head names');
      for (const command of contents.commands) add(command, 'a command it prints');
      await checkAddresses(site, landed, contents);
    });
  }
  report.count('pages', pages.size);
  report.count('addresses on the site', seen.size);
  return { pages, others };
}

export async function checkOtherSites(site, others) {
  if (!site.online) {
    if (others.size) site.report.notes.push(`${others.size} links to other sites were not read`);
    return;
  }
  for (const [url, from] of others) {
    const { state, reason } = await judge(url, site.options);
    if (state === 'unverified') site.report.unverified.push({ url, reason, from });
    if (state === 'broken') {
      site.report.fail('link', url, `a page, for the link from ${from}`, reason);
    }
  }
  site.report.count('links to other sites', others.size);
}

/** Waits for the page at `place`, a route with or without a section. Answers where it is if not. */
export const arrived = (site, page, place) =>
  settle(async () => {
    const url = page.url();
    if (routeOf(site, url) + new URL(url).hash !== place) return `the visitor is at ${url}`;
    // The address changes before the new page's scripts have run.
    await page.waitForLoadState();
  });

/** What keeps a visitor from the section the address names, or nothing. */
export const hiddenTarget = (page) =>
  settle(() =>
    page.evaluate(() => {
      const id = decodeURIComponent(location.hash.slice(1));
      const target = document.getElementById(id) ?? document.getElementsByName(id)[0];
      // Browsers take #top for the start of the page.
      if (!target && id.toLowerCase() === 'top') return;
      if (!target) return 'the page has no such section';
      const shut = target.closest('details:not([open])');
      if (shut) return 'the section is inside a closed disclosure';
      if (!target.checkVisibility({ visibilityProperty: true, opacityProperty: true })) {
        return 'the section is hidden';
      }
      const { top, bottom } = target.getBoundingClientRect();
      if (bottom < 0 || top >= innerHeight) return 'the section is outside the window';
    }),
  );

/** The stories page picks a story by the address, which names no element. */
export const wrongStory = (page) =>
  settle(async () => {
    const shown = await page.evaluate(() => ({
      asked: location.hash,
      current: document.querySelector('nav a[aria-current="true"]')?.hash,
      title: document.querySelector('article h2')?.checkVisibility(),
    }));
    if (!shown.title) return 'no story is shown';
    if (shown.current !== shown.asked) return `the story shown is ${shown.current ?? 'unnamed'}`;
  });

/** Every link to a section must show it, both from a click and as an address opened anew. */
export async function checkSections(site, pages) {
  const opened = new Set();
  for (const [route, { links }] of pages) {
    for (const { url, name } of links) {
      const target = onSite(site, url);
      const { hash } = URL.canParse(target) ? new URL(target) : {};
      let goal = hash && routeOf(site, target);
      // The host adds the slash to a folder's address.
      if (goal && !pages.has(goal)) goal += '/';
      if (goal === undefined || !hash || !pages.has(goal)) continue;
      const problem = goal === 'scenarios/' ? wrongStory : hiddenTarget;
      const expected = `the section ${hash} in view`;
      const address = site.base + goal + hash;
      for (const mode of [modes[0], desktop]) {
        const once = (key) => !opened.has(key) && opened.add(key);
        if (once(`${mode.name} ${address}`)) {
          await visit(site, mode, 'section-opened', address, (page, expect) =>
            expect(expected, () => problem(page)),
          );
          site.report.count('sections opened');
        }
        // A link that names the real site in full would leave an export. It was opened above.
        if (routeOf(site, url) === undefined) continue;
        if (!once(`${mode.name} ${route} ${url}`)) continue;
        await visit(site, mode, 'section-clicked', site.base + route, async (page, expect) => {
          const index = await page.evaluate(
            (href) =>
              [...document.querySelectorAll('a[href]')].findIndex(
                (node) =>
                  node.href === href &&
                  node.checkVisibility({ visibilityProperty: true }) &&
                  node.getBoundingClientRect().bottom > 0,
              ),
            url,
          );
          // A link that only shows later, or on focus above the page as the skip link does,
          // belongs to a journey (journeys.mjs).
          if (index < 0) return;
          site.report.count('sections clicked');
          await expect(`${expected}, from a click on "${name}"`, async () => {
            await page.locator('a[href]').nth(index).click();
            return (await arrived(site, page, goal + hash)) ?? problem(page);
          });
        });
      }
    }
  }
}

/** What sticks out of the window sideways. `body` may clip it, which only hides the loss. */
const overflow = (width) => {
  const clipped = (node) => {
    for (let up = node.parentElement; up && up !== document.body; up = up.parentElement) {
      if (getComputedStyle(up).overflowX !== 'visible') return true;
    }
    return false;
  };
  for (const node of document.body.querySelectorAll('*')) {
    if (!node.checkVisibility({ visibilityProperty: true, opacityProperty: true })) continue;
    const { left, right, width: wide, height } = node.getBoundingClientRect();
    if (!wide || !height || (left >= -1 && right <= width + 1) || clipped(node)) continue;
    const text = (node.textContent ?? '').trim().replace(/\s+/g, ' ').slice(0, 60);
    return `<${node.localName}> spans ${Math.round(left)} to ${Math.round(right)} px: "${text}"`;
  }
  const across = document.documentElement.scrollWidth;
  if (across > width) return `the page is ${across} px wide`;
};

const isLight = () => {
  const context = document.createElement('canvas').getContext('2d');
  context.fillStyle = getComputedStyle(document.body).color;
  context.fillRect(0, 0, 1, 1);
  const [red, green, blue] = context.getImageData(0, 0, 1, 1).data;
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue > 127;
};

async function checkLook(site, mode, route) {
  const { width } = mode.options.viewport;
  const url = site.base + route;
  await visit(site, mode, 'page', url, (page, expect) =>
    expect('a heading to read', async () => {
      const count = await page.locator('h1:visible').count();
      if (!count) return 'no visible h1';
    }),
  );
  await visit(site, mode, 'overflow', url, async (page, expect) => {
    const fits = () => page.evaluate(overflow, width);
    await expect(`everything within ${width} px`, fits);
    await page.evaluate(() => {
      for (const details of document.querySelectorAll('details')) details.open = true;
    });
    await expect(`everything within ${width} px, with the disclosures open`, fits);
  });
  await visit(site, mode, 'colours', url, async (page, expect) => {
    const dark = mode.options.colorScheme === 'dark';
    await expect(`${dark ? 'light' : 'dark'} text in ${dark ? 'dark' : 'light'} mode`, async () => {
      if ((await page.evaluate(isLight)) !== dark) return `${dark ? 'dark' : 'light'} text`;
    });
    await expect('no WCAG 2.2 A or AA violation', async () => {
      const tags = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'];
      const { violations } = await new site.Axe({ page }).withTags(tags).analyze();
      return violations.map((v) => `${v.id} at ${v.nodes[0].target.join(' ')}`).join('; ');
    });
  });
}

const markStops = () => {
  const canvas = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
  const rgba = (colour) => {
    canvas.clearRect(0, 0, 1, 1);
    canvas.fillStyle = colour;
    canvas.fillRect(0, 0, 1, 1);
    return [...canvas.getImageData(0, 0, 1, 1).data];
  };
  const luminance = (colour) => {
    const [r, g, b] = colour.map((part) => {
      const share = part / 255;
      return share <= 0.04045 ? share / 12.92 : ((share + 0.055) / 1.055) ** 2.4;
    });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  /** The outline, if it stands out from what is behind the control (WCAG 1.4.11, 3:1). */
  const ring = (node) => {
    const { outlineStyle, outlineWidth, outlineColor } = getComputedStyle(node);
    if (outlineStyle === 'none' || parseFloat(outlineWidth) === 0) return '';
    // The browser's own ring picks its colours to be seen.
    if (outlineStyle === 'auto') return 'auto';
    let behind = node.parentElement;
    while (behind && rgba(getComputedStyle(behind).backgroundColor)[3] < 128) {
      behind = behind.parentElement;
    }
    const under = rgba(behind ? getComputedStyle(behind).backgroundColor : 'Canvas');
    // A transparent outline is as good as none: take the colour it leaves on the page.
    const line = rgba(outlineColor);
    const drawn = under.map((part, i) => part + ((line[i] - part) * line[3]) / 255);
    const [low, high] = [luminance(under), luminance(drawn)].sort((a, b) => a - b);
    return (high + 0.05) / (low + 0.05) >= 3 ? `${outlineWidth} ${outlineColor}` : '';
  };
  const style = (node) => {
    const s = getComputedStyle(node);
    // A skip link shows its focus by coming in from above the page.
    const away = node.getBoundingClientRect().bottom + scrollY <= 0;
    return [away, s.boxShadow, s.backgroundColor, s.borderColor, s.textDecorationLine].join();
  };
  const selector = 'a[href], area[href], button, input, select, textarea, summary, [tabindex]';
  const stops = [...document.querySelectorAll(selector)].filter(
    (node) =>
      node.tabIndex >= 0 &&
      // The arrow keys move within a group of radio buttons.
      !node.matches(':disabled, [inert] *, input[type="radio"]') &&
      node.checkVisibility({ visibilityProperty: true }),
  );
  const before = stops.map((node) => ({ ring: ring(node), style: style(node) }));
  const name = (node) =>
    (node.innerText || node.getAttribute('aria-label') || node.localName).trim().slice(0, 60);
  window.keyboardCheck = {
    left: new Set(stops),
    size: stops.length,
    /** Judges the element that has the focus now. */
    now() {
      const node = document.activeElement;
      if (!node || node === document.body) return { done: true };
      const index = stops.indexOf(node);
      if (index < 0) return {};
      this.left.delete(node);
      const ringed = ring(node) !== '' && ring(node) !== before[index].ring;
      if (!ringed && style(node) === before[index].style)
        return { problem: `no visible focus on "${name(node)}"` };
      const { top, bottom, left, right } = node.getBoundingClientRect();
      if (bottom <= 0 || top >= innerHeight || right <= 0 || left >= innerWidth) {
        return { problem: `the focus is outside the window on "${name(node)}"` };
      }
      return { done: this.left.size === 0 };
    },
    missed() {
      return [...this.left].map((node) => `"${name(node)}"`).join(', ');
    },
  };
  return stops.length;
};

async function checkKeyboard(site, mode, route) {
  await visit(site, mode, 'keyboard', site.base + route, async (page, expect) => {
    const size = await page.evaluate(markStops);
    await expect('Tab to reach every control, with the focus in sight', async () => {
      if (!size) return 'nothing on the page takes the focus';
      // A region that scrolls takes the focus too, so allow for a few more stops.
      for (let press = 0; press < size + 20; press += 1) {
        await page.keyboard.press('Tab');
        const { done, problem } = await page.evaluate(() => window.keyboardCheck.now());
        if (problem) return problem;
        if (done) break;
      }
      const missed = await page.evaluate(() => window.keyboardCheck.missed());
      return missed && `never reached ${missed}`;
    });
    site.report.count('controls reached by Tab', size);
  });
}

export async function checkPages(site, pages) {
  for (const route of pages.keys()) {
    for (const mode of modes) {
      await checkLook(site, mode, route);
      await checkKeyboard(site, mode, route);
    }
  }
}
