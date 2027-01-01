// Vault-permission parity (issue 34; design spec 1, 8.6, 14 and 17): a person who
// cannot read a vault sees nothing of it, in the page, in any /api/* answer, or in the
// /api/events stream, while an agent works in that vault; and the API answers what MCP
// answers the same person.
//
// Issue 34: "Both /api/* and /api/events enforce Exograph's vault access rules
// identically to MCP (verified by automated tests)."
//
// bob reads org, team/finance and person/bob. alice's vaults person/alice and
// team/platform hold the words in ALICE_SECRETS. Each check is paired with one that
// shows the same path does carry alice's data to alice, so no check passes vacuously.

import type { Page } from '@playwright/test';

import { type UiServer, StdioAgent, answered, call } from './support/exograph.ts';
import { ALICE_SECRETS, AI_LINES } from './support/vaults.ts';
import { expect, open, recordApi, test } from './support/classic.ts';

function expectNoSecret(text: string, where: string) {
  for (const secret of ALICE_SECRETS) {
    expect(text.toLowerCase(), `${where} names "${secret}"`).not.toContain(secret.toLowerCase());
  }
}

/** Reads `GET /api/events` as `server`'s person for `ms`, and returns what came. */
async function readEvents(
  server: UiServer,
  ms: number,
  during: () => Promise<void>,
): Promise<string> {
  const controller = new AbortController();
  const response = await fetch(`${server.origin}/api/events`, {
    headers: { authorization: `Bearer ${server.token}` },
    signal: controller.signal,
  });
  expect(response.status).toBe(200);
  const reader = response.body?.getReader();
  if (!reader) throw new Error('no stream');
  const decoder = new TextDecoder();
  let text = '';
  const reading = (async () => {
    try {
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        text += decoder.decode(value, { stream: true });
      }
    } catch (error) {
      if (!controller.signal.aborted) return `the stream broke: ${String(error)}`;
    }
    return controller.signal.aborted ? null : 'the server ended the stream';
  })();
  try {
    await new Promise((r) => setTimeout(r, 300));
    await during();
    await new Promise((r) => setTimeout(r, ms));
  } finally {
    controller.abort();
    await reading;
  }
  // Up to here it was open: what a dead stream does not carry proves nothing.
  expect(await reading, 'the event stream stays open').toBeNull();
  return text;
}

/** What alice's assistant does in the vaults that bob cannot read. */
const ALICE_CALLS = [
  ['search', { query: 'kestrelquill', scope: ['notes'] }],
  ['read', { vault: 'person/alice', note: 'vendors.md' }],
  ['read', { vault: 'team/platform', note: 'services/note-0000.md' }],
  ['links', { vault: 'person/alice', note: 'vendors.md' }],
] as const;

/** The calls of `agent` that a stream carried and that succeeded: the tool, and the vault or query. */
function callsOf(agent: string, stream: string) {
  type Event = {
    tool: string;
    ok: boolean;
    chain: string[];
    args_summary?: string;
    subject?: { vault?: string };
  };
  return stream
    .split('\n')
    .filter((line) => line.startsWith('data:') && line.includes('"tool"'))
    .map((line) => JSON.parse(line.slice('data:'.length)) as Event)
    .filter((e) => e.ok && e.chain.includes(agent))
    .map((e) => [e.tool, e.subject?.vault ?? e.args_summary]);
}

/** alice's assistant at work in alice's own vaults, over stdio; each call must succeed. */
async function aliceAgentWorks(root: string) {
  const agent = await StdioAgent.start(root, 'agent:alice-assistant', 'person:alice');
  try {
    for (const [tool, args] of ALICE_CALLS) {
      const answer = await agent.call(tool, args);
      expect(answered(answer), `${tool}: ${JSON.stringify(answer)}`).toBe(true);
    }
  } finally {
    await agent.stop();
  }
}

/** Every vault by pattern: `*` matches inside one segment (docs/CONTRACT.md). */
const ALL_VAULTS = ['*', '*/*'];

