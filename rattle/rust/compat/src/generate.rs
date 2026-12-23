//! Makes calls of the eight tools over the root `org`: arguments put together at random
//! from what the root holds, from what it does not, and from what no tool accepts. The
//! same seed gives the same calls. This is what is kept of the differential harness the
//! tools were first compared with (`exo_tools/NOTES.md`), which sent such calls to both
//! programs.

use exo_json::{Map, ObjectBuilder, Value};

const LEDGER: &str = "example.test/acme/ledger";
const WEB: &str = "example.test/acme/web";
const SERVICES: &str = "example.test/acme/services";
const UNFETCHED: &str = "example.test/acme/unfetched";

/// What an argument may be: values that name something the root holds, and values that do
/// not or that no tool takes. [`Dice::of`] takes the second kind one time in ten.
type Choice = (&'static [&'static str], &'static [&'static str]);

const LEDGER_HEAD: &str = "e36744bc59d6568198065664ecba391524eb0cc4";
const COMMITS: Choice = (
    &[
        LEDGER_HEAD,
        "2c30babd4764",
        "3bea39860b06f80c1c47f5379a34e3d262fe867e",
        "v0.1.0",
        "refs/tags/v0.2.0",
    ],
    &["0123456789abcdef", "nosuch"],
);
const REFS: Choice = (&["main", "dev"], &["nosuch"]);
const WHEN: Choice = (
    &[
        "2026-01-10",
        "2026-01-20",
        "2026-02-01T00:00:00Z",
        "2026-02-20",
        "main",
        "v0.1.0",
        "2c30babd4764",
    ],
    &["2020-01-01", "nosuch", "2026-13-40"],
);
const DAYS: Choice = (
    &[
        "2026-01-10",
        "2026-01-20",
        "2026-02-01T00:00:00Z",
        "2026-02-20",
        "2026-11-01",
    ],
    &["2020-01-01", "main", "2026-13-40"],
);
/// Repositories to choose among, where wildcards are taken.
const REPOS: Choice = (
    &[
        LEDGER,
        LEDGER,
        LEDGER,
        WEB,
        SERVICES,
        "example.test/acme/*",
        "*/*/web",
    ],
    &[UNFETCHED, "example.test/acme/nosuch"],
);
/// One repository.
const REPO: Choice = (
    &[LEDGER, LEDGER, LEDGER, WEB, SERVICES],
    &[UNFETCHED, "example.test/acme/nosuch", "example.test/acme/*"],
);
const LEDGER_PATHS: Choice = (
    &[
        "src/lib.rs",
        "src/entry.rs",
        "src/account/mod.rs",
        "src/quote.rs",
        "src/refund.rs",
        "src/server.rs",
        "tools/monthly_report.py",
        "docs/fees.md",
        "docs/latin1.txt",
        "docs/big-table.csv",
        "docs/readme-link.md",
        "assets/logo.bin",
        "Cargo.toml",
        "proto/ledger.proto",
        "CODEOWNERS",
    ],
    // The first two were moved.
    &[
        "src/account.rs",
        "tools/report.py",
        "src",
        "nosuch.rs",
        "../secret",
        "/src/lib.rs",
    ],
);
const WEB_PATHS: Choice = (
    &[
        "src/api.ts",
        "bin/serve.js",
        "src/BalanceView.tsx",
        "src/index.ts",
        "src/lib/money.ts",
        "src/render.js",
        "package.json",
        ".github/workflows/ci.yml",
    ],
    &["src/lib.rs", "src/lib"],
);
const SERVICES_PATHS: Choice = (
    &[
        "go/main.go",
        "java/src/main/java/acme/Statements.java",
        "c/checksum.c",
        "c/checksum.h",
        "cpp/pool.cpp",
        "csharp/Billing.cs",
        "ruby/lib/mailer.rb",
        "ruby/lib/template.rb",
        "proto/mailer.proto",
        "java/pom.xml",
        "go/go.mod",
    ],
    &["go", "main.go"],
);
const GLOBS: Choice = (
    &[
        "src",
        "src/*.rs",
        "**/*.rs",
        "docs/**",
        "tools",
        "*",
        "**/lib*",
        "projects/*",
        "decisions/**",
    ],
    &["nosuch/**", "/src"],
);
const SYMBOLS: Choice = (
    &[
        "Entry",
        "Entry.check",
        "Account.post",
        "Account",
        "total",
        "Quote.total",
        "refund",
        "MAX_CENTS",
        "Report.add",
        "month_of",
        "LedgerApi.balance",
        "show",
        "format",
        "render",
        "Client.Post",
        "Statements.one",
        "checksum",
        "step",
        "acme.Pool.put",
        "Printer",
        "Acme.Mailer.deliver",
        "router",
        "balance",
    ],
    &["nosuch", "Entry.nosuch"],
);
const WORDS: Choice = (
    &[
        "refund",
        "quote",
        "cents",
        "balance",
        "ledger",
        "half cent",
        "entry memo",
        "checksum",
        "marigold",
        "tamarind",
        "petrichor",
        "wolfram",
        "report",
        "retry",
        "caf\u{e9}",
        "Refund",
        "MAX_CENTS",
        "fn total",
        "deploys quarter",
        "pub fn",
        "\"",
        "a",
    ],
    &["nosuchword", " "],
);
const REGEXES: Choice = (
    &[
        "fn \\w+\\(",
        "^use ",
        "cents?\\b",
        "[A-Z]{3,}",
        "(refund|quote)",
        "\\d{4}-\\d{2}",
        ".*",
        "\u{e9}",
    ],
    &["(", "a{2,1}"],
);
const LANGS: Choice = (
    &["rust", "python", "typescript", "markdown", "go"],
    &["nosuch"],
);
const LINE_KINDS: Choice = (
    &[
        "function", "method", "struct", "class", "fact", "decision", "rule",
    ],
    &["idea", "nosuch"],
);
const SYMBOL_KINDS: Choice = (
    &["function", "method", "struct", "class", "const"],
    &["fact", "nosuch"],
);
const NOTES: Choice = (
    &[
        "projects/ledger.md",
        "Ledger",
        "decisions/rounding.md",
        "Rounding",
        "projects/payments-platform.md",
        "Payments Platform",
        "handbook.md",
        "Handbook",
        "journal.md",
        "Month end",
        "notes.md",
        "plan.md",
        "decisions/retry-policy.md",
        "projects/ledger-migration.md",
        "reviews/2026-12-review.md",
        "sources/meetings/ledger-design-2026-10-30.md",
        "Ledger design review 2026-10-30",
        "decisions/refund-window.md",
    ],
    &["sealed.md", "nosuch.md", "No Such Note"],
);
/// Every kind of vault: which of them a caller reads is the point.
const VAULTS: Choice = (
    &[
        "team/platform",
        "team/platform",
        "team/platform",
        "org",
        "person/alex",
        "person/priya",
        "agent/juno",
    ],
    &["team/finance", "agent/orphan", "person/nosuch"],
);
const LINE_IDS: Choice = (
    &[
        "3aab0d578b83",
        "34c4915b48dc",
        "d5d68ce13aa2",
        "4120ee2f33f5",
    ],
    &["000000000000", "xyz"],
);
const AUTHORS: &[(&str, &str)] = &[
    ("kind", "ai"),
    ("kind", "human"),
    ("kind", "unknown"),
    ("agent", "claude"),
    ("agent", "alex-assistant"),
    ("agent", "Cursor"),
    ("model", "example/*"),
    ("model", "anthropic/claude-fable-5-2"),
    ("person", "Ben Okoro"),
    ("person", "cleo@example.test"),
    ("principal", "alex"),
    ("id", "c67c1cea"),
    ("kind", "robot"),
];

