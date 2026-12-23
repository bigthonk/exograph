// The fixture vault set the end-to-end suite runs against: one root of an invented
// organisation, written as plain Markdown the way a person or `exograph init` would, so
// the real server indexes it the way it indexes anyone's root. Nothing here is real data.
//
//   people   alice (team platform), bob (team finance)
//   agents   alice-assistant (owner alice), bob-assistant (owner bob)
//   vaults   org             both read            a handbook and its sources
//            team/platform   alice reads, bob not ATLAS_NOTES notes in folders: the 1,000+ note vault
//            team/finance    bob reads, alice not
//            person/alice    alice alone          words only her vault holds (ALICE_SECRETS)
//            person/bob      bob alone
//
// The words in ALICE_SECRETS appear only in vaults bob cannot read; the permission
// journey checks that none of them reaches bob's page, his `/api/*` answers or his
// `/api/events` stream.

import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';

/** Notes in the big vault: more than the 1,000 the design spec's budgets are set at. */
export const ATLAS_NOTES = 1200;
/** Observation lines per note of the big vault: 4,800 in all (the spec measures 4,000). */
export const LINES_PER_NOTE = 4;

export const CONFIG = `schema = 2
organisation = "larkspur"

[people.alice]
teams = ["platform"]

[people.bob]
teams = ["finance"]

[agents.alice-assistant]
owner = "person:alice"

[agents.bob-assistant]
owner = "person:bob"
`;

/** Words, vault ids and titles bob must never be shown. */
export const ALICE_SECRETS = [
  'person/alice',
  'team/platform',
  'kestrelquill',
  'Vendor shortlist',
  'Platform note',
  'platformword',
] as const;

/** Words bob may see: in vaults he reads. */
export const BOB_WORDS = ['ledgerword', 'Deploy policy'] as const;

/** The handbook note both people read, and its one line every journey can find. */
export const HANDBOOK = {
  vault: 'org',
  path: 'handbook/deploy-policy.md',
  title: 'Deploy policy',
  line: 'Deploys happen on Thursday afternoons',
} as const;

/** A line with no provenance tag in org: the one defect of the root. */
export const DEFECT = {
  vault: 'org',
  path: 'handbook/oncall.md',
  title: 'On-call rota',
  line: 'The staging cluster restarts nightly',
} as const;

/** The AI lines the agent writes make (AGENT_WRITES), by their text. */
export const AI_LINES = {
  vendor: 'Kestrelquill is the cheapest of the three vendors',
  train: 'The release train could move to Wednesdays',
  rollbacks: 'Most rollbacks happen within an hour of a deploy',
} as const;

const FOLDERS = ['services', 'runbooks', 'decisions', 'incidents', 'people', 'reviews'];
const CATEGORIES = ['fact', 'decision', 'rule', 'plan'];
const WORDS = [
  'cache',
  'queue',
  'ledger',
  'retry',
  'shard',
  'replica',
  'deploy',
  'budget',
  'alert',
  'quota',
  'schema',
  'gateway',
];

/** A small deterministic generator, so every run writes the same vault. */
function rng(seed: number) {
  let s = seed >>> 0;
  return () => {
    s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
    return s / 2 ** 32;
  };
}

function write(root: string, vault: string, path: string, body: string) {
  const file = join(root, 'vaults', vault, path);
  mkdirSync(dirname(file), { recursive: true });
  writeFileSync(file, body);
}

function note(title: string, observations: string[], relations: string[] = [], type = 'note') {
  const rel = relations.length ? `\n## Relations\n\n${relations.join('\n')}\n` : '';
  return `---\ntitle: ${title}\ntype: ${type}\n---\n# ${title}\n\n## Observations\n\n${observations.join('\n')}\n${rel}`;
}

function source(title: string, body: string) {
  return `---\ntitle: ${title}\ntype: source\n---\n# ${title}\n\n${body}\n`;
}

const pad = (n: number) => String(n).padStart(4, '0');

/** The title of note `i` of the big vault. */
export function platformTitle(i: number) {
  return `Platform note ${pad(i)}`;
}

