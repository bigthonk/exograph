// A page left open while an assistant writes (issue 550): Exograph in one window, the
// assistant in another. The open page shows the write once the index has it, with no
// reload and no navigation, and never goes on calling a replaced line current.

import type { Page } from '@playwright/test';

import {
  StdioAgent,
  answered,
  removeRoot,
  run,
  startUi,
  tempRoot,
  type UiServer,
} from './support/exograph.ts';
import { expect, open, test } from './support/classic.ts';

const VAULT = 'person/alice';
const NOTE = 'kestrel.md';
/** The index is looked at every few seconds, and the page reads for 15 after a write. */
const SHOWN = { timeout: 30_000 };

interface Written {
  line_id: string;
}

/** The assistant's `note_append`, answered: the lines it wrote. */
async function append(agent: StdioAgent, args: object): Promise<Written[]> {
  const answer = await agent.call('note_append', { vault: VAULT, note: NOTE, ...args });
  expect(answered(answer), JSON.stringify(answer)).toBe(true);
  const { structuredContent } = (answer as { result: { structuredContent: unknown } }).result;
  return (structuredContent as { written: Written[] }).written;
}

/** The note's checksum, as the assistant reads it once the index has the note. */
async function checksum(agent: StdioAgent): Promise<string> {
  let found: string | undefined;
  await expect(async () => {
    const answer = await agent.call('read', { vault: VAULT, note: NOTE });
    expect(answered(answer), JSON.stringify(answer)).toBe(true);
    const { structuredContent } = (answer as { result: { structuredContent: unknown } }).result;
    found = (structuredContent as { loc: { checksum: string } }).loc.checksum;
  }).toPass(SHOWN);
  if (!found) throw new Error('the note was never read');
  return found;
}

const FIRST = {
  title: 'Kestrel',
  observations: [
    {
      category: 'decision',
      text: 'Kestrel launches on Thursday 2027-06-03',
      provenance: 'stated',
      unsourced: 'planning call',
    },
  ],
};

/** A new local root of alice's with nothing in it, its UI, and her assistant over stdio. */
async function withAssistant(
  journey: (ui: UiServer, agent: StdioAgent) => Promise<void>,
): Promise<void> {
  const root = tempRoot('open-page');
  let ui: UiServer | undefined;
  let agent: StdioAgent | undefined;
  try {
    run(['init', '--root', root, '--name', 'alice', '--no-clients']);
    ui = await startUi(root, 'person:alice');
    agent = await StdioAgent.start(root, 'agent:codex', 'person:alice');
    await journey(ui, agent);
  } finally {
    await agent?.stop();
    await ui?.stop();
    removeRoot(root);
  }
}

/** Fails the journey if the page is loaded again: what it shows must arrive by itself. */
function forbidReload(page: Page) {
  let loads = 0;
  page.on('load', () => {
    loads += 1;
  });
  return () => {
    expect(loads, 'the page was loaded again').toBe(0);
  };
}

