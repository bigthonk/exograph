// The ways through the site that its pages promise, each walked twice: with a mouse in a
// desktop window, and with the keyboard on a phone-sized screen in dark colours.
import { modes, settle, visit } from './browser.mjs';
import { arrived, hiddenTarget, onSite, routeOf, wrongStory } from './pages.mjs';

const [, phone, desktop] = modes;
// Links to these stories have been given out (site/scenarios/README.md). The page opens on
// launch-reversal, so that one is not first: its link would change nothing to wait for.
const stories = ['disputed-inference', 'stale-decision', 'launch-reversal'];
const clients = {
  'Claude Code': 'claude-code',
  'Claude Desktop': 'claude-desktop',
  Cursor: 'cursor',
  Codex: 'codex',
};

const activate = (mode, control) => (mode.keyboard ? control.press('Enter') : control.click());
const shows = (locator, pattern) =>
  settle(async () => {
    const text = (await locator.innerText()).trim();
    if (!pattern.test(text)) return `"${text.replace(/\s+/g, ' ')}"`;
  });

/** Follows the first visible link of the page to `place`, a route with or without a section. */
async function follow(site, mode, page, place) {
  const all = await page.locator('a[href]').evaluateAll((nodes) =>
    nodes.map((node) => ({
      url: node.href,
      visible: node.checkVisibility({ visibilityProperty: true }),
    })),
  );
  const index = all.findIndex(({ url, visible }) => {
    if (!visible || !URL.canParse(url)) return false;
    const target = onSite(site, url);
    return (
      routeOf(site, target) !== undefined && routeOf(site, target) + new URL(target).hash === place
    );
  });
  if (index < 0) return `no link here leads to /${place}`;
  // A link that names the real site in full would leave an export.
  const target = onSite(site, all[index].url);
  if (target === all[index].url) await activate(mode, page.locator('a[href]').nth(index));
  else await page.goto(target);
  return arrived(site, page, place);
}

async function noBrowserCta(site, mode) {
  await visit(site, mode, 'removed-cta', site.base, (page, expect) =>
    expect('no call to try the demo in the browser', async () => {
      const controls = await page
        .locator('a, button')
        .evaluateAll((nodes) => nodes.map((n) => ({ url: n.href, name: n.textContent.trim() })));
      const found = controls.find(
        ({ url, name }) =>
          /try it in (your|the) browser/i.test(name) ||
          (url && URL.canParse(url) && /^demo(\/|$)/.test(routeOf(site, onSite(site, url)))),
      );
      return found && `"${found.name.replace(/\s+/g, ' ')}" leading to ${found.url ?? 'nothing'}`;
    }),
  );
}

async function markdown(site, mode) {
  const lines = (page) => page.locator('#file pre', { hasText: '[supersedes]' });
  const seen = (page) =>
    settle(async () => {
      if (!(await lines(page).count())) return 'the page does not have those lines';
      if (!(await lines(page).isVisible())) return 'the lines are on the page but hidden';
      const inWindow = await lines(page).evaluate((node) => {
        const { top, bottom } = node.getBoundingClientRect();
        return bottom > 0 && top < innerHeight;
      });
      if (!inWindow) return 'the lines are outside the window';
    });
  const expected = 'the Markdown lines in view, without another click';
  await visit(site, mode, 'markdown-clicked', site.base, (page, expect) =>
    expect(expected, async () => (await follow(site, mode, page, '#markdown')) ?? seen(page)),
  );
  await visit(site, mode, 'markdown-opened', `${site.base}#markdown`, (page, expect) =>
    expect(expected, () => seen(page)),
  );
}

async function instructions(site, mode) {
  await visit(site, mode, 'instructions', site.base, async (page, expect) => {
    await expect('a link to the installation', () => follow(site, mode, page, '#install'));
    await expect('the installation in view', () => hiddenTarget(page));
    const section = page.locator('#install');
    await expect('the command that connects an assistant', async () => {
      const commands = await section.locator('pre:visible').allInnerTexts();
      if (!commands.some((text) => text.trim() === 'exograph init')) return commands.join(' | ');
    });
    for (const [name, id] of Object.entries(clients)) {
      const command = new RegExp(`${name}\\s+exograph init --client ${id}(\\s|$)`);
      await expect(`"exograph init --client ${id}" beside ${name}`, async () => {
        if (await shows(section, command)) return 'the section does not have them together';
      });
    }
    await expect('a button after each command that copies it as printed', async () => {
      const commands = await section.locator('pre:visible').count();
      const buttons = await section.getByRole('button', { name: /^copy/i }).all();
      if (buttons.length !== commands) return `${buttons.length} buttons for ${commands} commands`;
      for (const button of buttons) {
        const printed = await button.evaluate((node) => {
          const before = [...document.querySelectorAll('#install pre')].filter(
            (pre) => pre.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING,
          );
          return before.at(-1)?.textContent.trim();
        });
        await page.evaluate(() => navigator.clipboard.writeText(''));
        await activate(mode, button);
        const wrong = await settle(async () => {
          const text = await page.evaluate(() => navigator.clipboard.readText());
          if (text !== printed) return `copied "${text}" after "${printed}"`;
        });
        if (wrong) return wrong;
      }
    });
  });
}

