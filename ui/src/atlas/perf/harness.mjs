// What the Atlas benchmark scripts share: loading this folder's TypeScript through Vite,
// running the real `exograph` binary, an assistant over stdio, and writing a seeded root.
// Node only; nothing here is part of the build or the tests.

import { execFileSync, spawn } from 'node:child_process';
import {
  createReadStream,
  existsSync,
  mkdirSync,
  mkdtempSync,
  readdirSync,
  rmSync,
  statSync,
  writeFileSync,
} from 'node:fs';
import { createServer, request as httpRequest } from 'node:http';
import { tmpdir } from 'node:os';
import { dirname, extname, join, normalize, resolve, sep } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';

export const here = fileURLToPath(new URL('.', import.meta.url));
/** The `ui/` folder. */
export const UI = resolve(here, '../../..');
/** The repository's root. */
export const REPO = resolve(UI, '..');

/** How long a process may take to start or answer. A loaded machine is slow, not stuck. */
const START_MS = 180_000;

/** Loads this folder's TypeScript (and the Atlas's own modules) as they are. */
export async function loadModules() {
  const { createServer } = await import('vite');
  const vite = await createServer({
    root: UI,
    configFile: false,
    logLevel: 'error',
    appType: 'custom',
    server: { middlewareMode: true, hmr: false, watch: null, ws: false },
  });
  return {
    load: (path) => vite.ssrLoadModule(path),
    close: () => vite.close(),
  };
}

/** The binary under test: `--binary`, else $EXOGRAPH_BIN. It must have the UI built in. */
export function binaryFrom(option) {
  const path = option ?? process.env.EXOGRAPH_BIN;
  if (!path) {
    throw new Error(
      'Name the binary to measure with --binary <path> or EXOGRAPH_BIN: the portable build with the UI, from `cargo build --manifest-path rattle/rust/Cargo.toml --locked --release -p exograph --features ui`.',
    );
  }
  return resolve(path);
}

const running = new Set();
process.once('exit', () => {
  for (const child of running) child.kill('SIGKILL');
});

function track(child) {
  running.add(child);
  child.once('exit', () => running.delete(child));
  return child;
}

/** Runs `exograph <args>` to its end and returns its standard output. */
export function run(binary, args) {
  return execFileSync(binary, args, {
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'pipe'],
    timeout: START_MS * 10,
    maxBuffer: 64 * 1024 * 1024,
  });
}

/** A log as it may be shown: without the token of a printed link. */
function redacted(log) {
  return log.join('\n').replace(/#token=\S+/g, '#token=<redacted>');
}

/** `exograph ui` for the benchmark's person: its origin and the token of its link. */
export async function startUi(binary, root, person) {
  const child = track(
    spawn(binary, ['ui', '--root', root, '--as', person, '--port', '0'], {
      stdio: ['ignore', 'ignore', 'pipe'],
    }),
  );
  const log = [];
  const started = performance.now();
  const match = await new Promise((done, fail) => {
    const timer = setTimeout(() => {
      child.kill('SIGKILL');
      fail(new Error(`exograph ui did not start:\n${redacted(log)}`));
    }, START_MS);
    child.once('exit', (code) => {
      clearTimeout(timer);
      fail(new Error(`exograph ui exited (${String(code)}):\n${redacted(log)}`));
    });
    createInterface({ input: child.stderr }).on('line', (line) => {
      log.push(line);
      const found = /open this link to use the UI: (http:\/\/127\.0\.0\.1:\d+)\/#token=(\S+)/.exec(
        line,
      );
      if (found) {
        clearTimeout(timer);
        done(found);
      }
    });
  });
  const origin = match[1];
  const token = match[2];
  let exited = false;
  child.once('exit', () => {
    exited = true;
  });
  return {
    origin,
    token,
    /** From the process starting to its link being printed. */
    startMs: performance.now() - started,
    link: (path = '/') => `${origin}${path}#token=${token}`,
    /** `GET /api/graph` as the page asks it; the answer, and how long it took. */
    async graph(query = {}) {
      const qs = new URLSearchParams(query).toString();
      const from = performance.now();
      const response = await fetch(`${origin}/api/graph${qs ? `?${qs}` : ''}`, {
        headers: { authorization: `Bearer ${token}` },
      });
      const text = await response.text();
      const ms = performance.now() - from;
      return { status: response.status, body: JSON.parse(text), ms, bytes: text.length };
    },
    async stop() {
      if (exited) return;
      const gone = new Promise((done) => child.once('exit', done));
      child.kill('SIGTERM');
      const timer = setTimeout(() => child.kill('SIGKILL'), 10_000);
      await gone;
      clearTimeout(timer);
    },
  };
}