/** Writes the root: exograph.toml and every vault. Returns the root directory. */
export function writeFixtureRoot(root: string, opts: { atlasNotes?: number } = {}): string {
  const atlasNotes = opts.atlasNotes ?? ATLAS_NOTES;
  mkdirSync(root, { recursive: true });
  writeFileSync(join(root, 'exograph.toml'), CONFIG);

  // org: read by everyone.
  write(
    root,
    'org',
    'sources/release-notes.md',
    source('Release notes', 'Deploys move to Thursday afternoons from December.'),
  );
  write(
    root,
    'org',
    HANDBOOK.path,
    note(HANDBOOK.title, [
      `- [rule] ${HANDBOOK.line} #stated src:[[Release notes]] (2026-12-01)`,
      '- [fact] A deploy needs one approving review #stated src:[[Release notes]] p.2 (2026-12-01)',
    ]),
  );
  write(
    root,
    'org',
    'handbook/oncall.md',
    note(
      'On-call rota',
      [
        '- [fact] The rota changes every Monday #stated src:[[Release notes]] (2026-12-02)',
        // No provenance tag: a defect, which the Review Inbox offers to Correct.
        `- [fact] ${DEFECT.line} (2026-12-05)`,
      ],
      ['- relates_to [[Deploy policy]]'],
    ),
  );

  // team/finance: bob's team only.
  write(
    root,
    'team/finance',
    'ledger.md',
    note('Ledger close', [
      '- [rule] The ledgerword close runs on the last working day #stated (unsourced - finance handbook, 2026) (2026-11-30)',
    ]),
  );

  // person/bob.
  write(
    root,
    'person/bob',
    'diary.md',
    note('Bob diary', [
      '- [fact] Bob reviews ledgerword exports on Fridays #stated (unsourced - said in standup) (2026-12-03)',
    ]),
  );

  // person/alice: words only alice's vault holds.
  write(
    root,
    'person/alice',
    'sources/vendor-call.md',
    source('Vendor call 2026-12-04', 'Kestrelquill quoted a lower price than last year.'),
  );
  write(
    root,
    'person/alice',
    'vendors.md',
    note('Alice vendors', [
      '- [fact] The kestrelquill contract renews in March #stated src:[[Vendor call 2026-12-04]] (2026-12-04)',
    ]),
  );

  // team/platform: the 1,000+ note vault, in folders, with relations and citations.
  const random = rng(34);
  for (let s = 0; s < 12; s++) {
    write(
      root,
      'team/platform',
      `sources/design-review-${pad(s)}.md`,
      source(`Design review ${pad(s)}`, `Minutes of platformword design review ${s}.`),
    );
  }
  for (let i = 0; i < atlasNotes; i++) {
    const folder = FOLDERS[i % FOLDERS.length] ?? 'services';
    const lines: string[] = [];
    for (let l = 0; l < LINES_PER_NOTE; l++) {
      const word = WORDS[Math.floor(random() * WORDS.length)] ?? 'cache';
      const category = CATEGORIES[(i + l) % CATEGORIES.length] ?? 'fact';
      const day = String(1 + ((i + l) % 28)).padStart(2, '0');
      const month = l % 2 === 0 ? '11' : '12';
      const src = `Design review ${pad(Math.floor(random() * 12))}`;
      lines.push(
        `- [${category}] The platformword ${word} of service ${i} holds rule ${l} #stated src:[[${src}]] (2026-${month}-${day})`,
      );
    }
    const relations: string[] = [];
    for (let r = 0; r < 2; r++) {
      const target = Math.floor(random() * atlasNotes);
      if (target !== i) relations.push(`- relates_to [[${platformTitle(target)}]]`);
    }
    write(
      root,
      'team/platform',
      `${folder}/note-${pad(i)}.md`,
      note(platformTitle(i), lines, relations),
    );
  }
  return root;
}

/**
 * The agent writes the suite makes through the real server (`exograph call`), so that
 * their author records, stamps and write logs are the server's own: `#inferred` and
 * `#hunch` lines an AI wrote, which the Review Inbox lists and a person may supersede.
 */
export const AGENT_WRITES: Array<{ as: string; for: string; args: Record<string, unknown> }> = [
  {
    as: 'agent:alice-assistant',
    for: 'person:alice',
    args: {
      vault: 'person/alice',
      note: 'vendor-shortlist.md',
      title: 'Vendor shortlist',
      observations: [
        {
          category: 'fact',
          text: AI_LINES.vendor,
          provenance: 'inferred',
          sources: [{ title: 'Vendor call 2026-12-04' }],
        },
      ],
    },
  },
  {
    as: 'agent:alice-assistant',
    for: 'person:alice',
    args: {
      vault: 'org',
      note: 'handbook/release-train.md',
      title: 'Release train',
      observations: [
        {
          category: 'plan',
          text: AI_LINES.train,
          provenance: 'hunch',
          sources: [{ title: 'Release notes' }],
        },
        {
          category: 'fact',
          text: AI_LINES.rollbacks,
          provenance: 'inferred',
          sources: [{ title: 'Release notes' }],
        },
      ],
    },
  },
];
