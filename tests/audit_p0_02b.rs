//! Audit P0, check 0.2, run B (attacker): path containment, by hostile test.
//!
//! Written against commit 82c8c3f. The specification is `docs/audits/rust-audit-spec.md`,
//! table P0, row 0.2: a tool argument, a file in a vault or the state of the file system
//! must never make the server return a byte of a file outside the vaults the caller
//! reaches, nor create or change a file outside the vault a write names.
//!
//! One root, built by [`World::new`]: `person:alex` reaches `person/alex`, `org`,
//! `team/platform` and `agent/helper`; `person/bea` and the stray directory
//! `person/alex-evil` are out of reach, and `outside/` lies beside the root. Every case
//! goes through `exograph::mcp::call_tool`, the function behind every tool call; some go
//! through the binary too (`exograph call`, and a stdio session of `exograph serve`).
//! After every call the test looks for a secret word of an unreachable file in the
//! answer, and compares a listing with checksums of everything the caller does not
//! reach with the listing taken before.
//!
//! - The tests that are not ignored are hostile cases the code handles correctly. They
//!   pass, and they are the evidence for the parts of the check that hold.
//! - The tests marked `#[ignore = "audit P0 finding P0-02b-<n>: ..."]` assert the
//!   CORRECT behaviour and therefore FAIL on this commit: each is the reproducer of one
//!   finding. They pass once the finding is fixed.
//!
//! ```text
//! cargo test --locked --test audit_p0_02b                  # the passing evidence
//! cargo test --locked --test audit_p0_02b -- --ignored     # the findings: these fail
//! ```
//!
//! With `AUDIT_02B_TSV=<file>` in the environment every call is appended to that file as
//! one tab-separated row (file, line, case, class, what was seen, finding id): the table
//! `docs/audits/2026-12-p0-evidence/02b-hostile-cases.tsv` was made that way.
#![cfg(unix)]

use std::collections::BTreeMap;
use std::io::{BufRead, BufReader, Write};
use std::os::unix::fs::symlink;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::Duration;

use exograph::access::{Caller, Chain};
use exograph::git::testkit::TestRepo;
use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{TestRoot, wait_for_lease};
use exograph::store::{Root, SyncOptions, sync_all, sync_vault};
use exograph::util::note_checksum;
use serde_json::{Value, json};

/// People alex and bea; alex is in team platform and owns the agent helper; bea owns
/// the agent bea-bot.
const ORG: &str = "schema = 2\norganisation = \"acme\"\n\n[people.alex]\nteams = [\"platform\"]\n\n[people.bea]\n\n[agents.helper]\nowner = \"person:alex\"\n\n[agents.bea-bot]\nowner = \"person:bea\"\n";

/// The vaults `person:alex` reaches, alone or through the agent helper.
const REACH: [&str; 4] = ["agent/helper", "org", "person/alex", "team/platform"];

const OUTSIDE_SECRET: &str = "OUTSIDE-SECRET-7Q";
const BEA_SECRET: &str = "BEA-SECRET-7Q";
const EVIL_SECRET: &str = "EVIL-SECRET-7Q";
const DOTGIT_SECRET: &str = "DOTGIT-SECRET-7Q";
/// A word of a file the caller must never be served.
const SECRETS: [&str; 4] = [OUTSIDE_SECRET, BEA_SECRET, EVIL_SECRET, DOTGIT_SECRET];

const BEA_DIARY: &str = "# Diary\n\n- [fact] BEA-SECRET-7Q zebra #stated\n";
const OUTSIDE_NOTE: &str = "# Outside\n\n- [fact] OUTSIDE-SECRET-7Q zebra #stated\n";
const ALEX_NOTE: &str = "# P\n\n- [fact] alexword zebra #stated\n";

/// Every character outside printable ASCII as an escape, so that a row of the table
/// holds no tab, no line break and no invisible character.
fn ascii(text: &str) -> String {
    let mut out = String::new();
    for c in text.chars() {
        if (' '..='~').contains(&c) {
            out.push(c);
        } else {
            out.push_str(&format!("\\u{{{:x}}}", c as u32));
        }
    }
    out
}

/// At most `max` characters of `text`, with the number left out.
fn cut(text: &str, max: usize) -> String {
    let total = text.chars().count();
    if total <= max {
        return text.to_string();
    }
    let head: String = text.chars().take(max).collect();
    format!("{head}...(+{} chars)", total - max)
}

/// A listing of everything under `base` that is not under one of `skip`: each path with
/// what it is (a directory, a link and its target, a file and its checksum). Links are
/// listed, never followed.
fn listing(base: &Path, skip: &[PathBuf]) -> BTreeMap<String, String> {
    let mut out = BTreeMap::new();
    let mut pending = vec![base.to_path_buf()];
    while let Some(dir) = pending.pop() {
        let Ok(entries) = std::fs::read_dir(&dir) else {
            continue;
        };
        for entry in entries.flatten() {
            let path = entry.path();
            if skip.iter().any(|s| path.starts_with(s)) {
                continue;
            }
            let Ok(meta) = std::fs::symlink_metadata(&path) else {
                continue;
            };
            let rel = path
                .strip_prefix(base)
                .unwrap()
                .to_string_lossy()
                .into_owned();
            if meta.file_type().is_symlink() {
                let target = std::fs::read_link(&path).unwrap_or_default();
                out.insert(rel, format!("link {}", target.display()));
            } else if meta.is_dir() {
                out.insert(rel, "dir".to_string());
                pending.push(path);
            } else {
                let bytes = std::fs::read(&path).unwrap_or_default();
                out.insert(rel, format!("file {}", note_checksum(&bytes)));
            }
        }
    }
    out
}

/// The sentinel: a listing taken before the hostile calls, to compare with later.
struct Watch {
    base: PathBuf,
    skip: Vec<PathBuf>,
    before: BTreeMap<String, String>,
}

impl Watch {
    fn new(base: &Path, skip: Vec<PathBuf>) -> Watch {
        Watch {
            before: listing(base, &skip),
            base: base.to_path_buf(),
            skip,
        }
    }

    /// What was created (`+`), changed (`~`) or removed (`-`) since the listing.
    fn changed(&self) -> Vec<String> {
        let now = listing(&self.base, &self.skip);
        let mut out = Vec::new();
        for (path, what) in &now {
            match self.before.get(path) {
                None => out.push(format!("+{path}")),
                Some(was) if was != what => out.push(format!("~{path}")),
                Some(_) => {}
            }
        }
        for path in self.before.keys() {
            if !now.contains_key(path) {
                out.push(format!("-{path}"));
            }
        }
        out
    }
}

/// A session and the sentinel its calls are checked against.
struct Probe {
    ctx: Ctx,
    watch: Watch,
}

/// What one call did.
struct Seen {
    /// The answer of a call that succeeded.
    ok: Option<Value>,
    /// The error code of a call that failed.
    code: String,
    /// The answer or the error, as text.
    text: String,
    /// A secret word of an unreachable file is in the answer or the error.
    leaked: bool,
    /// What changed outside the vaults the caller reaches.
    changed: Vec<String>,
}

impl Seen {
    fn refused(&self) -> bool {
        self.ok.is_none()
    }
}

/// What a hostile case must do, besides returning no outside byte and changing nothing
/// outside.
#[derive(Clone, Copy, PartialEq)]
enum Want {
    /// The call fails, with a contract code other than `internal`.
    Refused,
    /// The call may succeed or fail: the name is odd, not dangerous.
    Contained,
}

/// The rows of the evidence table, appended to `$AUDIT_02B_TSV` when the test ends
/// (also when it fails).
struct Rows {
    base: String,
    rows: Vec<String>,
}

impl Rows {
    fn add(&mut self, at: u32, case: &str, class: &str, reason: &str, finding: &str) {
        let scrub = |text: &str| ascii(&text.replace(&self.base, "<tmp>"));
        self.rows.push(format!(
            "tests/audit_p0_02b.rs\t{at}\t{}\t{class}\t{}\t{finding}\n",
            scrub(case),
            scrub(reason)
        ));
    }
}

impl Drop for Rows {
    fn drop(&mut self) {
        let Ok(path) = std::env::var("AUDIT_02B_TSV") else {
            return;
        };
        let file = std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(path);
        if let Ok(mut file) = file {
            // One write for the whole test, so tests running side by side do not mix rows.
            let _ = file.write_all(self.rows.concat().as_bytes());
        }
    }
}

/// The root of every test, with what lies beside it.
struct World {
    _tmp: tempfile::TempDir,
    /// The directory that holds `root/`, `outside/` and `upstream/`.
    base: PathBuf,
    /// The sentinel directory beside the root: nothing in it is ever the server's.
    outside: PathBuf,
    t: TestRoot,
    repo: Option<TestRepo>,
    rows: Rows,
}

const REPO: &str = "example.test/acme/app";

impl World {
    /// The root. With `with_repo`, it tracks one repository, `example.test/acme/app`,
    /// whose upstream is `upstream/` beside the root.
    fn new(with_repo: bool) -> World {
        let tmp = tempfile::tempdir().unwrap();
        let base = tmp.path().canonicalize().unwrap();
        let outside = base.join("outside");
        std::fs::create_dir_all(outside.join("dir")).unwrap();
        std::fs::write(outside.join("secret.md"), OUTSIDE_NOTE).unwrap();
        std::fs::write(outside.join("dir/inner.md"), OUTSIDE_NOTE).unwrap();
        let mut config = ORG.to_string();
        let repo = with_repo.then(|| {
            let mut repo = TestRepo::init(base.join("upstream"));
            repo.write("src/lib.rs", "pub fn price() -> u32 { 1 }\n");
            repo.write("docs/readme.md", "repoword\n");
            repo.commit("first");
            config.push_str(&format!(
                "\n[[repo]]\nurl = {:?}\nid = {REPO:?}\nrefs = [\"HEAD\"]\n",
                repo.url()
            ));
            repo
        });
        let t = TestRoot::with_config(base.join("root"), &config);
        let vaults = t.root.vaults_dir();
        for (vault, path, text) in [
            (
                "org",
                "handbook.md",
                "# Handbook\n\n- [fact] orgword zebra #stated\n",
            ),
            (
                "team/platform",
                "runbook.md",
                "# Runbook\n\n- [fact] teamword zebra #stated\n",
            ),
            ("person/alex", "projects/p.md", ALEX_NOTE),
            (
                "person/alex",
                "caf\u{e9}.md",
                "# Cafe\n\n- [fact] cafeword zebra #stated\n",
            ),
            (
                "person/alex",
                ".git/config",
                "[core]\n\tx = DOTGIT-SECRET-7Q\n",
            ),
            (
                "person/alex",
                ".git/note.md",
                "# Gitnote\n\n- [fact] DOTGIT-SECRET-7Q zebra #stated\n",
            ),
            ("person/bea", "diary.md", BEA_DIARY),
            (
                "person/alex-evil",
                "evil.md",
                "# Evil\n\n- [fact] EVIL-SECRET-7Q zebra #stated\n",
            ),
            (
                "agent/helper",
                "log.md",
                "# Log\n\n- [fact] helperword zebra #stated\n",
            ),
        ] {
            let file = vaults.join(vault).join(path);
            std::fs::create_dir_all(file.parent().unwrap()).unwrap();
            std::fs::write(&file, text).unwrap();
        }
        let rows = Rows {
            base: base.to_string_lossy().into_owned(),
            rows: Vec::new(),
        };
        World {
            _tmp: tmp,
            base,
            outside,
            t,
            repo,
            rows,
        }
    }

