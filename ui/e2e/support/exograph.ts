// Runs the real `exograph` binary for the suite: `exograph ui` on loopback, a stdio MCP
// server, `serve --http`, `call`, `sync` and `credential issue`. Every process is the
// binary built with `--features ui` (global-setup.ts), against a root in a temporary
// directory; nothing is mocked.

import { type ChildProcess, execFileSync, spawn } from 'node:child_process';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';

import { AGENT_WRITES, writeFixtureRoot } from './vaults.ts';

const here = dirname(fileURLToPath(import.meta.url));
/** The repository's root directory. */
export const REPO = resolve(here, '..', '..', '..');

/** The binary under test: $EXOGRAPH_BIN, else the debug build in the cargo target dir. */
export function binary(): string {
  const fromEnv = process.env['EXOGRAPH_BIN'];
  if (fromEnv) return fromEnv;
  const target = process.env['CARGO_TARGET_DIR'] ?? join(REPO, 'target');
  return join(resolve(REPO, target), 'debug', 'exograph');
}

/**
 * Every process this worker started that is still running. A test that times out never
 * reaches its `finally`, so whatever it started is killed when the worker exits instead
 * (Playwright ends a worker after a failed test), and no server outlives the run.
 */
const running = new Set<ChildProcess>();

function track<T extends ChildProcess>(child: T): T {
  running.add(child);
  child.once('exit', () => running.delete(child));
  return child;
}

process.once('exit', () => {
  for (const child of running) child.kill('SIGKILL');
});

/** How long a server may take to start or answer: the suite runs many processes. */
const START = 60_000;

/** Runs `exograph <args>` to its end, within `timeout` ms, and returns its standard output. */
export function run(args: string[], timeout = START * 2): string {
  return execFileSync(binary(), args, {
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'pipe'],
    timeout,
    // One that ignores SIGTERM would hold up the whole run.
    killSignal: 'SIGKILL',
  });
}

/** A fresh root in its own temporary directory. */
export function tempRoot(name: string): string {
  return join(mkdtempSync(join(tmpdir(), `exograph-e2e-${name}-`)), 'root');
}

/** Removes a root made by `tempRoot`, with its temporary directory; stop its servers first. */
export function removeRoot(root: string): void {
  rmSync(dirname(root), { recursive: true, force: true });
}

