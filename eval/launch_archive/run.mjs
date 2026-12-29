// One native release archive, from installation to the first line in Inspector.
import assert from 'node:assert/strict';
import { execFileSync, spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { once } from 'node:events';
import {
  copyFileSync,
  existsSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  realpathSync,
  rmSync,
} from 'node:fs';
import { createRequire } from 'node:module';
import { createServer, isIPv4 } from 'node:net';
import { tmpdir } from 'node:os';
import { basename, join, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';
import { parseArgs } from 'node:util';

import { playwrightEnv, revisionsOf, tripleOf } from '../../ui/scripts/parity/judge.mjs';
import { expectBuiltUi } from '../../ui/e2e/support/assets.ts';

import { correctionJourney } from './correction.mjs';

const repo = resolve(import.meta.dirname, '../..');
const targets = [
  'x86_64-unknown-linux-musl',
  'aarch64-unknown-linux-musl',
  'aarch64-apple-darwin',
  'x86_64-apple-darwin',
];
const vault = 'person/alice';
const note = 'notes/harbour-schedule.md';
const title = 'Harbour schedule';
const text = 'The harbour ferry leaves on Thursday';
const source = 'Fictional timetable';
const sha256 = (bytes) => createHash('sha256').update(bytes).digest('hex');

function install({ archive, manifest, target }, home, env, report, step) {
  const exec = (file, args, extra = {}) =>
    execFileSync(file, args, {
      cwd: home,
      env: { ...env, ...extra },
      stdio: 'pipe',
      timeout: 30000,
      killSignal: 'SIGKILL',
      maxBuffer: 128 * 1024 * 1024,
    });
  step('checkout');
  const revision = exec('git', ['-C', repo, 'rev-parse', 'HEAD']).toString().trim();
  assert.match(revision, /^[a-f0-9]{40}$/);
  report.sha = revision;
  const changes = exec('git', [
    '-C',
    repo,
    'status',
    '--porcelain',
    '--',
    'ui',
    'rattle/rust',
    'packaging',
    'install.sh',
    'eval/launch_archive',
  ]);
  assert.equal(changes.length, 0);
  step('candidate');
  const version = exec(join(repo, 'packaging/version.sh'), []).toString().trim();
  const name = basename(archive);
  const release = ['v' + version, 'v' + version + '-dev.' + revision.slice(0, 12)].find(
    (v) => name === 'exograph-' + v + '-' + target + '.tar.gz',
  );
  assert(release);

  // Stage private copies once. The installer fetches only from this file URL.
  const base = join(home, 'local release');
  const files = join(base, 'download', release);
  mkdirSync(files, { recursive: true });
  const staged = join(files, name);
  copyFileSync(archive, staged);
  copyFileSync(manifest, join(files, 'SHA256SUMS'));
  step('checksum');
  report.archive_sha256 = sha256(readFileSync(staged));
  const sums = readFileSync(join(files, 'SHA256SUMS'), 'utf8').trim().split(/\r?\n/);
  const matches = sums.map((line) => line.split(/\s+/)).filter(([, file]) => file === name);
  assert.deepEqual(matches, [[report.archive_sha256, name]]);

  step('identity');
  const bytes = exec('tar', ['-xOzf', staged, basename(name, '.tar.gz') + '/exograph']);
  assert.equal(tripleOf(bytes), target);
  assert.deepEqual(revisionsOf(bytes), [revision]);
  step('install');
  // Leave target detection to the real installer. Only this target was staged.
  exec('sh', [join(repo, 'install.sh')], {
    EXOGRAPH_VERSION: release,
    EXOGRAPH_DOWNLOAD_URL: pathToFileURL(base).href,
  });
  const bin = join(home, '.local/bin/exograph');
  const installed = readFileSync(bin);
  assert(installed.equals(bytes));
  report.binary_sha256 = sha256(installed);
  assert.equal(exec(bin, ['--version']).toString().trim(), 'exograph ' + version);
  step('init');
  exec(bin, ['init', '--name', 'alice', '--no-clients']);
  return { bin, exec: (args) => exec(bin, args) };
}

async function write(page, home) {
  await page.getByRole('banner').getByRole('button', { name: 'Add a memory' }).click();
  const add = page.getByRole('dialog', { name: 'Add a memory' });
  await add.getByLabel('What should be remembered?').fill(text);
  await add.getByLabel('Topic').fill(title);
  await add.getByLabel('Where or when was this said?').fill(source);
  await add.getByRole('button', { name: 'Save' }).click();
  const saved = page.getByRole('dialog', { name: 'Memory saved' });
  await saved.getByRole('button', { name: 'Done' }).click();
  const file = readFileSync(join(home, 'exograph/vaults', vault, note));
  assert(file.includes(text) && file.includes(source));
}

async function inspect(page) {
  const tree = page.getByRole('tree', { name: 'Vaults you can read' });
  const row = tree.getByRole('treeitem', { name: vault + ', 1 note', exact: true });
  await row.waitFor();
  if ((await row.getAttribute('aria-expanded')) !== 'true') await row.press('ArrowRight');
  const folder = tree.getByRole('treeitem', { name: 'notes, 1 note', exact: true });
  if ((await folder.getAttribute('aria-expanded')) !== 'true') await folder.press('ArrowRight');
  await tree.getByRole('treeitem', { name: title + ', 1 line, ' + vault }).click();
  await page.getByRole('button', { name: 'Open in Inspector' }).click();
  // Atlas also has an option with this text until the Inspector chunk loads.
  await page.getByRole('heading', { level: 1, name: 'Inspector', exact: true }).waitFor();
  await page.getByRole('option').filter({ hasText: text }).click();
  const url = new URL(page.url());
  assert.equal(url.pathname, '/inspect');
  assert.equal(url.searchParams.get('vault'), vault);
  assert.equal(url.searchParams.get('note'), note);
  await page
    .getByRole('complementary', { name: 'Why this line' })
    .filter({ hasText: source })
    .waitFor();
}

async function visit(bin, env, dist, step, journey, previous) {
  const restart = Boolean(previous);
  step(restart ? 'restart' : 'first_start');
  const child = spawn(bin, ['ui', '--as', 'person:alice'], {
    cwd: env.HOME,
    env,
    stdio: ['ignore', 'ignore', 'pipe'],
  });
  const closed = once(child, 'close').catch(() => [null]);
  const deadline = setTimeout(() => child.kill('SIGKILL'), 90000);
  const lines = createInterface({ input: child.stderr });
  let browser;
  try {
    let link;
    let fallback = false;
    for await (const line of lines) {
      if (line.includes('port 4747 is taken')) fallback = true;
      if (line.includes('/#token=')) {
        link = new URL(line.split(' ').at(-1));
        break;
      }
    }
    assert(
      link &&
        link.protocol === 'http:' &&
        isIPv4(link.hostname) &&
        link.hostname.startsWith('127.') &&
        link.port,
    );
    assert.equal(link.port !== '4747', fallback);
    assert.match(link.hash, /^#token=exgui_[a-f0-9]{64}$/);
    const token = link.hash.slice('#token='.length);
    if (restart) {
      assert(fallback);
      assert.notEqual(token, previous.token);
    }
    step(restart ? 'reauthenticate' : 'authenticate');
    const session = link.origin + '/api/session';
    const headers = restart ? { authorization: 'Bearer ' + previous.token } : {};
    const refused = await fetch(session, {
      headers,
      redirect: 'error',
      signal: AbortSignal.timeout(5000),
    });
    assert.equal(refused.status, 401);
    if (!restart || journey) {
      step(restart ? 'restarted_ui' : 'embedded_ui');
      await expectBuiltUi(link.origin, dist);
    }
    step(restart ? 'reopen_atlas' : journey ? 'open_atlas' : 'welcome');
    const { chromium } = createRequire(join(repo, 'ui/package.json'))('playwright');
    browser = await chromium.launch({ env });
    const page = await browser.newPage({
      serviceWorkers: 'block',
      viewport: { width: 1440, height: 900 },
    });
    page.setDefaultTimeout(25000);
    let external = 0;
    await page.route('**/*', (route) => {
      if (new URL(route.request().url()).origin === link.origin) return route.continue();
      external++;
      return route.abort();
    });
    await page.routeWebSocket('**/*', (socket) => {
      if (new URL(socket.url()).host === link.host) {
        socket.connectToServer();
        return;
      }
      external++;
      return socket.close();
    });
    const [answer] = await Promise.all([page.waitForResponse(session), page.goto(link.href)]);
    assert.equal(answer.status(), 200);
    assert.equal((await answer.json()).caller.actor, 'person:alice');
    const canvas = page.getByTestId('atlas-canvas');
    if (!restart && !journey) {
      await page.getByRole('heading', { name: 'Welcome to Exograph' }).waitFor();
      await page.getByRole('button', { name: 'Open Atlas' }).click();
      await page.getByRole('treeitem', { name: vault + ', 0 notes' }).waitFor();
      // The live stream includes this visitor's own writes only with this option on.
      const closedDrawer = page.locator('[data-trace-drawer="collapsed"]');
      const openDrawer = page.locator('[data-trace-drawer="open"]');
      await closedDrawer.getByRole('button').click();
      await openDrawer.getByRole('checkbox', { name: 'Show my own calls' }).check();
      await openDrawer.getByRole('button', { name: 'Close', exact: true }).click();
      await closedDrawer.waitFor();
      // Observe the canvas itself. A changed count or a moving overlay alone
      // does not show that the map drew this particular new note.
      const drawn = await canvas.evaluateHandle((el, title) => {
        const context = el.getContext('2d');
        const draw = context.fillText.bind(context);
        let changed = false;
        context.fillText = (label, ...args) => {
          if (label !== title || changed) return draw(label, ...args);
          const before = el.toDataURL();
          draw(label, ...args);
          changed = before !== el.toDataURL();
        };
        return () => changed;
      }, title);
      step('write');
      await write(page, env.HOME);
      step('growth');
      await page.getByRole('treeitem', { name: vault + ', 1 note' }).waitFor();
      await page.waitForFunction((wasDrawn) => wasDrawn(), drawn);
    }
    await canvas.waitFor();
    assert.equal(new URL(page.url()).hash, '');
    let targets;
    if (journey) {
      targets = await journey.visit(page, link.origin);
    } else {
      step(restart ? 'persisted_source' : 'source');
      await inspect(page);
    }
    assert.equal(external, 0);
    step(restart ? 'restart_stop' : 'first_stop');
    return { token, targets, host: link.hostname, defaultPort: !fallback };
  } finally {
    try {
      await browser?.close();
    } finally {
      child.kill('SIGTERM');
      const [code] = await closed;
      clearTimeout(deadline);
      assert.equal(code, 0);
    }
  }
}

// Keep evidence to checked identities, fixed labels and timings. Neither browser
// diagnostics nor server output (including the sign-in link) may reach the report.
export async function run(args, dist = join(repo, 'ui/dist'), removeHome = rmSync) {
  const start = performance.now();
  const report = { result: 'FAIL', timings_ms: {}, cleanup: false, unrun: targets };
  let at = start;
  let phase;
  function step(next) {
    const now = performance.now();
    if (phase) report.timings_ms[phase] = Math.round(now - at);
    at = now;
    phase = next;
  }
  let home;
  const busy = createServer((socket) => socket.destroy());
  try {
    step('inputs');
    assert(targets.includes(args.target));
    report.target = args.target;
    report.unrun = targets.filter((t) => t !== args.target);
    home = mkdtempSync(join(tmpdir(), 'Atlas clean install '));
    const env = {
      HOME: home,
      TMPDIR: join(home, 'tmp'),
      PATH: '/usr/bin:/bin:/usr/sbin:/sbin',
      USER: 'alice',
      GIT_CONFIG_NOSYSTEM: '1',
    };
    mkdirSync(env.TMPDIR);
    const { bin, exec } = install(args, home, env, report, step);
    const journey = args.correction ? correctionJourney(exec, home, step) : undefined;
    const first = await visit(bin, env, dist, step, journey);
    journey?.replace();
    report.default_port = first.defaultPort;
    step('occupied_port');
    try {
      await once(busy.listen(4747, first.host), 'listening');
    } catch (error) {
      if (error.code !== 'EADDRINUSE') throw error;
    }
    const second = await visit(bin, env, dist, step, journey, first);
    if (journey) report.correction = second.targets;
    report.result = 'PASS';
  } catch {
    report.failed = phase;
  } finally {
    step('cleanup');
    try {
      if (busy.listening) await new Promise((done) => busy.close(done));
      if (home) removeHome(home, { recursive: true, force: true, maxRetries: 3 });
      report.cleanup = !home || !existsSync(home);
    } catch {
      report.cleanup = false;
    }
    if (!report.cleanup) {
      report.result = 'FAIL';
      report.failed ??= 'cleanup';
    }
    step(null);
    report.total_ms = Math.round(performance.now() - start);
  }
  return report;
}

export function inputs() {
  const string = { type: 'string' };
  try {
    return parseArgs({
      options: {
        archive: string,
        manifest: string,
        target: string,
        correction: { type: 'boolean' },
      },
    }).values;
  } catch {
    return {};
  }
}

if (process.argv[1] && import.meta.filename === realpathSync(process.argv[1])) {
  // Playwright reads remote browser settings from Node's own environment.
  process.env = playwrightEnv(process.env);
  delete process.env.DEBUG;
  const report = await run(inputs());
  console.log(JSON.stringify(report));
  if (report.result !== 'PASS') process.exitCode = 1;
}