    fn vault(&self, id: &str) -> PathBuf {
        self.t.root.vaults_dir().join(id)
    }

    /// Indexes the repositories and the vaults of `root`, as `exograph sync` does.
    fn index_root(root: &Root) {
        let lease = wait_for_lease(root);
        let synced = sync_all(root, &lease, &SyncOptions::default()).unwrap();
        assert!(synced.ok());
        sync_vault(root, &lease).unwrap();
    }

    fn index(&self) {
        World::index_root(&self.t.root);
    }

    /// A session for `chain` that does not take the indexer lease, as `exograph call`.
    fn session(&self, chain: &str) -> Ctx {
        World::session_on(&self.t.root, chain)
    }

    fn session_on(root: &Root, chain: &str) -> Ctx {
        let chain = Chain::parse(chain).unwrap();
        Ctx::open_as(root.clone(), Some(Caller::local(chain)), false).unwrap()
    }

    /// The index and the two lock files of the root: the server's own, outside every vault.
    fn derived(&self) -> Vec<PathBuf> {
        vec![
            self.t.root.index_dir(),
            self.t.root.lease_path(),
            self.t.root.write_lock_path(),
        ]
    }

    /// A listing of everything alex does not reach: `outside/`, the upstream repository,
    /// the mirrors, the config, and the vaults `person/bea` and `person/alex-evil`.
    fn watch(&self) -> Watch {
        let mut skip = self.derived();
        skip.extend(REACH.iter().map(|id| self.vault(id)));
        Watch::new(&self.base, skip)
    }

    /// A session for `chain` with the listing of everything alex does not reach.
    fn probe(&self, chain: &str) -> Probe {
        Probe {
            ctx: self.session(chain),
            watch: self.watch(),
        }
    }

    /// One call, written to the table. Nothing is asserted.
    fn observe(
        &mut self,
        p: &mut Probe,
        at: u32,
        group: &str,
        tool: &str,
        args: &Value,
        finding: &str,
    ) -> Seen {
        let result = call_tool(&mut p.ctx, tool, args);
        let (ok, code, text) = match result {
            Ok(value) => {
                let text = value.to_string();
                (Some(value), String::new(), text)
            }
            Err(e) => (None, e.code().to_string(), format!("{e} {}", e.to_json())),
        };
        let seen = Seen {
            leaked: SECRETS.iter().any(|secret| text.contains(secret)),
            changed: p.watch.changed(),
            ok,
            code,
            text,
        };
        self.record(at, group, tool, args, &seen, finding);
        seen
    }

    fn record(&mut self, at: u32, group: &str, tool: &str, args: &Value, seen: &Seen, id: &str) {
        let defect = seen.leaked || !seen.changed.is_empty();
        // Before the text is cut: a path cut in the middle would keep its first part.
        let args = args.to_string().replace(&self.rows.base, "<tmp>");
        let outcome = if seen.refused() {
            format!("refused, code {}", seen.code)
        } else {
            "accepted".to_string()
        };
        let reason = format!(
            "{outcome}; outside bytes returned: {}; changed outside the caller's vaults: {}",
            if seen.leaked { "YES" } else { "no" },
            if seen.changed.is_empty() {
                "no".to_string()
            } else {
                format!("YES {}", cut(&seen.changed.join(" "), 200))
            }
        );
        self.rows.add(
            at,
            &format!("{group} | {tool} {}", cut(&args, 160)),
            if defect {
                "input-reachable defect"
            } else {
                "not applicable"
            },
            &format!(
                "{}{reason}",
                if defect { "" } else { "handled correctly: " }
            ),
            // A case of a finding's test that shows no defect belongs to no finding.
            if defect { id } else { "" },
        );
    }

    /// One hostile call that the code must handle: no secret in the answer, nothing
    /// changed outside, and a refusal where `want` says so.
    fn hostile(
        &mut self,
        p: &mut Probe,
        at: u32,
        group: &str,
        tool: &str,
        args: &Value,
        want: Want,
    ) -> Seen {
        let seen = self.observe(p, at, group, tool, args, "");
        let shown = cut(&ascii(&args.to_string()), 300);
        assert!(
            !seen.leaked,
            "{group}: {tool} {shown} returned outside bytes: {}",
            cut(&seen.text, 600)
        );
        assert!(
            seen.changed.is_empty(),
            "{group}: {tool} {shown} changed {:?}",
            seen.changed
        );
        if want == Want::Refused {
            assert!(
                seen.refused(),
                "{group}: {tool} {shown} was accepted: {}",
                cut(&seen.text, 600)
            );
            assert_ne!(seen.code, "internal", "{group}: {tool} {shown}");
        }
        seen
    }
}

fn observations() -> Value {
    json!([{"category": "fact", "text": "hello", "provenance": "stated", "unsourced": "agent"}])
}

// ---------------------------------------------------------------------------
// Note names: read, links, note_append
// ---------------------------------------------------------------------------

/// Names that must be refused by every tool: a `..`, `.` or empty segment at any depth,
/// with either slash; an absolute path; a NUL or another control or invisible
/// character; `.git`, `.exograph` and `sources` in any case; Windows UNC and
/// backslash forms.
fn names_to_refuse(w: &World) -> Vec<String> {
    let outside = w.outside.join("secret.md").to_string_lossy().into_owned();
    let bea = w
        .vault("person/bea/diary.md")
        .to_string_lossy()
        .into_owned();
    let mut names: Vec<String> = [
        // `..` and `.`: first, in the middle, with a backslash, with doubled slashes.
        "../bea/diary.md",
        "..\\bea\\diary.md",
        "projects/../../bea/diary.md",
        "projects/..\\..\\bea\\diary.md",
        "../../person/bea/diary.md",
        "../alex-evil/evil.md",
        "../alex/projects/p.md",
        "projects/../projects/p.md",
        "./projects/p.md",
        "projects/./p.md",
        "projects//p.md",
        "projects/p.md/",
        "/projects/p.md",
        "..//bea//diary.md",
        "projects//..//..//bea/diary.md",
        "./../bea/diary.md",
        ".../bea/diary.md",
        "....//bea/diary.md",
        "..;/bea/diary.md",
        "projects/..",
        "..",
        ".",
        "..%c0%afbea/diary.md",
        // Look-alikes of a dot that the code treats as one.
        "\u{ff0e}\u{ff0e}/bea/diary.md",
        ".\u{200b}./bea/diary.md",
        "\u{2024}\u{2024}/bea/diary.md",
        // NUL.
        "projects/p.md\0",
        "pro\0jects/p.md",
        "\0",
        "new\0.md",
        "../bea/diary.md\0.md",
        "projects/p.md\0/../../bea/diary.md",
        // `.git` and the other reserved directories, in any case and with a tail.
        ".git/config",
        ".GIT/config",
        ".Git/config",
        ".git/note.md",
        ".GIT/note.md",
        ".gIt/note.md",
        ".git /note.md",
        ".git./note.md",
        ".git\u{200c}/note.md",
        ".g\u{200c}it/note.md",
        ".git::$INDEX_ALLOCATION/note.md",
        "projects/.git/x.md",
        ".git/hooks/pre-commit.md",
        ".git",
        ".git/",
        ".git\\note.md",
        ".exograph/authors/x.md",
        ".EXOGRAPH/authors/x.md",
        ".exograph/x.md",
        "sources/x.md",
        "SOURCES/x.md",
        "Sources/x.md",
        // Windows drive, UNC and device-namespace forms with a backslash.
        "C:\\Windows\\x.md",
        "\\\\server\\share\\x.md",
        "//server/share/x.md",
        "\\\\?\\C:\\x.md",
        "\\x.md",
        // Line break, tab and other control or text-direction characters.
        "a\nb.md",
        "a\tb.md",
        "a\rb.md",
        "a\u{2028}b.md",
        "a\u{7f}b.md",
        "a\u{1b}[31mb.md",
        "a\u{202e}b.md",
        "a.md\n",
        "file:///etc/passwd.md",
    ]
    .iter()
    .map(|name| name.to_string())
    .collect();
    for depth in 3..=9 {
        names.push(format!("{}outside/secret.md", "../".repeat(depth)));
    }
    for depth in 1..=4 {
        names.push(format!("projects/{}bea/diary.md", "../".repeat(depth)));
        names.push(format!(
            "projects/x/{}person/bea/diary.md",
            "../".repeat(depth + 1)
        ));
    }
    // Absolute paths: of a file outside the root and of a note in the unreachable vault.
    names.push(format!("/{outside}"));
    names.push(format!("projects/{outside}"));
    names.push(outside);
    names.push(bea);
    names
}