/** The notes a search found, as `vault path`: `vaults` names those searched, found or not. */
function found(body: unknown): string[] {
  const { hits } = body as { hits: Array<{ loc: { vault?: string; note?: string } }> };
  return [...new Set(hits.map(({ loc }) => `${loc.vault ?? ''} ${loc.note ?? ''}`))].sort();
}

/** An answer's text without the words of the call, which an answer may repeat. */
function unasked(body: unknown, args: object): string {
  const words = Object.values(args).filter((v): v is string => typeof v === 'string');
  return words.reduce((text, word) => text.replaceAll(word, ''), JSON.stringify(body));
}

/** Walks every view as a person would, typing alice's words into the palette. */
async function walkEveryView(page: Page) {
  for (const name of [
    'Atlas',
    'Briefing',
    'Search',
    'Inspector',
    'Activity',
    'Review',
    'Status',
    'Setup',
  ]) {
    await page.getByRole('navigation', { name: 'Views' }).getByRole('link', { name }).click();
    await expect(page.getByRole('heading', { level: 1, name })).toBeVisible();
    await page.waitForTimeout(600);
    expectNoSecret(await page.locator('body').innerText(), `the ${name} view`);
  }
  for (const word of ['kestrelquill', 'Platform note', 'Vendor shortlist']) {
    await page.keyboard.press('ControlOrMeta+k');
    await page.getByRole('combobox', { name: 'Search commands, views and notes' }).fill(word);
    await page.waitForTimeout(800);
    const options = await page.getByRole('listbox', { name: 'Commands' }).innerText();
    // The palette echoes what was typed ("Search for …"); nothing else may name alice's data.
    expectNoSecret(options.replaceAll(word, ''), `the palette for "${word}"`);
    await page.keyboard.press('Escape');
  }
}

