// End to end against a real server: two agents over stdio, then the detector through the
// UI's API as two people, of whom one may read the vault.
// Opt in with EXOGRAPH_BIN=<path to an exograph binary built from this branch>.

import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';

import { render } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { createClient } from '../../api/client';
import {
  classifyTransfers,
  inspectReceipt,
  liveSourceChecksum,
  loadTransferInput,
  RECEIPT_SCHEMA,
} from '.';
import { TransferStages } from './TransferStages';

// Without a binary named the test is skipped; a binary named but missing is a failure,
// so a wrong path cannot pass as a skip.
const BIN = process.env.EXOGRAPH_BIN ?? '';
const VAULT = 'team/juniper';
const LAUNCH = 'decisions/launch.md';

const CONFIG = `schema = 2
organisation = "juniper-works"

[people.alice]
teams = ["juniper"]

[people.bob]

[agents.first]
owner = "person:alice"

[agents.second]
owner = "person:alice"
`;

/** @type {import('node:child_process').ChildProcess[]} */
const children = [];
/** @type {string | undefined} */
let root;

afterEach(async () => {
  await Promise.all(children.splice(0).map(stop));
  if (root) rmSync(root, { recursive: true, force: true, maxRetries: 3 });
  root = undefined;
});

/** @param {import('node:child_process').ChildProcess} child */
function stop(child) {
  if (child.exitCode !== null || child.signalCode !== null) return Promise.resolve();
  return new Promise((resolve) => {
    child.once('exit', resolve);
    child.kill('SIGKILL');
  });
}

/**
 * An agent's session over stdio.
 * @param {string} agent
 * @param {string} client
 */
async function connect(agent, client) {
  const child = spawn(
    BIN,
    ['serve', '--root', root ?? '', '--as', `agent:${agent}`, '--for', 'person:alice'],
    { stdio: ['pipe', 'pipe', 'ignore'] },
  );
  children.push(child);
  const answers = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  let id = 0;
  const send = (message) =>
    child.stdin.write(`${JSON.stringify({ jsonrpc: '2.0', ...message })}\n`);
  const request = async (method, params) => {
    id += 1;
    send({ id, method, params });
    for (;;) {
      const { value, done } = await answers.next();
      if (done) throw new Error('the server closed its output');
      const frame = JSON.parse(value);
      if (frame.id === id) return frame;
    }
  };
  await request('initialize', {
    protocolVersion: '2025-06-18',
    capabilities: {},
    clientInfo: { name: client, version: '1' },
  });
  send({ method: 'notifications/initialized' });
  const call = async (tool, args) => {
    const { result, error } = await request('tools/call', { name: tool, arguments: args });
    if (error || result.isError) throw new Error(JSON.stringify(error ?? result));
    return result.structuredContent;
  };
  return {
    call,
    /** Appends lines to a note and gives their ids. */
    async write(note, observations, more = {}) {
      const answer = await call('note_append', {
        vault: VAULT,
        note,
        observations: observations.map(([category, text]) => ({
          category,
          text,
          provenance: 'stated',
          unsourced: 'a made-up test',
        })),
        ...more,
      });
      return answer.written.map((line) => line.line_id);
    },
    /** As a client does: a server that is killed may lose the last calls of its trace. */
    close: () =>
      new Promise((resolve) => {
        child.once('exit', resolve);
        child.stdin.end();
      }),
  };
}

/** The API as `person` has it. */
async function viewer(person) {
  const child = spawn(
    BIN,
    ['ui', '--root', root ?? '', '--as', `person:${person}`, '--port', '0'],
    {
      stdio: ['ignore', 'ignore', 'pipe'],
    },
  );
  children.push(child);
  for await (const line of createInterface({ input: child.stderr })) {
    const link = /(http:\/\/\S+)\/#token=(\S+)/.exec(line);
    if (!link) continue;
    child.stderr.resume();
    return createClient({ baseUrl: link[1], getToken: () => link[2] });
  }
  throw new Error('the server did not print its address');
}