/// Who the sessions act as; the calls of a tool are dealt out to them in turn.
const CALLERS: &[&[&str]] = &[
    &["--as", "agent:alex-assistant", "--for", "person:alex"],
    &["--as", "person:priya"],
    &["--as", "agent:juno"],
    &[],
];

type Make = fn(&mut Dice) -> Args;
const TOOLS: &[(&str, usize, Make)] = &[
    ("search", 200, search),
    ("read", 200, read),
    ("symbol", 160, symbol),
    ("map", 80, map),
    ("history", 200, history),
    ("links", 160, links),
    ("note_append", 80, note_append),
    ("status", 24, status),
];

/// The groups of calls and their names, without what they answer.
pub fn groups() -> Vec<(String, Value)> {
    let mut groups = Vec::new();
    for (seed, (tool, calls, make)) in TOOLS.iter().enumerate() {
        let mut dice = Dice(0x0347_0000 + seed as u64);
        let mut made: Vec<String> = Vec::new();
        let mut dealt = vec![Vec::new(); CALLERS.len()];
        while made.len() < *calls {
            let mut args = make(&mut dice);
            if dice.one_in(12) {
                spoil(&mut dice, &mut args);
            }
            let args = args.0.build();
            let text = exo_json::to_string(&args);
            if made.contains(&text) {
                continue;
            }
            let pages = if text.contains("\"limit\"") { 4 } else { 1 };
            let call = ObjectBuilder::new()
                .field("call", *tool)
                .field("args", args)
                .field_if(pages > 1, "pages", pages);
            dealt[made.len() % CALLERS.len()].push(call.build());
            made.push(text);
        }
        let run = ["sync", "--root", "r", "--no-fetch"]
            .map(Value::from)
            .to_vec();
        let mut steps = vec![
            ObjectBuilder::new().field("run", run).build(),
            ObjectBuilder::new().field("hold", true).build(),
        ];
        for (caller, calls) in CALLERS.iter().zip(dealt) {
            let args: Vec<Value> = ["--root", "r"]
                .iter()
                .chain(*caller)
                .map(|a| Value::from(*a))
                .collect();
            steps.push(
                ObjectBuilder::new()
                    .field("stdio", args)
                    .field("send", calls)
                    .build(),
            );
        }
        if *tool == "note_append" {
            steps.push(ObjectBuilder::new().field("files", "work/r/vaults").build());
        }
        let scenario = ObjectBuilder::new()
            .field("name", *tool)
            .field("root", "org")
            .field("steps", steps)
            .build();
        let about = format!(
            "Calls of {tool} made by `compat generate`, by an agent for a person, a person, an agent as itself and nobody."
        );
        let fixture = ObjectBuilder::new()
            .field("about", about)
            .field("scenarios", vec![scenario])
            .build();
        groups.push((format!("tools-{tool}"), fixture));
    }
    groups
}

