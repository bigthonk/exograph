// End to end against a real `exograph ui` server: a stdio call and an HTTP call
// appear in the trace drawer within the 500 ms budget of design spec 8.6 and 12.
// Opt in with EXOGRAPH_BIN=<path to an exograph binary built from this branch>.

import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';

import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it } from 'vitest';

import { SessionProvider } from '../app/session';
import { KeyboardContext } from '../keyboard/context';
import { fakeClient } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';
import { LiveHost } from './LiveHost';
import { createLiveSource } from './source';

const BUDGET_MS = 500;
// Without a binary named the test is skipped; a binary named but missing is a failure,
// so a wrong path cannot pass as a skip.
const BIN = process.env.EXOGRAPH_BIN ?? '';

const CONFIG = `schema = 2
organisation = "larkspur"

[people.alice]

[agents.alice-assistant]
owner = "person:alice"
`;

const NOTE = `---
title: Handbook
---
# Handbook

- [fact] Deploys happen on Thursday #stated
`;

/**
 * @param {unknown} value
 * @returns {value is Record<string, unknown>}
 */
function isObject(value) {
  return typeof value === 'object' && value !== null;
}

/**
 * The drawer records a failed call too, so the test has to see the call succeed.
 * @param {unknown} frame
 * @param {string} label
 */
function expectToolOk(frame, label) {
  if (!isObject(frame)) throw new Error(`${label} returned no answer`);
  if (frame['error']) throw new Error(`${label} failed: ${JSON.stringify(frame['error'])}`);
  const result = frame['result'];
  if (isObject(result) && result['isError']) {
    throw new Error(`${label} failed: ${JSON.stringify(result)}`);
  }
}

/**
 * A JSON-RPC answer, from a JSON body or from the SSE `data:` lines of one.
 * @param {string} text
 * @returns {unknown}
 */
function jsonRpc(text) {
  const trimmed = text.trim();
  if (trimmed.startsWith('{')) return JSON.parse(trimmed);
  // An SSE answer can open with an empty `data:` line that primes the stream.
  for (const line of trimmed.split('\n')) {
    if (!line.startsWith('data:')) continue;
    const data = line.slice(5).trim();
    if (!data) continue;
    const frame = JSON.parse(data);
    if (isObject(frame) && 'id' in frame) return frame;
  }
  throw new Error(`no JSON-RPC answer in ${trimmed.slice(0, 200)}`);
}

/** @type {import('node:child_process').ChildProcess[]} */
const children = [];
/** @type {string | undefined} */
let rootDir;

/**
 * Stops a server and waits for it to exit, so that it no longer writes under the root.
 * @param {import('node:child_process').ChildProcess} child
 * @returns {Promise<void>}
 */
function stop(child) {
  if (child.exitCode !== null || child.signalCode !== null) return Promise.resolve();
  return new Promise((resolve) => {
    const kill = setTimeout(() => {
      child.kill('SIGKILL');
    }, 2_000);
    child.once('exit', () => {
      clearTimeout(kill);
      resolve();
    });
    child.kill('SIGTERM');
  });
}

afterEach(async () => {
  await Promise.all(children.splice(0).map(stop));
  if (rootDir) {
    rmSync(rootDir, { recursive: true, force: true, maxRetries: 3 });
    rootDir = undefined;
  }
});

/**
 * @param {string[]} args
 * @returns {Promise<{ code: number, stdout: string, stderr: string }>}
 */
function run(args) {
  return new Promise((resolve, reject) => {
    const child = spawn(BIN, args, { stdio: ['ignore', 'pipe', 'pipe'] });
    let stdout = '';
    let stderr = '';
    child.stdout.on('data', (chunk) => {
      stdout += chunk.toString();
    });
    child.stderr.on('data', (chunk) => {
      stderr += chunk.toString();
    });
    child.on('error', reject);
    child.on('close', (code) => {
      resolve({ code: code ?? 1, stdout, stderr });
    });
  });
}

/**
 * Resolves with the first stderr line `match` accepts, as a server prints its address.
 * @param {import('node:child_process').ChildProcess} child
 * @param {(line: string) => string | undefined} match
 * @returns {Promise<string>}
 */
function waitForLine(child, match) {
  const err = child.stderr;
  if (!err) return Promise.reject(new Error('server stderr is closed'));
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      reject(new Error('server did not print its address'));
    }, 60_000);
    const lines = createInterface({ input: err });
    lines.on('line', (line) => {
      const found = match(line);
      if (found !== undefined) {
        clearTimeout(timer);
        lines.close();
        // Keep draining stderr, so a server that logs more never blocks on a full pipe.
        err.resume();
        resolve(found);
      }
    });
    child.on('exit', (code) => {
      clearTimeout(timer);
      reject(new Error(`server exited ${String(code)} before it was ready`));
    });
  });
}