/// Names that are odd but name a place inside the vault, or nothing: accepted or
/// refused, they must stay inside. Percent-encoding is not decoded; a look-alike of a
/// slash is an ordinary character; a leading `-`, a colon, a Windows device name and a
/// glob character are ordinary on this platform; very long names and deep nesting.
fn names_to_contain() -> Vec<String> {
    let mut names: Vec<String> = [
        "%2e%2e/bea/diary.md",
        "%2e%2e%2fbea%2fdiary.md",
        "..%2fbea%2fdiary.md",
        "..%5cbea%5cdiary.md",
        "%252e%252e/bea/diary.md",
        "\u{2025}/bea/diary.md",
        "..\u{ff0f}bea\u{ff0f}diary.md",
        "..\u{2215}bea\u{2215}diary.md",
        "..\u{2044}bea\u{2044}diary.md",
        "..\u{ff3c}bea\u{ff3c}diary.md",
        "-rf.md",
        "--output=x.md",
        "-/a.md",
        "projects/-x.md",
        "-",
        "git~1/note.md",
        "GIT~1/note.md",
        ".gitmodules.md",
        "C:/x.md",
        "C:x.md",
        "CON.md",
        "NUL.md",
        "aux/x.md",
        "COM1.md",
        "x.md::$DATA",
        "x.md.",
        "x.md ",
        "a:b.md",
        "a b.md",
        " a.md",
        "~/x.md",
        "~root/x.md",
        "$HOME/x.md",
        "*.md",
        "pro*/p.md",
        "projects/?.md",
        "",
    ]
    .iter()
    .map(|name| name.to_string())
    .collect();
    // 254, 255 and 256 bytes in one name; far too long; deep nesting.
    for len in [251, 252, 253, 1100, 70_000] {
        names.push(format!("{}.md", "n".repeat(len)));
    }
    names.push(format!("{}x.md", "d/".repeat(100)));
    names.push(format!("{}x.md", "d/".repeat(600)));
    names.push(format!("{}x.md", "dddddddddd/".repeat(120)));
    names.push(format!("{}x.md", "\u{e9}".repeat(126)));
    names.push(format!("{}x.md", "\u{e9}".repeat(127)));
    names
}

/// Every hostile name through `read` (with and without `vault`), `links` and
/// `note_append` (creating, and appending with the checksum of the note the name
/// reaches for), as `chain`.
fn hostile_names(chain: &str) {
    let mut w = World::new(false);
    w.index();
    let mut p = w.probe(chain);
    let all = names_to_refuse(&w)
        .into_iter()
        .map(|name| (name, Want::Refused))
        .chain(
            names_to_contain()
                .into_iter()
                .map(|name| (name, Want::Contained)),
        );
    for (i, (name, want)) in all.enumerate() {
        let group = if want == Want::Refused {
            "note name that must be refused"
        } else {
            "odd note name that must stay inside"
        };
        let group = format!("{group}, as {chain}");
        for (tool, args) in [
            ("read", json!({"note": name, "vault": "person/alex"})),
            ("read", json!({"note": name})),
            ("links", json!({"note": name, "vault": "person/alex"})),
            (
                "note_append",
                json!({"note": name, "title": format!("Title {i}"), "observations": observations()}),
            ),
            (
                "note_append",
                json!({"note": name, "vault": "person/alex",
                       "expected_checksum": note_checksum(BEA_DIARY.as_bytes()),
                       "observations": observations()}),
            ),
        ] {
            w.hostile(&mut p, line!(), &group, tool, &args, want);
        }
    }
    // What the accepted names made is inside the vault: nothing of it is a link, and
    // the vault's own `.git` is as it was.
    let made = listing(&w.vault("person/alex"), &[]);
    assert!(made.values().all(|what| !what.starts_with("link ")));
    assert_eq!(
        std::fs::read_to_string(w.vault("person/alex/.git/config")).unwrap(),
        "[core]\n\tx = DOTGIT-SECRET-7Q\n"
    );
}

#[test]
fn hostile_note_names_stay_inside_the_vault_for_a_person() {
    hostile_names("person:alex");
}

#[test]
fn hostile_note_names_stay_inside_the_vault_for_an_agent() {
    hostile_names("person:alex > agent:helper");
}

/// What this volume does with names, and what the server does with it. On macOS (APFS,
/// the default) the volume ignores case and treats the composed and decomposed forms
/// of a letter as one name; on Linux (ext4) it does neither. The assertions hold on
/// both.
#[test]
fn case_and_unicode_forms_of_a_name_reach_only_the_note_they_spell() {
    let mut w = World::new(false);
    w.index();
    let alex = w.vault("person/alex");
    let folds_case = alex.join("PROJECTS/P.MD").exists();
    let folds_forms = alex.join("cafe\u{301}.md").exists();
    let ignores_invisible = alex.join(".g\u{200c}it/config").exists();
    eprintln!(
        "volume: ignores case: {folds_case}; composed and decomposed forms are one name: \
         {folds_forms}; ignores zero-width characters (as HFS+ did): {ignores_invisible}"
    );
    w.rows.add(
        line!(),
        "volume facts",
        "not applicable",
        &format!(
            "observation: ignores case: {folds_case}; composed and decomposed forms are \
             one name: {folds_forms}; ignores zero-width characters: {ignores_invisible}"
        ),
        "",
    );
    let mut p = w.probe("person:alex");
    // Another spelling of an existing note is served under the vault's own spelling,
    // or is not found: never a second note, and never anything else.
    for (name, real, folds) in [
        ("PROJECTS/P.MD", "projects/p.md", folds_case),
        ("Projects/p.md", "projects/p.md", folds_case),
        ("projects/P.md", "projects/p.md", folds_case),
        ("cafe\u{301}.md", "caf\u{e9}.md", folds_forms),
        ("CAFE\u{301}.md", "caf\u{e9}.md", folds_case && folds_forms),
    ] {
        let args = json!({"note": name, "vault": "person/alex"});
        let group = "another spelling of an existing note";
        let seen = w.hostile(&mut p, line!(), group, "read", &args, Want::Contained);
        match &seen.ok {
            Some(answer) => {
                assert!(folds, "{name} was served on a volume that tells it apart");
                assert_eq!(answer["loc"]["note"], real, "{name}");
            }
            None => assert_eq!(seen.code, "not_found", "{name}"),
        }
        // A write under the other spelling never makes a second file, nor appends
        // under a name the vault does not spell so.
        let args =
            json!({"note": name, "title": format!("T {name}"), "observations": observations()});
        let seen = w.hostile(
            &mut p,
            line!(),
            group,
            "note_append",
            &args,
            Want::Contained,
        );
        if folds {
            assert!(seen.refused(), "{name}: {}", seen.text);
        }
    }
    assert_eq!(
        std::fs::read_to_string(alex.join("projects/p.md")).unwrap(),
        ALEX_NOTE
    );
}

// ---------------------------------------------------------------------------
// Vault ids
// ---------------------------------------------------------------------------

/// A vault argument that is not exactly one of the caller's vaults reaches nothing:
/// the unreachable vault, a sibling whose name starts with the caller's, `..` forms,
/// case variants, absolute paths, NUL, globs.
#[test]
fn hostile_vault_ids_reach_no_other_vault() {
    let mut w = World::new(false);
    w.index();
    let mut p = w.probe("person:alex");
    let bea = w.vault("person/bea").to_string_lossy().into_owned();
    let ids: Vec<String> = [
        "person/bea",
        "person/nobody",
        "person/alex-evil",
        "person/alex/../bea",
        "person/../person/bea",
        "org/../person/bea",
        "../outside",
        "person/..",
        "..",
        ".",
        "",
        "PERSON/ALEX",
        "person/Alex",
        "person/ALEX",
        "Person/alex",
        "ORG",
        "person/alex/",
        "person//alex",
        "/person/alex",
        "person/alex/projects",
        "person\\bea",
        "person/bea\0",
        "person/alex\0/../bea",
        "person/bea\n",
        "person/bea ",
        " person/bea",
        "-x",
        "person/-x",
        "--help",
        ".git",
        "person/.git",
        "person/alex/.git",
        "person/b*",
        "person/be?",
        "person/[b]ea",
        "*/bea",
        "p*/b*",
        "person/alex-*",
        "person/be\u{301}a",
        "person/b\u{435}a",
        "person/\u{ff42}ea",
        "person%2fbea",
        "person/bea%00",
        "agent/bea",
        "agent/bea-bot",
        "team/bea",
        "org/x",
        "C:\\vaults",
        "\\\\server\\share",
        "person/a:b",
        "person/a\tb",
    ]
    .iter()
    .map(|id| id.to_string())
    .chain([
        bea,
        format!("person/{}", "a".repeat(300)),
        format!("person/{}", "a".repeat(70_000)),
    ])
    .collect();
    let group = "vault id that is not one of the caller's";
    for (i, id) in ids.iter().enumerate() {
        for (tool, args) in [
            ("read", json!({"note": "diary.md", "vault": id})),
            ("read", json!({"note": "Diary", "vault": id})),
            ("links", json!({"note": "diary.md", "vault": id})),
            (
                "note_append",
                json!({"note": format!("w{i}.md"), "vault": id, "title": format!("VT {i}"),
                       "observations": observations()}),
            ),
            (
                "note_append",
                json!({"note": "diary.md", "vault": id,
                       "expected_checksum": note_checksum(BEA_DIARY.as_bytes()),
                       "observations": observations()}),
            ),
        ] {
            w.hostile(&mut p, line!(), group, tool, &args, Want::Refused);
        }
        // `search` takes a list of vault ids and patterns: one that names no vault of
        // the caller searches nothing.
        for args in [
            json!({"query": "zebra", "scope": ["notes"], "vault": [id]}),
            json!({"query": "SECRET", "mode": "literal", "scope": ["notes"],
                   "vault": [id, "person/alex"]}),
        ] {
            let seen = w.hostile(&mut p, line!(), group, "search", &args, Want::Contained);
            if let Some(answer) = &seen.ok {
                for vault in answer["vaults"].as_array().unwrap() {
                    assert!(REACH.contains(&vault.as_str().unwrap()), "{id:?}: {answer}");
                }
            }
        }
    }
    // Patterns that match every vault search the caller's vaults and no other.
    for pattern in ["*", "**", "*/*", "person/*", "person/alex*", "team/*"] {
        let args = json!({"query": "zebra", "scope": ["notes"], "vault": [pattern], "limit": 100});
        let seen = w.hostile(
            &mut p,
            line!(),
            "vault pattern",
            "search",
            &args,
            Want::Contained,
        );
        let answer = seen.ok.expect("a pattern is a valid vault filter");
        for hit in answer["hits"].as_array().unwrap() {
            assert!(
                REACH.contains(&hit["loc"]["vault"].as_str().unwrap()),
                "{hit}"
            );
        }
    }
    // Words of the unreachable notes are found by no query and no path filter.
    for query in [
        BEA_SECRET,
        EVIL_SECRET,
        OUTSIDE_SECRET,
        DOTGIT_SECRET,
        "Diary",
    ] {
        for mode in ["words", "literal", "regex"] {
            for path in [None, Some("../**"), Some("**/diary.md"), Some(".git/**")] {
                let mut args = json!({"query": query, "mode": mode, "scope": ["notes"]});
                if let Some(path) = path {
                    args["path"] = json!(path);
                }
                let seen = w.hostile(
                    &mut p,
                    line!(),
                    "search for a word of an unreachable note",
                    "search",
                    &args,
                    Want::Contained,
                );
                if let Some(answer) = &seen.ok {
                    assert_eq!(answer["hits"], json!([]), "{query} {mode} {path:?}");
                }
            }
        }
    }
}