/// SplitMix64: small, and the same everywhere.
struct Dice(u64);

impl Dice {
    fn roll(&mut self, sides: usize) -> usize {
        self.0 = self.0.wrapping_add(0x9e37_79b9_7f4a_7c15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xbf58_476d_1ce4_e5b9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94d0_49bb_1331_11eb);
        ((z ^ (z >> 31)) % sides as u64) as usize
    }

    fn one_in(&mut self, n: usize) -> bool {
        self.roll(n) == 0
    }

    fn of(&mut self, (usual, odd): Choice) -> String {
        let from = if !odd.is_empty() && self.one_in(10) {
            odd
        } else {
            usual
        };
        from[self.roll(from.len())].to_string()
    }

    /// A repository and a path, most often one that it has.
    fn file(&mut self) -> (String, String) {
        let repo = self.of(REPO);
        let paths = match &repo[..] {
            WEB => WEB_PATHS,
            SERVICES => SERVICES_PATHS,
            _ => LEDGER_PATHS,
        };
        (repo, self.of(paths))
    }

    /// One or two of `from`, each once.
    fn some(&mut self, from: Choice) -> Vec<Value> {
        let mut out = vec![Value::from(self.of(from))];
        let more = Value::from(self.of(from));
        if self.one_in(3) && more != out[0] {
            out.push(more);
        }
        out
    }

    fn lines(&mut self) -> Vec<Value> {
        let first = 1 + self.roll(20) as i64;
        vec![
            Value::from(first),
            Value::from(first + self.roll(12) as i64),
        ]
    }
}

struct Args(ObjectBuilder);