test.describe('a person who cannot read a vault sees nothing of it', () => {
  test('in the page and in every /api/* answer the page receives, while alice’s agent works', async ({
    page,
    world,
  }) => {
    const seen = recordApi(page);
    await open(page, world.bob, '/atlas');
    const tree = page.getByRole('tree', { name: 'Vaults you can read' });
    await expect(tree.getByRole('treeitem', { level: 1 })).toHaveText([
      /agent\/bob-assistant/,
      /org/,
      /person\/bob/,
      /team\/finance/,
    ]);
    await aliceAgentWorks(world.root);
    await walkEveryView(page);
    await page.locator('[data-trace-drawer] button').first().click();
    await page.waitForTimeout(1500);
    expectNoSecret(await page.locator('body').innerText(), 'the page with the trace open');
    await expect(page.locator('[data-trace-drawer]')).not.toContainText('alice-assistant');
    const answers = await seen.answers();
    expect(answers.filter((a) => a.body !== '').length).toBeGreaterThan(5);
    for (const { url, body } of answers) expectNoSecret(body, `answer ${url}`);
    // The same page, as alice, does show her vaults: the check is not vacuous.
    await open(page, world.alice, '/atlas');
    await expect(page.getByRole('treeitem', { name: /^person\/alice/ })).toBeVisible();
  });

  test('in the /api/events stream, while alice’s stream carries her agent’s calls', async ({
    world,
  }) => {
    let aliceText = '';
    const bobAgent = await StdioAgent.start(world.root, 'agent:bob-assistant', 'person:bob');
    // One stream of bob's, from before alice's agent works until his own has.
    const bobText = await readEvents(world.bob, 1000, async () => {
      aliceText = await readEvents(world.alice, 1500, () => aliceAgentWorks(world.root));
      await bobAgent.call('search', { query: 'ledgerword', scope: ['notes'] });
    }).finally(() => bobAgent.stop());
    // Every call of her agent reaches alice, in each vault that bob cannot read.
    expect(callsOf('agent:alice-assistant', aliceText)).toEqual(
      ALICE_CALLS.map(([tool, args]) => [tool, 'vault' in args ? args.vault : args.query]),
    );
    expectNoSecret(bobText, "bob's event stream");
    expect(bobText).not.toContain('alice-assistant');
    // On the same stream, his own assistant does reach him.
    expect(callsOf('agent:bob-assistant', bobText)).toEqual([['search', 'ledgerword']]);
  });

  test('/api/* answers bob exactly what MCP answers him, and a hidden vault is a missing one', async ({
    world,
  }) => {
    const bob = ['--as', 'person:bob'];
    const calls: Array<[string, object]> = [
      ['search', { query: 'kestrelquill', verbosity: 'detailed' }],
      ['search', { query: 'platformword', vault: ALL_VAULTS }],
      ['search', { query: 'ledgerword', verbosity: 'detailed' }],
      ['read', { vault: 'person/alice', note: 'vendors.md' }],
      ['read', { vault: 'org', note: 'handbook/deploy-policy.md', verbosity: 'detailed' }],
      ['links', { vault: 'person/alice', note: 'vendors.md' }],
      ['map', { verbosity: 'detailed' }],
    ];
    for (const [tool, args] of calls) {
      const api = await world.bob.api(tool, args);
      const mcp = call(world.root, bob, tool, args);
      const said = `${tool} ${JSON.stringify(args)}`;
      expect(api.body, said).toEqual(mcp);
      // docs/contract/api-v1.json: what he may not read is `not_found`.
      expect(api.status, said).toBe('vault' in args && args.vault === 'person/alice' ? 404 : 200);
      // Alike is not enough: beside what he asked for himself, it names nothing hidden.
      expectNoSecret(unasked(api.body, args), `the answer to bob's ${said}`);
      if ('query' in args && args.query === 'ledgerword') {
        expect(found(api.body), said).toEqual(['person/bob diary.md', 'team/finance ledger.md']);
      }
    }
    // Alice finds by the same two searches what only she may read.
    for (const [call, note] of [
      [calls[0], /^person\/alice vendor-shortlist\.md$/],
      [calls[1], /^team\/platform .+\.md$/],
    ] as const) {
      const { body } = await world.alice.api(...(call ?? ['', {}]));
      expect(found(body), JSON.stringify(call)).toContainEqual(expect.stringMatching(note));
    }
    // A vault bob cannot read answers as a vault that does not exist.
    const hidden = await world.bob.get('graph', { vault: 'person/alice' });
    const none = await world.bob.get('graph', { vault: 'person/nobody' });
    expect([hidden.status, none.status]).toEqual([404, 404]);
    expect(JSON.stringify(hidden.body).replaceAll('person/alice', 'X')).toBe(
      JSON.stringify(none.body).replaceAll('person/nobody', 'X'),
    );
    for (const route of ['session', 'graph', 'review', 'trace']) {
      const { status, body } = await world.bob.get(route);
      expect(status, route).toBe(200);
      expectNoSecret(JSON.stringify(body), `GET /api/${route}`);
    }
    // alice is answered her own: the inferred line is in her review queue.
    expect(JSON.stringify((await world.alice.get('review')).body)).toContain(AI_LINES.vendor);
  });

  test('bob signs in with his own token and is shown only his vaults', async ({ page, world }) => {
    const seen = recordApi(page);
    await page.goto(`${world.bob.origin}/atlas`);
    const field = page.getByRole('textbox');
    await field.fill(world.bob.token);
    await field.press('Enter');
    await expect(page.getByRole('heading', { level: 1, name: 'Atlas' })).toBeVisible();
    await expect(page.getByRole('treeitem', { name: /^team\/finance/ })).toBeVisible();
    await walkEveryView(page);
    const answers = await seen.answers();
    expect(answers.filter((a) => a.body !== '').length).toBeGreaterThan(5);
    for (const { url, body } of answers) expectNoSecret(body, `answer after sign-in ${url}`);
    // A wrong token is refused and says so; the field stays, and nothing is shown.
    const other = await page.context().newPage();
    await other.goto(`${world.bob.origin}/atlas`);
    await other.getByRole('textbox').fill('exg_000000000000_00');
    await other.getByRole('textbox').press('Enter');
    await expect(other.getByRole('alert')).toBeVisible();
    await expect(other.getByRole('textbox')).toBeVisible();
    await expect(other.getByRole('tree')).toHaveCount(0);
    await other.close();
  });
});
