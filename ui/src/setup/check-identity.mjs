// Run from the repository root with EXOGRAPH_BIN set to the embedded build.
// Exercises both local stdio clients and hosted credential-backed HTTP clients in
// an isolated temporary home directory with synthetic identities only.
import assert from 'node:assert/strict';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import { chromium, expect } from '@playwright/test';

import {
  HttpAgent,
  issue,
  run,
  startHosted,
  startLocal,
  StdioAgent,
} from '../../e2e/support/exograph.ts';

const browser = await chromium.launch();
const home = mkdtempSync(join(tmpdir(), 'exograph-identity-'));
const localRoot = join(home, 'local');
const hostedRoot = join(home, 'hosted');
process.env.HOME = home;

// Matches the exact projected JSON shape requested by IDENTITY_PROMPT.
function compactStatus(structured) {
  if (structured.cut || structured.server?.cut || structured.author?.cut) {
    return 'UNKNOWN';
  }
  const { server, author } = structured;
  return JSON.stringify({
    server: {
      principal: server.principal,
      agent: server.agent,
      chain: server.chain,
      identity_trust: server.identity_trust,
    },
    ...(author
      ? {
          author: {
            actor: author.actor,
            chain: author.chain,
            owners: author.owners,
            identity_trust: author.identity_trust,
            kind: author.kind,
            origin: author.origin,
          },
        }
      : {}),
  });
}

assert.equal(
  compactStatus({
    cut: true,
    server: {
      principal: 'acme',
      agent: 'codex',
      chain: ['person:alice', 'agent:codex'],
      identity_trust: 'local',
    },
  }),
  'UNKNOWN',
);
assert.equal(
  compactStatus({
    server: {
      cut: true,
      principal: 'acme',
      agent: 'codex',
      chain: ['person:alice', 'agent:codex'],
      identity_trust: 'local',
    },
  }),
  'UNKNOWN',
);
assert.equal(
  compactStatus({
    server: {
      principal: 'acme',
      agent: 'codex',
      chain: ['person:alice', 'agent:codex'],
      identity_trust: 'local',
    },
    author: { cut: true },
  }),
  'UNKNOWN',
);

async function stdioStatus(root, actor, principal) {
  const agent = await StdioAgent.start(root, actor, principal);
  try {
    const { result } = await agent.call('status', { verbosity: 'detailed' });
    assert.ok(result.structuredContent);
    return compactStatus(result.structuredContent);
  } finally {
    await agent.stop();
  }
}

async function httpStatus(origin, token) {
  const agent = new HttpAgent(origin, token);
  await agent.initialize();
  const { result } = await agent.call('status', { verbosity: 'detailed' });
  assert.ok(result.structuredContent);
  return compactStatus(result.structuredContent);
}