impl Args {
    fn new() -> Args {
        Args(ObjectBuilder::new())
    }

    fn with<V: Into<Value>>(self, key: &str, value: V) -> Args {
        Args(self.0.field(key, value))
    }

    /// With `key` once in `n` times.
    fn maybe<V: Into<Value>>(
        self,
        dice: &mut Dice,
        n: usize,
        key: &str,
        value: impl FnOnce(&mut Dice) -> V,
    ) -> Args {
        if dice.one_in(n) {
            self.with(key, value(dice))
        } else {
            self
        }
    }

    fn ending(self, dice: &mut Dice) -> Args {
        self.maybe(dice, 3, "verbosity", |_| "detailed")
    }

    fn paged(self, dice: &mut Dice) -> Args {
        self.maybe(dice, 3, "limit", |d| 1 + d.roll(7) as i64)
    }
}

/// Breaks arguments: a key nobody knows, a value of the wrong type or out of range.
fn spoil(dice: &mut Dice, args: &mut Args) {
    let (key, value) = match dice.roll(8) {
        0 => ("nosuch", Value::from(1)),
        1 => ("verbosity", Value::from("loud")),
        2 => ("limit", Value::from(0)),
        3 => ("limit", Value::from(2.5)),
        4 => ("repo", Value::from(7)),
        5 => ("path", Value::from("")),
        6 => ("cursor", Value::from("bm90IGEgY3Vyc29y")),
        _ => ("note", Value::Null),
    };
    let old = std::mem::replace(args, Args::new());
    *args = old.with(key, value);
}

fn author(dice: &mut Dice) -> Value {
    let (key, value) = AUTHORS[dice.roll(AUTHORS.len())];
    Value::Object(Map::from_entries(vec![(
        key.to_string(),
        Value::from(value),
    )]))
}

fn search(dice: &mut Dice) -> Args {
    let args = match dice.roll(4) {
        0 => Args::new()
            .with("query", dice.of(REGEXES))
            .with("mode", "regex"),
        1 => Args::new()
            .with("query", dice.of(WORDS))
            .with("mode", "literal"),
        _ => Args::new().with("query", dice.of(WORDS)),
    };
    args.maybe(dice, 2, "scope", |d| {
        d.some((&["code", "notes", "commits", "diffs"], &[]))
    })
    .maybe(dice, 3, "repo", |d| d.some(REPOS))
    .maybe(dice, 8, "case_sensitive", |_| true)
    .maybe(dice, 8, "vault", |d| {
        d.some((
            &["team/platform", "team/*", "org", "person/alex"],
            &["agent/orphan"],
        ))
    })
    .maybe(dice, 12, "ref", |d| d.of(REFS))
    .maybe(dice, 8, "path", |d| d.of(GLOBS))
    .maybe(dice, 12, "lang", |d| d.some(LANGS))
    .maybe(dice, 12, "kind", |d| d.some(LINE_KINDS))
    .maybe(dice, 9, "author", author)
    .maybe(dice, 12, "since", |d| d.of(DAYS))
    .maybe(dice, 12, "until", |d| d.of(DAYS))
    .maybe(dice, 14, "as_of", |d| d.of(WHEN))
    .maybe(dice, 7, "group_by", |d| {
        d.of((&["repo", "path", "lang", "kind", "author"], &[]))
    })
    .paged(dice)
    .ending(dice)
}

