// Scratch, never merged. The opener handoff in a real browser and plain MCP, on one installed program.
//   node smoke.mjs <program> <folder with node_modules/playwright-core or @playwright/test>
// It prints no token: a failure names the check alone.
import { spawn, execFileSync } from 'node:child_process';
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const program = resolve(process.argv[2]);
const { chromium } = createRequire(resolve(process.argv[3], 'package.json'))('@playwright/test');
const D = realpathSync(mkdtempSync(join(tmpdir(), 'smoke-')));
for (const d of ['home', 'empty', 'bin', 'tmp', 'cwd']) mkdirSync(join(D, d));
const root = join(D, 'root');
const base = { HOME: join(D, 'home'), USER: 'alice', EXOGRAPH_ROOT: root, TMPDIR: join(D, 'tmp') };
const full = { ...base, PATH: process.env.PATH };
let count = 0;
const ok = (what, holds) => { if (!holds) throw new Error(`FAIL ${what}`); count += 1; console.log(`ok   ${what}`); };
const started = new Set();
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
async function until(what, f) {
  for (const end = Date.now() + 30_000; Date.now() < end; await wait(50)) { const v = f(); if (v) return v; }
  throw new Error(`FAIL waited 30 s for ${what}`);
}
/** Starts a server and gives what it says on standard error. */
function start(args, env) {
  const child = spawn(program, args, { cwd: join(D, 'cwd'), env, stdio: ['pipe', 'pipe', 'pipe'] });
  started.add(child);
  const s = { child, err: '', out: '' };
  child.stderr.setEncoding('utf8').on('data', (t) => (s.err += t));
  child.stdout.setEncoding('utf8').on('data', (t) => (s.out += t));
  s.stop = async (signal = 'SIGTERM') => {
    if (child.exitCode === null && child.signalCode === null) { child.kill(signal); await new Promise((r) => child.once('exit', r)); }
    started.delete(child);
  };
  return s;
}
const init = (id) => ({ jsonrpc: '2.0', id, method: 'initialize', params: { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 'smoke', version: '1' } } });
const ready = { jsonrpc: '2.0', method: 'notifications/initialized' };
const list = { jsonrpc: '2.0', id: 2, method: 'tools/list', params: {} };
const status = { jsonrpc: '2.0', id: 3, method: 'tools/call', params: { name: 'status', arguments: { verbosity: 'detailed' } } };
const EIGHT = ['history', 'links', 'map', 'note_append', 'read', 'search', 'status', 'symbol'];
function mcpOk(how, i, l, s) {
  ok(`${how}: initialize says 0.2.0`, i.result.serverInfo.version === '0.2.0');
  ok(`${how}: the eight tools`, JSON.stringify(l.result.tools.map((t) => t.name).sort()) === JSON.stringify(EIGHT));
  ok(`${how}: status answers`, s.result.isError !== true && JSON.parse(s.result.content[0].text).server.version === '0.2.0');
}
async function signIn(browser, how, url, token) {
  const page = await (await browser.newContext()).newPage();
  const session = page.waitForResponse((r) => new URL(r.url()).pathname === '/api/session' && r.status() === 200, { timeout: 60_000 });
  await page.goto(url).catch(() => {});       // the page of the opener goes on at once
  const said = await (await session).json();
  ok(`${how}: signed in as person:alice`, said.caller.actor === 'person:alice');
  await page.getByRole('navigation', { name: 'Views' }).first().waitFor({ timeout: 30_000 });
  ok(`${how}: the views are there`, true);
  ok(`${how}: the address no longer has the token`, !page.url().includes('token') && !page.url().includes(token));
  await page.context().close();
}
const link = /open this link to use the UI: (\S+#token=(\S+))/;

let failed = false;
const browser = await chromium.launch();
try {
  execFileSync(program, ['init', '--name', 'alice', '--no-clients'], { env: full, cwd: join(D, 'cwd'), stdio: 'ignore' });
  // 1. No opener on PATH: the printed link.
  {
    const s = start(['ui', '--as', 'person:alice', '--open', '--port', '0'], { ...base, PATH: join(D, 'empty') });
    const m = await until('the link', () => s.err.match(link));
    await signIn(browser, 'printed link, no opener', m[1], m[2]);
    await s.stop();
  }
  // 2. A stand-in for the system's opener.
  {
    const args = join(D, 'opened');
    const fake = join(D, 'bin', process.platform === 'darwin' ? 'open' : 'xdg-open');
    writeFileSync(fake, `#!/bin/sh\nprintf '%s\\n' "$@" > '${args}.part' && /bin/mv '${args}.part' '${args}'\n`);
    chmodSync(fake, 0o755);
    const s = start(['ui', '--as', 'person:alice', '--open', '--port', '0'], { ...base, PATH: join(D, 'bin') });
    const m = await until('the link', () => s.err.match(link));
    await until('the opener', () => existsSync(args));
    const given = readFileSync(args, 'utf8').trimEnd().split('\n');
    ok('opener: one argument, a file, without the token', given.length === 1 && existsSync(given[0]) && !given[0].includes(m[2]));
    ok('opener: the file is private (0600)', (statSync(given[0]).mode & 0o777) === 0o600);
    await signIn(browser, 'opener', pathToFileURL(given[0]).href, m[2]);
    await s.stop();
    ok('opener: the file is gone after the server stopped', !existsSync(given[0]));
  }
  // 3. MCP over stdio.
  {
    const s = start(['serve', '--as', 'person:alice'], full);
    for (const message of [init(1), ready, list, status]) s.child.stdin.write(`${JSON.stringify(message)}\n`);
    const lines = await until('three answers', () => { const l = s.out.split('\n').filter(Boolean); return l.length >= 3 && s.out.endsWith('\n') ? l : null; });
    const by = (id) => lines.map((l) => JSON.parse(l)).find((a) => a.id === id);
    mcpOk('stdio', by(1), by(2), by(3));
    await s.stop();
  }
  // 4. MCP over HTTP, without the UI and with it.
  const { token } = JSON.parse(execFileSync(program, ['credential', 'issue', '--as', 'person:alice'], { env: full, cwd: join(D, 'cwd'), encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }));
  for (const ui of [false, true]) {
    const how = ui ? 'HTTP with --ui' : 'HTTP without --ui';
    const s = start(['serve', '--http', '127.0.0.1:0', ...(ui ? ['--ui'] : [])], full);
    const at = (await until('the address', () => s.err.match(/ over HTTP at (http:\/\/[^\s/]+)\/mcp/)))[1];
    const auth = { authorization: `Bearer ${token}` };
    let session;
    const post = async (message, headers = auth) => {
      const r = await fetch(`${at}/mcp`, { method: 'POST', body: JSON.stringify(message), headers: { 'content-type': 'application/json', accept: 'application/json, text/event-stream', ...(session && { 'mcp-session-id': session, 'mcp-protocol-version': '2025-06-18' }), ...headers } });
      const text = await r.text();
      // A stream may begin with an event that has no data.
      const data = [...text.matchAll(/^data: *(.+)$/gm)].at(-1)?.[1] ?? text;
      return { status: r.status, headers: r.headers, json: r.status === 200 ? JSON.parse(data) : null };
    };
    ok(`${how}: /mcp without a token is 401`, (await post(init(1), { authorization: '' })).status === 401);
    ok(`${how}: /mcp with a wrong token is 401`, (await post(init(1), { authorization: 'Bearer wrong' })).status === 401);
    const i = await post(init(1));
    session = i.headers.get('mcp-session-id');
    ok(`${how}: a session id`, Boolean(session));
    await post(ready);
    mcpOk(how, i.json, (await post(list)).json, (await post(status)).json);
    const get = (path, headers) => fetch(at + path, { headers, redirect: 'manual' });
    if (ui) {
      ok(`${how}: / is served`, (await get('/', {})).status === 200);
      ok(`${how}: /api/session without a token is 401`, (await get('/api/session', {})).status === 401);
      ok(`${how}: /api/session with a wrong token is 401`, (await get('/api/session', { authorization: 'Bearer wrong' })).status === 401);
      const r = await get('/api/session', auth);
      ok(`${how}: /api/session names the caller`, r.status === 200 && (await r.json()).caller.actor === 'person:alice');
    } else {
      for (const path of ['/', '/api/session']) ok(`${how}: ${path} is 404`, (await get(path, auth)).status === 404);
    }
    await s.stop();
  }
  console.log(`${count} smoke checks passed`);
} catch (error) {
  failed = true;
  console.log(String(error?.message ?? error).split('\n')[0].replace(/token=\S+/g, 'token=...').slice(0, 300));
} finally {
  for (const child of started) child.kill('SIGKILL');
  await browser.close();
  rmSync(D, { recursive: true, force: true });
}
process.exit(failed ? 1 : 0);