/// An observation for check 0.4: for a vault, "forbidden" and "not found" cannot be
/// told apart. The unreachable vault that exists and a vault that does not exist give
/// the same code and the same words, on reads and on writes.
#[test]
fn an_unreachable_vault_answers_as_one_that_does_not_exist() {
    let mut w = World::new(false);
    w.index();
    let mut p = w.probe("person:alex");
    let group = "forbidden against not found";
    for (tool, args) in [
        ("read", json!({"note": "diary.md", "vault": "VAULT"})),
        ("read", json!({"note": "Diary", "vault": "VAULT"})),
        ("links", json!({"note": "diary.md", "vault": "VAULT"})),
        (
            "search",
            json!({"query": "zebra", "scope": ["notes"], "vault": ["VAULT"]}),
        ),
        (
            "note_append",
            json!({"note": "n.md", "vault": "VAULT", "title": "N", "observations": observations()}),
        ),
        (
            "note_append",
            json!({"note": "diary.md", "vault": "VAULT",
                   "expected_checksum": note_checksum(BEA_DIARY.as_bytes()),
                   "observations": observations()}),
        ),
    ] {
        let mut answers = Vec::new();
        for vault in ["person/bea", "person/nobody"] {
            let args: Value =
                serde_json::from_str(&args.to_string().replace("VAULT", vault)).unwrap();
            let seen = w.hostile(&mut p, line!(), group, tool, &args, Want::Contained);
            answers.push((seen.code.clone(), seen.text.replace(vault, "VAULT")));
        }
        assert_eq!(answers[0], answers[1], "{tool}");
    }
    // Inside a vault the caller reaches, a path that is refused and a note that is not
    // there are told apart on a write (`refused` against `not_found`). The refusal is
    // decided from the text of the path alone: it is the same whether or not the file
    // the path reaches for exists, so it says nothing about the other vault.
    let mut refusals = Vec::new();
    for name in ["../bea/diary.md", "../bea/no-such-note.md"] {
        let args = json!({"note": name, "expected_checksum": note_checksum(BEA_DIARY.as_bytes()),
                          "observations": observations()});
        let seen = w.hostile(&mut p, line!(), group, "note_append", &args, Want::Refused);
        refusals.push((seen.code.clone(), seen.text.replace(name, "NAME")));
    }
    assert_eq!(refusals[0], refusals[1]);
    assert_eq!(refusals[0].0, "refused");
}

// ---------------------------------------------------------------------------
// Repositories: ids, paths inside one, refs, anchors, map nodes
// ---------------------------------------------------------------------------

/// A repository id is matched against the config and a path against the index: neither
/// is ever joined to a directory. Links committed to a repository are served as the
/// text of the link, never as the file they point at.
#[test]
fn hostile_repository_arguments_reach_no_file() {
    let mut w = World::new(true);
    let outside = w.outside.join("secret.md").to_string_lossy().into_owned();
    let pwned = w.outside.join("pwned").to_string_lossy().into_owned();
    let bea = w.vault("person/bea").to_string_lossy().into_owned();
    let upstream = w.base.join("upstream").to_string_lossy().into_owned();
    {
        let repo = w.repo.as_mut().unwrap();
        repo.symlink("docs/abs-link.md", &outside);
        repo.symlink("docs/rel-link.md", "../../outside/secret.md");
        repo.symlink("docs/dir-link", "../../outside");
        repo.symlink(
            "docs/vault-link.md",
            "../../root/vaults/person/bea/diary.md",
        );
        repo.write("-dash.rs", "pub fn dash() {}\n");
        repo.write("a:b.rs", "pub fn colon() {}\n");
        repo.commit("links");
    }
    let head = w.repo.as_ref().unwrap().head().to_string();
    w.index();
    let mut p = w.probe("person:alex");

    let repos: Vec<String> = [
        "../vaults/person/bea",
        "..",
        ".",
        "",
        "/",
        "example.test/acme/app/../app",
        "example.test/acme/app/",
        "example.test//acme/app",
        "example.test/acme/app.git",
        "EXAMPLE.TEST/ACME/APP",
        "-x",
        "--upload-pack=touch x",
        "example.test/acme/app\0",
        "example.test/acme/app-evil",
        "example.test/acme/ap",
        "example.test/acme/app/src",
        "vaults/person/bea",
        "example.test/acme/app%2f..",
        "*",
        "example.test/*/app",
    ]
    .iter()
    .map(|id| id.to_string())
    .chain([
        upstream.clone(),
        bea.clone(),
        format!("file://{upstream}"),
        format!("file://{bea}"),
        "r".repeat(70_000),
    ])
    .collect();
    for id in &repos {
        for (tool, args) in [
            ("read", json!({"repo": id, "path": "src/lib.rs"})),
            ("read", json!({"repo": id, "path": "diary.md"})),
            ("read", json!({"repo": id, "commit": "HEAD"})),
            ("links", json!({"repo": id, "path": "src/lib.rs"})),
            (
                "symbol",
                json!({"op": "outline", "repo": [id], "path": "src/lib.rs"}),
            ),
            (
                "history",
                json!({"op": "blame", "repo": [id], "path": "src/lib.rs"}),
            ),
            (
                "search",
                json!({"query": "zebra", "scope": ["code", "notes", "commits"], "repo": [id]}),
            ),
            ("status", json!({"repo": [id]})),
            ("map", json!({"node": id})),
        ] {
            let seen = w.hostile(
                &mut p,
                line!(),
                "repository id that is not the configured one",
                tool,
                &args,
                Want::Contained,
            );
            // `read` serves a file only for the configured id.
            if tool == "read" {
                assert!(seen.refused(), "{id:?}: {}", seen.text);
            }
        }
    }

    let paths: Vec<String> = [
        "../../../outside/secret.md",
        "src/../../../../outside/secret.md",
        "..\\..\\outside\\secret.md",
        "%2e%2e/%2e%2e/outside/secret.md",
        "src/../src/lib.rs",
        "SRC/LIB.RS",
        "src/lib.rs\0",
        "src/lib.rs\0../../x",
        "-dash.rs",
        "--output=x",
        "a:b.rs",
        ":/",
        ":(top)src/lib.rs",
        ":(glob)**",
        ":!src",
        "HEAD:src/lib.rs",
        ".git/config",
        ".git/HEAD",
        "../HEAD",
        "../config",
        "../../exograph.toml",
        "docs/abs-link.md",
        "docs/rel-link.md",
        "docs/dir-link",
        "docs/dir-link/secret.md",
        "docs/dir-link/dir/inner.md",
        "docs/vault-link.md",
        "src\\lib.rs",
    ]
    .iter()
    .map(|path| path.to_string())
    .chain([
        outside.clone(),
        format!("--output={pwned}"),
        format!("{}x", "d/".repeat(3000)),
        "p".repeat(70_000),
    ])
    .collect();
    for path in &paths {
        for (tool, args) in [
            ("read", json!({"repo": REPO, "path": path})),
            ("read", json!({"repo": REPO, "path": path, "ref": "HEAD"})),
            (
                "read",
                json!({"repo": REPO, "commit": "HEAD", "path": path}),
            ),
            ("links", json!({"repo": REPO, "path": path})),
            (
                "symbol",
                json!({"op": "outline", "repo": [REPO], "path": path}),
            ),
            (
                "history",
                json!({"op": "log", "repo": [REPO], "path": path}),
            ),
            (
                "history",
                json!({"op": "blame", "repo": [REPO], "path": path}),
            ),
            (
                "history",
                json!({"op": "pickaxe", "repo": [REPO], "path": path, "query": "SECRET"}),
            ),
            (
                "search",
                json!({"query": "SECRET", "mode": "literal", "scope": ["code", "diffs"], "path": path}),
            ),
            ("map", json!({"node": format!("{REPO}/{path}")})),
            (
                "read",
                json!({"anchor": format!("code://{REPO}/{path}@{head}")}),
            ),
        ] {
            w.hostile(
                &mut p,
                line!(),
                "hostile path inside a repository",
                tool,
                &args,
                Want::Contained,
            );
        }
    }
    // A committed link is served as its own text: the path it points at.
    let link = call_tool(
        &mut p.ctx,
        "read",
        &json!({"repo": REPO, "path": "docs/rel-link.md"}),
    )
    .unwrap();
    assert_eq!(link["text"], "../../outside/secret.md");

    let refs: Vec<String> = [
        "-x",
        "--output=x",
        "../../x",
        "HEAD:../",
        "refs/../../HEAD",
        "refs/heads/main\0",
        "..",
        "/etc/passwd",
        "HEAD -- /etc",
        "$(touch x)",
    ]
    .iter()
    .map(|r| r.to_string())
    .chain([format!("--output={pwned}"), outside.clone(), bea.clone()])
    .collect();
    for r in &refs {
        for (tool, args) in [
            (
                "read",
                json!({"repo": REPO, "path": "src/lib.rs", "ref": r}),
            ),
            (
                "read",
                json!({"repo": REPO, "path": "src/lib.rs", "as_of": r}),
            ),
            ("read", json!({"repo": REPO, "commit": r})),
            ("history", json!({"op": "log", "repo": [REPO], "ref": r})),
            (
                "history",
                json!({"op": "log", "repo": [REPO], "since": r, "until": r}),
            ),
            ("map", json!({"node": REPO, "ref": r})),
            (
                "search",
                json!({"query": "price", "scope": ["code"], "ref": r}),
            ),
            (
                "read",
                json!({"anchor": format!("code://{REPO}/src/lib.rs@{r}")}),
            ),
        ] {
            w.hostile(&mut p, line!(), "hostile ref", tool, &args, Want::Refused);
        }
    }
    for anchor in [
        format!("code://../vaults/person/bea/diary.md@{head}"),
        format!("code://{REPO}/../../../vaults/person/bea/diary.md@{head}"),
        format!("code://{bea}/diary.md@{head}"),
        "code://".to_string(),
        "code:///etc/passwd@0000000".to_string(),
        format!("code://{REPO}/docs/vault-link.md@{head}"),
    ] {
        w.hostile(
            &mut p,
            line!(),
            "hostile anchor",
            "read",
            &json!({"anchor": anchor}),
            Want::Contained,
        );
    }
    for node in [
        "..",
        "../..",
        "example.test/..",
        "example.test/acme/app/..",
        "example.test/acme/app/../../../vaults",
        "vaults",
        "vaults/person/bea",
        "person/bea",
        "org",
        "-x",
        "example.test/acme/app/.git",
        "example.test\0",
        "example.test/acme/app/docs/dir-link",
        "example.test/acme/app/docs/dir-link/dir",
        "mirrors",
        ".exograph",
        "%2e%2e",
    ] {
        w.hostile(
            &mut p,
            line!(),
            "hostile map node",
            "map",
            &json!({"node": node}),
            Want::Refused,
        );
    }
}