test.describe('a page left open while an assistant writes', () => {
  test('Atlas marks a newly indexed note after an assistant write', async ({ page }) => {
    await withAssistant(async (ui, agent) => {
      await append(agent, FIRST);
      await checksum(agent);
      await page.addInitScript(() => {
        const proto = CanvasRenderingContext2D.prototype;
        // The proxy forwards the original canvas receiver through Reflect.apply.
        // eslint-disable-next-line @typescript-eslint/unbound-method
        proto.fillText = new Proxy(proto.fillText, {
          apply(
            target,
            context: CanvasRenderingContext2D,
            args: Parameters<CanvasRenderingContext2D['fillText']>,
          ) {
            if (args[0].includes('+1 note')) context.canvas.dataset['growth'] = args[0];
            Reflect.apply(target, context, args);
          },
        });
      });
      await open(page, ui, '/atlas');
      await expect(page.getByRole('treeitem', { name: /^person\/alice, 1 note/ })).toBeVisible(
        SHOWN,
      );
      const canvas = page.getByTestId('atlas-canvas');
      await expect(canvas).toBeVisible();
      await expect(canvas).not.toHaveAttribute('data-growth');
      await append(agent, { ...FIRST, title: 'Merlin', note: 'merlin.md' });
      await expect(canvas).toHaveAttribute('data-growth', /\+1 note/, SHOWN);
    });
  });
  test('the welcome page gives way to the first note an assistant saves', async ({ page }) => {
    await withAssistant(async (ui, agent) => {
      await open(page, ui, '/');
      await expect(page.getByText('No notes you can read yet.')).toBeVisible();
      const stayed = forbidReload(page);

      // Looking again at a memory that has not changed disturbs nothing: a dialog the
      // person has open stays open, with its focus.
      await page.getByRole('button', { name: 'Connect a client' }).click();
      const connect = page.getByRole('dialog', { name: 'Connect a client' });
      const close = connect.getByRole('button', { name: 'Close' });
      await close.focus();
      for (let i = 0; i < 2; i += 1) {
        const graph = page.waitForResponse((r) => new URL(r.url()).pathname === '/api/graph');
        await page.evaluate(() => window.dispatchEvent(new Event('focus')));
        await graph;
        await page.waitForTimeout(300);
        await expect(connect).toBeVisible();
        await expect(close).toBeFocused();
      }
      await close.click();

      await append(agent, FIRST);

      await expect(page.getByText('No notes you can read yet.')).toBeHidden(SHOWN);
      await expect(page.getByRole('heading', { level: 1, name: 'Atlas' })).toBeVisible();
      await expect(
        page
          .getByRole('tree')
          .first()
          .getByRole('treeitem', { name: /^person\/alice, 1 note\b/ }),
      ).toBeVisible(SHOWN);
      stayed();
    });
  });

  test('the Inspector lists an assistant’s new line and stops calling the replaced one current', async ({
    page,
  }) => {
    await withAssistant(async (ui, agent) => {
      const [first] = await append(agent, FIRST);
      if (!first) throw new Error('nothing was written');
      const before = await checksum(agent);
      await open(
        page,
        ui,
        `/inspect?vault=${encodeURIComponent(VAULT)}&note=${NOTE}&line=${first.line_id}`,
      );
      const why = page.getByRole('complementary', { name: 'Why this line' });
      await expect(why).toContainText('Current since');
      const lines = page.getByRole('listbox').first();
      await expect(lines.getByRole('option')).toHaveCount(1);
      const stayed = forbidReload(page);

      await append(agent, {
        expected_checksum: before,
        observations: [
          {
            category: 'supersedes',
            text: `Kestrel launches on Friday 2027-06-04, replacing [[Kestrel#^${first.line_id}]]`,
            provenance: 'stated',
            unsourced: 'release review',
          },
        ],
      });

      await expect(why).toContainText('Replaced on', SHOWN);
      await expect(why).not.toContainText('Current since');
      await expect(lines.getByRole('option')).toHaveCount(2);
      await expect(lines).toContainText('Kestrel launches on Friday 2027-06-04');
      // The line the person had selected is still the one selected.
      await expect(page).toHaveURL(new RegExp(`line=${first.line_id}`));
      stayed();
    });
  });

  test('Search and Activity show an assistant’s write made while they are open', async ({
    page,
  }) => {
    await withAssistant(async (ui, agent) => {
      await append(agent, FIRST);
      const before = await checksum(agent);

      await open(page, ui, '/search?q=Kestrel');
      const results = page.getByRole('list', { name: 'Search results' });
      await expect(results).toContainText('Thursday 2027-06-03', SHOWN);
      await expect(results).not.toContainText('Monday 2027-05-24');
      let stayed = forbidReload(page);
      await append(agent, {
        expected_checksum: before,
        observations: [
          {
            category: 'fact',
            text: 'Kestrel beta opens on Monday 2027-05-24',
            provenance: 'stated',
            unsourced: 'beta plan',
          },
        ],
      });
      await expect(results).toContainText('Monday 2027-05-24', SHOWN);
      stayed();

      await open(page, ui, '/activity');
      await expect(page.locator('#main')).toContainText('Monday 2027-05-24', SHOWN);
      stayed = forbidReload(page);
      const again = await checksum(agent);
      await append(agent, {
        expected_checksum: again,
        observations: [
          {
            category: 'fact',
            text: 'Kestrel pricing is settled on Tuesday 2027-05-25',
            provenance: 'stated',
            unsourced: 'pricing review',
          },
        ],
      });
      await expect(page.locator('#main')).toContainText('Tuesday 2027-05-25', SHOWN);
      stayed();
    });
  });
});