/** A server's log as it may be shown in an error: without the token of a printed link. */
function redacted(log: string[]): string {
  return log.join('\n').replace(/#token=\S+/g, '#token=<redacted>');
}

/**
 * Writes the fixture vault set into a new root, makes the agent writes through the
 * server, and indexes everything, so a server started on it answers at once.
 */
export function makeFixtureRoot(name: string, opts: { atlasNotes?: number } = {}): string {
  const root = tempRoot(name);
  try {
    writeFixtureRoot(root, opts);
    for (const write of AGENT_WRITES) {
      run([
        'call',
        '--root',
        root,
        '--as',
        write.as,
        '--for',
        write.for,
        'note_append',
        JSON.stringify(write.args),
      ]);
    }
    sync(root);
  } catch (error) {
    removeRoot(root);
    throw error;
  }
  return root;
}

/** `exograph sync --no-fetch`: brings the index up to date with the vaults. */
export function sync(root: string): void {
  run(['sync', '--root', root, '--no-fetch']);
}

/** `exograph sync`: also clones and fetches the repositories, which are on this machine. */
export function syncWithRepositories(root: string): void {
  run(['sync', '--root', root]);
}

/**
 * A tool call through `exograph call`, as `who`: its JSON answer, the result or the
 * error body (printed on standard output either way; an error exits 1).
 */
export function call(root: string, who: string[], tool: string, args: object): unknown {
  const argv = ['call', '--root', root, ...who, tool, JSON.stringify(args)];
  try {
    return JSON.parse(run(argv));
  } catch (error) {
    const stdout = (error as { stdout?: string }).stdout;
    if (typeof stdout === 'string' && stdout.trim().startsWith('{')) return JSON.parse(stdout);
    throw error;
  }
}

/** Issues a credential for the chain and returns its token. */
export function issue(root: string, as: string, forChain?: string): string {
  const out = run([
    'credential',
    'issue',
    '--root',
    root,
    '--as',
    as,
    ...(forChain ? ['--for', forChain] : []),
  ]);
  const { token } = JSON.parse(out) as { token?: string };
  if (!token) throw new Error(`no token in the output of credential issue: ${out}`);
  return token;
}

/** A running server process and its log. */
export class Server {
  readonly log: string[] = [];
  readonly child: ChildProcess;
  readonly origin: string;
  private exited = false;

  constructor(child: ChildProcess, origin: string) {
    this.child = child;
    this.origin = origin;
    child.on('exit', () => {
      this.exited = true;
    });
  }

  /** Stops the server (SIGTERM) and waits for it to exit. */
  async stop(): Promise<void> {
    if (this.exited) return;
    const done = new Promise<void>((resolve) => {
      this.child.once('exit', () => {
        resolve();
      });
    });
    this.child.kill('SIGTERM');
    const timer = setTimeout(() => this.child.kill('SIGKILL'), 10_000);
    await done;
    clearTimeout(timer);
  }
}

/** Where a process runs, when it is not this worker's own environment and folder. */
export interface Place {
  env?: Record<string, string>;
  cwd?: string;
}

/** Starts `exograph <args>` and waits for a line of its standard error to match. */
function start(
  args: string[],
  ready: RegExp,
  place: Place = {},
): Promise<{ child: ChildProcess; match: RegExpExecArray; log: string[] }> {
  // A path is made whole for another folder; a bare name is looked up in PATH as before.
  const command = place.cwd === undefined ? binary() : resolve(binary());
  const child = track(spawn(command, args, { ...place, stdio: ['ignore', 'ignore', 'pipe'] }));
  const log: string[] = [];
  return new Promise((resolvePromise, reject) => {
    const timer = setTimeout(() => {
      child.kill('SIGKILL');
      reject(new Error(`exograph ${args[0] ?? ''} did not start:\n${redacted(log)}`));
    }, START);
    const exited = (code: number | null) => {
      clearTimeout(timer);
      reject(new Error(`exograph ${args[0] ?? ''} exited (${String(code)}):\n${redacted(log)}`));
    };
    child.once('exit', exited);
    createInterface({ input: child.stderr }).on('line', (line) => {
      log.push(line);
      const match = ready.exec(line);
      if (match) {
        clearTimeout(timer);
        child.removeListener('exit', exited);
        resolvePromise({ child, match, log });
      }
    });
  });
}

/** The UI for one person: the server, and the link that signs them in. */
export class UiServer extends Server {
  readonly token: string;
  readonly person: string;

  constructor(child: ChildProcess, origin: string, token: string, person: string) {
    super(child, origin);
    this.token = token;
    this.person = person;
  }

  /** The link `exograph ui` prints: the page moves the token into session storage. */
  link(path = '/'): string {
    return `${this.origin}${path}#token=${this.token}`;
  }

  /** `POST /api/<tool>` with this server's token, as the page sends it, in `session` if given. */
  async api(
    tool: string,
    args: object,
    session?: string,
  ): Promise<{ status: number; body: unknown }> {
    const headers: Record<string, string> = {
      authorization: `Bearer ${this.token}`,
      'content-type': 'application/json',
    };
    if (session !== undefined) headers['exograph-session'] = session;
    const response = await fetch(`${this.origin}/api/${tool}`, {
      method: 'POST',
      headers,
      body: JSON.stringify(args),
    });
    return { status: response.status, body: await response.json() };
  }

  /** `GET /api/<route>?<query>`. */
  async get(
    route: string,
    query: Record<string, string> = {},
  ): Promise<{ status: number; body: unknown }> {
    const qs = new URLSearchParams(query).toString();
    const response = await fetch(`${this.origin}/api/${route}${qs ? `?${qs}` : ''}`, {
      headers: { authorization: `Bearer ${this.token}` },
    });
    return { status: response.status, body: await response.json() };
  }
}

/**
 * How a person reaches the UI: `local` is `exograph ui`, their own server on loopback;
 * `hosted` is `exograph serve --http --ui`, a shared server each person signs in to with
 * a credential. Playwright runs the journeys in both, as two projects, each in worker
 * processes of its own (support/test.ts sets the mode when a worker starts).
 */
export const MODES = ['local', 'hosted'] as const;
export type Mode = (typeof MODES)[number];
let mode: Mode = 'local';

export function setMode(name: string): void {
  const known = MODES.find((m) => m === name);
  if (!known) throw new Error(`no such mode: ${name} (${MODES.join(' or ')})`);
  mode = known;
}

/** The author record's `identity_trust` of a write by a person signed in in this mode. */
export function identityTrust(): string {
  return mode === 'hosted' ? 'credential' : 'local';
}

/**
 * The UI served to `person` in this worker's mode, signed in as they would be; at `port`, for
 * a browser that has to find it at an address it knows.
 */
export async function startUi(root: string, person: string, port = '0'): Promise<UiServer> {
  const [server] = await startUis(root, [person], port);
  if (!server) throw new Error('no server was started');
  return server;
}

/** The UI for several people of one root: a server each, or one hosted server for all. */
export async function startUis(root: string, people: string[], port = '0'): Promise<UiServer[]> {
  if (mode === 'hosted') {
    const hosted = await startHosted(root, port);
    try {
      return people.map((person) => {
        // Issued while the server runs, as a new colleague's is.
        const server = new UiServer(hosted.child, hosted.origin, issue(root, person), person);
        server.log.push(...hosted.log);
        return server;
      });
    } catch (error) {
      await hosted.stop();
      throw error;
    }
  }
  const servers: UiServer[] = [];
  try {
    for (const person of people) servers.push(await startLocal(root, person, port));
  } catch (error) {
    await Promise.all(servers.map((server) => server.stop()));
    throw error;
  }
  return servers;
}

/** `exograph ui --as <person>`, signed in through the link it prints. */
export async function startLocal(
  root: string,
  person: string,
  port = '0',
  place?: Place,
): Promise<UiServer> {
  const { child, match, log } = await start(
    ['ui', '--root', root, '--as', person, '--port', port],
    /open this link to use the UI: (http:\/\/127\.0\.0\.1:\d+)\/#token=(\S+)/,
    place,
  );
  const server = new UiServer(child, match[1] ?? '', match[2] ?? '', person);
  server.log.push(...log);
  return server;
}

/** `exograph serve --http 127.0.0.1:0 --ui`: a hosted server; each caller brings a credential. */
export async function startHosted(root: string, port = '0'): Promise<Server> {
  const { child, match, log } = await start(
    ['serve', '--root', root, '--http', `127.0.0.1:${port}`, '--ui'],
    / over HTTP at (http:\/\/127\.0\.0\.1:\d+)\/mcp/,
  );
  const server = new Server(child, match[1] ?? '');
  server.log.push(...log);
  return server;
}

/**
 * The HTTP server an agent calls while `viewer` watches: hosted, the one that serves the
 * viewer; locally one of its own, on the same root.
 */
export async function startForAgent(
  root: string,
  viewer: UiServer,
): Promise<{ origin: string; stop(): Promise<void> }> {
  if (mode === 'hosted') return { origin: viewer.origin, stop: () => Promise.resolve() };
  return startHosted(root);
}

/** Whether an MCP tools/call answer is a result, not an error. */
export function answered(message: unknown): boolean {
  const m = message as { result?: { isError?: boolean }; error?: unknown } | null;
  return m?.result !== undefined && m.error === undefined && m.result.isError !== true;
}

/** One MCP call over streamable HTTP, with a bearer credential; resolves on its answer. */
export class HttpAgent {
  readonly origin: string;
  readonly token: string;
  private session: string | null = null;
  private id = 0;

  constructor(origin: string, token: string) {
    this.origin = origin;
    this.token = token;
  }

  private async post(message: object): Promise<{ status: number; body: unknown }> {
    const headers: Record<string, string> = {
      authorization: `Bearer ${this.token}`,
      'content-type': 'application/json',
      accept: 'application/json, text/event-stream',
    };
    if (this.session) headers['mcp-session-id'] = this.session;
    const response = await fetch(`${this.origin}/mcp`, {
      method: 'POST',
      headers,
      body: JSON.stringify(message),
    });
    this.session = response.headers.get('mcp-session-id') ?? this.session;
    const text = await response.text();
    return { status: response.status, body: parseMcpBody(text) };
  }

  async initialize(): Promise<void> {
    await this.post({
      jsonrpc: '2.0',
      id: ++this.id,
      method: 'initialize',
      params: {
        protocolVersion: '2025-06-18',
        capabilities: {},
        clientInfo: { name: 'e2e-http-agent', version: '1.0.0' },
      },
    });
    await this.post({ jsonrpc: '2.0', method: 'notifications/initialized' });
  }

  /** A `tools/call`; resolves when the answer has been read. */
  async call(name: string, args: object): Promise<unknown> {
    const { body } = await this.post({
      jsonrpc: '2.0',
      id: ++this.id,
      method: 'tools/call',
      params: { name, arguments: args },
    });
    return body;
  }
}

/** The JSON-RPC message of an MCP answer, sent as JSON or as one server-sent event. */
function parseMcpBody(text: string): unknown {
  const trimmed = text.trim();
  if (!trimmed) return null;
  if (trimmed.startsWith('{')) return JSON.parse(trimmed);
  const data = trimmed
    .split('\n')
    .filter((line) => line.startsWith('data:'))
    .map((line) => line.slice(5).trim())
    .join('');
  return data ? JSON.parse(data) : null;
}

/** `exograph serve` over stdio: an MCP client's agent, called one request at a time. */
export class StdioAgent {
  readonly child: ChildProcess;
  private id = 0;
  private readonly waiting = new Map<number, (message: unknown) => void>();
  private readonly exit: Promise<number | string>;

  private constructor(child: ChildProcess) {
    this.child = child;
    this.exit = new Promise((resolveExit) => {
      child.once('exit', (code, signal) => {
        resolveExit(code ?? signal ?? 'unknown');
      });
    });
    if (!child.stdout) throw new Error('no standard output');
    createInterface({ input: child.stdout }).on('line', (line) => {
      let message: { id?: number };
      try {
        message = JSON.parse(line) as { id?: number };
      } catch {
        return;
      }
      if (typeof message.id === 'number') {
        this.waiting.get(message.id)?.(message);
        this.waiting.delete(message.id);
      }
    });
  }

  static start(root: string, as: string, forChain: string): Promise<StdioAgent> {
    return StdioAgent.launch(binary(), ['serve', '--root', root, '--as', as, '--for', forChain]);
  }

  /** Starts a server as a client's registration has it, from `place` when given. */
  static async launch(command: string, args: string[], place: Place = {}): Promise<StdioAgent> {
    const child = track(spawn(command, args, { ...place, stdio: ['pipe', 'pipe', 'ignore'] }));
    const agent = new StdioAgent(child);
    try {
      await agent.request('initialize', {
        protocolVersion: '2025-06-18',
        capabilities: {},
        clientInfo: { name: 'e2e-stdio-agent', version: '1.0.0' },
      });
    } catch (error) {
      await agent.stop();
      throw error;
    }
    agent.send({ jsonrpc: '2.0', method: 'notifications/initialized' });
    return agent;
  }

  private send(message: object) {
    this.child.stdin?.write(`${JSON.stringify(message)}\n`);
  }

  request(method: string, params: object): Promise<unknown> {
    const id = ++this.id;
    return new Promise((resolvePromise, reject) => {
      const timer = setTimeout(() => {
        this.child.kill('SIGKILL');
        reject(new Error(`no answer to ${method}`));
      }, START);
      this.waiting.set(id, (message) => {
        clearTimeout(timer);
        resolvePromise(message);
      });
      this.send({ jsonrpc: '2.0', id, method, params });
    });
  }

  /** A `tools/call`; resolves when its answer has been read. */
  call(name: string, args: object): Promise<unknown> {
    return this.request('tools/call', { name, arguments: args });
  }

  /** End the MCP session with EOF, so the recorder can drain before process exit. */
  async stop(): Promise<void> {
    if (this.child.exitCode === null && this.child.signalCode === null) this.child.stdin?.end();
    const timer = setTimeout(() => this.child.kill('SIGKILL'), 10_000);
    const status = await this.exit;
    clearTimeout(timer);
    if (status !== 0) {
      throw new Error(`stdio server failed to close cleanly: ${String(status)}`);
    }
  }
}