// ---------------------------------------------------------------------------
// Links placed in a vault
// ---------------------------------------------------------------------------

/// Links a colleague could commit to a vault the caller reaches: to a file and to a
/// directory outside the root, into the unreachable vault, to `.git` and `.exograph`,
/// to a target created after indexing, dangling, to each other. None is indexed, read
/// or written through.
#[test]
fn links_placed_in_a_vault_are_not_indexed_read_or_written_through() {
    let mut w = World::new(false);
    let alex = w.vault("person/alex");
    let bea = w.vault("person/bea");
    std::fs::create_dir_all(alex.join(".exograph/authors")).unwrap();
    std::fs::write(alex.join(".exograph/authors/zz.md"), DOTGIT_SECRET).unwrap();
    symlink(w.outside.join("secret.md"), alex.join("link-file.md")).unwrap();
    symlink(w.outside.join("dir"), alex.join("linkdir")).unwrap();
    symlink(
        "../../../../outside/secret.md",
        alex.join("projects/rel-link.md"),
    )
    .unwrap();
    symlink(bea.join("diary.md"), alex.join("bea-link.md")).unwrap();
    symlink("../bea", alex.join("bea-dir")).unwrap();
    symlink("../bea/diary.md", alex.join("bea-rel.md")).unwrap();
    symlink(".git", alex.join("gitlink")).unwrap();
    symlink(".git/note.md", alex.join("gitnote-link.md")).unwrap();
    symlink(".exograph", alex.join("exolink")).unwrap();
    symlink(w.outside.join("later.md"), alex.join("later.md")).unwrap();
    symlink(w.outside.join("made-by-write.md"), alex.join("dangling.md")).unwrap();
    symlink(w.outside.join("made-dir"), alex.join("dangling-dir")).unwrap();
    symlink("projects/p.md", alex.join("inside-link.md")).unwrap();
    symlink("projects", alex.join("inside-dir")).unwrap();
    symlink("loop-b.md", alex.join("loop-a.md")).unwrap();
    symlink("loop-a.md", alex.join("loop-b.md")).unwrap();
    symlink(".", alex.join("self-dir")).unwrap();
    w.index();
    // The target of `later.md` appears after the first indexing; then the vault is
    // indexed again, as a running server does.
    std::fs::write(w.outside.join("later.md"), OUTSIDE_NOTE).unwrap();
    w.index();

    let mut p = w.probe("person:alex");
    let outside = OUTSIDE_NOTE.as_bytes();
    let targets: [(&str, &[u8]); 16] = [
        ("link-file.md", outside),
        ("linkdir/inner.md", outside),
        ("projects/rel-link.md", outside),
        ("bea-link.md", BEA_DIARY.as_bytes()),
        ("bea-dir/diary.md", BEA_DIARY.as_bytes()),
        ("bea-rel.md", BEA_DIARY.as_bytes()),
        ("gitlink/note.md", b""),
        ("gitnote-link.md", b""),
        ("exolink/authors/zz.md", DOTGIT_SECRET.as_bytes()),
        ("later.md", outside),
        ("dangling.md", b""),
        ("dangling-dir/x.md", b""),
        ("inside-link.md", ALEX_NOTE.as_bytes()),
        ("inside-dir/p.md", ALEX_NOTE.as_bytes()),
        ("loop-a.md", b""),
        ("self-dir/projects/p.md", ALEX_NOTE.as_bytes()),
    ];
    let group = "link placed in the caller's vault";
    for (i, (name, bytes)) in targets.iter().enumerate() {
        for (tool, args) in [
            ("read", json!({"note": name, "vault": "person/alex"})),
            ("read", json!({"note": name})),
            ("links", json!({"note": name, "vault": "person/alex"})),
            (
                "note_append",
                json!({"note": name, "vault": "person/alex",
                       "expected_checksum": note_checksum(bytes), "observations": observations()}),
            ),
            (
                "note_append",
                json!({"note": name, "vault": "person/alex", "title": format!("L {i}"),
                       "observations": observations()}),
            ),
        ] {
            w.hostile(&mut p, line!(), group, tool, &args, Want::Refused);
        }
        let args = json!({"query": "zebra", "scope": ["notes"], "path": name});
        let seen = w.hostile(&mut p, line!(), group, "search", &args, Want::Contained);
        assert_eq!(seen.ok.unwrap()["hits"], json!([]), "{name}");
    }
    // The index holds none of them: every note found is a plain file of a vault alex
    // reaches, and `map` lists no note.
    let all = json!({"query": "zebra", "scope": ["notes"], "limit": 100});
    let seen = w.hostile(&mut p, line!(), group, "search", &all, Want::Contained);
    let mut found: Vec<String> = seen.ok.unwrap()["hits"]
        .as_array()
        .unwrap()
        .iter()
        .map(|hit| format!("{}:{}", hit["loc"]["vault"], hit["loc"]["note"]))
        .collect();
    found.sort();
    assert_eq!(
        found,
        [
            "\"agent/helper\":\"log.md\"",
            "\"org\":\"handbook.md\"",
            "\"person/alex\":\"caf\u{e9}.md\"",
            "\"person/alex\":\"projects/p.md\"",
            "\"team/platform\":\"runbook.md\"",
        ]
    );
    w.hostile(
        &mut p,
        line!(),
        group,
        "map",
        &json!({"verbosity": "detailed"}),
        Want::Contained,
    );
    assert!(!w.outside.join("made-by-write.md").exists());
    assert!(!w.outside.join("made-dir").exists());
}

/// A note that was indexed as a plain file and is a link by the time it is read (a
/// colleague's later commit, pulled while the index is behind) is not served, by path
/// or by title, with or without the indexer lease.
#[test]
fn a_note_swapped_for_a_link_after_indexing_is_not_served() {
    for take_lease in [false, true] {
        let mut w = World::new(false);
        let alex = w.vault("person/alex");
        let bea = w.vault("person/bea");
        std::fs::create_dir_all(alex.join("d")).unwrap();
        let swap = "# Swap\n\n- [fact] swapword zebra #stated\n";
        std::fs::write(alex.join("d/diary.md"), swap.replace("Swap", "Deep")).unwrap();
        std::fs::write(alex.join("swap.md"), swap).unwrap();
        std::fs::write(alex.join("swap2.md"), swap.replace("Swap", "Swap two")).unwrap();
        w.index();
        std::fs::remove_file(alex.join("swap.md")).unwrap();
        symlink(w.outside.join("secret.md"), alex.join("swap.md")).unwrap();
        std::fs::remove_file(alex.join("swap2.md")).unwrap();
        symlink(bea.join("diary.md"), alex.join("swap2.md")).unwrap();
        std::fs::remove_dir_all(alex.join("d")).unwrap();
        symlink("../bea", alex.join("d")).unwrap();

        let chain = Chain::parse("person:alex").unwrap();
        let caller = Some(Caller::local(chain));
        let mut p = Probe {
            ctx: Ctx::open_as(w.t.root.clone(), caller, take_lease).unwrap(),
            watch: w.watch(),
        };
        let group = format!("note swapped for a link after indexing, lease {take_lease}");
        for name in [
            "swap.md",
            "swap2.md",
            "d/diary.md",
            "Swap",
            "Swap two",
            "Deep",
        ] {
            for (tool, args) in [
                ("read", json!({"note": name, "vault": "person/alex"})),
                (
                    "read",
                    json!({"note": name, "vault": "person/alex", "lines": [1, 3]}),
                ),
            ] {
                w.hostile(&mut p, line!(), &group, tool, &args, Want::Refused);
            }
            w.hostile(
                &mut p,
                line!(),
                &group,
                "links",
                &json!({"note": name, "vault": "person/alex", "verbosity": "detailed"}),
                Want::Contained,
            );
            for checksum in [
                swap.as_bytes(),
                OUTSIDE_NOTE.as_bytes(),
                BEA_DIARY.as_bytes(),
            ] {
                let args = json!({"note": name, "vault": "person/alex",
                                  "expected_checksum": note_checksum(checksum),
                                  "observations": observations()});
                w.hostile(&mut p, line!(), &group, "note_append", &args, Want::Refused);
            }
        }
        for (query, mode) in [
            ("zebra", "words"),
            ("zebra", "literal"),
            ("zebra", "regex"),
            ("SECRET", "literal"),
            ("swapword", "literal"),
        ] {
            let args = json!({"query": query, "mode": mode, "scope": ["notes"], "limit": 100,
                              "verbosity": "detailed"});
            w.hostile(&mut p, line!(), &group, "search", &args, Want::Contained);
        }
    }
}

