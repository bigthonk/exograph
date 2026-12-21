// End to end against a real `exograph ui` server: a stdio call and an HTTP call
// appear in the trace drawer within the 500 ms budget of design spec 8.6 and 12.

import { spawn } from 'node:child_process';
import { mkdtempSync, mkdirSync, writeFileSync, rmSync, existsSync } from 'node:fs';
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
const BIN =
  process.env.EXOGRAPH_BIN ??
  (process.env.CARGO_TARGET_DIR ? join(process.env.CARGO_TARGET_DIR, 'debug/exograph') : '');
// Without a binary named the test is skipped; a binary named but missing is a failure,
// so a wrong path cannot pass as a skip.
const HAVE_BIN = Boolean(BIN);

/**
 * A tools/call answer, from JSON or from an SSE `data:` line. The drawer records a
 * failed call too, so the test has to see that the call itself succeeded.
 * @param {unknown} frame
 * @param {string} label
 */
function expectToolOk(frame, label) {
  if (typeof frame !== 'object' || frame === null) throw new Error(`${label} returned no answer`);
  if ('error' in frame && frame.error)
    throw new Error(`${label} failed: ${JSON.stringify(frame.error)}`);
  const result = 'result' in frame ? frame.result : undefined;
  if (typeof result === 'object' && result !== null && 'isError' in result && result.isError) {
    throw new Error(`${label} failed: ${JSON.stringify(result)}`);
  }
}

/** @param {string} text */
function jsonRpc(text) {
  const trimmed = text.trim();
  if (trimmed.startsWith('{')) return JSON.parse(trimmed);
  // An SSE answer can open with an empty `data:` line that primes the stream.
  for (const line of trimmed.split('\n')) {
    if (!line.startsWith('data:')) continue;
    const data = line.slice(5).trim();
    if (!data) continue;
    const frame = JSON.parse(data);
    if (typeof frame === 'object' && frame !== null && 'id' in frame) return frame;
  }
  throw new Error(`no JSON-RPC answer in ${trimmed.slice(0, 200)}`);
}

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

/** @type {import('node:child_process').ChildProcess[]} */
const children = [];
/** @type {string | undefined} */
let rootDir;

afterEach(() => {
  for (const child of children.splice(0)) {
    child.kill('SIGTERM');
  }
  if (rootDir) {
    rmSync(rootDir, { recursive: true, force: true });
    rootDir = undefined;
  }
});

/**
 * @param {string[]} args
 * @returns {Promise<{ code: number, stdout: string, stderr: string }>}
 */
function run(args) {
  return new Promise((resolve, reject) => {
    const child = spawn(BIN, args, { stdio: ['pipe', 'pipe', 'pipe'] });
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
    child.stdin.end();
  });
}

/**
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
  const split = link.split('/#token=');
  const baseUrl = split[0];
  const token = split[1];
  if (!baseUrl || !token) throw new Error('UI link was not a token link');
  return { baseUrl, token };
}

class StdioAgent {
  /** @param {string} root */
  constructor(root) {
    this.nextId = 1;
    /** @type {Map<number, (value: unknown) => void>} */
    this.pending = new Map();
    this.child = spawn(
      BIN,
      ['serve', '--root', root, '--as', 'agent:alice-assistant', '--for', 'person:alice'],
      { stdio: ['pipe', 'pipe', 'ignore'] },
    );
    children.push(this.child);
    const out = this.child.stdout;
    if (!out) throw new Error('stdio server stdout is closed');
    const lines = createInterface({ input: out });
    lines.on('line', (line) => {
      const frame = JSON.parse(line);
      if (typeof frame.id === 'number') this.pending.get(frame.id)?.(frame);
    });
  }

  /** @param {unknown} message */
  send(message) {
    this.child.stdin?.write(`${JSON.stringify(message)}\n`);
  }

  /**
   * @param {string} method
   * @param {unknown} params
   */
  request(method, params) {
    const id = this.nextId;
    this.nextId += 1;
    return new Promise((resolve) => {
      this.pending.set(id, resolve);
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

describe('the live drawer against a real UI server', () => {
  it.skipIf(!HAVE_BIN)(
    'shows a stdio call and an HTTP call in under 500 ms',
    async () => {
      if (!existsSync(BIN)) throw new Error(`no exograph binary at ${BIN}`);
      rootDir = mkdtempSync(join(tmpdir(), 'i34-live-'));
      mkdirSync(join(rootDir, 'vaults/org'), { recursive: true });
      writeFileSync(join(rootDir, 'exograph.toml'), CONFIG);
      writeFileSync(join(rootDir, 'vaults/org/handbook.md'), NOTE);
      const synced = await run(['sync', '--root', rootDir, '--no-fetch']);
      expect(synced.code, synced.stderr).toBe(0);

      const ui = await startUi(rootDir);
      renderLive(ui.baseUrl, ui.token);
      const user = userEvent.setup();
      await user.click(await screen.findByRole('button', { name: /trace/i }));
      await screen.findByText('No calls yet. Live firing starts when an agent uses this memory.');

      const agent = new StdioAgent(rootDir);
      await agent.start();
      const searched = await agent.call('search', { query: 'Thursday', scope: ['notes'] });
      expectToolOk(searched, 'stdio search');
      const stdioAt = performance.now();
      const log = await screen.findByRole('log', { name: 'Live trace' });
      await waitFor(() => {
        expect(log).toHaveTextContent('search');
        expect(log).toHaveTextContent('Thursday');
      });
      expect(performance.now() - stdioAt).toBeLessThan(BUDGET_MS);

      const issued = await run([
        'credential',
        'issue',
        '--root',
        rootDir,
        '--as',
        'agent:alice-assistant',
      ]);
      expect(issued.code, issued.stderr).toBe(0);
      const credential = JSON.parse(issued.stdout);
      if (!credential.token) throw new Error('credential issue printed no token');

      const httpAddr = await startHttp(rootDir);
      const init = await mcpPost(httpAddr, credential.token, undefined, {
        jsonrpc: '2.0',
        id: 1,
        method: 'initialize',
        params: {
          protocolVersion: '2025-06-18',
          capabilities: {},
          clientInfo: { name: 'live-http', version: '0.2' },
        },
      });
      await mcpPost(httpAddr, credential.token, init.session ?? undefined, {
        jsonrpc: '2.0',
        method: 'notifications/initialized',
      });
      const read = await mcpPost(httpAddr, credential.token, init.session ?? undefined, {
        jsonrpc: '2.0',
        id: 2,
        method: 'tools/call',
        params: { name: 'read', arguments: { note: 'handbook.md', vault: 'org' } },
      });
      expectToolOk(jsonRpc(read.text), 'HTTP read');
      const httpAt = performance.now();
      await waitFor(() => {
        expect(log).toHaveTextContent('read');
        expect(log).toHaveTextContent('handbook');
      });
      expect(performance.now() - httpAt).toBeLessThan(BUDGET_MS);
    },
    90_000,
  );
});
