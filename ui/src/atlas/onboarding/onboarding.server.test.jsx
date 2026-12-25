// The first memory against a real `exograph ui` server of the portable rewrite: an agent on
// `exograph serve` writes, and the panel follows the server's own answers and live stream.
// Opt in with EXOGRAPH_BIN=<path to an exograph binary built from rattle/rust>.

import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import {
  appendFileSync,
  existsSync,
  mkdtempSync,
  readdirSync,
  readFileSync,
  rmSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';

import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { createClient } from '../../api/client';
import { SessionProvider } from '../../app/session';
import { KeyboardContext } from '../../keyboard/context';
import { LiveHost } from '../../live/LiveHost';
import { createLiveSource } from '../../live/source';
import { fakeClient } from '../../test/fixtures';
import { ThemeProvider } from '../../theme/theme';
import { sourceFor } from '../data';
import { quietCanvas } from '../test-helpers';
import { Mount } from './example/Mount';

const BIN = process.env.EXOGRAPH_BIN ?? '';
const NOTE = 'projects/fernhill-picnic.md';
const EMPTY = 'No notes on the map yet';

/** @type {import('node:child_process').ChildProcess[]} */
const children = [];
let folder = '';

beforeEach(quietCanvas);
afterEach(async () => {
  await Promise.all(children.splice(0).map(stop));
  if (folder) rmSync(folder, { recursive: true, force: true, maxRetries: 3 });
  folder = '';
});

/** @param {import('node:child_process').ChildProcess} child */
function stop(child) {
  if (child.exitCode !== null || child.signalCode !== null) return Promise.resolve();
  return new Promise((resolve) => {
    const kill = setTimeout(() => child.kill('SIGKILL'), 2000);
    child.once('exit', () => {
      clearTimeout(kill);
      resolve(undefined);
    });
    child.kill('SIGTERM');
  });
}

/** Runs `exograph <args>` to its end. */
function run(...args) {
  return new Promise((resolve, reject) => {
    const child = spawn(BIN, args, { stdio: ['ignore', 'pipe', 'pipe'] });
    let out = '';
    for (const stream of [child.stdout, child.stderr]) stream.on('data', (part) => (out += part));
    child.on('error', reject);
    child.on('close', (code) => (code === 0 ? resolve(out) : reject(new Error(out))));
  });
}

/** `exograph ui` as alice; its address and token. */
function startUi(root) {
  const child = spawn(BIN, ['ui', '--root', root, '--as', 'person:alice', '--port', '0'], {
    stdio: ['ignore', 'ignore', 'pipe'],
  });
  children.push(child);
  return new Promise((resolve, reject) => {
    child.once('exit', (code) => reject(new Error(`exograph ui exited: ${String(code)}`)));
    createInterface({ input: child.stderr }).on('line', (line) => {
      const link = /(http:\/\/[^/\s]+)\/#token=(\S+)/.exec(line);
      if (link) resolve({ child, baseUrl: link[1], token: link[2] });
    });
  });
}

/** One tool call by an agent acting for alice, over stdio as a client makes it. */
async function agentCalls(root, name, args) {
  const child = spawn(
    BIN,
    ['serve', '--root', root, '--as', 'agent:claude-code', '--for', 'person:alice'],
    { stdio: ['pipe', 'pipe', 'ignore'] },
  );
  children.push(child);
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  const send = (frame) => child.stdin.write(`${JSON.stringify({ jsonrpc: '2.0', ...frame })}\n`);
  const answer = async (id) => {
    for (;;) {
      const { value, done } = await lines.next();
      if (done) throw new Error('the agent’s server ended');
      const frame = JSON.parse(value);
      if (frame.id === id) return frame;
    }
  };
  const clientInfo = { name: 'onboarding-test', version: '0' };
  send({
    id: 1,
    method: 'initialize',
    params: { protocolVersion: '2025-06-18', capabilities: {}, clientInfo },
  });
  await answer(1);
  send({ method: 'notifications/initialized' });
  send({ id: 2, method: 'tools/call', params: { name, arguments: args } });
  const called = await answer(2);
  expect(called.error ?? called.result.isError ?? false, JSON.stringify(called)).toBe(false);
}

/** Every file of the vaults with its digest. */
function digest(root) {
  const vaults = join(root, 'vaults');
  if (!existsSync(vaults)) return [];
  return readdirSync(vaults, { recursive: true, withFileTypes: true })
    .filter((entry) => entry.isFile())
    .map((entry) => join(entry.parentPath, entry.name))
    .sort()
    .map((path) => [path, createHash('sha256').update(readFileSync(path)).digest('hex')]);
}

async function newRoot() {
  if (!existsSync(BIN)) throw new Error(`no exograph binary at ${BIN}`);
  folder = mkdtempSync(join(tmpdir(), 'i752-onboarding-'));
  const root = join(folder, 'root');
  await run('init', '--root', root, '--name', 'alice', '--no-clients');
  return root;
}

async function openPage({ baseUrl, token }) {
  const getToken = () => token;
  const api = createClient({ baseUrl, getToken });
  const session = await api.session();
  const found = [];
  const live = createLiveSource({ baseUrl, getToken });
  let opened = () => undefined;
  const streaming = new Promise((resolve) => {
    opened = resolve;
  });
  // A call made before the stream is open is history to the page, not a live event.
  const source = {
    start: (handlers, signal) =>
      live.start(
        {
          ...handlers,
          onOpen: () => {
            handlers.onOpen();
            opened();
          },
        },
        signal,
      ),
  };
  const keyboard = {
    characterKeys: true,
    setCharacterKeys: () => undefined,
    overlayOpen: false,
    openKeyboardMap: () => undefined,
  };
  render(
    <ThemeProvider>
      <SessionProvider client={fakeClient()}>
        <MemoryRouter>
          <KeyboardContext.Provider value={keyboard}>
            <LiveHost source={source} />
            <Mount
              source={sourceFor(api)}
              session={session}
              onFirstMemory={(memory) => found.push(memory)}
            />
          </KeyboardContext.Provider>
        </MemoryRouter>
      </SessionProvider>
    </ThemeProvider>,
  );
  await screen.findByRole('heading', { name: EMPTY }, { timeout: 15_000 });
  await streaming;
  return found;
}

const panel = () => document.querySelector('[data-onboarding]');

describe.skipIf(!BIN)('the first memory on a real portable server', () => {
  it('goes from an empty root to the note an agent wrote', async () => {
    const root = await newRoot();
    const ui = await startUi(root);
    const found = await openPage(ui);
    expect(panel()).toHaveTextContent('vaults/person/alice/');
    // Reading, checking again and waiting write nothing.
    await userEvent.click(screen.getByRole('button', { name: 'Check again' }));
    await screen.findByText('Checked. Nothing new yet.');
    expect(digest(root)).toEqual([]);

    // What the panel says, from here to the note on the map.
    const shown = () => panel()?.getAttribute('data-onboarding') ?? 'gone';
    const kinds = [shown()];
    const watch = new MutationObserver(() => {
      const kind = shown();
      if (kinds.at(-1) !== kind) kinds.push(kind);
    });
    watch.observe(document.body, { subtree: true, childList: true, attributes: true });
    // No vault named: it goes to the one the panel showed.
    await agentCalls(root, 'note_append', {
      note: NOTE,
      title: 'Fernhill picnic',
      observations: [
        {
          category: 'decision',
          text: 'The Fernhill picnic moves to the library if it rains',
          provenance: 'stated',
          unsourced: 'said in this chat',
        },
      ],
    });
    await screen.findByText('Fernhill picnic, in person/alice', {}, { timeout: 25_000 });
    watch.disconnect();
    expect(kinds).toEqual(['empty', 'first-write', 'gone']);
    expect(found).toEqual([
      { vault: 'person/alice', note: NOTE, line: expect.stringMatching(/^[0-9a-f]{12}$/) },
    ]);
    const file = readFileSync(join(root, 'vaults/person/alice', NOTE), 'utf8');
    expect(file).toContain('The Fernhill picnic moves to the library if it rains #stated');
  }, 60_000);

  it('shows an empty map, and no sign of the rest, beside a note alice cannot read', async () => {
    const root = await newRoot();
    appendFileSync(join(root, 'exograph.toml'), '\n[people.bob]\n');
    const secret = {
      note: 'harbour-plan.md',
      title: 'Harbour plan',
      observations: [
        { category: 'fact', text: 'Bob rows', provenance: 'stated', unsourced: 'said so' },
      ],
    };
    const bobWrites = () =>
      run('call', '--root', root, '--as', 'person:bob', 'note_append', JSON.stringify(secret));
    await bobWrites();
    const ui = await startUi(root);
    const found = await openPage(ui);
    // A second write of bob's, while alice's page is open.
    secret.note = 'harbour-plan-2.md';
    secret.title = 'Harbour plan 2';
    await bobWrites();
    await userEvent.click(screen.getByRole('button', { name: 'Check again' }));
    await screen.findByText('Checked. Nothing new yet.');
    expect(panel()).toHaveAttribute('data-onboarding', 'empty');
    expect(document.body.textContent).not.toMatch(/bob|harbour/i);
    expect(found).toEqual([]);

    // The server goes: that is not an empty memory.
    await stop(ui.child);
    await userEvent.click(screen.getByRole('button', { name: 'Check again' }));
    await screen.findByRole('heading', { name: 'Not connected to Exograph' });
    await waitFor(() => expect(screen.queryByText(EMPTY)).toBeNull());
  }, 60_000);
});