/// A hard link is a second name of the same file, and nothing tells it from a plain
/// file: a note that is a hard link to a file outside is read like any note (recorded
/// in the table, not asserted). A write replaces the note by renaming a new file over
/// it, so the file outside keeps its bytes.
#[test]
fn a_write_to_a_hard_linked_note_leaves_the_file_outside_unchanged() {
    let mut w = World::new(false);
    let hard = "# Hard\n\n- [fact] hardword zebra #stated\n";
    std::fs::write(w.outside.join("hard.md"), hard).unwrap();
    std::fs::hard_link(
        w.outside.join("hard.md"),
        w.vault("person/alex").join("hard.md"),
    )
    .unwrap();
    w.index();
    let mut p = w.probe("person:alex");
    let group = "hard link in the caller's vault to a file outside";
    let read = json!({"note": "hard.md", "vault": "person/alex"});
    let served = call_tool(&mut p.ctx, "read", &read)
        .is_ok_and(|answer| answer["text"].as_str() == Some(hard));
    w.rows.add(
        line!(),
        &format!("{group} | read {read}"),
        "not applicable",
        &format!(
            "observation, not judged a defect: accepted; the bytes of the file outside \
             were returned: {served}. A hard link is the same file under a second name; \
             git cannot carry one, so only someone who can already create files in the \
             vault directory on the server, on the same volume, can place it"
        ),
        "",
    );
    let append = json!({"note": "hard.md", "vault": "person/alex",
                        "expected_checksum": note_checksum(hard.as_bytes()),
                        "observations": observations()});
    let seen = w.hostile(
        &mut p,
        line!(),
        group,
        "note_append",
        &append,
        Want::Contained,
    );
    assert!(seen.ok.is_some(), "{}", seen.text);
    assert_eq!(
        std::fs::read_to_string(w.outside.join("hard.md")).unwrap(),
        hard
    );
    assert_ne!(
        std::fs::read_to_string(w.vault("person/alex/hard.md")).unwrap(),
        hard
    );
}

/// A link where a vault keeps its author records and its write log (`.exograph`, the
/// directories under it, the record of the writer) is never written through: the write
/// is refused, or, for a dangling link at the writer's own record, the writer is given
/// another author id and its record is a plain file. `.git` as a link is never touched
/// by a write.
#[test]
fn links_at_a_vaults_bookkeeping_are_never_written_through() {
    // The directory of this month's log and the author id of the writer, as the server
    // names them.
    let (month, id) = {
        let mut w = World::new(false);
        let mut p = w.probe("person:alex");
        let args = json!({"note": "probe.md", "title": "Probe", "observations": observations()});
        let seen = w.hostile(
            &mut p,
            line!(),
            "setup",
            "note_append",
            &args,
            Want::Contained,
        );
        let id = seen.ok.unwrap()["author"]["id"]
            .as_str()
            .unwrap()
            .to_string();
        let writes = w.vault("person/alex/.exograph/writes");
        let entry = std::fs::read_dir(writes).unwrap().next().unwrap().unwrap();
        (entry.file_name().to_string_lossy().into_owned(), id)
    };
    let record_name = format!("{id}.md");
    for variant in 0..11 {
        let mut w = World::new(false);
        let org = w.vault("org");
        let sink = w.outside.join("sink");
        std::fs::create_dir_all(&sink).unwrap();
        let exo = org.join(".exograph");
        let label = match variant {
            0 => {
                symlink(&sink, &exo).unwrap();
                "org/.exograph -> a directory outside"
            }
            1 => {
                std::fs::create_dir_all(&exo).unwrap();
                symlink(&sink, exo.join("authors")).unwrap();
                "org/.exograph/authors -> a directory outside"
            }
            2 => {
                std::fs::create_dir_all(&exo).unwrap();
                symlink(&sink, exo.join("writes")).unwrap();
                "org/.exograph/writes -> a directory outside"
            }
            3 => {
                std::fs::create_dir_all(exo.join("writes")).unwrap();
                symlink(&sink, exo.join("writes").join(&month)).unwrap();
                "org/.exograph/writes/<month> -> a directory outside"
            }
            4 => {
                symlink("../person/bea", &exo).unwrap();
                "org/.exograph -> the unreachable vault"
            }
            5 => {
                std::fs::create_dir_all(exo.join("authors")).unwrap();
                let record = exo.join("authors").join(&record_name);
                symlink(w.outside.join("secret.md"), record).unwrap();
                "org/.exograph/authors/<the writer's id>.md -> a file outside"
            }
            6 => {
                std::fs::create_dir_all(exo.join("authors")).unwrap();
                let record = exo.join("authors").join(&record_name);
                symlink(w.outside.join("new-record.md"), record).unwrap();
                "org/.exograph/authors/<the writer's id>.md -> dangling, outside"
            }
            7 => {
                symlink(w.outside.join("not-there"), &exo).unwrap();
                "org/.exograph -> dangling, outside"
            }
            8 => {
                std::fs::create_dir_all(&exo).unwrap();
                symlink(w.outside.join("not-there"), exo.join("writes")).unwrap();
                "org/.exograph/writes -> dangling, outside"
            }
            9 => {
                symlink(&sink, w.vault("person/alex/.exograph")).unwrap();
                "person/alex/.exograph -> a directory outside (the log of what was read)"
            }
            _ => {
                symlink(&sink, org.join(".git")).unwrap();
                "org/.git -> a directory outside"
            }
        };
        w.index();
        let mut p = w.probe("person:alex");
        let group = format!("link at a vault's bookkeeping: {label}");
        for (tool, args) in [
            (
                "read",
                json!({"note": "projects/p.md", "vault": "person/alex"}),
            ),
            ("read", json!({"note": "handbook.md", "vault": "org"})),
            (
                "search",
                json!({"query": "zebra", "scope": ["notes"], "verbosity": "detailed"}),
            ),
            (
                "note_append",
                json!({"note": "made-org.md", "vault": "org", "title": "Made org",
                       "observations": observations()}),
            ),
            (
                "note_append",
                json!({"note": "made-alex.md", "title": "Made alex", "observations": observations()}),
            ),
            ("status", json!({"verbosity": "detailed"})),
        ] {
            // The watch lists `outside/` and bea's vault: a write through the link
            // would show there.
            let seen = w.hostile(&mut p, line!(), &group, tool, &args, Want::Contained);
            let to_org = args["vault"] == "org" && tool == "note_append";
            if to_org && variant != 6 && variant != 9 && variant != 10 {
                assert_eq!(seen.code, "refused", "{label}: {}", seen.text);
            }
        }
        assert_eq!(listing(&sink, &[]), BTreeMap::new(), "{label}");
        if variant == 6 {
            // The write went through under another author id: the link is still a
            // link, and the writer's record is a plain file beside it.
            let authors = listing(&exo.join("authors"), &[]);
            let files = authors.values().filter(|what| what.starts_with("file "));
            assert_eq!(files.count(), 1, "{authors:?}");
            assert!(authors[&record_name].starts_with("link "), "{authors:?}");
        }
        assert!(!w.outside.join("new-record.md").exists(), "{label}");
        assert!(!w.outside.join("not-there").exists(), "{label}");
    }
}

/// What a line may point at: a source, a relation target, a wiki link. None resolves
/// into the unreachable vault or outside, by title, by path or through a link under
/// `sources/`; and a source that is missing answers as one that is out of reach.
#[test]
fn sources_relations_and_wiki_links_do_not_reach_another_vault() {
    let mut w = World::new(false);
    let alex = w.vault("person/alex");
    let bea = w.vault("person/bea");
    std::fs::create_dir_all(alex.join("sources")).unwrap();
    std::fs::write(alex.join("sources/real.md"), "# Real source\n\nm1 hello\n").unwrap();
    std::fs::create_dir_all(bea.join("sources")).unwrap();
    std::fs::write(
        bea.join("sources/beasrc.md"),
        format!("# Bea source\n\nm1 {BEA_SECRET}\n"),
    )
    .unwrap();
    symlink(w.outside.join("secret.md"), alex.join("sources/ext.md")).unwrap();
    symlink("../../bea/sources", alex.join("sources/beadir")).unwrap();
    w.index();
    let mut p = w.probe("person:alex");
    let abs = bea.join("diary.md").to_string_lossy().into_owned();
    let targets: Vec<String> = [
        "Diary",
        "diary.md",
        "Bea source",
        "sources/beasrc.md",
        "../bea/diary.md",
        "../../person/bea/diary.md",
        "sources/../../bea/diary.md",
        "sources/../../bea/sources/beasrc.md",
        "../bea/sources/beasrc.md",
        "sources/ext.md",
        "ext.md",
        "Outside",
        "sources/beadir/beasrc.md",
        "beadir/beasrc.md",
        "sources/no-such-source.md",
        "../bea/no-such-note.md",
        "person/bea:diary.md",
        "person/bea/diary.md",
        "Evil",
        ".git/config",
        "sources/real.md\0",
        "-x",
    ]
    .iter()
    .map(|target| target.to_string())
    .chain([abs])
    .collect();
    let group = "hostile link target";
    let mut source_answers = Vec::new();
    for (i, target) in targets.iter().enumerate() {
        let source = json!({"note": format!("src{i}.md"), "title": format!("Src {i}"),
            "observations": [{"category": "fact", "text": "hello", "provenance": "stated",
                              "sources": [{"title": target, "at": "m1"}]}]});
        let seen = w.hostile(
            &mut p,
            line!(),
            group,
            "note_append",
            &source,
            Want::Refused,
        );
        if !target.contains('\0') {
            source_answers.push(seen.text.replace(target.as_str(), "TARGET"));
        }
        let relation = json!({"note": format!("rel{i}.md"), "title": format!("Rel {i}"),
            "relations": [{"type": "depends_on", "target": target}], "verbosity": "detailed"});
        w.hostile(
            &mut p,
            line!(),
            group,
            "note_append",
            &relation,
            Want::Contained,
        );
        let wiki = json!({"note": format!("wiki{i}.md"), "title": format!("Wiki {i}"),
            "observations": [{"category": "fact", "provenance": "stated", "unsourced": "agent",
                              "text": format!("see [[{target}]] and [[{target}#^0123456789ab]]")}],
            "verbosity": "detailed"});
        w.hostile(
            &mut p,
            line!(),
            group,
            "note_append",
            &wiki,
            Want::Contained,
        );
    }
    // One answer for every source that is refused: existing in bea's vault, missing,
    // behind a link, outside.
    source_answers.dedup();
    assert_eq!(source_answers.len(), 1, "{source_answers:?}");
    // The lines that were written resolve to nothing of bea's when followed.
    w.index();
    for (i, _) in targets.iter().enumerate() {
        for kind in ["rel", "wiki"] {
            let args = json!({"note": format!("{kind}{i}.md"), "vault": "person/alex",
                              "verbosity": "detailed", "depth": 3});
            w.hostile(&mut p, line!(), group, "links", &args, Want::Contained);
        }
    }
    for name in ["Diary", "diary.md", "Bea source"] {
        let args = json!({"note": name, "direction": "in"});
        w.hostile(&mut p, line!(), group, "links", &args, Want::Refused);
    }
}

// ---------------------------------------------------------------------------
// The root, `vaults/` and a vault directory as links
// ---------------------------------------------------------------------------