fn read(dice: &mut Dice) -> Args {
    let args = match dice.roll(8) {
        0..=2 => Args::new()
            .with("note", dice.of(NOTES))
            .maybe(dice, 6, "vault", |d| d.of(VAULTS)),
        3 => {
            let what: Choice = (
                &[
                    "/src/quote.rs#Quote.total",
                    "/src/entry.rs#L3-L9",
                    "/README.md",
                    "/src/lib.rs#MAX_CENTS",
                ],
                &["", "/src/nosuch.rs", "/src/lib.rs#nosuch"],
            );
            let commit: Choice = (
                &[LEDGER_HEAD, "2c30babd47645f7bf81fa48408782bb7a799ef1e"],
                &["0123456789abcdef0123456789abcdef01234567", "2c30babd4764"],
            );
            Args::new().with(
                "anchor",
                format!("code://{LEDGER}{}@{}", dice.of(what), dice.of(commit)),
            )
        }
        4 => Args::new()
            .with("repo", LEDGER)
            .with("commit", dice.of(COMMITS))
            .maybe(dice, 3, "path", |d| d.of(LEDGER_PATHS)),
        5 => {
            let file: &[&str] = [
                &["src/entry.rs", "Entry.check"],
                &["src/quote.rs", "Quote.total"],
                &["src/refund.rs", "refund"],
                &["src/account/mod.rs", "Account.post"],
                &["tools/monthly_report.py", "Report.add"],
                &["src/lib.rs", "nosuch"],
            ][dice.roll(6)];
            Args::new()
                .with("repo", LEDGER)
                .with("path", file[0])
                .with("symbol", file[1])
                .maybe(dice, 6, "ref", |d| d.of(REFS))
        }
        _ => {
            let (repo, path) = dice.file();
            let args = Args::new().with("repo", repo).with("path", path);
            if dice.one_in(6) {
                args.with("as_of", dice.of(WHEN))
            } else {
                args.maybe(dice, 8, "ref", |d| d.of(REFS))
            }
        }
    };
    args.maybe(dice, 5, "lines", Dice::lines)
        .maybe(dice, 6, "max_lines", |d| 1 + d.roll(9) as i64)
        .ending(dice)
}

fn symbol(dice: &mut Dice) -> Args {
    let op = dice.of((
        &[
            "definitions",
            "definitions",
            "references",
            "callers",
            "callees",
            "outline",
        ],
        &[],
    ));
    if op == "outline" {
        let (repo, path) = dice.file();
        let args = Args::new()
            .with("op", op)
            .with("repo", vec![Value::from(repo)])
            .with("path", path);
        return args
            .maybe(dice, 6, "ref", |d| d.of(REFS))
            .paged(dice)
            .ending(dice);
    }
    let walks = op.starts_with("call");
    let args = Args::new().with("op", op).with("name", dice.of(SYMBOLS));
    args.maybe(dice, 4, "repo", |d| d.some(REPOS))
        .maybe(dice, 9, "ref", |d| d.of(REFS))
        .maybe(dice, 8, "path", |d| d.of(GLOBS))
        .maybe(dice, 9, "kind", |d| d.some(SYMBOL_KINDS))
        .maybe(dice, if walks { 2 } else { 20 }, "depth", |d| {
            1 + d.roll(5) as i64
        })
        .paged(dice)
        .ending(dice)
}

fn map(dice: &mut Dice) -> Args {
    let node = match dice.roll(3) {
        0 => dice.of((
            &["", "example.test", "example.test/acme", UNFETCHED],
            &["/example.test/", "nosuch.test"],
        )),
        1 => dice.of(REPO),
        _ => {
            let under: Choice = (
                &[
                    "ledger/src",
                    "ledger/docs",
                    "ledger/tools",
                    "ledger/src/account",
                    "ledger/Cargo.toml",
                    "web/src",
                    "web/bin",
                    "web/src/lib",
                    "services/java/src",
                    "services/go",
                    "services/ruby/lib",
                ],
                &["ledger/nosuch", "web/src/"],
            );
            format!("example.test/acme/{}", dice.of(under))
        }
    };
    Args::new()
        .with("node", node)
        .maybe(dice, 6, "ref", |d| d.of(REFS))
        .maybe(dice, 3, "budget_tokens", |d| 200 + 150 * d.roll(12) as i64)
        .maybe(dice, 2, "verbosity", |_| "detailed")
}

