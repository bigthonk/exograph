// Writes orchard.json: what a real server answers to `read` for an invented orchard.
// The notes are written out below, stamps included, and carry their pointers by line id,
// which this script works out as the contract does (4.4, and 7.5 for author ids). So the
// answers are the same on every run, and need no model, network or key.
//
//   cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
//   cd ui
//   node src/timeline/reflections/example/capture.mjs ../rattle/rust/target/debug/exograph
//   npx prettier --write src/timeline/reflections/example/orchard.json
//
// With `--check` after the binary it writes nothing, and exits 1 when the answers differ.

import { spawn, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';

const VAULT = 'team/orchard';
const OUT = join(import.meta.dirname, 'orchard.json');
const hash = (text) => createHash('sha256').update(text).digest('hex');

// ---- who writes ----

const files = new Map();

/** An author record, and the name and id a stamp gives. */
function author(kind, chain, owners = '') {
  const fields = `kind=${kind}\nchain=${chain.join(' > ')}\nowners=${owners}\nidentity_trust=local\n`;
  const id = hash(`exograph-author/2\n${fields}model=\nmodel_trust=\nharness=\nharness_trust=\n`);
  const actor = chain.at(-1);
  const record = [
    'type: author',
    `id: ${id.slice(0, 8)}`,
    `kind: ${kind}`,
    `actor: ${actor}`,
    `chain: ${chain.join(' > ')}`,
    ...(owners ? [`owners: ${owners}`] : []),
    'identity_trust: local',
    'created: 2026-01-05',
  ];
  files.set(`.exograph/authors/${id.slice(0, 8)}.md`, `---\n${record.join('\n')}\n---\n`);
  return `${actor.split(':')[1]}@${id.slice(0, 8)}`;
}

const ada = author('human', ['person:ada']);
const ben = author('human', ['person:ben']);
const scout = author('ai', ['person:ada', 'agent:scout'], 'agent:scout=person:ada');

// ---- what they wrote ----

/** A note's lines, in the order they are added; `add` gives the pointer at the line. */
function note(path, title) {
  const lines = [];
  const write = () => {
    const front = `---\ntitle: ${title}\ntype: project\nderived: true\nauthor: ada\n---\n`;
    files.set(path, `${front}# ${title}\n\n## Observations\n\n${lines.join('\n')}\n`);
  };
  return (text) => {
    lines.push(`- ${text}`);
    write();
    return `[[${title}#^${hash(text).slice(0, 12)}]]`;
  };
}

function source(path, title, text) {
  files.set(`sources/${path}`, `---\ntitle: ${title}\ntype: source\n---\n# ${title}\n\n${text}\n`);
}

source(
  'spring-walk.md',
  'Spring walk 2026-03-02',
  'm1 Ada: we water by hand this year, the pump is not worth its cost.\nm2 Ada: the north slope needs no frost cover.\nm3 Ada: the bees stay on the east side.\nm4 Ada: the press stays in the barn.',
);
source(
  'pump-trial.md',
  'Pump trial 2026-05-03',
  'm1 Ben: the pump ran for a month.\nm2 Ada: then I was wrong, it pays for itself in one dry month.',
);
source('frost-log.md', 'Frost log 2026', 'm1 2026-03-20: buds lost on the north slope.');
source('bee-walk.md', 'Bee walk 2026-06-08', 'm1 Ben: move the hives west, the east side floods.');
source(
  'summer-plan.md',
  'Summer plan 2026-06-01',
  'm1 Ada: September fills 40 crates, if there is no hail.\nm2 Ada: the cider will do well soon.\nm3 Ada: the new shed opens in November.\nm4 Ada: the August market pays for the boxes.\nm5 Ada: the road is mended by the end of July.',
);
source(
  'harvest-count.md',
  'Harvest count 2026-09-30',
  'm1 Ben: 31 crates. Hail on the 12th.\nm2 Ben: 12 bottles of cider went in July.',
);
// "Barn survey 2026-07-01" and "Market ledger 2026-08" are cited below and are not here:
// their files were taken out of the vault.

const plans = note('plans/orchard-plans.md', 'Orchard plans');
const hand = plans(
  `[decision] We water the orchard by hand, because the pump is not worth its cost #stated (by:${ada} 2026-03-02) src:[[Spring walk 2026-03-02]] @m1 (2026-03-02)`,
);
const frost = plans(
  `[fact] The north slope needs no frost cover #stated (by:${ada} 2026-03-02) src:[[Spring walk 2026-03-02]] @m2 (2026-03-02)`,
);
const bees = plans(
  `[decision] The bees stay on the east side #stated (by:${ada} 2026-03-02) src:[[Spring walk 2026-03-02]] @m3 (2026-03-02)`,
);
const press = plans(
  `[decision] The cider press stays in the barn #stated (by:${ada} 2026-03-02) src:[[Spring walk 2026-03-02]] @m4 (2026-03-02)`,
);
const roof = plans(
  `[fact] The barn roof lasts another ten years #stated (by:${scout} 2026-03-03) src:[[Spring walk 2026-03-02]] (2026-03-02)`,
);
// An explicit reversal.
plans(
  `[supersedes] @effective:2026-05-04 We do not water by hand any more: the pump pays for itself in one dry month, replaces ${hand} #stated (by:${ada} 2026-05-04) src:[[Pump trial 2026-05-03]] @m2 (2026-05-03)`,
);
// Late evidence: it holds from March, and was written down in June.
plans(
  `[supersedes] @effective:2026-03-20 The north slope needs frost cover until April, at least below the wall, replaces ${frost} #stated (by:${ada} 2026-06-25) src:[[Frost log 2026]] @m1 (2026-03-20)`,
);
// Somebody else's correction, which its first author still disputes.
const west = plans(
  `[supersedes] @effective:2026-06-08 The bees move to the west side, replaces ${bees} #stated (by:${ben} 2026-06-08) src:[[Bee walk 2026-06-08]] @m1 (2026-06-08)`,
);
plans(
  `[contradiction] The west side has no water for the bees in August ${west} #stated (by:${ada} 2026-06-10) (unsourced - owner fiat, talk by the hives) (2026-06-10)`,
);
// An agent's inference.
plans(
  `[supersedes] @effective:2026-07-01 The cider press has probably moved to the shed, replaces ${press} #inferred (by:${scout} 2026-07-02) src:[[Bee walk 2026-06-08]] (2026-07-01)`,
);
// A withdrawn source.
plans(
  `[supersedes] @effective:2026-07-01 The barn roof lasts two more years, replaces ${roof} #stated (by:${scout} 2026-07-02) src:[[Barn survey 2026-07-01]] @m1 (2026-07-01)`,
);

const said = `#stated (by:${ada} 2026-06-01) src:[[Summer plan 2026-06-01]]`;
const forecasts = note('plans/orchard-forecasts.md', 'Orchard forecasts');
const crates = forecasts(
  `[prediction] @effective[2026-09-01,2026-10-01) The September harvest fills 40 crates, if there is no hail ${said} @m1 (2026-06-01)`,
);
const cider = forecasts(`[prediction] The cider will do well soon ${said} @m2 (2026-06-01)`);
forecasts(
  `[prediction] @effective[2026-11-01,2026-12-01) The new shed opens in November ${said} @m3 (2026-06-01)`,
);
const market = forecasts(
  `[prediction] @effective[2026-08-01,2026-09-01) The August market pays for the boxes ${said} @m4 (2026-06-01)`,
);
const road = forecasts(
  `[prediction] @effective[2026-07-01,2026-08-01) The road is mended by the end of July ${said} @m5 (2026-06-01)`,
);
const count = 'src:[[Harvest count 2026-09-30]]';
forecasts(
  `[outcome] partly fulfilled: 31 crates, with hail on the 12th, for ${crates} #stated (by:${ben} 2026-10-14) ${count} @m1 (2026-09-30)`,
);
forecasts(
  `[outcome] unclear: 12 bottles went in July, and nobody said what doing well means, for ${cider} #stated (by:${ben} 2026-10-14) ${count} @m2 (2026-09-30)`,
);
forecasts(
  `[outcome] fulfilled: the boxes were paid for, for ${market} #stated (by:${ben} 2026-09-02) src:[[Market ledger 2026-08]] @m1 (2026-08-31)`,
);
forecasts(
  `[outcome] fulfilled: the van came through without a detour, for ${road} #inferred (by:${scout} 2026-08-02) src:[[Harvest count 2026-09-30]] (2026-07-31)`,
);

// ---- ask a server ----

const CONFIG =
  'schema = 2\norganisation = "orchard"\n\n[people.ada]\nteams = ["orchard"]\n\n[people.ben]\nteams = ["orchard"]\n\n[agents.scout]\nowner = "person:ada"\n';

async function link(server) {
  let seen = '';
  for await (const chunk of server.stderr) {
    seen += chunk;
    const found = /(http:\/\/127\.0\.0\.1:\d+)\/#token=(\S+)\s/.exec(seen);
    if (found) return { base: found[1], token: found[2] };
  }
  throw new Error(`the server printed no link: ${seen}`);
}

async function capture(binary) {
  const work = mkdtempSync(join(tmpdir(), 'reflections-'));
  let server;
  try {
    const root = join(work, 'root');
    for (const [path, text] of files) {
      const at = join(root, 'vaults', VAULT, path);
      mkdirSync(dirname(at), { recursive: true });
      writeFileSync(at, text);
    }
    writeFileSync(join(root, 'exograph.toml'), CONFIG);
    const sync = spawnSync(binary, ['sync', '--root', root, '--no-fetch'], { encoding: 'utf8' });
    if (sync.status !== 0) throw new Error(`sync failed: ${sync.stdout}${sync.stderr}`);
    server = spawn(binary, ['ui', '--root', root, '--as', 'person:ada', '--port', '0'], {
      stdio: ['ignore', 'ignore', 'pipe'],
    });
    const { base, token } = await link(server);
    const reads = [];
    for (const path of ['plans/orchard-plans.md', 'plans/orchard-forecasts.md']) {
      const answer = await fetch(`${base}/api/read`, {
        method: 'POST',
        headers: { authorization: `Bearer ${token}`, 'content-type': 'application/json' },
        body: JSON.stringify({ vault: VAULT, note: path, verbosity: 'detailed', max_lines: 2000 }),
      });
      if (!answer.ok) throw new Error(`read answered ${answer.status}: ${await answer.text()}`);
      reads.push(await answer.json());
    }
    return { reads };
  } finally {
    server?.kill();
    rmSync(work, { recursive: true, force: true });
  }
}

const [binary, mode] = process.argv.slice(2);
if (!binary || (mode !== undefined && mode !== '--check')) {
  console.error('usage: node capture.mjs <exograph binary> [--check]');
  process.exit(2);
}
const answers = await capture(resolve(binary));
if (mode === '--check') {
  const same = JSON.stringify(JSON.parse(readFileSync(OUT, 'utf8'))) === JSON.stringify(answers);
  console.log(same ? 'orchard.json is what the server answers' : 'orchard.json is out of date');
  process.exit(same ? 0 : 1);
}
writeFileSync(OUT, `${JSON.stringify(answers, null, 2)}\n`);
console.log(`wrote ${OUT}`);
