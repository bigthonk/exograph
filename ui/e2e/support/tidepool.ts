// An invented repository, `larkspur/tidepool`, for the journeys that explore code on the
// Atlas: nested directories, a file and a symbol known by name, written with git the way
// anyone's repository is. Nothing here is real data.

import { execFileSync } from 'node:child_process';
import { appendFileSync, mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';

export const TIDEPOOL = 'larkspur/tidepool';

/** The symbol the journeys look for, and where it is. */
export const KNOWN = {
  symbol: 'bulk_discount',
  path: 'src/pricing/rules/discount.rs',
  lines: [16, 19],
  body: 'let percent = if items >= 10 { 15 } else { 0 };',
} as const;

const FILES: Record<string, string> = {
  'Cargo.toml': '[package]\nname = "tidepool"\nversion = "0.1.0"\nedition = "2021"\n',
  'README.md': '# Tidepool\n\nA made-up shop.\n',
  // A name with characters that mean something in a glob.
  'web/[order]/page.ts': 'export const page = 1;\n',
  'src/lib.rs': 'pub mod api { pub mod orders; }\npub mod pricing;\n',
  'src/api/orders.rs': `use crate::pricing::quote_total;
use crate::pricing::rules::discount::bulk_discount;

pub fn place_order(prices: &[u64]) -> String {
    let saved = bulk_discount(prices.len()).percent;
    format!("total {} saved {}%", quote_total(prices), saved)
}
`,
  'src/pricing/mod.rs': `pub mod rules;
use rules::discount::bulk_discount;

/// The total of an order.
pub fn quote_total(prices: &[u64]) -> u64 {
    let sum = prices.iter().sum();
    bulk_discount(prices.len()).apply(sum)
}
`,
  'src/pricing/rules/mod.rs': 'pub mod discount;\n',
  [KNOWN.path]: `//! Discounts of the tidepool shop.

/// The part of a price a discount takes off, in percent.
pub struct Discount {
    pub percent: u32,
}

impl Discount {
    /// The price after the discount.
    pub fn apply(&self, cents: u64) -> u64 {
        cents - cents * u64::from(self.percent) / 100
    }
}

/// The discount for an order of this many items.
pub fn bulk_discount(items: usize) -> Discount {
    ${KNOWN.body}
    Discount { percent }
}
`,
};

/** Files of a generated directory, for a repository too large to load at once. */
export function manyFiles(count: number): Record<string, string> {
  return Object.fromEntries(
    Array.from({ length: count }, (_, i) => {
      const id = String(i).padStart(4, '0');
      return [`generated/part_${id}.rs`, `pub fn part_${id}() -> u32 {\n    ${String(i)}\n}\n`];
    }),
  );
}

/** Writes a repository beside `root`, as anyone's own checkout; the folder it is in. */
export function makeRepository(
  root: string,
  { id = TIDEPOOL, more = {} }: { id?: string; more?: Record<string, string> } = {},
): string {
  const dir = join(dirname(root), 'repositories', id);
  for (const [path, text] of Object.entries({ ...FILES, ...more })) {
    mkdirSync(dirname(join(dir, path)), { recursive: true });
    writeFileSync(join(dir, path), text);
  }
  const git = gitIn(dir);
  git('init', '--quiet', '--initial-branch=main');
  git('add', '.');
  git('commit', '--quiet', '-m', 'Open the shop');
  return dir;
}

/**
 * Writes a repository beside `root`, adds it to the root's configuration as `id`, and
 * returns the commit it is at. The index has it after a `sync`.
 */
export function addRepository(
  root: string,
  { id = TIDEPOOL, more = {} }: { id?: string; more?: Record<string, string> } = {},
): string {
  const dir = makeRepository(root, { id, more });
  appendFileSync(join(root, 'exograph.toml'), `\n[[repo]]\nid = "${id}"\nurl = "${dir}"\n`);
  return gitIn(dir)('rev-parse', 'HEAD');
}

/** Advance the branch so a read of the first commit differs from a read of HEAD. */
export function updateReadme(root: string, text: string) {
  const dir = join(dirname(root), 'repositories', TIDEPOOL);
  writeFileSync(join(dir, 'README.md'), text);
  gitIn(dir)('commit', '--quiet', '-am', 'Update the shop description');
}

function gitIn(dir: string) {
  return (...args: string[]) =>
    execFileSync('git', ['-C', dir, ...args], {
      encoding: 'utf8',
      env: {
        ...process.env,
        // Only what is set here, so that the commit is the same on every machine.
        GIT_CONFIG_GLOBAL: '/dev/null',
        GIT_CONFIG_NOSYSTEM: '1',
        GIT_AUTHOR_NAME: 'Alice',
        GIT_AUTHOR_EMAIL: 'alice@example.com',
        GIT_AUTHOR_DATE: '2026-12-01T09:00:00Z',
        GIT_COMMITTER_NAME: 'Alice',
        GIT_COMMITTER_EMAIL: 'alice@example.com',
        GIT_COMMITTER_DATE: '2026-12-01T09:00:00Z',
      },
    }).trim();
}