fn history(dice: &mut Dice) -> Args {
    let op = dice.of((&["log", "log", "blame", "pickaxe", "activity"], &[]));
    let (repo, path) = dice.file();
    let one = vec![Value::from(repo)];
    let args = match &op[..] {
        "blame" => {
            Args::new()
                .with("repo", one)
                .with("path", path)
                .maybe(dice, 3, "lines", Dice::lines)
        }
        "pickaxe" => {
            let regex = dice.one_in(3);
            let args = Args::new()
                .with("repo", dice.some(REPOS))
                .with("query", dice.of(if regex { REGEXES } else { WORDS }));
            let args = if regex {
                args.with("mode", "regex")
            } else {
                args
            };
            args.maybe(dice, 4, "path", |d| d.of(LEDGER_PATHS))
        }
        "activity" => {
            let by = dice.of((&["repo", "path", "author", "month"], &["kind"]));
            Args::new()
                .with("repo", dice.some(REPOS))
                .with("group_by", by)
                .maybe(dice, 5, "path", |d| d.of(GLOBS))
        }
        _ => match dice.roll(3) {
            0 => Args::new().with("repo", dice.some(REPOS)),
            1 => Args::new()
                .with("repo", vec![Value::from(LEDGER)])
                .with("path", "src/quote.rs")
                .with("symbol", "Quote.total"),
            _ => Args::new().with("repo", one).with("path", path),
        },
    };
    let args = args.with("op", op);
    args.maybe(dice, 10, "ref", |d| d.of(REFS))
        .maybe(dice, 6, "since", |d| d.of(DAYS))
        .maybe(dice, 8, "until", |d| d.of(DAYS))
        .maybe(dice, 6, "first_parent", |d| d.one_in(2))
        .maybe(dice, 8, "author", author)
        .paged(dice)
        .ending(dice)
}

fn links(dice: &mut Dice) -> Args {
    let args = match dice.roll(5) {
        0 => Args::new().with("repo", dice.of(REPO)),
        1 => {
            let (repo, path) = dice.file();
            Args::new()
                .with("repo", repo)
                .with("path", path)
                .maybe(dice, 5, "symbol", |d| d.of(SYMBOLS))
        }
        2 => {
            let args = Args::new().with(
                "note",
                dice.of((&["projects/ledger.md", "Ledger"], &["nosuch.md"])),
            );
            args.with("line_id", dice.of(LINE_IDS))
        }
        _ => Args::new()
            .with("note", dice.of(NOTES))
            .maybe(dice, 6, "vault", |d| d.of(VAULTS)),
    };
    args.maybe(dice, 3, "direction", |d| {
        d.of((&["out", "in", "both"], &[]))
    })
    .maybe(dice, 3, "kind", |d| {
        d.some((
            &[
                "package", "schema", "route", "anchor", "relation", "evidence",
            ],
            &[],
        ))
    })
    .maybe(dice, 3, "depth", |d| 1 + d.roll(4) as i64)
    .maybe(dice, 6, "group_by", |d| {
        d.of((&["kind", "repo", "tier", "drift", "author"], &[]))
    })
    .paged(dice)
    .ending(dice)
}

fn note_append(dice: &mut Dice) -> Args {
    let mut lines = Vec::new();
    for _ in 0..1 + dice.roll(2) {
        lines.push(observation(dice));
    }
    let n = dice.roll(1000);
    let args = if dice.one_in(3) {
        // A note that is there; its checksum is right, wrong, or left out.
        let sums: Choice = (
            &["sha256:{hash of work/r/vaults/team/platform/projects/ledger.md}"],
            &["sha256:0000000000000000000000000000000000000000000000000000000000000000"],
        );
        let args = Args::new()
            .with("vault", "team/platform")
            .with("note", "projects/ledger.md");
        if dice.one_in(5) {
            args
        } else {
            args.with("expected_checksum", dice.of(sums))
        }
    } else {
        let place = dice.of((
            &["projects/n{n}.md", "a/b/n{n}.md"],
            &[
                "sources/n{n}.md",
                ".hidden/n{n}.md",
                "../n{n}.md",
                "-n{n}.md",
                "n{n}.txt",
            ],
        ));
        let args = Args::new().with("note", place.replace("{n}", &n.to_string()));
        let args = if dice.one_in(12) {
            args
        } else {
            args.with("title", format!("Note {n}"))
        };
        args.maybe(dice, 4, "vault", |d| d.of(VAULTS))
            .maybe(dice, 3, "type", |d| {
                d.of((&["project", "decision"], &["two words"]))
            })
    };
    let args = if dice.one_in(12) {
        args
    } else {
        args.with("observations", lines)
    };
    args.maybe(dice, 4, "relations", |d| {
        let kind = d.of((&["depends_on", "refines"], &["Bad Type"]));
        vec![
            ObjectBuilder::new()
                .field("type", kind)
                .field("target", d.of(NOTES))
                .build(),
        ]
    })
    .maybe(dice, 3, "model", |d| {
        d.of((
            &["example/model-1", "anthropic/claude-fable-5-2"],
            &["no-provider"],
        ))
    })
    .ending(dice)
}

