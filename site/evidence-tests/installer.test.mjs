// Is the installer that a visitor reads the one that the page's command runs, and does the
// page's check notice when it is another? Nothing is downloaded or installed here.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';

const read = path => readFileSync(new URL(path, import.meta.url), 'utf8');
const page = path => process.env.SITE_DIR ? readFileSync(join(process.env.SITE_DIR, path), 'utf8') : read('../' + path);
const home = page('index.html');
const install = home.match(/<section[^>]* id="install">.*?<\/section>/s)[0];
const commands = html => [...html.matchAll(/<pre[^>]*><code>(.*?)<\/code><\/pre>/gs)]
  .map(([, code]) => code.replaceAll('&amp;', '&'));
const [details] = install.match(/<details>.*?<\/details>/s);
const [oneLine] = commands(install);
const [download, check, show, run, ...more] = commands(details);

const base = 'https://github.com/bigthonk/exograph/releases/latest/download/';

const published = { script: read('v0.1.0/install.sh'), sums: read('v0.1.0/SHA256SUMS') };
const template = read('../../install.sh');
const release = version => template.replace('__EXOGRAPH_VERSION__', version);
const sumsFor = script =>
  `${'0'.repeat(64)}  other.tar.gz\n${createHash('sha256').update(script).digest('hex')}  install.sh\n`;

/** Runs the page's check in a folder with these two files. Nothing else from the page is run. */
function checked(t, { script, sums }) {
  assert.equal(check, String.raw`entry=$(grep '  install[.]sh$' SHA256SUMS) && printf '%s\n' "$entry" | sha256sum -c -`);
  const folder = mkdtempSync(join(tmpdir(), 'exograph-check-'));
  t.after(() => rmSync(folder, { recursive: true }));
  writeFileSync(join(folder, 'install.sh'), script);
  writeFileSync(join(folder, 'SHA256SUMS'), sums);
  // The page says to write the other name on macOS.
  const mac = spawnSync('sh', ['-c', 'command -v sha256sum']).status !== 0;
  const command = mac ? check.replace('sha256sum', 'shasum -a 256') : check;
  const { status, stdout } = spawnSync('sh', ['-c', command], { cwd: folder, encoding: 'utf8' });
  return { ok: status === 0, stdout };
}

test('the files to read come from the release that the one-line command installs', () => {
  const files = [base + 'install.sh', base + 'SHA256SUMS'];
  assert.equal(oneLine, `curl -fsSL ${files[0]} | sh`);
  assert.equal(download, 'mkdir exograph-installer && cd exograph-installer &&\n' +
    `curl -fsSL -O ${files[0]} -O ${files[1]}`);
  assert.deepEqual([...details.matchAll(/href="([^"]*)"/g)].map(([, href]) => href), files);
  // What was read is run: nothing is fetched a second time.
  assert.deepEqual([show, run, more], ['less install.sh', 'sh install.sh', []]);
  // The script on main is the template of the next release.
  assert.doesNotMatch(install, /blob\/main\/install\.sh/);
});

test('first steps offer the released offline demo before client setup', () => {
  for (const [name, text] of [
    ['homepage', install], ['quickstart', page('start/index.html')],
    ['README', read('../../README.md')], ['guide', read('../../docs/GUIDE.md')],
  ]) {
    const setup = text.search(/(?:exograph|"\$exo") init/);
    assert.ok(setup >= 0, `${name}: missing setup command`);
    assert.ok(text.slice(0, setup).includes('exograph demo'), `${name}: missing demo before setup`);
  }
  const demos = read('../../demo/README.md');
  assert.match(demos, /0\.2\.0.*`exograph demo`/);
  assert.doesNotMatch(demos, /Source build only/i);
});

test('the installer published with 0.1.0 passes, and names its release', t => {
  assert.deepEqual(checked(t, published), { ok: true, stdout: 'install.sh: OK\n' });
  assert.match(published.script, /^SCRIPT_VERSION="v0\.1\.0"$/m);
});

test('the next release passes with its own checksums', t => {
  const script = release('v9.9.9');
  assert.match(script, /^SCRIPT_VERSION="v9\.9\.9"$/m);
  assert.ok(checked(t, { script, sums: sumsFor(script) }).ok);
});

for (const [what, files] of Object.entries({
  'the template on main': { script: template, sums: published.sums },
  'another release’s installer': { script: release('v9.9.9'), sums: published.sums },
  'another release’s checksums': { script: published.script, sums: sumsFor(release('v9.9.9')) },
  'a changed installer': { script: published.script + '\n', sums: published.sums },
  'checksums without the installer': { script: published.script, sums: sumsFor('').split('\n')[0] + '\n' },
})) {
  test(`the check fails for ${what}`, t => {
    const { ok, stdout } = checked(t, files);
    assert.equal(ok, false);
    assert.doesNotMatch(stdout, /OK/);
  });
}
