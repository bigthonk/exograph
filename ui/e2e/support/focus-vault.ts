// One readable vault for the focused search of the Atlas (issue 564): 500 invented notes
// and enough sources that the old source shelf drew a solid strip. Three notes hold the
// phrase "retry budget": two cite one source, one of those two also points at a code
// symbol, and the third is connected to nothing. A hub with many relations shares no
// word and no edge with them.

import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';

export const FOCUS_NOTES = 500;
export const FOCUS_SOURCES = 220;

/** The person who reads the one vault. */
export const FOCUS_READER = 'person:mira';
export const FOCUS_VAULT = 'org';

const CODE = `code://example.test/harbor/api/src/retry.rs#spend_budget@${'ab12'.repeat(10)}`;

export const FOCUS = {
  query: 'retry budget',
  source: { title: 'Outage review 2026-10-12', path: 'sources/outage-review.md' },
  code: { symbol: 'spend_budget', path: 'src/retry.rs' },
  /** Cites the source, and points at the code symbol. */
  client: { title: 'Client retries', path: 'services/client-retries.md' },
  /** Cites the source. */
  gateway: { title: 'Gateway limits', path: 'decisions/gateway-limits.md' },
  /** Connected to nothing. */
  isolated: { title: 'Batch import rules', path: 'runbooks/batch-import.md' },
  /** The cluster that has nothing to do with the query. */
  hub: { title: 'Harbor glossary', path: 'glossary/harbor.md' },
} as const;

const FOLDERS = ['decisions', 'glossary', 'incidents', 'people', 'runbooks', 'services'];
/** Notes per hundred in each folder, so that the groups differ in size. */
const SHARE = [22, 8, 14, 6, 18, 32];

function write(root: string, path: string, body: string) {
  const file = join(root, 'vaults', FOCUS_VAULT, path);
  mkdirSync(dirname(file), { recursive: true });
  writeFileSync(file, body);
}

function note(title: string, lines: string[], relations: string[] = []): string {
  const related = relations.length ? `\n## Relations\n\n${relations.join('\n')}\n` : '';
  return `---\ntitle: ${title}\ntype: note\n---\n# ${title}\n\n## Observations\n\n${lines.join('\n')}\n${related}`;
}

const pad = (n: number) => String(n).padStart(3, '0');

/** The folder of filler note `i`. */
function folderOf(i: number): string {
  let left = i % 100;
  for (const [at, share] of SHARE.entries()) {
    if (left < share) return FOLDERS[at] ?? 'services';
    left -= share;
  }
  return 'services';
}

/** Writes the root: exograph.toml and the one vault. */
export function writeFocusRoot(root: string): string {
  mkdirSync(root, { recursive: true });
  writeFileSync(
    join(root, 'exograph.toml'),
    'schema = 2\norganisation = "harbor"\n\n[people.mira]\n',
  );
  write(
    root,
    FOCUS.source.path,
    `---\ntitle: ${FOCUS.source.title}\ntype: source\n---\n# ${FOCUS.source.title}\n\nMinutes of the outage review.\n`,
  );
  for (let s = 1; s < FOCUS_SOURCES; s++) {
    const title = `Harbor log ${pad(s)}`;
    write(
      root,
      `sources/log-${pad(s)}.md`,
      `---\ntitle: ${title}\ntype: source\n---\n# ${title}\n\nEntry ${s} of the harbor log.\n`,
    );
  }
  const cite = `src:[[${FOCUS.source.title}]]`;
  write(
    root,
    FOCUS.client.path,
    note(FOCUS.client.title, [
      `- [rule] The client spends its retry budget in ${CODE} #stated ${cite} (2026-10-20)`,
    ]),
  );
  write(
    root,
    FOCUS.gateway.path,
    note(FOCUS.gateway.title, [
      `- [decision] The gateway holds a retry budget of ten percent #stated ${cite} (2026-10-21)`,
      '- [fact] The gateway answers in forty milliseconds #stated (unsourced - bench run) (2026-09-02)',
    ]),
  );
  write(
    root,
    FOCUS.isolated.path,
    note(FOCUS.isolated.title, [
      '- [rule] Batch import has no retry budget of its own #inferred (unsourced - code reading) (2026-11-03)',
    ]),
  );
  const filler = FOCUS_NOTES - 4;
  for (let i = 0; i < filler; i++) {
    const day = pad((i % 27) + 1).slice(1);
    const log = `src:[[Harbor log ${pad((i % (FOCUS_SOURCES - 1)) + 1)}]]`;
    write(
      root,
      `${folderOf(i)}/note-${pad(i)}.md`,
      note(`Harbor note ${pad(i)}`, [
        `- [fact] Crane ${i} lifts pallets on shift ${i % 7} #stated ${log} (2026-08-${day})`,
        `- [fact] Berth ${i % 40} was painted by crew ${i % 9} #inferred ${log} (2026-09-${day})`,
      ]),
    );
  }
  write(
    root,
    FOCUS.hub.path,
    note(
      FOCUS.hub.title,
      ['- [fact] Every harbor word is explained here #stated (unsourced - glossary) (2026-08-01)'],
      Array.from({ length: 80 }, (_, i) => `- explains [[Harbor note ${pad(i)}]]`),
    ),
  );
  return root;
}