async function tell(site, mode) {
  await visit(site, mode, 'stories', site.base, async (page, expect) => {
    await expect('a link to the decision stories', () => follow(site, mode, page, 'scenarios/'));
    const stage = page.locator('#stage');
    const next = page.locator('#next');
    const title = page.locator('article h2');
    const titles = new Set();
    const openings = {};
    for (const id of stories) {
      const place = `scenarios/#${id}`;
      await expect(`the story ${id}, from its link`, async () => {
        const wrong = (await follow(site, mode, page, place)) ?? (await wrongStory(page));
        if (wrong) return wrong;
        titles.add(await title.innerText());
        openings[id] = await stage.innerText();
      });
      await expect(`the steps of ${id}, then the first one again`, async () => {
        const steps = new Set([openings[id]]);
        while ((await next.innerText()) !== 'Replay') {
          await activate(mode, next);
          let step;
          const repeated = await settle(async () => {
            step = await stage.innerText();
            if (steps.has(step)) return `step ${steps.size + 1} repeats an earlier one`;
          });
          if (repeated) return repeated;
          steps.add(step);
        }
        if (steps.size < 2) return 'only one step';
        await activate(mode, next);
        return settle(async () => {
          if ((await stage.innerText()) !== openings[id]) return 'Replay shows another step';
        });
      });
    }
    await expect('a story of its own behind each link', () =>
      titles.size === stories.length ? undefined : `the titles ${[...titles].join(', ')}`,
    );
    await expect('the story before, on going back', async () => {
      await page.goBack();
      const before = stories.at(-2);
      const wrong = (await arrived(site, page, `scenarios/#${before}`)) ?? (await wrongStory(page));
      if (wrong) return wrong;
      if ((await stage.innerText()) !== openings[before]) return 'another first step than before';
    });
  });
}

async function handoff(site, mode) {
  await visit(site, mode, 'handoff', `${site.base}scenarios/`, async (page, expect) => {
    await expect('a link to the handoff', () => follow(site, mode, page, 'demo/'));
    const answer = page.locator('#answer');
    const press = (name) => activate(mode, page.getByRole('button', { name }));
    const install = page.locator('main a[href$="#install"]');
    // A corrected answer names Thursday too, as the day it was moved from.
    const uncorrected = /^(?![\s\S]*Friday)[\s\S]*Thursday/;
    await expect('Thursday before the correction', () => shows(answer, uncorrected));
    await expect('no way out before the handoff', async () =>
      (await install.isVisible()) ? 'the installation link is already there' : undefined,
    );
    const correct = async () => {
      await expect('Friday, moved by Alice, once corrected', async () => {
        await press(/move launch to friday/i);
        return shows(answer, /Friday[\s\S]*Alice/);
      });
      await expect('the same answer in a session without the chat', async () => {
        await press(/switch reader/i);
        return shows(answer, /Fresh session[\s\S]*Friday[\s\S]*Alice[\s\S]*Unconfirmed/i);
      });
    };
    await correct();
    await expect('Thursday again when comparing', async () => {
      await press(/before correction/i);
      return shows(answer, uncorrected);
    });
    await expect('the start again after Reset', async () => {
      await press(/reset/i);
      return (await shows(answer, uncorrected)) ?? shows(answer, /Original session/i);
    });
    await correct();
    await expect('the installation, from the finished handoff', async () => {
      if (!(await install.isVisible())) return 'no link to it is shown';
      await activate(mode, install);
      return (await arrived(site, page, '#install')) ?? hiddenTarget(page);
    });
  });
  for (const route of ['demo/', 'scenarios/']) {
    await visit(site, mode, 'way-home', site.base + route, (page, expect) =>
      expect('the homepage, from the header', async () => {
        await activate(mode, page.locator('header a').first());
        return arrived(site, page, '');
      }),
    );
  }
}

async function skipLink(site, mode) {
  await visit(site, mode, 'skip-link', site.base, (page, expect) =>
    expect('the first Tab stop to lead past the navigation', async () => {
      await page.keyboard.press('Tab');
      await page.keyboard.press('Enter');
      const inMain = () => document.activeElement?.closest('main') !== null;
      return settle(async () => {
        if (!(await page.evaluate(inMain))) return 'the focus is not in the main part';
      });
    }),
  );
}

export async function checkJourneys(site) {
  const journeys = [noBrowserCta, markdown, instructions, tell, handoff];
  for (const mode of [phone, desktop]) {
    for (const journey of journeys) await journey(site, mode);
  }
  await skipLink(site, phone);
  site.report.count('journeys', journeys.length);
}
