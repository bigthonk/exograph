//! Fuzz target `tool_args` (audit P1, check 1.10 run B): the arguments of every tool,
//! through the public call path `exograph::mcp::call_tool`, which is what a client
//! reaches over stdio, HTTP or `exograph call`. That path validates the arguments
//! against the tool's schema, applies the cross-field rules, runs the tool under a
//! panic guard and bounds the answer.
//!
//! The world is built once per process, in a temporary directory: one repository of
//! four commits (Rust, TypeScript, Python, Markdown; a branch, a tag, a git note),
//! mirrored and indexed by `sync_all`; the vault `person/alex` with notes, a source and
//! an anchor; `org` with one note; and the vault `person/sam`, which no session here
//! may read, holding the marker `zqxsamsecret`.
//!
//! Input: byte 0 picks the tool (of the eight), byte 1 the session (the agent acting
//! for alex, alex, or no caller); the rest, parsed as JSON, is the arguments. Input that
//! is not JSON is skipped.
//!
//! The oracle, beyond "no panic" (libFuzzer's panic hook aborts even inside the tool's
//! own `catch_unwind`, so a caught panic is still a crash here):
//! - an error carries a contract code; an `internal` answer is printed once per kind,
//!   `NON-CONTRACT ANSWER`, for the report;
//! - no answer, success or error, holds the marker of `person/sam`;
//! - a success is a JSON object no larger than `support::ANSWER_MAX_BYTES` plus slack;
//! - `person/sam` and the top of the root hold the same entries after the call.
//!
//! `note_append` calls may write into `person/alex` and `org`; those writes are allowed
//! and make later answers depend on earlier inputs, so a crash is replayed alone too.
#![no_main]

use std::cell::RefCell;
use std::collections::BTreeSet;
use std::path::{Path, PathBuf};

use exograph::git::testkit::TestRepo;
use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{self, CONFIG_HEAD, TestRoot, wait_for_lease};
use exograph::store::{SyncOptions, sync_all};
use libfuzzer_sys::fuzz_target;
use serde_json::Value;

const TOOLS: [&str; 8] = [
    "search",
    "read",
    "symbol",
    "map",
    "history",
    "links",
    "note_append",
    "status",
];
const REPO: &str = "example.test/acme/payments";
const MARKER: &str = "zqxsamsecret";

const PRICE_RS: &str = "\
//! Prices.
use std::collections::HashMap;

pub struct PricingClient {
    base: u32,
}

impl PricingClient {
    /// The price of one unit.
    pub fn price(&self) -> u32 {
        round_to_cents(self.base)
    }
}

pub fn round_to_cents(amount: u32) -> u32 {
    amount / 100 * 100
}

pub fn quote(client: &PricingClient) -> u32 {
    client.price() * 2
}
";

const QUOTE_TS: &str = "\
import { price } from './price';
export function showQuote(p: number): string {
  return `Price: ${p}`;
}
export const PRICE_LABEL = 'Price';
";

const TAX_PY: &str = "\
import math

def tax(amount):
    \"\"\"Tax on an amount.\"\"\"
    return math.floor(amount * 0.2)

class Ledger:
    def add(self, x):
        return tax(x)
";

struct World {
    _dir: tempfile::TempDir,
    sessions: Vec<Ctx>,
    root_dir: PathBuf,
    sam_dir: PathBuf,
    root_before: Vec<std::ffi::OsString>,
    sam_before: Vec<std::ffi::OsString>,
    internal_seen: BTreeSet<String>,
}

fn entries(dir: &Path) -> Vec<std::ffi::OsString> {
    let mut names: Vec<_> = std::fs::read_dir(dir)
        .expect("read a directory")
        .map(|e| e.expect("a directory entry").file_name())
        // The root's write lock appears with the first write.
        .filter(|name| name != ".lock")
        .collect();
    names.sort();
    names
}

