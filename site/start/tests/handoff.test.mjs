// Local only. A stand-in records the registration arguments. Exograph performs
// every write and read, and Chromium opens the actual UI on the same root.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, realpathSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { call, startUi, sync } from '../../../ui/e2e/support/exograph.ts';

const require = createRequire(new URL('../../../ui/package.json', import.meta.url));
const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
const prompts = [...html.matchAll(/<blockquote>(.*?)<\/blockquote>/gs)].map(m => m[1]);

const ORIGINAL =
  'At v0.2.0 the download used portable Rust, while the repository root still built the SQLite implementation.';
const CURRENT = 'After PR #1555 the repository root builds portable Rust too.';
const note = { vault: 'person/alice', note: 'builds.md' };

test('build history prompts, evidence and answer match the guide', () => {
  assert.deepEqual(prompts, [
    `Save my statement in Exograph under ${note.vault} in ${note.note}, titled “Exograph builds”. ${ORIGINAL} Read it back and cite the line.`,
    `Update the same Exograph note. ${CURRENT} Record this as the current state, link it to the line it supersedes and keep the original as history.`,
    'Check Exograph for the build history. What changed at the repository root? Did the download change at the same time? Cite both entries.',
  ]);
  assert.doesNotMatch(prompts[2], /SQLite|portable Rust|1555|v0\.2\.0|builds\.md/);
  const answer = html.match(/<p class="answer">(.*?)<\/p>/s)[1];
  assert.equal(answer, 'The download already used portable Rust. PR #1555 brought the repository root into line with it.');
  assert.ok(html.includes(`$sample/vaults/${note.vault}/${note.note}`));
  assert.ok(html.includes('Claude Code still the writer'));
  assert.ok(html.includes('https://github.com/bigthonk/exograph/blob/v0.2.0/Cargo.toml'));
  assert.ok(html.includes('https://github.com/bigthonk/exograph/pull/1555'));
  assert.ok(html.includes('type <strong>builds</strong>'));
});

test('Build history from a clean root through a cold read and Atlas', async t => {
  assert.ok(process.env.EXOGRAPH_BIN, 'Set EXOGRAPH_BIN to the portable UI build');
  const { chromium } = require('@playwright/test');
  const exe = realpathSync(process.env.EXOGRAPH_BIN);
  const home = realpathSync(mkdtempSync(join(tmpdir(), 'builds-')));
  t.after(() => rmSync(home, { recursive: true }));
  // A temporary directory can have a symlinked parent, as on macOS.
  const temp = join(home, 'temp');
  symlinkSync(mkdtempSync(join(home, 'physical-')), temp);
  const root = mkdtempSync(join(temp, 'sample-'));
  assert.notEqual(root, realpathSync(root));
  const capture = 'printf "%s\\n" "$@" > "$HOME/registration"\n';
  writeFileSync(join(home, 'claude'), '#!/bin/sh\n' + capture, { mode: 0o700 });
  writeFileSync(join(home, 'codex'), `#!/bin/sh
if [ "$2" = get ]; then
  echo "No MCP server named exograph" >&2
  exit 1
fi
` + capture, { mode: 0o700 });
  assert.ok(html.includes('"$exo" ui --root "${sample:?}" --as person:alice'));
  assert.ok(html.includes('"$exo" sync --root "${sample:?}" --no-fetch'));
  const started = performance.now();
  function register(client) {
    assert.ok(html.includes('"$exo" init --root "${sample:?}" --name alice --client ' + client));
    const init = execFileSync(exe, ['init', '--root', root, '--name', 'alice', '--client', client], {
      env: { HOME: home, PATH: home + ':/usr/bin:/bin' }, encoding: 'utf8',
    });
    assert.match(init, client === 'codex' ? /Codex\s+registered \(/ : /Claude Code\s+registered \(user scope\)/);
    const who = ['--as', 'agent:' + client, '--for', 'person:alice'];
    const scope = client === 'codex' ? [] : ['--scope', 'user'];
    assert.deepEqual(readFileSync(join(home, 'registration'), 'utf8').trim().split('\n'), [
      'mcp', 'add', ...scope, 'exograph', '--', exe, 'serve', '--root', root, ...who,
    ]);
    return who;
  }
  const writer = register('claude-code');

  const read = who => call(root, who, 'read', { ...note, verbosity: 'detailed' });
  const statement = { provenance: 'stated', unsourced: 'Alice said so' };
  const first = call(root, writer, 'note_append', {
    ...note, title: 'Exograph builds',
    observations: [{ ...statement, category: 'fact', text: ORIGINAL }],
  });
  const before = read(writer);
  assert.ok(before.text.includes(ORIGINAL));
  const replacement = call(root, writer, 'note_append', {
    ...note, expected_checksum: before.loc.checksum,
    observations: [{
      ...statement, category: 'supersedes',
      text: `${CURRENT} Replaces [[Exograph builds#^${first.written[0].line_id}]]`,
    }],
  });
  assert.equal(replacement.written[0].line, 13);

  // Each call starts a new process. Neither reader gets the answer in the query.
  function check(who) {
    const { hits } = call(root, who, 'search', { scope: ['notes'], query: 'repository root' });
    const old = hits.find(hit => hit.loc.line_id === first.written[0].line_id);
    assert.equal(old.superseded_by[0].line_id, replacement.written[0].line_id);
    const { lines, text } = read(who);
    assert.deepEqual(lines.map(line => line.category), ['fact', 'supersedes']);
    assert.ok(text.split('\n')[11].includes(ORIGINAL));
    assert.ok(text.split('\n')[12].includes(CURRENT));
    for (const line of lines) {
      assert.deepEqual(line.author.chain, ['person:alice', 'agent:claude-code']);
      assert.equal(line.provenance, 'stated');
      assert.deepEqual(line.sources, []);
    }
  }
  check(writer);
  check(register('codex'));
  const recalled = performance.now();
  sync(root);
  check(writer);
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const server = await startUi(root, 'person:alice');
  try {
    const page = await browser.newPage();
    await page.goto(server.link()).catch(() => assert.fail('Could not open the local UI'));
    await page.getByRole('textbox', { name: 'Search notes on this map' }).fill('builds');
    await page.keyboard.press('Enter');
    await page.getByText('1 matching note for “builds” in person/alice', { exact: true }).waitFor();
    t.diagnostic(`init through both readers ${Math.round(recalled - started)} ms, sync through Atlas ${Math.round(performance.now() - recalled)} ms`);
  } finally {
    await server.stop();
  }
});
