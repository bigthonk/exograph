// Captures fixture/story.json: the answers a real `exograph` gives about one changing
// decision. Nothing in the answers is edited, so their shapes, line ids and author
// records are the server's own.
//
//   node design/second-mind/fixture/capture.mjs            write story.json
//   node design/second-mind/fixture/capture.mjs --check    compare a new capture with it
//
// It needs Node 22.18 or later (it imports the end-to-end suite's TypeScript helpers)
// and a binary built with `--features ui`, named by $EXOGRAPH_BIN or in target/debug. The
// root is a temporary directory, removed at the end. No client settings, no network.
//
// The story and its words are those of issue 365: Alice records Thursday, an agent
// infers a reason, Alice moves the day to Friday. The sources and the notes around the
// decision are this fixture's own additions; README.md lists them.

import { mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  StdioAgent,
  call,
  removeRoot,
  run,
  startUi,
  sync,
  tempRoot,
} from '../../../ui/e2e/support/exograph.ts';

const OUT = join(dirname(fileURLToPath(import.meta.url)), 'story.json');
export const VAULT = 'person/alice';
const ALICE = 'person:alice';

const CONFIG = `schema = 2
organisation = "harbour"

[people.alice]
teams = []

[agents.scout]
owner = "person:alice"
`;

const SOURCES = {
  'sources/launch-plan.md': [
    'Launch plan',
    'Alice: the launch is Thursday.\n\nThe accessibility review is still open. Support needs two people on the day.',
  ],
  'sources/release-check.md': [
    'Release check',
    'Alice: the launch moves to Friday.\n\nNobody gave a reason in this meeting.',
  ],
  'sources/pricing-call.md': ['Pricing call', 'Alice: the starter plan stays free.'],
};

/** A write by Alice through `exograph call`. `sources` are titles under sources/. */
function alice(root, note, title, observations, relations) {
  const old = readChecksum(root, note);
  return call(root, ['--as', ALICE], 'note_append', {
    vault: VAULT,
    note,
    ...(old ? { expected_checksum: old } : { title }),
    observations: observations.map(([category, text, source, date]) => ({
      category,
      text,
      provenance: 'stated',
      sources: [{ title: source }],
      date,
    })),
    ...(relations ? { relations } : {}),
  });
}

function readChecksum(root, note) {
  const answer = call(root, ['--as', ALICE], 'read', { vault: VAULT, note });
  return answer.loc?.checksum;
}

/** The structured answer of an MCP `tools/call`; an error answer stops the capture. */
async function ask(agent, name, args) {
  const message = await agent.request('tools/call', { name, arguments: args });
  const result = message.result;
  if (!result || result.isError) throw new Error(`${name}: ${JSON.stringify(message)}`);
  return result.structuredContent ?? JSON.parse(result.content[0].text);
}

function must(answer, what) {
  if (answer.error || answer.code) throw new Error(`${what}: ${JSON.stringify(answer)}`);
  return answer;
}

/** What the inspector's own routes answer about the vault, as Alice. */
async function snapshot(root) {
  const server = await startUi(root, ALICE);
  try {
    const get = async (query) => {
      const { status, body } = await server.get('graph', query);
      if (status !== 200 || body.more) throw new Error(`graph: ${status} ${JSON.stringify(body)}`);
      return body;
    };
    const tool = async (name, args) => {
      const { status, body } = await server.api(name, args);
      if (status !== 200) throw new Error(`${name}: ${status} ${JSON.stringify(body)}`);
      return body;
    };
    const graph = await get({ vault: VAULT });
    const vault = graph.vaults[0];
    const notes = (vault.folders ?? []).flatMap((folder) => folder.notes);
    const reads = {};
    const evidence = {};
    for (const { path } of notes) {
      reads[path] = await tool('read', { vault: VAULT, note: path, verbosity: 'detailed' });
      evidence[path] = await tool('links', {
        vault: VAULT,
        note: path,
        kind: ['evidence'],
        direction: 'out',
        verbosity: 'detailed',
      });
    }
    const sources = {};
    for (const { path } of vault.sources ?? []) {
      sources[path] = await tool('read', { vault: VAULT, note: path });
    }
    return { graph, reads, evidence, sources };
  } finally {
    await server.stop();
  }
}