/** `exograph serve` over stdio: an assistant's persistent MCP session. */
export async function startAgent(binary, root, as, forChain) {
  const child = track(
    spawn(binary, ['serve', '--root', root, '--as', as, '--for', forChain], {
      stdio: ['pipe', 'pipe', 'ignore'],
    }),
  );
  const waiting = new Map();
  let id = 0;
  createInterface({ input: child.stdout }).on('line', (line) => {
    let message;
    try {
      message = JSON.parse(line);
    } catch {
      return;
    }
    if (typeof message.id === 'number') {
      waiting.get(message.id)?.(message);
      waiting.delete(message.id);
    }
  });
  const send = (message) => child.stdin.write(`${JSON.stringify(message)}\n`);
  const request = (method, params) => {
    const mine = ++id;
    return new Promise((done, fail) => {
      const timer = setTimeout(() => {
        fail(new Error(`no answer to ${method} from the assistant's session`));
      }, START_MS);
      waiting.set(mine, (message) => {
        clearTimeout(timer);
        done(message);
      });
      send({ jsonrpc: '2.0', id: mine, method, params });
    });
  };
  await request('initialize', {
    protocolVersion: '2025-06-18',
    capabilities: {},
    clientInfo: { name: 'atlas-bench-assistant', version: '1.0.0' },
  });
  send({ jsonrpc: '2.0', method: 'notifications/initialized' });
  return {
    /** A `tools/call`: the tool's answer, and how long the call took. A refusal throws. */
    async call(name, args) {
      const from = performance.now();
      const message = await request('tools/call', { name, arguments: args });
      const ms = performance.now() - from;
      const result = message.result;
      if (message.error || !result || result.isError) {
        throw new Error(`${name} was refused: ${JSON.stringify(message.error ?? result)}`);
      }
      return { ms, result: result.structuredContent ?? result };
    },
    async stop() {
      if (child.exitCode !== null || child.signalCode !== null) return;
      const gone = new Promise((done) => child.once('exit', done));
      child.stdin.end();
      const timer = setTimeout(() => child.kill('SIGKILL'), 10_000);
      await gone;
      clearTimeout(timer);
    },
  };
}

/** The bytes under a directory. */
export function bytesUnder(dir) {
  let total = 0;
  let entries;
  try {
    entries = readdirSync(dir, { withFileTypes: true });
  } catch {
    return 0;
  }
  for (const entry of entries) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) total += bytesUnder(path);
    else if (entry.isFile()) total += statSync(path).size;
  }
  return total;
}

/**
 * Writes a root of `notes` derived notes under a new temporary directory and indexes it,
 * so a server started on it answers from the index. Returns the root and what it cost.
 */
export function seedRoot(binary, plan, notes, base = process.env.TMPDIR ?? tmpdir()) {
  const dir = mkdtempSync(join(base, `exograph-atlas-bench-${notes}-`));
  const root = join(dir, 'root');
  const from = performance.now();
  mkdirSync(root, { recursive: true });
  writeFileSync(join(root, 'exograph.toml'), plan.CONFIG);
  const made = new Set();
  let files = 0;
  for (const file of plan.seedFiles(notes)) {
    const path = join(root, 'vaults', file.vault, file.path);
    const parent = dirname(path);
    if (!made.has(parent)) {
      mkdirSync(parent, { recursive: true });
      made.add(parent);
    }
    writeFileSync(path, file.body);
    files += 1;
  }
  const written = performance.now();
  run(binary, ['sync', '--root', root, '--no-fetch']);
  const synced = performance.now();
  return {
    root,
    files,
    writeMs: written - from,
    syncMs: synced - written,
    vaultBytes: bytesUnder(join(root, 'vaults')),
    indexBytes: bytesUnder(join(root, 'index')),
    remove: () => rmSync(dir, { recursive: true, force: true }),
  };
}