try {
  // 1. Local stdio verification (copied config vs two agents for one owner)
  run(['init', '--root', localRoot, '--name', 'alice', '--no-clients']);
  const localUi = await startLocal(localRoot, 'person:alice');
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
    await page.goto(localUi.link('/setup?os=Linux&client=codex'));
    await page.getByLabel('What did you find?').selectOption('matches');
    await page.getByRole('button', { name: 'Compare two assistant identities' }).click();

    const codexA = await stdioStatus(localRoot, 'agent:codex', 'person:alice');
    const codexB = await stdioStatus(localRoot, 'agent:codex', 'person:alice');
    const cursor = await stdioStatus(localRoot, 'agent:cursor', 'person:alice');

    await page.getByLabel('First assistant’s identity report').fill(codexA);
    await page.getByLabel('Second assistant’s identity report').fill(codexB);
    await page.getByRole('button', { name: 'Compare identities' }).click();
    const localResult = page.getByRole('region', { name: 'Identity comparison result' });
    await expect(localResult).toContainText('Same actor');
    await expect(localResult).toContainText('Local trust (local)');

    await page.getByLabel('Second assistant’s identity report').fill(cursor);
    await page.getByRole('button', { name: 'Compare identities' }).click();
    await expect(localResult).toContainText('Shared owner with distinct agents');
    await page.close();
  } finally {
    await localUi.stop();
  }

  // 2. Hosted credential-backed verification (independent principals, conflict, missing)
  run(['init', '--root', hostedRoot, '--name', 'alice', '--no-clients']);
  writeFileSync(
    join(hostedRoot, 'exograph.toml'),
    [
      'schema = 2',
      'organisation = "acme"',
      '',
      '[people.alice]',
      'teams = ["core"]',
      '',
      '[people.bob]',
      'teams = ["core"]',
      '',
      '[agents.codex]',
      'kind = "ai"',
      'owner = "person:alice"',
      'teams = ["core"]',
      '',
      '[agents.cursor]',
      'kind = "ai"',
      'owner = "person:bob"',
      'teams = ["core"]',
      '',
    ].join('\n'),
  );
  const hosted = await startHosted(hostedRoot);
  try {
    const aliceTab = issue(hostedRoot, 'person:alice');
    const aliceCodex = issue(hostedRoot, 'agent:codex', 'person:alice');
    const bobCursor = issue(hostedRoot, 'agent:cursor', 'person:bob');

    // Write one shared org note as Alice's codex and one private person/bob note as Bob's cursor
    // so we can verify Load observed writers respects read access boundaries end-to-end.
    const writerAlice = new HttpAgent(hosted.origin, aliceCodex);
    await writerAlice.initialize();
    await writerAlice.call('note_append', {
      vault: 'org',
      note: 'identity-check-org.md',
      title: 'Identity check org',
      observations: [
        {
          category: 'decision',
          text: 'Record one synthetic shared observation',
          provenance: 'stated',
          unsourced: 'synthetic check',
        },
      ],
    });
    const writerBob = new HttpAgent(hosted.origin, bobCursor);
    await writerBob.initialize();
    await writerBob.call('note_append', {
      vault: 'person/bob',
      note: 'identity-check-private.md',
      title: 'Identity check private',
      observations: [
        {
          category: 'decision',
          text: 'Record one synthetic private observation',
          provenance: 'stated',
          unsourced: 'synthetic check',
        },
      ],
    });

    const statusAlice = await httpStatus(hosted.origin, aliceCodex);
    const statusBob = await httpStatus(hosted.origin, bobCursor);

    const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
    await page.goto(`${hosted.origin}/setup#token=${aliceTab}`);
    await expect(page.getByText(/shared server/)).toBeVisible();
    await page.getByRole('button', { name: 'Compare two assistant identities' }).click();

    // Verify Load observed writers surfaces Alice's org write and excludes Bob's private person/bob write
    await expect(async () => {
      await page.getByRole('button', { name: 'Load observed writers' }).click();
      await expect(page.getByLabel('Use observed writer for first assistant')).toBeVisible({
        timeout: 1500,
      });
    }).toPass({ timeout: 30000 });
    const observedOptions = await page
      .getByLabel('Use observed writer for first assistant')
      .locator('option')
      .allTextContents();
    assert.ok(observedOptions.some((text) => text.includes('person:alice → agent:codex')));
    assert.ok(!observedOptions.some((text) => text.includes('person:bob')));
    assert.ok(!observedOptions.some((text) => text.includes('agent:cursor')));

    await page.getByLabel('First assistant’s identity report').fill(statusAlice);
    await page.getByLabel('Second assistant’s identity report').fill(statusBob);
    await page.getByRole('button', { name: 'Compare identities' }).click();
    const hostedResult = page.getByRole('region', { name: 'Identity comparison result' });
    await expect(hostedResult).toContainText('Independent principals');
    await expect(hostedResult).toContainText('Reported credential-backed trust (credential)');

    // Conflicting server.principal preserved by the prompt format
    const otherOrg = JSON.parse(statusAlice);
    otherOrg.server.principal = 'other-org';
    await page.getByLabel('Second assistant’s identity report').fill(JSON.stringify(otherOrg));
    await page.getByRole('button', { name: 'Compare identities' }).click();
    await expect(hostedResult).toContainText('Unverified caller report');

    // Missing identity evidence
    await page.getByLabel('Second assistant’s identity report').fill('UNKNOWN');
    await page.getByRole('button', { name: 'Compare identities' }).click();
    await expect(hostedResult).toContainText('Missing identity evidence');

    await page.getByRole('button', { name: 'Cancel comparison' }).click();
    await expect(page.getByLabel('Identity check prompt')).toHaveCount(0);
    await page.close();
    console.log(
      'Local copied config, shared owner, hosted independent principals, conflict, and missing evidence verified.',
    );
  } finally {
    await hosted.stop();
  }
} finally {
  await browser.close();
  rmSync(home, { recursive: true, force: true });
}