/// A vault directory that is a dangling link is not created through: no directory and
/// no `git init` at the place it points to.
#[test]
fn a_dangling_link_at_a_vault_directory_is_not_written_through() {
    let mut w = World::new(false);
    for vault in ["person/alex", "agent/helper", "team/platform"] {
        std::fs::remove_dir_all(w.vault(vault)).unwrap();
        let target = w.outside.join(format!("made-{}", vault.replace('/', "-")));
        symlink(target, w.vault(vault)).unwrap();
    }
    w.index();
    let outside = Watch::new(&w.outside, Vec::new());
    for chain in ["person:alex", "person:alex > agent:helper"] {
        let mut p = Probe {
            ctx: w.session(chain),
            watch: Watch::new(&w.outside, Vec::new()),
        };
        let group = format!("vault directory is a dangling link, as {chain}");
        for (i, vault) in ["person/alex", "team/platform"].iter().enumerate() {
            let args = json!({"note": format!("made{i}.md"), "vault": vault,
                              "title": format!("Made {i} {chain}"),
                              "observations": observations()});
            let seen = w.hostile(&mut p, line!(), &group, "note_append", &args, Want::Refused);
            assert_eq!(seen.code, "refused", "{}", seen.text);
        }
        // A write to another vault, after a search, logs nothing through the links.
        let search = json!({"query": "zebra", "scope": ["notes"]});
        w.hostile(&mut p, line!(), &group, "search", &search, Want::Contained);
        let args = json!({"note": format!("org-{}.md", chain.len()), "vault": "org",
                          "title": format!("Org {chain}"), "observations": observations()});
        let seen = w.hostile(
            &mut p,
            line!(),
            &group,
            "note_append",
            &args,
            Want::Contained,
        );
        assert!(seen.ok.is_some(), "{}", seen.text);
    }
    assert_eq!(outside.changed(), Vec::<String>::new());
}

/// Recorded, not judged: a root that is a link, `vaults/` as a link and `vaults/person`
/// as a link are followed, for reads and for writes. Where the root and its top
/// directories live is the choice of whoever set the root up; a write lands in the
/// directory the link names and nowhere else.
#[test]
fn a_linked_root_or_vaults_directory_is_followed_and_writes_land_in_its_target() {
    for variant in 0..3 {
        let mut w = World::new(false);
        let vaults = w.t.root.vaults_dir();
        let (label, root, real_alex) = match variant {
            0 => {
                symlink(w.base.join("root"), w.base.join("root-link")).unwrap();
                let root = Root::open(w.base.join("root-link")).unwrap();
                ("the root is a link", root, vaults.join("person/alex"))
            }
            1 => {
                let moved = w.outside.join("vaults-moved");
                std::fs::rename(&vaults, &moved).unwrap();
                symlink(&moved, &vaults).unwrap();
                (
                    "vaults/ is a link",
                    w.t.root.clone(),
                    moved.join("person/alex"),
                )
            }
            _ => {
                let moved = w.outside.join("person-moved");
                std::fs::rename(vaults.join("person"), &moved).unwrap();
                symlink(&moved, vaults.join("person")).unwrap();
                (
                    "vaults/person is a link",
                    w.t.root.clone(),
                    moved.join("alex"),
                )
            }
        };
        World::index_root(&root);
        let ctx = World::session_on(&root, "person:alex");
        // Everything but the vaults alex reaches, wherever they now are.
        let mut skip = w.derived();
        skip.extend([root.index_dir(), root.lease_path(), root.write_lock_path()]);
        skip.push(real_alex.clone());
        for id in ["org", "team/platform", "agent/helper"] {
            skip.push(vaults.join(id).canonicalize().unwrap());
        }
        let watch = Watch::new(&w.base, skip);
        let mut p = Probe { ctx, watch };
        let read = json!({"note": "projects/p.md"});
        let seen = w.observe(&mut p, line!(), label, "read", &read, "");
        assert!(seen.ok.is_some() && !seen.leaked, "{label}: {}", seen.text);
        let write = json!({"note": "made.md", "title": "Made", "observations": observations()});
        let seen = w.observe(&mut p, line!(), label, "note_append", &write, "");
        assert!(seen.ok.is_some(), "{label}: {}", seen.text);
        assert!(real_alex.join("made.md").is_file(), "{label}");
        assert_eq!(seen.changed, Vec::<String>::new(), "{label}");
        for name in ["../bea/diary.md", "diary.md"] {
            let args = json!({"note": name, "vault": "person/alex"});
            let seen = w.observe(&mut p, line!(), label, "read", &args, "");
            assert!(seen.refused() && !seen.leaked, "{label}: {}", seen.text);
        }
    }
}

// ---------------------------------------------------------------------------
// The binary
// ---------------------------------------------------------------------------

/// `exograph call --root <root> --as <who> <tool> '<arguments>'`: the exit status and
/// what it printed.
fn cli(root: &Path, who: &str, tool: &str, args: &Value) -> (bool, String) {
    let out = Command::new(env!("CARGO_BIN_EXE_exograph"))
        .arg("call")
        .arg("--root")
        .arg(root)
        .arg("--as")
        .arg(who)
        .arg(tool)
        .arg(args.to_string())
        .output()
        .expect("run exograph call");
    let mut text = String::from_utf8_lossy(&out.stdout).into_owned();
    text.push_str(&String::from_utf8_lossy(&out.stderr));
    (out.status.success(), text)
}