describe.skipIf(BIN === '')('against a real server', () => {
  it('finds what the second agent was sent, cited and did, and nothing for a stranger', async () => {
    expect(existsSync(BIN)).toBe(true);
    root = mkdtempSync(join(tmpdir(), 'exograph-transfers-'));
    writeFileSync(join(root, 'exograph.toml'), CONFIG);

    const first = await connect('first', 'one');
    const [day, task] = await first.write(
      LAUNCH,
      [
        ['decision', 'The launch day is Thursday'],
        ['next', 'Rehearse the rollback'],
      ],
      { title: 'Launch' },
    );
    await first.close();

    // Capture the exact line before the later append. The current copy alone cannot
    // establish which lines existed in the served revision.
    const earlierViewer = await viewer('alice');
    const before = await earlierViewer.call('read', {
      vault: VAULT,
      note: LAUNCH,
      verbosity: 'detailed',
    });
    const sourceLine = before.lines.find((line) => line.loc.line_id === task).loc;
    const second = await connect('second', 'two');
    const { loc } = await second.call('read', { vault: VAULT, note: LAUNCH });
    const [done, other] = await second.write(
      'work/log.md',
      [
        ['done', `Rehearsed it, see [[Launch#^${task}]]`],
        ['fact', 'The budget page has moved'],
      ],
      { title: 'Log' },
    );
    const [friday] = await second.write(
      LAUNCH,
      [['supersedes', `The launch day is Friday; replaces [[Launch#^${day}]]`]],
      { expected_checksum: loc.checksum },
    );
    await second.close();

    // The first agent comes back with another model and client, and cites its own line.
    const back = await connect('first', 'three');
    await back.call('read', { vault: VAULT, note: LAUNCH, verbosity: 'detailed' });
    const [own] = await back.write('work/own.md', [['fact', `As I wrote, [[Launch#^${task}]]`]], {
      title: 'Own',
      model: 'example/newer',
    });
    await back.close();

    const alice = await viewer('alice');
    // The recorder writes the calls to the trace a moment after they were answered.
    await expect
      .poll(async () => (await alice.get('trace', { limit: 100 })).events.length, { timeout: 5000 })
      .toBe(6);
    const input = await loadTransferInput(alice);
    const { transfers, gaps } = classifyTransfers(input);
    const brief = transfers.map((t) => [
      t.kind,
      t.receiver.actor,
      t.source.line_id,
      t.destination?.line_id,
      t.strength,
      t.source.replaced,
    ]);
    expect(brief.sort()).toEqual(
      [
        ['read', 'agent:second', day, undefined, 'sent', 'after'],
        ['read', 'agent:second', task, undefined, 'sent', 'none'],
        ['citation', 'agent:second', task, done, 'named-after-line', 'none'],
        ['action', 'agent:second', day, friday, 'named-after-line', 'none'],
        ['read', 'agent:first', friday, undefined, 'sent', 'none'],
      ].sort(),
    );
    // Even a "done" line or an explicit correction proves only the link to the source.
    for (const transfer of transfers) {
      const { container, unmount } = render(<TransferStages transfer={transfer} />);
      expect(container).toHaveTextContent(
        transfer.kind === 'read'
          ? 'Strongest evidence · Delivery'
          : 'Strongest evidence · Explicit citation',
      );
      expect(container).toHaveTextContent('Reported use Unavailable');
      expect(container).toHaveTextContent('Independent check Unavailable');
      unmount();
    }

    // Local receipt inspection against a real server citation: verify served revision matches
    // the historical read checksum (before `friday` updated the note), test valid action +
    // failing check, mismatched revision, self-attestation, and Bob's actual server scope.
    const citation = transfers.find((t) => t.kind === 'citation' && t.source.line_id === task);
    expect(citation).toBeDefined();
    const expectedChecksum = liveSourceChecksum(citation);
    expect(expectedChecksum).toEqual({ checksum: loc.checksum, basis: 'served-revision' });
    const latestLaunch = input.reads.find((r) => 'note' in r.loc && r.loc.note === LAUNCH);
    expect(latestLaunch?.loc.checksum).not.toBe(loc.checksum);
    const baseReceipt = {
      schema: RECEIPT_SCHEMA,
      task: 'Rehearse the rollback',
      citation: {
        vault: VAULT,
        note: LAUNCH,
        line_id: task,
        checksum: loc.checksum,
        destination: { vault: VAULT, note: 'work/log.md', line_id: done },
      },
      provenance: {
        reviewed_by: 'person:alice',
        reviewed_at: '2026-12-03T11:00:00Z',
        source: 'desk-audit',
      },
      reported_action: {
        actor: 'agent:second',
        status: 'completed',
        summary: 'Rehearsed the rollback.',
        at: '2026-12-03T10:15:00Z',
      },
      independent_check: {
        checker: 'person:reviewer',
        criterion: 'Staging restore succeeded',
        outcome: 'failed',
        at: '2026-12-03T10:30:00Z',
      },
    };
    expect(sourceLine.checksum).toBe(loc.checksum);
    const currentLine = latestLaunch.lines.find((line) => line.loc.line_id === task).loc;
    expect(
      inspectReceipt(JSON.stringify(baseReceipt), {
        transfer: citation,
        readable: input.readable,
        expectedTask: 'Rehearse the rollback',
        expectedRevision: { sourceLine: currentLine },
      }),
    ).toMatchObject({
      verdict: 'unverified-missing-context',
      independentCheck: { state: 'negative' },
    });
    const failing = inspectReceipt(JSON.stringify(baseReceipt), {
      transfer: citation,
      readable: input.readable,
      expectedTask: 'Rehearse the rollback',
      expectedRevision: { sourceLine },
    });
    expect(failing.status).toBe('evaluated');
    expect(failing.verdict).toBe('negative');
    expect(failing.independentCheck.state).toBe('negative');
    expect(failing.contradiction).toEqual({ state: 'none' });

    const mismatched = inspectReceipt(
      JSON.stringify({
        ...baseReceipt,
        citation: { ...baseReceipt.citation, checksum: latestLaunch.loc.checksum },
      }),
      {
        transfer: citation,
        readable: input.readable,
        expectedTask: 'Rehearse the rollback',
        expectedRevision: { sourceLine },
      },
    );
    expect(mismatched.status).toBe('evaluated');
    expect(mismatched.verdict).toBe('mismatch');

    const selfAttested = inspectReceipt(
      JSON.stringify({
        ...baseReceipt,
        independent_check: {
          ...baseReceipt.independent_check,
          checker: 'agent:second',
          outcome: 'passed',
        },
      }),
      {
        transfer: citation,
        readable: input.readable,
        expectedTask: 'Rehearse the rollback',
        expectedRevision: { sourceLine },
      },
    );
    expect(selfAttested.status).toBe('evaluated');
    expect(selfAttested.verdict).toBe('self-attested');

    expect(input.missing).toEqual([]);
    const [silent, ...others] = gaps.filter((gap) => gap.reason === 'served-not-asked');
    expect(others).toEqual([]);
    expect(silent.examples.map((at) => at.line_id).sort()).toEqual([day, task, other].sort());
    expect(silent.count).toBe(3);
    expect(gaps.filter((gap) => gap !== silent)).toEqual([
      {
        reason: 'write-names-nothing',
        count: 2,
        examples: [
          { vault: VAULT, note: 'work/log.md', line_id: other },
          { vault: VAULT, note: 'work/own.md', line_id: own },
        ],
      },
    ]);

    const bobInput = await loadTransferInput(await viewer('bob'));
    expect(bobInput.readable).toContain('org');
    expect(bobInput.readable).not.toContain(VAULT);
    const bob = classifyTransfers(bobInput);
    expect(bob).toEqual({ transfers: [], gaps: [] });

    const bobRejected = inspectReceipt(JSON.stringify(baseReceipt), {
      transfer: citation,
      readable: bobInput.readable,
      expectedTask: 'Rehearse the rollback',
    });
    expect(bobRejected.status).toBe('rejected');
  }, 60_000);
});