fn observation(dice: &mut Dice) -> Value {
    let text: Choice = (
        &[
            "Refunds are entries",
            "The caf\u{e9} rate is flat \u{2615}",
            "Quotes round half a cent up",
            "Entries are never edited",
            "The limit is set in code://example.test/acme/ledger/src/lib.rs#MAX_CENTS@e36744bc59d6568198065664ecba391524eb0cc4",
        ],
        &[
            "Points nowhere [[Ledger#^000000000000]]",
            "Two\nlines",
            "Has a tag #stated",
            "Ends with a date (2026-11-30)",
            " ",
        ],
    );
    let category = dice.of((
        &["fact", "decision", "rule", "supersedes", "endorsed"],
        &["Not One"],
    ));
    let old = category == "supersedes" || category == "endorsed";
    let text = dice.of(text)
        + if old && !dice.one_in(8) {
            " [[Ledger#^3aab0d578b83]]"
        } else {
            ""
        };
    let args = Args::new().with("category", category).with("text", text);
    let args = args.with(
        "provenance",
        dice.of((&["stated", "stated", "inferred", "hunch"], &["guess"])),
    );
    let args = match dice.roll(6) {
        0 => args,
        1 | 2 => args.with("unsourced", "owner fiat, chat"),
        _ => {
            let title = dice.of((
                &[
                    "Ledger design review 2026-10-30",
                    "sources/docs/refund-policy.md",
                ],
                &["Ledger", "nosuch"],
            ));
            let at: Choice = (&["m2", "2026-10-30", "p.3"], &["line 4"]);
            args.with(
                "sources",
                vec![
                    Args::new()
                        .with("title", title)
                        .maybe(dice, 2, "at", |d| d.of(at))
                        .0
                        .build(),
                ],
            )
        }
    };
    let args = args.maybe(dice, 2, "date", |d| {
        d.of((
            &["2026-10-30", "2026-11-02"],
            &["2026-11", "2026", "2026-02-30"],
        ))
    });
    if dice.one_in(6) {
        let args = args.with(
            "effective_from",
            dice.of((&["2026-10-01", "2099-01-01"], &["soon"])),
        );
        return args
            .maybe(dice, 2, "effective_to", |d| {
                d.of((&["2099-02-15"], &["2026-01-01"]))
            })
            .0
            .build();
    }
    args.0.build()
}

fn status(dice: &mut Dice) -> Args {
    Args::new().maybe(dice, 2, "repo", |d| d.some(REPOS)).maybe(
        dice,
        2,
        "verbosity",
        |_| "detailed",
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    fn without_answers(value: &Value) -> Value {
        match value {
            Value::Array(items) => Value::Array(items.iter().map(without_answers).collect()),
            Value::Object(map) => Value::Object(exo_json::Map::from_entries(
                map.iter()
                    .filter(|(key, _)| !matches!(*key, "expect" | "differs"))
                    .map(|(key, value)| (key.to_string(), without_answers(value)))
                    .collect(),
            )),
            other => other.clone(),
        }
    }

    /// None of them was lost, shortened or changed by hand since.
    #[test]
    fn the_recorded_calls_are_the_ones_made_here() {
        for (group, made) in groups() {
            let recorded = exo_compat::load(&format!("{group}.json"));
            assert_eq!(
                exo_json::to_string(&without_answers(&recorded)),
                exo_json::to_string(&made),
                "{group}"
            );
        }
    }
}