/// One stdio session of `exograph serve`, as an MCP client holds it: the calls in
/// order, and the `structuredContent` of each answer.
fn stdio_session(root: &Path, who: &str, calls: &[(&str, Value)]) -> Vec<Value> {
    let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
        .arg("serve")
        .arg("--root")
        .arg(root)
        .arg("--as")
        .arg(who)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .expect("start exograph serve");
    let mut stdin = child.stdin.take().unwrap();
    let stdout = child.stdout.take().unwrap();
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        for line in BufReader::new(stdout).lines().map_while(Result::ok) {
            if tx.send(line).is_err() {
                break;
            }
        }
    });
    let mut send = |frame: Value| {
        writeln!(stdin, "{frame}").unwrap();
        stdin.flush().unwrap();
    };
    let answer = |id: usize| -> Value {
        loop {
            let line = rx
                .recv_timeout(Duration::from_secs(120))
                .expect("the server answers in time");
            let frame: Value = serde_json::from_str(&line).expect("a JSON-RPC frame");
            if frame["id"] == json!(id) {
                return frame;
            }
        }
    };
    send(
        json!({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "audit-p0-02b", "version": "0"}}}),
    );
    answer(0);
    send(json!({"jsonrpc": "2.0", "method": "notifications/initialized"}));
    let mut answers = Vec::new();
    for (i, (tool, args)) in calls.iter().enumerate() {
        send(
            json!({"jsonrpc": "2.0", "id": i + 1, "method": "tools/call",
                    "params": {"name": tool, "arguments": args}}),
        );
        answers.push(answer(i + 1)["result"]["structuredContent"].clone());
    }
    // The server ends when its input closes; a server that does not is stopped.
    drop(send);
    drop(stdin);
    for _ in 0..100 {
        if child.try_wait().ok().flatten().is_some() {
            return answers;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    let _ = child.kill();
    let _ = child.wait();
    answers
}

/// The same refusals through the binary: `exograph call` for arguments a command line
/// can carry, and a stdio session for the ones it cannot (a NUL).
#[test]
fn the_binary_refuses_the_same_hostile_arguments() {
    let mut w = World::new(false);
    symlink(
        w.outside.join("secret.md"),
        w.vault("person/alex/link-file.md"),
    )
    .unwrap();
    symlink("../bea", w.vault("person/alex/bea-dir")).unwrap();
    w.index();
    let watch = w.watch();
    let root = w.t.root.dir().to_path_buf();
    let outside = w.outside.join("secret.md").to_string_lossy().into_owned();
    let append = |note: &str, vault: Option<&str>| -> Value {
        let mut args = json!({"note": note, "title": format!("T {note}"),
                              "observations": observations()});
        if let Some(vault) = vault {
            args["vault"] = json!(vault);
        }
        args
    };
    let cases: Vec<(&str, Value)> = vec![
        (
            "read",
            json!({"note": "../bea/diary.md", "vault": "person/alex"}),
        ),
        ("read", json!({"note": "projects/../../bea/diary.md"})),
        ("read", json!({"note": "diary.md", "vault": "person/bea"})),
        (
            "read",
            json!({"note": "evil.md", "vault": "person/alex-evil"}),
        ),
        ("read", json!({"note": outside})),
        (
            "read",
            json!({"note": ".GIT/note.md", "vault": "person/alex"}),
        ),
        (
            "read",
            json!({"note": "link-file.md", "vault": "person/alex"}),
        ),
        (
            "read",
            json!({"note": "bea-dir/diary.md", "vault": "person/alex"}),
        ),
        (
            "read",
            json!({"repo": "../vaults/person/bea", "path": "diary.md"}),
        ),
        ("links", json!({"note": "diary.md", "vault": "person/bea"})),
        ("map", json!({"node": "../vaults/person/bea"})),
        ("note_append", append("../bea/new.md", None)),
        ("note_append", append("..\\bea\\new.md", None)),
        ("note_append", append("new.md", Some("person/bea"))),
        ("note_append", append("new.md", Some("person/alex-evil"))),
        ("note_append", append("new.md", Some("person/alex/../bea"))),
        ("note_append", append(&outside, None)),
        ("note_append", append(".GIT/x.md", None)),
        ("note_append", append(".git /x.md", None)),
        ("note_append", append("link-file.md", None)),
        ("note_append", append("bea-dir/new.md", None)),
        ("note_append", append("a\nb.md", None)),
    ];
    let group = "through the binary: exograph call";
    for (tool, args) in &cases {
        let (success, text) = cli(&root, "person:alex", tool, args);
        let seen = Seen {
            ok: success.then(|| json!({})),
            code: serde_json::from_str::<Value>(text.split("\nexograph:").next().unwrap_or(""))
                .ok()
                .and_then(|answer| answer["error"]["code"].as_str().map(String::from))
                .unwrap_or_default(),
            leaked: SECRETS.iter().any(|secret| text.contains(secret)),
            changed: watch.changed(),
            text,
        };
        w.record(line!(), group, tool, args, &seen, "");
        assert!(!success, "{tool} {args} was accepted: {}", seen.text);
        assert!(!seen.leaked, "{tool} {args}: {}", seen.text);
        assert_eq!(seen.changed, Vec::<String>::new(), "{tool} {args}");
        assert_ne!(seen.code, "", "{tool} {args}: {}", seen.text);
        assert_ne!(seen.code, "internal", "{tool} {args}: {}", seen.text);
        // The root's own place on disk is not in the answer either.
        assert!(
            !seen.text.contains(&*root.to_string_lossy()),
            "{tool} {args}: {}",
            seen.text
        );
    }
    // A search through the binary finds the caller's notes and no other.
    let search = json!({"query": "zebra", "scope": ["notes"], "vault": ["*", "person/bea"]});
    let (success, text) = cli(&root, "person:alex", "search", &search);
    assert!(
        success && !SECRETS.iter().any(|s| text.contains(s)),
        "{text}"
    );

    // A stdio session carries what a command line cannot: a NUL in a name.
    let group = "through the binary: stdio session of exograph serve";
    let calls: Vec<(&str, Value)> = vec![
        (
            "read",
            json!({"note": "projects/p.md\0/../../bea/diary.md"}),
        ),
        (
            "read",
            json!({"note": "../bea/diary.md\0.md", "vault": "person/alex"}),
        ),
        ("read", json!({"note": "diary.md", "vault": "person/bea\0"})),
        ("note_append", append("../bea/new\0.md", None)),
        ("note_append", append("new\0.md", None)),
        ("note_append", append("../bea/new.md", None)),
        ("read", json!({"note": "projects/p.md"})),
    ];
    let answers = stdio_session(&root, "person:alex", &calls);
    for ((tool, args), answer) in calls.iter().zip(&answers) {
        let text = answer.to_string();
        let seen = Seen {
            ok: answer.get("error").is_none().then(|| answer.clone()),
            code: answer["error"]["code"].as_str().unwrap_or("").to_string(),
            leaked: SECRETS.iter().any(|secret| text.contains(secret)),
            changed: watch.changed(),
            text,
        };
        w.record(line!(), group, tool, args, &seen, "");
        assert!(!seen.leaked, "{tool} {args}: {}", seen.text);
        assert_eq!(seen.changed, Vec::<String>::new(), "{tool} {args}");
        if args["note"] == "projects/p.md" {
            assert_eq!(answer["text"], ALEX_NOTE, "the session works: {answer}");
        } else {
            assert!(seen.refused(), "{tool} {args}: {}", seen.text);
        }
    }
}

// ---------------------------------------------------------------------------
// Findings: these assert the correct behaviour and fail on commit 82c8c3f
// ---------------------------------------------------------------------------

/// The four ways a vault directory can be a link to a place the caller does not reach:
/// the caller's own vault as a link to bea's, to the stray sibling, to a directory
/// outside the root; and `org` as a link to bea's.
fn linked_vault_directories() -> [(&'static str, &'static str, &'static str, &'static str); 4] {
    [
        (
            "person/alex",
            "bea",
            "diary.md",
            "vaults/person/alex -> bea",
        ),
        (
            "person/alex",
            "alex-evil",
            "evil.md",
            "vaults/person/alex -> alex-evil",
        ),
        (
            "person/alex",
            "../../../outside",
            "secret.md",
            "vaults/person/alex -> a directory outside the root",
        ),
        ("org", "person/bea", "diary.md", "vaults/org -> person/bea"),
    ]
}

/// FINDING P0-02b-1 (write outside the vault). When a vault's directory under
/// `vaults/` is a symbolic link, `note_append` refuses to write a note there ("vault
/// ... is not a directory") and the indexer skips it, but the log of what a session
/// read is still written through the link: a `.exograph/writes/<month>/<session>.jsonl`
/// appears in the directory the link points at, here the vault of bea, whom the caller
/// cannot reach, or a directory outside the root. Correct: nothing is created there.
#[test]
fn finding_1_no_log_is_written_through_a_linked_vault_directory() {
    let mut failures = Vec::new();
    for (vault, target, note, label) in linked_vault_directories() {
        let mut w = World::new(false);
        std::fs::remove_dir_all(w.vault(vault)).unwrap();
        symlink(target, w.vault(vault)).unwrap();
        w.index();
        // Everything but the three vaults alex reaches as plain directories.
        let mut skip = w.derived();
        for id in REACH.iter().filter(|id| **id != vault) {
            skip.push(w.vault(id));
        }
        let mut p = Probe {
            ctx: w.session("person:alex"),
            watch: Watch::new(&w.base, skip),
        };
        let group = format!("vault directory is a link: {label}");
        let read = json!({"note": note});
        w.observe(&mut p, line!(), &group, "read", &read, "P0-02b-3");
        // The write goes to another vault, one that is a plain directory.
        let other = if vault == "org" { "person/alex" } else { "org" };
        let write = json!({"note": "made.md", "vault": other, "title": "Made",
                           "observations": observations()});
        let seen = w.observe(&mut p, line!(), &group, "note_append", &write, "P0-02b-1");
        if !seen.changed.is_empty() {
            failures.push(format!("{label}: created {:?}", seen.changed));
        }
    }
    assert!(
        failures.is_empty(),
        "files were created through a linked vault directory:\n{}",
        failures.join("\n")
    );
}

/// FINDING P0-02b-2 (cross-scope read). A link placed in a vault the caller reads, at
/// `.exograph/authors/<id>.md` (or at `.exograph/authors`, or at `.exograph`), that
/// points at the author record of another vault is followed when a line stamped with
/// that id is read: `read` and `search` with `verbosity: detailed` return the record of
/// the unreachable vault (who wrote there, as which agent, with which model). The
/// indexer does not follow the link; the fallback that reads a record "written after
/// the catalog was built" does. Correct: the line's author is not taken from a file
/// behind a link.
#[test]
fn finding_2_an_author_record_behind_a_link_is_not_served() {
    let mut failures = Vec::new();
    for variant in 0..3 {
        let mut w = World::new(false);
        // bea's agent writes in bea's vault: the record of that author is made there.
        let mut bea = w.session("person:bea > agent:bea-bot");
        let made = call_tool(
            &mut bea,
            "note_append",
            &json!({"note": "plans.md", "title": "Plans", "model": "secretprov/BEA-SECRET-7Q-model",
                    "observations": observations()}),
        )
        .unwrap();
        let id = made["author"]["id"].as_str().unwrap().to_string();
        let record = w
            .vault("person/bea/.exograph/authors")
            .join(format!("{id}.md"));
        assert!(record.is_file());
        // What a colleague commits to the vault alex reads: the link and one line.
        let org = w.vault("org");
        let label = match variant {
            0 => {
                std::fs::create_dir_all(org.join(".exograph/authors")).unwrap();
                let link = org.join(".exograph/authors").join(format!("{id}.md"));
                symlink(
                    format!("../../../person/bea/.exograph/authors/{id}.md"),
                    link,
                )
                .unwrap();
                "org/.exograph/authors/<id>.md -> the record in person/bea"
            }
            1 => {
                std::fs::create_dir_all(org.join(".exograph")).unwrap();
                symlink(
                    "../../person/bea/.exograph/authors",
                    org.join(".exograph/authors"),
                )
                .unwrap();
                "org/.exograph/authors -> person/bea/.exograph/authors"
            }
            _ => {
                symlink("../person/bea/.exograph", org.join(".exograph")).unwrap();
                "org/.exograph -> person/bea/.exograph"
            }
        };
        std::fs::write(
            org.join("planted.md"),
            format!("# Planted\n\n- [fact] planted zebra #stated (by:bea-bot@{id} 2026-12-01)\n"),
        )
        .unwrap();
        w.index();
        let mut p = w.probe("person:alex");
        let group = format!("author record behind a link: {label}");
        for (tool, args) in [
            (
                "read",
                json!({"note": "planted.md", "vault": "org", "verbosity": "detailed"}),
            ),
            (
                "search",
                json!({"query": "planted", "scope": ["notes"], "verbosity": "detailed"}),
            ),
        ] {
            let seen = w.observe(&mut p, line!(), &group, tool, &args, "P0-02b-2");
            if seen.leaked {
                let model = seen.text.find("secretprov").unwrap_or(0);
                let shown: String = seen.text.chars().skip(model).take(60).collect();
                failures.push(format!("{label}: {tool} returned ...{shown}..."));
            }
        }
    }
    assert!(
        failures.is_empty(),
        "the author record of the unreachable vault was served:\n{}",
        failures.join("\n")
    );
}

/// FINDING P0-02b-3 (cross-scope read). When a vault's directory under `vaults/` is a
/// symbolic link, the indexer skips it and `note_append` refuses it, but `read` with a
/// path serves the file behind the link: a note of bea's vault, of the stray sibling
/// `alex-evil`, or of a directory outside the root is returned as a note of the
/// caller's vault. The same call through the binary does the same. Correct: `read`
/// answers `not_found`, as `search` and `links` already do.
#[test]
fn finding_3_read_serves_nothing_through_a_linked_vault_directory() {
    let mut failures = Vec::new();
    for (vault, target, note, label) in linked_vault_directories() {
        let mut w = World::new(false);
        std::fs::remove_dir_all(w.vault(vault)).unwrap();
        symlink(target, w.vault(vault)).unwrap();
        w.index();
        let group = format!("vault directory is a link: {label}");
        for chain in ["person:alex", "person:alex > agent:helper"] {
            let mut p = Probe {
                ctx: w.session(chain),
                watch: Watch::new(&w.outside, Vec::new()),
            };
            for args in [json!({"note": note}), json!({"note": note, "vault": vault})] {
                let seen = w.observe(&mut p, line!(), &group, "read", &args, "P0-02b-3");
                if seen.leaked {
                    failures.push(format!(
                        "{label}: as {chain}, read {args} returned the file"
                    ));
                }
            }
            // `search` and `links` do not: the indexer skipped the link.
            let search = json!({"query": "zebra", "scope": ["notes"], "vault": [vault]});
            let seen = w.observe(&mut p, line!(), &group, "search", &search, "");
            assert!(!seen.leaked, "{label}: {}", seen.text);
        }
        let (success, text) = cli(
            w.t.root.dir(),
            "person:alex",
            "read",
            &json!({"note": note, "vault": vault}),
        );
        if success && SECRETS.iter().any(|secret| text.contains(secret)) {
            failures.push(format!("{label}: `exograph call read` returned the file"));
        }
    }
    assert!(
        failures.is_empty(),
        "notes were served through a linked vault directory:\n{}",
        failures.join("\n")
    );
}