/** Writes the story into a new `root`, stopping at each state for `at`. */
export async function seed(root, at = async () => {}) {
  const vault = join(root, 'vaults', VAULT);
  mkdirSync(join(vault, 'sources'), { recursive: true });
  writeFileSync(join(root, 'exograph.toml'), CONFIG);
  sync(root);
  await at('empty');

  for (const [path, [title, body]] of Object.entries(SOURCES)) {
    writeFileSync(
      join(vault, path),
      `---\ntitle: ${title}\ntype: source\n---\n# ${title}\n\n${body}\n`,
    );
  }
  must(
    alice(root, 'projects/launch.md', 'Launch', [
      ['decision', 'The launch is Thursday.', 'Launch plan', '2026-12-14'],
    ]),
    'launch-1',
  );
  must(
    alice(
      root,
      'projects/launch-announcement.md',
      'Launch announcement',
      [['plan', 'The announcement goes out on launch morning.', 'Launch plan', '2026-12-14']],
      [{ type: 'depends_on', target: 'Launch' }],
    ),
    'announcement',
  );
  must(
    alice(
      root,
      'projects/support-rota.md',
      'Support rota',
      [['decision', 'Two people cover support on launch day.', 'Launch plan', '2026-12-14']],
      [{ type: 'depends_on', target: 'Launch' }],
    ),
    'rota',
  );
  must(
    alice(root, 'business/pricing.md', 'Pricing', [
      ['decision', 'The starter plan stays free.', 'Pricing call', '2026-12-02'],
    ]),
    'pricing',
  );

  // Scout, an agent acting for Alice, reads before it writes; the server records that.
  sync(root);
  const scout = await StdioAgent.start(root, 'agent:scout', ALICE);
  try {
    await ask(scout, 'read', { vault: VAULT, note: 'sources/launch-plan.md' });
    const launch = await ask(scout, 'read', { vault: VAULT, note: 'projects/launch.md' });
    await ask(scout, 'note_append', {
      vault: VAULT,
      note: 'projects/launch.md',
      expected_checksum: launch.loc.checksum,
      observations: [
        {
          category: 'reason',
          text: 'The launch may depend on the accessibility review.',
          provenance: 'inferred',
          sources: [{ title: 'Launch plan' }],
          date: '2026-12-15',
        },
      ],
    });
    await ask(scout, 'note_append', {
      vault: VAULT,
      note: 'business/launch-measure.md',
      title: 'Launch measure',
      observations: [
        {
          category: 'decision',
          text: 'Weekly returning users is the number to watch.',
          provenance: 'inferred',
          sources: [{ title: 'Launch plan' }],
          date: '2026-12-15',
        },
      ],
    });
  } finally {
    await scout.stop();
  }
  // The pricing line now cites a source that is gone.
  rmSync(join(vault, 'sources/pricing-call.md'));
  sync(root);
  await at('before');

  const thursday = must(
    call(root, ['--as', ALICE], 'read', {
      vault: VAULT,
      note: 'projects/launch.md',
      verbosity: 'detailed',
    }),
    'read',
  ).lines[0].loc.line_id;
  must(
    alice(root, 'projects/launch.md', 'Launch', [
      [
        'supersedes',
        `The launch is Friday. [[Launch#^${thursday}]]`,
        'Release check',
        '2026-12-16',
      ],
    ]),
    'launch-3',
  );
  sync(root);
  await at('after');
}

/** The answers at each state of the story, with the binary's version. */
export async function capture() {
  const root = tempRoot('second-mind');
  try {
    const states = {};
    await seed(root, async (name) => {
      states[name] = await snapshot(root);
    });
    return { binary: run(['--version']).trim(), states };
  } finally {
    removeRoot(root);
  }
}

/**
 * The capture with what changes from day to day or run to run made equal: a line's stamp
 * date is part of its id and of its note's checksum, and each write has a new write id.
 */
export function comparable(story) {
  const names = new Map();
  const name = (kind) => (id) => {
    if (!names.has(id)) names.set(id, `<${kind} ${names.size + 1}>`);
    return names.get(id);
  };
  const text = JSON.stringify(story.states)
    .replace(/sha256:[0-9a-f]{64}/g, name('checksum'))
    .replace(/(?<="line_id":"|#\^)[0-9a-f]{12}/g, name('line'))
    .replace(/(?<="write_id":")[^"]+/g, name('write'))
    .replace(/(?<="written":")[0-9-]+/g, '<today>')
    .replace(/(\(by:[a-z]+@[0-9a-f]{8} )[0-9-]+\)/g, '$1<today>)');
  return JSON.parse(text);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const story = await capture();
  if (process.argv.includes('--check')) {
    const { isDeepStrictEqual } = await import('node:util');
    const saved = JSON.parse(readFileSync(OUT, 'utf8'));
    if (!isDeepStrictEqual(comparable(saved), comparable(story))) {
      console.error('story.json is not what this binary answers: run capture.mjs again.');
      process.exit(1);
    }
    console.log(`story.json matches a new capture (${story.binary}).`);
  } else {
    writeFileSync(OUT, `${JSON.stringify(story, null, 1)}\n`);
    console.log(`wrote ${OUT}`);
  }
}