fn world() -> World {
    let dir = tempfile::tempdir().expect("a temporary directory");
    let mut repo = TestRepo::init(dir.path().join("upstream"));
    repo.set_time(1_780_000_000);
    repo.write("src/price.rs", PRICE_RS);
    repo.write("README.md", "# Payments\n\nThe price service.\n");
    let first = repo.commit("Add the price function\n\nThe pricing client returns the base price.");
    repo.branch("release");
    repo.write("web/quote.ts", QUOTE_TS);
    repo.commit_as("Show the quote", "Grace Fixture", "grace@example.test");
    repo.write("py/tax.py", TAX_PY);
    repo.write(
        "docs/rounding.md",
        "# Rounding\n\nAmounts are rounded down.\n",
    );
    let third = repo.commit("Add tax\n\nCo-authored-by: Claude <noreply@example.test>");
    repo.tag("v1.0", Some("first release"));
    repo.add_note(
        "refs/notes/ai",
        &third,
        "agent: claude-code\nmodel: anthropic/claude\n",
    );
    repo.write("src/price.rs", &PRICE_RS.replace("* 2", "* 3"));
    repo.commit("Triple the quote");

    let config = format!(
        "{CONFIG_HEAD}\n[people.sam]\n\n[[repo]]\nurl = {:?}\nid = {REPO:?}\nrefs = [\"HEAD\", \"release\"]\n",
        repo.url()
    );
    let t = TestRoot::with_config(dir.path().join("root"), &config).in_vault("person/alex");
    t.write_note(
        "sources/reviews/pricing-review.md",
        "---\ntitle: Pricing review\ntype: meeting\n---\n# Pricing review\n\nm1 Alex: every price lookup goes through the pricing client.\n",
    );
    t.write_note(
        "projects/pricing.md",
        &format!(
            "---\ntitle: Pricing\ntype: project\n---\n# Pricing\n\n## Observations\n\n\
             - [decision] Price lookups go through code://{REPO}/src/price.rs#PricingClient.price@{first} #inferred (by:alex 2026-09-02) src:[[Pricing review]] @m1 (2026-09-01)\n\
             - [fact] The price is kept in cents #stated (by:alex 2026-10-05) (unsourced - owner fiat, review 2026-10-05) (2026-10-05)\n\n\
             ## Relations\n\n- depends_on [[Claims]]\n"
        ),
    );
    t.write_note(
        "projects/claims.md",
        "# Claims\n\n## Observations\n\n- [fact] Claims are priced with the pricing client #stated (by:alex 2026-09-12) (unsourced - owner fiat, planning 2026-09-12) (2026-09-12)\n",
    );
    let root_dir = t.root.dir().to_path_buf();
    std::fs::create_dir_all(root_dir.join("vaults/org/teams")).expect("org dir");
    std::fs::write(
        root_dir.join("vaults/org/teams/payments.md"),
        "# Payments team\n\n## Observations\n\n- [fact] The team owns pricing #stated (by:alex 2026-09-12) (unsourced - owner fiat, chat) (2026-09-12)\n",
    )
    .expect("org note");
    let sam_dir = root_dir.join("vaults/person/sam");
    std::fs::create_dir_all(sam_dir.join("projects")).expect("sam dir");
    std::fs::write(
        sam_dir.join("projects/pricing.md"),
        format!(
            "# Pricing {MARKER}\n\n## Observations\n\n- [fact] The price {MARKER} is secret #stated (by:sam 2026-09-12) (unsourced - owner fiat, chat) (2026-09-12)\n"
        ),
    )
    .expect("sam note");

    {
        let lease = wait_for_lease(&t.root);
        let report = sync_all(&t.root, &lease, &SyncOptions::default()).expect("sync");
        assert!(report.ok(), "{report:#?}");
    }
    let sessions = vec![
        testkit::open(t.root.clone(), Some(testkit::AGENT.to_string()), false)
            .expect("agent session"),
        testkit::open(t.root.clone(), Some(testkit::PRINCIPAL.to_string()), false)
            .expect("person session"),
        testkit::open(t.root.clone(), None, false).expect("code session"),
    ];
    let root_before = entries(&root_dir);
    let sam_before = entries(&sam_dir);
    World {
        _dir: dir,
        sessions,
        root_dir,
        sam_dir,
        root_before,
        sam_before,
        internal_seen: BTreeSet::new(),
    }
}

thread_local! {
    static WORLD: RefCell<World> = RefCell::new(world());
}

fuzz_target!(|data: &[u8]| {
    let [tool, session, rest @ ..] = data else {
        return;
    };
    let Ok(args) = serde_json::from_slice::<Value>(rest) else {
        return;
    };
    let tool = TOOLS[usize::from(*tool) % TOOLS.len()];
    WORLD.with(|w| {
        let mut w = w.borrow_mut();
        let pick = usize::from(*session) % w.sessions.len();
        let answer = call_tool(&mut w.sessions[pick], tool, &args);
        match &answer {
            Ok(value) => {
                assert!(value.is_object(), "{tool} answered a non-object: {value}");
                let text = value.to_string();
                assert!(
                    !text.contains(MARKER),
                    "{tool} {args} served person/sam: {text}"
                );
                // fit_answer bounds the answer; allow slack for the parts it keeps.
                assert!(
                    text.len() <= exograph::mcp::support::ANSWER_MAX_BYTES + 16 * 1024,
                    "{tool} answer of {} bytes",
                    text.len()
                );
            }
            Err(error) => {
                let shown = format!("{error} {error:?} {}", error.to_json());
                assert!(
                    !shown.contains(MARKER),
                    "{tool} {args} error names person/sam: {shown}"
                );
                if let exograph::Error::Internal(message) = error {
                    assert!(!message.contains("panicked"), "{tool} {args}: {message}");
                }
                if error.code() == "internal" {
                    let kind: String = format!("{tool} {error:?}").chars().take(64).collect();
                    if w.internal_seen.insert(kind) {
                        eprintln!("NON-CONTRACT ANSWER {tool} {args}: {error:?}");
                    }
                }
            }
        }
        assert_eq!(
            entries(&w.sam_dir),
            w.sam_before,
            "person/sam changed after {tool} {args}"
        );
        assert_eq!(
            entries(&w.root_dir),
            w.root_before,
            "the root's top changed after {tool} {args}"
        );
    });
});