/**
 * @param {string} root
 * @returns {Promise<{ baseUrl: string, token: string }>}
 */
async function startUi(root) {
  const child = spawn(BIN, ['ui', '--root', root, '--as', 'person:alice', '--port', '0'], {
    stdio: ['ignore', 'ignore', 'pipe'],
  });
  children.push(child);
  const link = await waitForLine(child, (line) => {
    const marker = 'open this link to use the UI: ';
    const at = line.indexOf(marker);
    return at === -1 ? undefined : line.slice(at + marker.length).trim();
  });
  const [baseUrl, token] = link.split('/#token=');
  if (!baseUrl || !token) throw new Error('UI link was not a token link');
  return { baseUrl, token };
}

/** An agent on `exograph serve` over stdio. */
class StdioAgent {
  /** @param {string} root */
  constructor(root) {
    this.nextId = 1;
    /** @type {Map<number, { resolve: (frame: unknown) => void, reject: (error: Error) => void }>} */
    this.pending = new Map();
    this.child = spawn(
      BIN,
      ['serve', '--root', root, '--as', 'agent:alice-assistant', '--for', 'person:alice'],
      { stdio: ['pipe', 'pipe', 'ignore'] },
    );
    children.push(this.child);
    const out = this.child.stdout;
    if (!out) throw new Error('stdio server stdout is closed');
    createInterface({ input: out }).on('line', (line) => {
      const frame = JSON.parse(line);
      if (!isObject(frame) || typeof frame['id'] !== 'number') return;
      this.pending.get(frame['id'])?.resolve(frame);
      this.pending.delete(frame['id']);
    });
    // A server that dies fails its pending calls at once instead of at the timeout.
    this.child.on('exit', (code) => {
      for (const { reject } of this.pending.values()) {
        reject(new Error(`stdio server exited ${String(code)}`));
      }
      this.pending.clear();
    });
  }

  /** @param {unknown} message */
  send(message) {
    this.child.stdin?.write(`${JSON.stringify(message)}\n`);
  }

  /**
   * @param {string} method
   * @param {unknown} params
   * @returns {Promise<unknown>}
   */
  request(method, params) {
    const id = this.nextId;
    this.nextId += 1;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.send({ jsonrpc: '2.0', id, method, params });
    });
  }

  async start() {
    await this.request('initialize', {
      protocolVersion: '2025-06-18',
      capabilities: {},
      clientInfo: { name: 'live-e2e', version: '0.1' },
    });
    this.send({ jsonrpc: '2.0', method: 'notifications/initialized' });
  }

  /**
   * @param {string} tool
   * @param {unknown} args
   */
  call(tool, args) {
    return this.request('tools/call', { name: tool, arguments: args });
  }
}

/**
 * Starts `exograph serve --http` and resolves with its host:port.
 * @param {string} root
 * @returns {Promise<string>}
 */
async function startHttp(root) {
  const child = spawn(BIN, ['serve', '--root', root, '--http', '127.0.0.1:0'], {
    stdio: ['ignore', 'ignore', 'pipe'],
  });
  children.push(child);
  return waitForLine(child, (line) => {
    const marker = ' over HTTP at http://';
    const at = line.indexOf(marker);
    if (at === -1) return undefined;
    return line
      .slice(at + marker.length)
      .trim()
      .replace(/\/mcp$/, '');
  });
}

/**
 * @param {string} addr
 * @param {string} token
 * @param {string | undefined} session
 * @param {unknown} message
 * @returns {Promise<{ session: string | undefined, text: string }>}
 */
async function mcpPost(addr, token, session, message) {
  /** @type {Record<string, string>} */
  const headers = {
    Authorization: `Bearer ${token}`,
    'Content-Type': 'application/json',
    Accept: 'application/json, text/event-stream',
  };
  if (session) {
    headers['Mcp-Session-Id'] = session;
    headers['MCP-Protocol-Version'] = '2025-06-18';
  }
  const response = await fetch(`http://${addr}/mcp`, {
    method: 'POST',
    headers,
    body: JSON.stringify(message),
  });
  const text = await response.text();
  return { session: response.headers.get('mcp-session-id') ?? session, text };
}

/**
 * @param {string} baseUrl
 * @param {string} token
 */