/** The server's content security policy (design spec 14), sent with the prototype's page too. */
const CSP =
  "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'";
const TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
  '.txt': 'text/plain; charset=utf-8',
  '.woff2': 'font/woff2',
};

/**
 * Builds the prototype's page (progressive/index.html) as the app is built, into `outDir`.
 * It is a build of its own: the app's `dist` does not hold it. Returns the page's file.
 */
export async function buildPrototype(outDir) {
  const { build } = await import('vite');
  const { default: react } = await import('@vitejs/plugin-react');
  const { default: tailwindcss } = await import('@tailwindcss/vite');
  // Vite's development server (loadModules) sets NODE_ENV to development, and a build
  // in the same process would then bundle React's development build. The page is
  // measured against the production build of the app, so it is built as one.
  const before = process.env.NODE_ENV;
  process.env.NODE_ENV = 'production';
  try {
    await buildFor(build, [react(), tailwindcss()], outDir);
  } finally {
    if (before === undefined) delete process.env.NODE_ENV;
    else process.env.NODE_ENV = before;
  }
  return join(outDir, 'src', 'atlas', 'perf', 'progressive', 'index.html');
}

async function buildFor(build, plugins, outDir) {
  await build({
    root: UI,
    configFile: false,
    mode: 'production',
    logLevel: 'warn',
    plugins,
    build: {
      outDir,
      emptyOutDir: true,
      target: 'es2022',
      sourcemap: false,
      modulePreload: { polyfill: false },
      assetsInlineLimit: 0,
      reportCompressedSize: false,
      rollupOptions: { input: join(here, 'progressive', 'index.html') },
    },
  });
}

/**
 * Serves the prototype's build on loopback and passes /api to a running `exograph ui`,
 * without the page's Origin (the server answers only its own origin, and to it this is a
 * client without one, as with `npm run dev`). `api` can be changed between runs.
 */
export async function servePrototype(outDir, page) {
  const target = { origin: null };
  const server = createServer((request, response) => {
    const url = new URL(request.url ?? '/', 'http://127.0.0.1');
    if (url.pathname.startsWith('/api/')) {
      if (!target.origin) {
        response.statusCode = 503;
        response.end();
        return;
      }
      const headers = { ...request.headers };
      delete headers.origin;
      delete headers.host;
      const upstream = httpRequest(
        `${target.origin}${url.pathname}${url.search}`,
        { method: request.method, headers },
        (answer) => {
          response.writeHead(answer.statusCode ?? 502, answer.headers);
          answer.pipe(response);
        },
      );
      upstream.on('error', () => {
        response.statusCode = 502;
        response.end();
      });
      request.pipe(upstream);
      return;
    }
    response.setHeader('Content-Security-Policy', CSP);
    response.setHeader('Referrer-Policy', 'no-referrer');
    let path = normalize(join(outDir, url.pathname));
    const inside = path.startsWith(outDir.endsWith(sep) ? outDir : outDir + sep);
    if (!inside || !existsSync(path) || statSync(path).isDirectory()) path = page;
    response.setHeader('Content-Type', TYPES[extname(path)] ?? 'application/octet-stream');
    createReadStream(path).pipe(response);
  });
  await new Promise((done) => server.listen(0, '127.0.0.1', done));
  const origin = `http://127.0.0.1:${server.address().port}`;
  return {
    origin,
    /** Points /api at a server: its origin, or null for none. */
    use(apiOrigin) {
      target.origin = apiOrigin;
    },
    close: () => new Promise((done) => server.close(done)),
  };
}
