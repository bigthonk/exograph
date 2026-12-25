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
const { chromium } = require('@playwright/test');
const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
const prompts = [...html.matchAll(/<blockquote>(.*?)<\/blockquote>/gs)].map(m => m[1]);

test('Kestrel from a clean root through a cold read and Atlas', async t => {
  assert.ok(process.env.EXOGRAPH_BIN, 'Set EXOGRAPH_BIN to the portable UI build');
  const exe = realpathSync(process.env.EXOGRAPH_BIN);
  const home = realpathSync(mkdtempSync(join(tmpdir(), 'kestrel-')));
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

  const note = { vault: 'person/alice', note: 'kestrel.md' };
  const read = who => call(root, who, 'read', { ...note, verbosity: 'detailed' });
  const statement = { provenance: 'stated', unsourced: 'Alice said so' };
  const [record, correct, question] = prompts;
  assert.match(record, /Remember in Exograph: Kestrel launches on Thursday 2027-06-03\./);
  assert.match(correct, /Update Exograph: Kestrel now launches on Friday 2027-06-04/);
  assert.match(question, /Check Exograph/);
  assert.doesNotMatch(question, /Thursday|Friday|2027/);
  const answer = html.match(/<p class="answer">(.*?)<\/p>/s)[1];
  assert.match(answer, /Friday, June 4, 2027/);
  assert.match(answer, /Alice moved the launch from\s+Thursday, June 3/);
  assert.match(answer, /Claude Code recorded both statements for Alice/);
  assert.ok(answer.includes(`${note.vault}/${note.note}`));
  const first = call(root, writer, 'note_append', {
    ...note, title: 'Kestrel',
    observations: [{ ...statement, category: 'decision', text: 'Kestrel launches on Thursday 2027-06-03.' }],
  });
  const before = read(writer);
  assert.match(before.text, /Thursday 2027-06-03/);
  const replacement = call(root, writer, 'note_append', {
    ...note, expected_checksum: before.loc.checksum,
    observations: [{
      ...statement, category: 'supersedes',
      text: `Kestrel launches on Friday 2027-06-04. Replaces [[Kestrel#^${first.written[0].line_id}]]`,
    }],
  });
  assert.equal(replacement.written[0].line, 13);

  // Each call starts a new process. Neither reader gets the dates in the query.
  function check(who) {
    const { hits } = call(root, who, 'search', { scope: ['notes'], query: 'Kestrel' });
    const old = hits.find(hit => hit.loc.line_id === first.written[0].line_id);
    assert.equal(old.superseded_by[0].line_id, replacement.written[0].line_id);
    const { lines, text } = read(who);
    assert.deepEqual(lines.map(line => line.category), ['decision', 'supersedes']);
    assert.match(text.split('\n')[11], /Thursday 2027-06-03/);
    assert.match(text.split('\n')[12], /Friday 2027-06-04/);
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
    await page.getByRole('textbox', { name: 'Search notes on this map' }).fill('Kestrel');
    await page.keyboard.press('Enter');
    await page.getByText('1 matching note for “Kestrel” in person/alice', { exact: true }).waitFor();
    t.diagnostic(`init through both readers ${Math.round(recalled - started)} ms, sync through Atlas ${Math.round(performance.now() - recalled)} ms`);
  } finally {
    await server.stop();
  }
});