function renderLive(baseUrl, token) {
  render(
    <ThemeProvider>
      <SessionProvider client={fakeClient()}>
        <MemoryRouter initialEntries={['/atlas']}>
          <KeyboardContext.Provider
            value={{
              characterKeys: true,
              setCharacterKeys: () => undefined,
              overlayOpen: false,
              openKeyboardMap: () => undefined,
            }}
          >
            <LiveHost
              source={createLiveSource({
                baseUrl,
                getToken: () => token,
              })}
            />
          </KeyboardContext.Provider>
        </MemoryRouter>
      </SessionProvider>
    </ThemeProvider>,
  );
}

/**
 * Waits until the drawer's log shows every text, looking the log up again on each try
 * in case it was replaced. The caller times it against the budget.
 * @param {RegExp[]} texts
 */
async function shows(texts) {
  await waitFor(
    () => {
      const log = screen.getByRole('log', { name: 'Live trace' });
      for (const text of texts) expect(log).toHaveTextContent(text);
    },
    { timeout: 5_000, interval: 10 },
  );
}

describe('the live drawer against a real UI server', () => {
  it.skipIf(!BIN)(
    'shows a stdio call and an HTTP call in under 500 ms',
    async () => {
      if (!existsSync(BIN)) throw new Error(`no exograph binary at ${BIN}`);
      const root = mkdtempSync(join(tmpdir(), 'i34-live-'));
      rootDir = root;
      mkdirSync(join(root, 'vaults/org'), { recursive: true });
      writeFileSync(join(root, 'exograph.toml'), CONFIG);
      writeFileSync(join(root, 'vaults/org/handbook.md'), NOTE);
      const synced = await run(['sync', '--root', root, '--no-fetch']);
      expect(synced.code, synced.stderr).toBe(0);

      const ui = await startUi(root);
      renderLive(ui.baseUrl, ui.token);
      const user = userEvent.setup();
      await user.click(await screen.findByRole('button', { name: /trace/i }));
      await screen.findByText('No calls yet. Live firing starts when an agent uses this memory.');

      // The budget runs from the call finishing to the drawer showing it (spec 12).
      const agent = new StdioAgent(root);
      await agent.start();
      const searched = await agent.call('search', { query: 'Thursday', scope: ['notes'] });
      expectToolOk(searched, 'stdio search');
      const stdioAt = performance.now();
      await shows([/search\s+"Thursday"/]);
      expect(performance.now() - stdioAt, 'ms from the stdio call to the drawer').toBeLessThan(
        BUDGET_MS,
      );
      await user.click(
        screen.getByRole('button', { name: /Inspect request/, description: 'search' }),
      );
      const evidence = screen.getByRole('region', { name: 'Request evidence' });
      expect(evidence).toHaveTextContent('search');
      expect(evidence).toHaveTextContent('vault org');
      expect(evidence).toHaveTextContent('handbook.md');
      expect(evidence).not.toHaveTextContent('Thursday');

      const issued = await run([
        'credential',
        'issue',
        '--root',
        root,
        '--as',
        'agent:alice-assistant',
      ]);
      expect(issued.code, issued.stderr).toBe(0);
      const credential = JSON.parse(issued.stdout);
      const token = isObject(credential) ? credential['token'] : undefined;
      if (typeof token !== 'string') throw new Error('credential issue printed no token');

      const httpAddr = await startHttp(root);
      const init = await mcpPost(httpAddr, token, undefined, {
        jsonrpc: '2.0',
        id: 1,
        method: 'initialize',
        params: {
          protocolVersion: '2025-06-18',
          capabilities: {},
          clientInfo: { name: 'live-http', version: '0.2' },
        },
      });
      await mcpPost(httpAddr, token, init.session, {
        jsonrpc: '2.0',
        method: 'notifications/initialized',
      });
      const read = await mcpPost(httpAddr, token, init.session, {
        jsonrpc: '2.0',
        id: 2,
        method: 'tools/call',
        params: { name: 'read', arguments: { note: 'handbook.md', vault: 'org' } },
      });
      expectToolOk(jsonRpc(read.text), 'HTTP read');
      const httpAt = performance.now();
      // The drawer follows the newest session, so the stdio search row is gone here.
      await shows([/read\s+handbook/]);
      expect(screen.getByRole('log', { name: 'Live trace' })).not.toHaveTextContent('Thursday');
      expect(performance.now() - httpAt, 'ms from the HTTP call to the drawer').toBeLessThan(
        BUDGET_MS,
      );
      expect(evidence).not.toBeInTheDocument();
      await user.click(
        screen.getByRole('button', { name: /Inspect request/, description: 'read' }),
      );
      expect(screen.getByRole('region', { name: 'Request evidence' })).toHaveTextContent(
        'Target · org · handbook.md',
      );
    },
    90_000,
  );
});
