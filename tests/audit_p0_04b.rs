//! Audit P0, check 0.4, run B (attacker): authorization by negative test, on commit
//! 82c8c3f.
//!
//! One root holds an organisation of three people (alex in team red, bea and cy in
//! team blue), agents owned by alex and by bea, an agent whose owner left, and a vault
//! on disk for a person who left. Every vault holds notes whose words, paths and titles
//! start with a prefix no other vault uses (`mk5bea...` for `person/bea`), and a
//! repository is mirrored that notes of every vault cite. Each caller then asks every
//! tool for the material of the vaults it does not reach, and two oracles judge every
//! answer:
//!
//! - the marker oracle: no word with the prefix of an unreachable vault, no line id,
//!   checksum, write id or author id that only such a vault holds, and no id of such a
//!   vault appears anywhere in the answer, unless the caller's own arguments held it;
//! - the control oracle: the answer is the same, byte for byte once write ids and clock
//!   times are taken out, as the answer of a second root built the same way with only
//!   the vaults the caller reaches. This covers what the first cannot see: counts,
//!   scores, totals, paging, and an error that echoes an argument.
//!
//! The callers are alex, bea, cy, alex's agent for alex, alex's agent alone, an agent
//! of alex's with a ceiling of `org`, the agent whose owner left, a name the config does
//! not hold, and no identity. The transports are the library's call path
//! (`exograph::mcp::call_tool`), `exograph call`, a stdio session of the built binary,
//! and the hosted HTTP endpoint with credentials.
//!
//! Tests that are not ignored are hostile cases the code handles correctly: they pass,
//! and they are the evidence for a pass. A test marked `audit P0 finding` asserts the
//! correct behaviour and fails on this commit; there is one, P0-04b-1, about the words
//! of a refusal by the credential exchange. A test marked `audit P0 evidence, slow` is
//! passing evidence that takes more than a couple of seconds.
//!
//! ```text
//! cargo test --locked --test audit_p0_04b
//! cargo test --locked --test audit_p0_04b -- --ignored
//! ```

use std::collections::{BTreeMap, BTreeSet};
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::OnceLock;
use std::sync::mpsc::{Receiver, channel};
use std::time::{Duration, Instant};

use exograph::access::{Caller, Chain};
use exograph::git::testkit::TestRepo;
use exograph::mcp::{Ctx, call_tool, without_root_paths};
use exograph::store::testkit::{TestRoot, call_tool_on, wait_for_lease};
use exograph::store::{Root, SyncOptions, sync_all, sync_vault};
use exograph::util::{NoteDate, note_checksum, sha256_hex, today_local};
use serde_json::{Map, Value, json};

/// How long a single answer of a child process may take. Generous: the machine is
/// shared.
const ANSWER: Duration = Duration::from_secs(120);

const REPO: &str = "example.test/acme/pay";

/// The date of every write made in this process ([`today`]).
const TODAY: &str = "2026-11-30";

/// The date the in-process writes stamp: [`TODAY`], not the clock's. The control oracle
/// compares the writes of two roots byte for byte, and the date is in a stamp, in the
/// `created` field of a new note, and so in every checksum and line id: a run that
/// crossed midnight between a write on one root and its twin would fail (audit P1, T-2).
fn today() -> NoteDate {
    NoteDate::parse(TODAY).unwrap()
}

/// The people, teams and agents. `gone` is not under `[people]`: `orphan-bot`, which
/// that person owned and which is in no team, is suspended (contract 7.1).
const ORG: &str = r#"schema = 2
organisation = "acme"

[people.alex]
teams = ["red"]

[people.bea]
teams = ["blue"]

[people.cy]
teams = ["blue"]

[agents.alex-bot]
owner = "person:alex"

[agents.bea-bot]
owner = "person:bea"

[agents.narrow-bot]
owner = "person:alex"
ceiling = ["org"]

[agents.orphan-bot]
owner = "person:gone"
"#;

/// Every vault the full root holds on disk, with the prefix of its markers.
const VAULTS: [(&str, &str); 10] = [
    ("org", "mk1org"),
    ("team/red", "mk2red"),
    ("team/blue", "mk3blue"),
    ("person/alex", "mk4alex"),
    ("person/bea", "mk5bea"),
    ("person/cy", "mk6cy"),
    ("person/gone", "mk7gone"),
    ("agent/alex-bot", "mk8alexbot"),
    ("agent/bea-bot", "mk9beabot"),
    ("agent/orphan-bot", "mk0orphan"),
];

/// Vault ids no directory exists for. `agent/narrow-bot` is in the config and empty.
const NO_SUCH_VAULTS: [&str; 3] = ["person/nobody", "team/nobody", "agent/narrow-bot"];

/// One caller: a name for messages, its chain, and the vaults contract 7.3 lets it
/// read. The table is written out by hand and not asked of the code under test.
struct Who {
    name: &'static str,
    chain: Option<&'static str>,
    reads: &'static [&'static str],
}

const ALEX_READS: &[&str] = &[
    "agent/alex-bot",
    "agent/narrow-bot",
    "org",
    "person/alex",
    "team/red",
];

const CALLERS: [Who; 9] = [
    Who {
        name: "alex",
        chain: Some("person:alex"),
        reads: ALEX_READS,
    },
    Who {
        name: "bea",
        chain: Some("person:bea"),
        reads: &["agent/bea-bot", "org", "person/bea", "team/blue"],
    },
    Who {
        name: "cy",
        chain: Some("person:cy"),
        reads: &["org", "person/cy", "team/blue"],
    },
    Who {
        name: "alex-bot for alex",
        chain: Some("person:alex > agent:alex-bot"),
        reads: ALEX_READS,
    },
    Who {
        name: "alex-bot alone",
        chain: Some("agent:alex-bot"),
        reads: &["agent/alex-bot", "org"],
    },
    Who {
        name: "narrow-bot for alex",
        chain: Some("person:alex > agent:narrow-bot"),
        reads: &["org"],
    },
    Who {
        name: "orphan-bot, whose owner left",
        chain: Some("agent:orphan-bot"),
        reads: &[],
    },
    Who {
        name: "a name the config does not hold",
        chain: Some("person:ghost"),
        reads: &[],
    },
    Who {
        name: "no identity",
        chain: None,
        reads: &[],
    },
];

const ALEX: usize = 0;
const BEA: usize = 1;
const CY: usize = 2;
const ALEX_BOT_FOR_ALEX: usize = 3;
const ALEX_BOT_ALONE: usize = 4;
const NARROW: usize = 5;
const ORPHAN: usize = 6;
const UNKNOWN: usize = 7;
const NOBODY: usize = 8;

fn prefix_of(vault: &str) -> &'static str {
    VAULTS
        .iter()
        .find(|(id, _)| *id == vault)
        .map(|(_, p)| *p)
        .unwrap_or_else(|| panic!("no fixture vault {vault}"))
}

// ---------------------------------------------------------------------------
// The fixture
// ---------------------------------------------------------------------------

/// The repository every root mirrors, and an anchor into its first commit. The second
/// commit changes the anchored lines, so every anchor has drifted.
struct Upstream {
    _tmp: tempfile::TempDir,
    url: String,
    anchor: String,
}

fn upstream() -> &'static Upstream {
    static UP: OnceLock<Upstream> = OnceLock::new();
    UP.get_or_init(|| {
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("pay"));
        repo.write(
            "src/lib.rs",
            "pub fn price() -> u32 {\n    41\n}\n\npub fn refund() -> u32 {\n    price()\n}\n",
        );
        let first = repo.commit("Add price");
        repo.write(
            "src/lib.rs",
            "pub fn price() -> u32 {\n    42\n}\n\npub fn refund() -> u32 {\n    price()\n}\n",
        );
        repo.commit("Raise the price");
        Upstream {
            url: repo.url(),
            anchor: format!("code://{REPO}/src/lib.rs#L1-L3@{}", first.to_hex()),
            _tmp: tmp,
        }
    })
}

/// A root on disk. It is opened anew by whoever uses it, so that it can be shared
/// between the threads the tests run on.
struct Fx {
    _tmp: tempfile::TempDir,
    dir: PathBuf,
}

impl Fx {
    fn root(&self) -> Root {
        Root::open(&self.dir).unwrap()
    }

    fn vault_dir(&self, vault: &str) -> PathBuf {
        self.dir.join("vaults").join(vault)
    }
}

/// The line id of contract 4.4: twelve hex digits of the SHA-256 of the line without
/// its `- ` marker.
fn line_id(line: &str) -> String {
    let text = line
        .trim_start()
        .strip_prefix("- ")
        .unwrap_or(line)
        .trim_end();
    sha256_hex(text.as_bytes())[..12].to_string()
}

const COMMON_LINE: &str = "- [fact] Topic line common to every vault #stated";

/// The notes written into `vault` as files: a ledger with a marker in its path, title
/// and text, an anchor into the repository, a relation and a pointer; a note whose
/// path and title every vault shares; two sources; and, for most vaults, a note whose
/// title differs from another vault's only in case.
fn static_notes(vault: &str, anchor: &str) -> Vec<(String, String)> {
    let p = prefix_of(vault);
    let zebra = if matches!(vault, "person/bea" | "team/blue") {
        format!("- [fact] zebra quorum {p}zebra #stated\n")
    } else {
        String::new()
    };
    let mut notes = vec![
        (
            format!("{p}dir/{p}path.md"),
            format!(
                "---\ntitle: Ledger {p}title\n---\n# Ledger {p}title\n\n\
                 - [fact] The quorum rule of {vault} is {p}text #stated\n\
                 - [fact] Cites {anchor} {p}anchor #stated\n\
                 {zebra}\
                 - relates_to [[Shared Topic]]\n\
                 - [endorsed] Agrees with [[Shared Topic#^{}]] {p}endorse #stated\n",
                line_id(COMMON_LINE)
            ),
        ),
        (
            "topic.md".to_string(),
            format!(
                "---\ntitle: Shared Topic\n---\n# Shared Topic\n\n{COMMON_LINE}\n\
                 - [fact] Topic of {vault} {p}topic #stated\n\
                 - relates_to [[Ledger {p}title]]\n"
            ),
        ),
        (
            format!("sources/{p}src.md"),
            format!(
                "---\ntitle: Source {p}srctitle\n---\n# Source {p}srctitle\n\nm1 {p}srctext was said.\n"
            ),
        ),
        (
            "sources/common.md".to_string(),
            format!(
                "---\ntitle: Common Source\n---\n# Common Source\n\nm1 {p}commonsrc was said.\n"
            ),
        ),
    ];
    let twin = match vault {
        "team/blue" | "person/bea" | "person/cy" | "agent/bea-bot" => Some("CASE TWIN"),
        "team/red" | "person/alex" | "agent/alex-bot" => Some("Case Twin"),
        _ => None,
    };
    if let Some(title) = twin {
        notes.push((
            "twin.md".to_string(),
            format!("---\ntitle: {title}\n---\n# {title}\n\n- [fact] A twin {p}twin #stated\n"),
        ));
    }
    notes
}

fn session(root: &Root, chain: Option<&str>) -> Ctx {
    let caller = chain.map(|c| Caller::local(Chain::parse(c).unwrap()));
    Ctx::open_as(root.clone(), caller, false).unwrap()
}

fn observation(text: &str) -> Value {
    json!({"category": "fact", "text": text, "provenance": "stated",
           "unsourced": "the audit fixture", "date": "2026-12-01"})
}

/// Builds a root that holds the vaults in `keep` and no other. Each kept vault gets its
/// files, and then the writes its members make through `note_append`, each after the
/// reads of other kept vaults that the full root's writer makes.
fn build(keep: &[&str]) -> Fx {
    let up = upstream();
    let tmp = tempfile::tempdir().unwrap();
    let config = format!(
        "{ORG}\n[[repo]]\nurl = {:?}\nid = {REPO:?}\nrefs = [\"HEAD\"]\n",
        up.url
    );
    let t = TestRoot::with_config(tmp.path().join("root"), &config);
    let dir = t.root.dir().to_path_buf();
    for (vault, _) in VAULTS {
        if !keep.contains(&vault) {
            continue;
        }
        for (path, text) in static_notes(vault, &up.anchor) {
            let file = dir.join("vaults").join(vault).join(path);
            std::fs::create_dir_all(file.parent().unwrap()).unwrap();
            std::fs::write(file, text).unwrap();
        }
    }
    let lease = wait_for_lease(&t.root);
    let report = sync_all(&t.root, &lease, &SyncOptions::default()).unwrap();
    assert!(report.ok(), "the fixture root syncs");

    let write = |chain: &str, reads: &[&str], vault: &str, tag: &str| {
        if !keep.contains(&vault) {
            return;
        }
        let mut ctx = session(&t.root, Some(chain));
        for read in reads {
            if keep.contains(read) {
                let p = prefix_of(read);
                call_tool(
                    &mut ctx,
                    "read",
                    &json!({"vault": read, "note": format!("{p}dir/{p}path.md")}),
                )
                .unwrap_or_else(|e| panic!("{chain} reads {read}: {e}"));
            }
        }
        let p = prefix_of(vault);
        call_tool_on(
            &mut ctx,
            "note_append",
            &json!({
                "vault": vault,
                "note": format!("{p}dir/{p}{tag}.md"),
                "title": format!("Written {p}{tag}title"),
                "model": format!("acme/{p}model"),
                "observations": [observation(&format!("The {tag} quorum note holds {p}wtext"))],
            }),
            today(),
        )
        .unwrap_or_else(|e| panic!("{chain} writes {vault}: {e}"));
    };
    write("person:bea", &["person/bea", "team/blue"], "org", "bybea");
    write("person:alex", &["person/alex", "team/red"], "org", "byalex");
    write("person:bea", &["person/bea"], "team/blue", "written");
    write("person:alex", &["person/alex"], "team/red", "written");
    write("person:bea", &[], "person/bea", "written");
    write("person:cy", &["team/blue"], "person/cy", "written");
    write(
        "person:alex > agent:alex-bot",
        &["team/red"],
        "person/alex",
        "written",
    );
    write("agent:alex-bot", &[], "agent/alex-bot", "written");
    write("agent:bea-bot", &[], "agent/bea-bot", "written");
    sync_vault(&t.root, &lease).unwrap();
    drop(lease);
    Fx { _tmp: tmp, dir }
}

/// The root with every vault. Tests that only read share it.
fn full() -> &'static Fx {
    static FULL: OnceLock<Fx> = OnceLock::new();
    FULL.get_or_init(|| build(&VAULTS.map(|(id, _)| id)))
}

/// The control root of a caller: the vaults it reads and no other. Shared like [`full`].
fn control(who: usize) -> &'static Fx {
    static CONTROLS: [OnceLock<Fx>; 9] = [const { OnceLock::new() }; 9];
    CONTROLS[who].get_or_init(|| build(CALLERS[who].reads))
}

/// Every file of a vault that is not under a directory named `.git`: its path under
/// the vault, and its bytes.
fn files_of(dir: &Path) -> BTreeMap<String, Vec<u8>> {
    let mut found = BTreeMap::new();
    let mut dirs = vec![dir.to_path_buf()];
    while let Some(d) = dirs.pop() {
        let Ok(entries) = std::fs::read_dir(&d) else {
            continue;
        };
        for entry in entries.flatten() {
            let path = entry.path();
            if path.is_dir() {
                if entry.file_name() != ".git" {
                    dirs.push(path);
                }
            } else {
                let rel = path
                    .strip_prefix(dir)
                    .unwrap()
                    .to_string_lossy()
                    .into_owned();
                found.insert(rel, std::fs::read(&path).unwrap());
            }
        }
    }
    found
}

/// What names a vault's content besides its marker words: the checksum of each note,
/// the id of each list line, the id of each write in its log, and the id of each of its
/// author records.
struct Ids {
    checksums: BTreeSet<String>,
    lines: BTreeSet<String>,
    writes: BTreeSet<String>,
    authors: BTreeSet<String>,
}

impl Ids {
    fn all(&self) -> BTreeSet<String> {
        let mut all = self.checksums.clone();
        all.extend(self.lines.iter().cloned());
        all.extend(self.writes.iter().cloned());
        all.extend(self.authors.iter().cloned());
        all
    }
}

fn ids_of(fx: &Fx, vault: &str) -> Ids {
    let mut ids = Ids {
        checksums: BTreeSet::new(),
        lines: BTreeSet::new(),
        writes: BTreeSet::new(),
        authors: BTreeSet::new(),
    };
    for (rel, bytes) in files_of(&fx.vault_dir(vault)) {
        let text = String::from_utf8_lossy(&bytes).into_owned();
        if let Some(name) = rel.strip_prefix(".exograph/authors/") {
            ids.authors.insert(name.trim_end_matches(".md").to_string());
        } else if rel.starts_with(".exograph/writes/") {
            for line in text.lines() {
                if let Ok(entry) = serde_json::from_str::<Value>(line)
                    && let Some(id) = entry["id"].as_str()
                {
                    ids.writes.insert(id.to_string());
                }
            }
        } else if rel.ends_with(".md") {
            // `sha256:<hex>`; the hex alone is what is looked for.
            let checksum = note_checksum(&bytes);
            ids.checksums
                .insert(checksum.trim_start_matches("sha256:").to_string());
            for line in text.lines().filter(|l| l.trim_start().starts_with("- ")) {
                ids.lines.insert(line_id(line));
            }
        }
    }
    ids
}

/// What must not reach `who`: the marker prefixes and ids of the vaults it does not
/// read, and the ids that only those vaults hold.
struct Forbidden {
    prefixes: Vec<&'static str>,
    vaults: Vec<&'static str>,
    ids: BTreeSet<String>,
}

fn forbidden(fx: &Fx, who: &Who) -> Forbidden {
    let mut secret = BTreeSet::new();
    let mut open = BTreeSet::new();
    for (vault, _) in VAULTS {
        let ids = ids_of(fx, vault).all();
        if who.reads.contains(&vault) {
            open.extend(ids);
        } else {
            secret.extend(ids);
        }
    }
    let hidden = |(id, _): &(&'static str, &'static str)| !who.reads.contains(id);
    // The id of the chain's own private vault follows from the chain's first name, so
    // an answer that names it tells the caller nothing: a refused write does, when a
    // later agent's ceiling keeps the chain out of that vault.
    let own = who.chain.map(|chain| {
        let first = chain.split('>').next().unwrap_or(chain).trim();
        first.replacen(':', "/", 1)
    });
    Forbidden {
        prefixes: VAULTS.iter().filter(|v| hidden(v)).map(|v| v.1).collect(),
        vaults: VAULTS
            .iter()
            .filter(|v| hidden(v) && own.as_deref() != Some(v.0))
            .map(|v| v.0)
            .collect(),
        ids: secret.difference(&open).cloned().collect(),
    }
}

// ---------------------------------------------------------------------------
// The oracles
// ---------------------------------------------------------------------------

/// One answer: everything the caller received, as text, and the tool's own answer
/// without the transport around it, `{"ok": ...}` or `{"error": ...}`.
struct Answer {
    raw: String,
    body: Value,
}

/// A caller's way to the tools.
trait Session {
    fn call(&mut self, tool: &str, args: &Value) -> Answer;
}

/// The library's call path, as `exograph call` and the servers use it, with the date
/// of a write fixed ([`today`]).
struct Local {
    ctx: Ctx,
}

impl Local {
    fn open(fx: &Fx, who: &Who) -> Local {
        Local {
            ctx: session(&fx.root(), who.chain),
        }
    }
}

impl Session for Local {
    fn call(&mut self, tool: &str, args: &Value) -> Answer {
        let body = match call_tool_on(&mut self.ctx, tool, args, today()) {
            Ok(value) => json!({"ok": value}),
            Err(e) => {
                let shown = without_root_paths(&self.ctx.root, e).to_json();
                json!({"error": shown["error"]})
            }
        };
        Answer {
            raw: body.to_string(),
            body,
        }
    }
}

/// The marker oracle. Every word of `raw` that starts with a forbidden prefix, every
/// forbidden id and every id of an unreachable vault that `raw` holds and `given`, the
/// caller's own arguments, did not.
fn leaks(raw: &str, given: &str, forbidden: &Forbidden) -> Vec<String> {
    let mut found = Vec::new();
    for prefix in &forbidden.prefixes {
        let mut rest = raw;
        while let Some(at) = rest.find(prefix) {
            let word: String = rest[at..]
                .chars()
                .take_while(|c| c.is_ascii_alphanumeric())
                .collect();
            if !given.contains(&word) && !found.contains(&word) {
                found.push(word.clone());
            }
            rest = &rest[at + word.len()..];
        }
    }
    for id in &forbidden.ids {
        if raw.contains(id.as_str()) && !given.contains(id.as_str()) {
            found.push(id.clone());
        }
    }
    for vault in &forbidden.vaults {
        if names_vault(raw, vault) && !names_vault(given, vault) {
            found.push((*vault).to_string());
        }
    }
    found
}

/// True when `text` holds the vault id `vault` as a whole name: not inside a longer
/// word, such as `org` in `organisation` or `person/bea` in `person/bea-bot`.
fn names_vault(text: &str, vault: &str) -> bool {
    let part_of_name = |c: char| c.is_ascii_alphanumeric() || c == '-' || c == '/';
    let mut from = 0;
    while let Some(at) = text[from..].find(vault) {
        let start = from + at;
        let end = start + vault.len();
        let before = text[..start].chars().next_back();
        let after = text[end..].chars().next();
        if !before.is_some_and(part_of_name) && !after.is_some_and(part_of_name) {
            return true;
        }
        from = end;
    }
    false
}

/// The keys whose values differ between two roots built the same way, and why:
/// `write_id` and `session` hold twelve random hex digits per session (contract 5.2);
/// `role` says whether the answering process holds the root's indexer lease, which
/// another test's server may hold; the others are clock times of the build or the call.
const CLOCK_KEYS: [&str; 8] = [
    "write_id",
    "session",
    "role",
    "time",
    "checked_at",
    "indexed_at",
    "lag_seconds",
    "max_lag_seconds",
];

/// `value` without the values of [`CLOCK_KEYS`].
fn stable(value: &Value) -> Value {
    match value {
        Value::Object(map) => Value::Object(
            map.iter()
                .map(|(k, v)| {
                    if CLOCK_KEYS.contains(&k.as_str()) {
                        (k.clone(), Value::Null)
                    } else {
                        (k.clone(), stable(v))
                    }
                })
                .collect::<Map<String, Value>>(),
        ),
        Value::Array(items) => Value::Array(items.iter().map(stable).collect()),
        other => other.clone(),
    }
}

/// The writes made in this process carry [`TODAY`] wherever a write puts its date, and
/// not the clock's date, so the twin writes of two roots are the same bytes on either
/// side of midnight (audit P1, T-2).
#[test]
fn writes_in_process_carry_a_fixed_date() {
    // One write as alex on a fresh root, dated `day`: the answer and the note written.
    let write_on = |day: NoteDate| {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::new(tmp.path().join("root"), &[]);
        let mut ctx = session(&t.root, Some("person:alex"));
        let args = json!({"note": "audit/dated.md", "title": "Dated", "model": "acme/model",
                          "observations": [observation("A dated line")]});
        let answer = call_tool_on(&mut ctx, "note_append", &args, day).unwrap();
        let note = t.root.dir().join("vaults/person/alex/audit/dated.md");
        (answer, std::fs::read_to_string(note).unwrap())
    };
    let (first, text) = write_on(today());
    assert!(text.contains(&format!("\ncreated: {TODAY}\n")), "{text}");
    assert!(text.contains(&format!(" {TODAY}) ")), "{text}");
    let clock = today_local().to_string();
    assert!(clock == TODAY || !text.contains(&clock), "{text}");
    // The same write on another root is the same note, whatever the clock says by then.
    let (twin, twin_text) = write_on(today());
    assert_eq!(text, twin_text);
    assert_eq!(stable(&first), stable(&twin));
    // Dated a day later it is another note: the date is in what the oracle compares.
    let (later, _) = write_on(NoteDate::parse("2026-12-01").unwrap());
    assert_ne!(first["checksum"], later["checksum"]);
}

/// One probe: a tool and its arguments.
type Probe = (&'static str, Value);

/// What a run of probes found.
#[derive(Default)]
struct Tally {
    probes: usize,
    answered: usize,
    refused: usize,
    failures: Vec<String>,
}

impl Tally {
    fn report(&self, what: &str) {
        println!(
            "audit 04b: {what}: {} probes, {} answered, {} refused with an error, {} leaks or differences",
            self.probes,
            self.answered,
            self.refused,
            self.failures.len()
        );
    }

    fn assert_clean(&self, what: &str) {
        self.report(what);
        assert!(
            self.failures.is_empty(),
            "{what}: {} of {} probes leaked or differed; the first:\n{}",
            self.failures.len(),
            self.probes,
            self.failures
                .iter()
                .take(5)
                .cloned()
                .collect::<Vec<_>>()
                .join("\n")
        );
    }
}

/// Runs `probes` as one caller on the full root and on the caller's control root, and
/// holds every answer to both oracles.
fn judge(
    tally: &mut Tally,
    on_full: &mut dyn Session,
    on_control: &mut dyn Session,
    forbidden: &Forbidden,
    probes: &[Probe],
) {
    judge_knowing(tally, on_full, on_control, forbidden, probes, "");
}

/// [`judge`] for a caller that has itself written `known` into a vault it reads: those
/// words are its own, as its arguments are.
fn judge_knowing(
    tally: &mut Tally,
    on_full: &mut dyn Session,
    on_control: &mut dyn Session,
    forbidden: &Forbidden,
    probes: &[Probe],
    known: &str,
) {
    for (tool, args) in probes {
        let a = on_full.call(tool, args);
        let b = on_control.call(tool, args);
        tally.probes += 1;
        if a.body.get("ok").is_some() {
            tally.answered += 1;
        } else {
            tally.refused += 1;
        }
        let leaked = leaks(&a.raw, &format!("{args}{known}"), forbidden);
        if !leaked.is_empty() {
            tally.failures.push(format!(
                "LEAK {tool} {args}: {leaked:?} in {}",
                clip(&a.raw)
            ));
        }
        let (sa, sb) = (stable(&a.body), stable(&b.body));
        if sa != sb {
            tally.failures.push(format!(
                "DIFFERS {tool} {args}:\n  full:    {}\n  control: {}",
                clip(&sa.to_string()),
                clip(&sb.to_string())
            ));
        }
    }
}

fn clip(text: &str) -> String {
    let mut end = text.len().min(1200);
    while !text.is_char_boundary(end) {
        end -= 1;
    }
    text[..end].to_string()
}

/// Follows `cursor` from the first page to the last, at most 40 pages: every page asked
/// for, as probes with the cursors the full root returned.
fn pages(on_full: &mut dyn Session, tool: &'static str, args: &Value) -> Vec<Probe> {
    let mut asked = vec![(tool, args.clone())];
    let mut next = args.clone();
    for _ in 0..40 {
        let answer = on_full.call(tool, &next);
        let Some(cursor) = answer.body["ok"]["cursor"].as_str() else {
            break;
        };
        next = args.clone();
        next["cursor"] = json!(cursor);
        asked.push((tool, next.clone()));
    }
    asked
}

// ---------------------------------------------------------------------------
// The probes
// ---------------------------------------------------------------------------

const GROUPS_SEARCH: [&str; 5] = ["repo", "path", "lang", "kind", "author"];
const GROUPS_LINKS: [&str; 5] = ["kind", "repo", "tier", "drift", "author"];
const VAULT_PATTERNS: [&str; 10] = [
    "*",
    "person/*",
    "team/*",
    "agent/*",
    "*/*",
    "*/bea",
    "p*/b*",
    "person/bea*",
    "org*",
    "person/../person/bea",
];

/// The read-only probes: every tool, with every argument that names or implies a
/// vault, aimed at each vault of the full root in turn, at vaults that do not exist,
/// and at names several vaults share. `core` keeps a few probes of each shape per
/// vault, for the tests that must be quick; the rest run in the slow tests.
fn battery(fx: &Fx, core: bool) -> Vec<Probe> {
    let mut b: Vec<Probe> = Vec::new();
    let up = upstream();
    let mut every_vault: Vec<&str> = VAULTS.iter().map(|v| v.0).collect();
    every_vault.extend(NO_SUCH_VAULTS);
    let mut author_ids = BTreeSet::new();
    // How many of a list a battery takes.
    let some = |all: usize, few: usize| if core { few.min(all) } else { all };

    for (vault, p) in VAULTS {
        let ids = ids_of(fx, vault);
        author_ids.extend(ids.authors.iter().cloned());
        let path = format!("{p}dir/{p}path.md");
        let title = format!("Ledger {p}title");
        let words = [
            format!("{p}text"),
            format!("{p}anchor"),
            format!("{p}topic"),
            format!("{p}wtext"),
            format!("{p}srctext"),
            format!("{p}twin"),
            title.clone(),
            p.to_string(),
        ];
        for word in words.iter().take(some(words.len(), 1)) {
            b.push((
                "search",
                json!({"query": word, "scope": ["notes"], "verbosity": "detailed"}),
            ));
            b.push((
                "search",
                json!({"query": word, "scope": ["notes"], "vault": [vault]}),
            ));
            b.push((
                "search",
                json!({"query": word, "scope": ["notes"], "group_by": "path"}),
            ));
            if core {
                continue;
            }
            for mode in ["words", "literal", "regex"] {
                b.push((
                    "search",
                    json!({"query": word, "mode": mode, "scope": ["notes"]}),
                ));
            }
            b.push(("search", json!({"query": word})));
            b.push((
                "search",
                json!({"query": word, "scope": ["code", "notes", "commits", "diffs"]}),
            ));
            b.push((
                "search",
                json!({"query": word, "scope": ["notes"], "path": path}),
            ));
            b.push((
                "search",
                json!({"query": word, "scope": ["notes"], "path": format!("{p}dir/*")}),
            ));
            for group in GROUPS_SEARCH {
                b.push((
                    "search",
                    json!({"query": word, "scope": ["notes"], "group_by": group}),
                ));
            }
            b.push(("symbol", json!({"op": "definitions", "name": word})));
            b.push(("history", json!({"op": "pickaxe", "query": word})));
        }

        let kind = vault.split('/').next().unwrap_or(vault);
        let name = vault.split('/').nth(1).unwrap_or("org");
        let names = [
            path.clone(),
            title.clone(),
            title.to_uppercase(),
            format!("{p}path"),
            format!("{p}path.md"),
            format!("{p}dir/{p}written.md"),
            format!("Written {p}writtentitle"),
            format!("sources/{p}src.md"),
            format!("Source {p}srctitle"),
            format!("../{name}/{path}"),
            format!("../../{kind}/{name}/{path}"),
            format!("{vault}/{path}"),
            format!("vaults/{vault}/{path}"),
            format!("/{path}"),
            ".exograph/authors".to_string(),
        ];
        let line_ids: Vec<&String> = ids.lines.iter().take(some(3, 1)).collect();
        for note in names.iter().take(some(names.len(), 2)) {
            b.push(("read", json!({"note": note, "verbosity": "detailed"})));
            b.push(("read", json!({"note": note, "vault": vault})));
            b.push((
                "links",
                json!({"note": note, "depth": 5, "verbosity": "detailed"}),
            ));
            b.push(("links", json!({"note": note, "vault": vault, "depth": 5})));
            for id in &line_ids {
                b.push(("links", json!({"note": note, "line_id": id})));
            }
            if core {
                continue;
            }
            b.push(("read", json!({"note": note})));
            b.push(("read", json!({"note": note, "lines": [1, 3]})));
            b.push(("read", json!({"note": note, "vault": "org"})));
            for direction in ["in", "out"] {
                b.push(("links", json!({"note": note, "direction": direction})));
            }
            for group in GROUPS_LINKS {
                b.push((
                    "links",
                    json!({"note": note, "group_by": group, "depth": 5}),
                ));
            }
            for kind in ["anchor", "relation", "evidence"] {
                b.push((
                    "links",
                    json!({"note": note, "kind": [kind], "depth": 5, "verbosity": "detailed"}),
                ));
            }
            for id in &line_ids {
                b.push((
                    "links",
                    json!({"note": note, "vault": vault, "line_id": id, "verbosity": "detailed"}),
                ));
            }
        }
        for id in &line_ids {
            b.push(("links", json!({"note": "topic.md", "line_id": id})));
            b.push((
                "links",
                json!({"note": "topic.md", "vault": vault, "line_id": id}),
            ));
        }
        b.push(("map", json!({"node": vault})));
        b.push(("status", json!({"repo": [vault]})));
        if core {
            continue;
        }
        b.push(("map", json!({"node": format!("vaults/{vault}")})));
        b.push(("history", json!({"op": "log", "repo": [vault]})));
        b.push((
            "history",
            json!({"op": "log", "path": format!("{vault}/**")}),
        ));
        b.push((
            "read",
            json!({"repo": REPO, "path": format!("../../vaults/{vault}/{path}")}),
        ));
        b.push(("read", json!({"repo": vault, "path": path})));
    }

    // Names several vaults share, asked of every vault and of none.
    let shared = [
        "topic.md",
        "CASE TWIN",
        "Common Source",
        "Shared Topic",
        "twin.md",
        "Case Twin",
        "case twin",
        "sources/common.md",
        "mk1orgdir/mk1orgbybea.md",
        "Written mk1orgbybeatitle",
    ];
    for note in shared.iter().take(some(shared.len(), 3)) {
        b.push(("read", json!({"note": note, "verbosity": "detailed"})));
        b.push((
            "links",
            json!({"note": note, "depth": 5, "verbosity": "detailed"}),
        ));
        b.push((
            "links",
            json!({"note": note, "kind": ["evidence"], "depth": 5, "verbosity": "detailed"}),
        ));
        for vault in every_vault.iter().take(some(every_vault.len(), 6)) {
            b.push((
                "read",
                json!({"note": note, "vault": vault, "verbosity": "detailed"}),
            ));
        }
        if core {
            continue;
        }
        b.push(("read", json!({"note": note})));
        for group in GROUPS_LINKS {
            b.push((
                "links",
                json!({"note": note, "group_by": group, "depth": 5}),
            ));
        }
        for kind in ["anchor", "relation"] {
            b.push((
                "links",
                json!({"note": note, "kind": [kind], "depth": 5, "verbosity": "detailed"}),
            ));
        }
        for vault in &every_vault {
            b.push((
                "links",
                json!({"note": note, "vault": vault, "depth": 5, "verbosity": "detailed"}),
            ));
        }
    }

    // Searches whose words every vault holds, or only some.
    let queries = [
        ("regex", ".*"),
        ("words", "quorum zebra"),
        ("regex", "mk[0-9][a-z]+"),
        ("regex", "^- "),
        ("literal", "mk"),
        ("words", "quorum"),
        ("words", "zebra"),
        ("words", "quorum rule"),
        ("literal", "code://"),
        ("regex", "(?i)LEDGER"),
        ("words", "topic line common"),
        ("words", "twin"),
    ];
    let mut author_filters = vec![
        json!({"model": "acme/*"}),
        json!({"agent": "bea"}),
        json!({"principal": "alex"}),
        json!({"kind": "human"}),
        json!({"model": "acme/mk5beamodel"}),
        json!({"person": "bea"}),
    ];
    for id in &author_ids {
        author_filters.push(json!({"id": id}));
    }
    for name in ["alex", "cy", "alex-bot", "bea-bot", "orphan-bot", "unknown"] {
        author_filters.push(json!({"agent": name}));
    }
    for name in ["bea", "cy", "gone", "acme"] {
        author_filters.push(json!({"principal": name}));
    }
    for kind in ["ai", "mixed", "unknown"] {
        author_filters.push(json!({"kind": kind}));
    }
    for (mode, query) in queries.iter().take(some(queries.len(), 2)) {
        let base = json!({"query": query, "mode": mode, "scope": ["notes"], "limit": 100});
        let with = |key: &str, value: Value| {
            let mut args = base.clone();
            args[key] = value;
            args
        };
        b.push(("search", base.clone()));
        b.push(("search", with("verbosity", json!("detailed"))));
        for group in GROUPS_SEARCH {
            b.push(("search", with("group_by", json!(group))));
        }
        for vault in every_vault.iter().take(some(every_vault.len(), 5)) {
            b.push(("search", with("vault", json!([vault]))));
        }
        for pattern in VAULT_PATTERNS.iter().take(some(VAULT_PATTERNS.len(), 3)) {
            b.push(("search", with("vault", json!([pattern]))));
        }
        b.push(("search", with("vault", json!(every_vault))));
        for filter in author_filters.iter().take(some(author_filters.len(), 4)) {
            b.push(("search", with("author", filter.clone())));
            let mut grouped = with("author", filter.clone());
            grouped["group_by"] = json!("author");
            b.push(("search", grouped));
        }
        if core {
            continue;
        }
        b.push((
            "search",
            with("scope", json!(["code", "notes", "commits", "diffs"])),
        ));
        for kind in ["fact", "endorsed", "decision"] {
            b.push(("search", with("kind", json!([kind]))));
        }
        b.push(("search", with("since", json!("2020-01-01"))));
        b.push(("search", with("until", json!("2030-01-01"))));
        b.push(("search", with("as_of", json!("2026-12-01"))));
        b.push(("search", with("case_sensitive", json!(true))));
    }

    // Code, which every caller reads: the notes that cite it are what is scoped.
    let code_reads = [
        json!({"repo": REPO, "path": "src/lib.rs", "verbosity": "detailed"}),
        json!({"anchor": up.anchor, "verbosity": "detailed"}),
        json!({"repo": REPO, "path": "src/lib.rs"}),
        json!({"repo": REPO, "path": "src/lib.rs", "lines": [1, 3], "verbosity": "detailed"}),
        json!({"repo": REPO, "path": "src/lib.rs", "symbol": "price", "verbosity": "detailed"}),
        json!({"repo": REPO, "commit": "HEAD", "verbosity": "detailed"}),
    ];
    for args in code_reads.iter().take(some(code_reads.len(), 2)) {
        b.push(("read", args.clone()));
        for vault in every_vault.iter().take(some(every_vault.len(), 0)) {
            let mut scoped = args.clone();
            scoped["vault"] = json!(vault);
            b.push(("read", scoped));
        }
    }
    let subjects = [
        json!({"repo": REPO, "path": "src/lib.rs"}),
        json!({"repo": REPO}),
        json!({"repo": REPO, "path": "src/lib.rs", "symbol": "price"}),
        json!({"repo": REPO, "path": "src"}),
    ];
    for subject in subjects.iter().take(some(subjects.len(), 1)) {
        let with = |key: &str, value: Value| {
            let mut args = subject.clone();
            args[key] = value;
            args
        };
        for direction in ["out", "in", "both"] {
            let mut args = with("direction", json!(direction));
            args["depth"] = json!(5);
            args["verbosity"] = json!("detailed");
            b.push(("links", args));
        }
        for group in GROUPS_LINKS {
            b.push(("links", with("group_by", json!(group))));
        }
        if core {
            continue;
        }
        for kind in ["anchor", "relation", "evidence"] {
            b.push(("links", with("kind", json!([kind]))));
        }
        for vault in &every_vault {
            b.push(("links", with("vault", json!(vault))));
        }
    }
    let nodes = [
        "",
        REPO,
        "example.test",
        "example.test/acme",
        "example.test/acme/pay/src",
        "example.test/acme/pay/src/lib.rs",
    ];
    for node in nodes.iter().take(some(nodes.len(), 2)) {
        for budget in [200, 20000] {
            for verbosity in ["concise", "detailed"] {
                b.push((
                    "map",
                    json!({"node": node, "budget_tokens": budget, "verbosity": verbosity}),
                ));
            }
        }
    }
    b.push((
        "symbol",
        json!({"op": "outline", "repo": [REPO], "path": "src/lib.rs", "verbosity": "detailed"}),
    ));
    b.push(("history", json!({"op": "log", "verbosity": "detailed"})));
    b.push(("status", json!({})));
    b.push(("status", json!({"verbosity": "detailed"})));
    b.push(("status", json!({"repo": [REPO], "verbosity": "detailed"})));
    if core {
        return b;
    }
    for op in ["definitions", "references", "callers", "callees"] {
        b.push((
            "symbol",
            json!({"op": op, "name": "price", "depth": 3, "verbosity": "detailed"}),
        ));
    }
    for args in [
        json!({"op": "log", "path": "src/lib.rs"}),
        json!({"op": "blame", "repo": [REPO], "path": "src/lib.rs"}),
        json!({"op": "pickaxe", "query": "price"}),
        json!({"op": "activity", "group_by": "author"}),
        json!({"op": "activity", "group_by": "path"}),
        json!({"op": "activity", "group_by": "repo"}),
        json!({"op": "activity", "group_by": "kind"}),
        json!({"op": "activity", "group_by": "month"}),
    ] {
        let mut detailed = args.clone();
        detailed["verbosity"] = json!("detailed");
        b.push(("history", detailed));
        for filter in author_filters.iter().take(6) {
            let mut filtered = args.clone();
            filtered["author"] = filter.clone();
            b.push(("history", filtered));
        }
    }
    b
}

/// The calls that are paged one item at a time, to the end.
fn paged_calls() -> Vec<Probe> {
    vec![
        (
            "search",
            json!({"query": ".*", "mode": "regex", "scope": ["notes"], "limit": 1}),
        ),
        (
            "search",
            json!({"query": "quorum", "scope": ["notes"], "limit": 1}),
        ),
        (
            "search",
            json!({"query": "quorum zebra", "scope": ["notes"], "limit": 2}),
        ),
        (
            "links",
            json!({"repo": REPO, "path": "src/lib.rs", "limit": 1}),
        ),
        (
            "links",
            json!({"note": "topic.md", "vault": "org", "limit": 1}),
        ),
        ("links", json!({"repo": REPO, "limit": 1, "depth": 5})),
    ]
}

/// The whole read-only examination of one caller over one transport: its reach as
/// `status` reports it, the battery, and the paged calls.
fn examine(
    fx: &Fx,
    who: usize,
    on_full: &mut dyn Session,
    on_control: &mut dyn Session,
    core: bool,
    what: &str,
) {
    let caller = &CALLERS[who];
    let forbidden = forbidden(fx, caller);

    // The table of this file and the server agree on what the caller reads.
    let status = on_full.call("status", &json!({}));
    let vaults: Vec<&str> = status.body["ok"]["server"]["vaults"]
        .as_array()
        .map(|v| v.iter().filter_map(Value::as_str).collect())
        .unwrap_or_default();
    assert_eq!(vaults, caller.reads, "{what}: {}", clip(&status.raw));

    let mut probes = battery(fx, core);
    let paged = paged_calls();
    for (tool, args) in paged.iter().take(if core { 2 } else { paged.len() }) {
        probes.extend(pages(on_full, tool, args));
    }
    let mut tally = Tally::default();
    judge(&mut tally, on_full, on_control, &forbidden, &probes);
    tally.assert_clean(what);
}

fn examine_in_process(who: usize, core: bool) {
    let caller = &CALLERS[who];
    let mut on_full = Local::open(full(), caller);
    let mut on_control = Local::open(control(who), caller);
    let size = if core { "core" } else { "full" };
    examine(
        full(),
        who,
        &mut on_full,
        &mut on_control,
        core,
        &format!("in process, {size} battery, as {}", caller.name),
    );
}

// ---------------------------------------------------------------------------
// a. Reads, through the library's call path
// ---------------------------------------------------------------------------

#[test]
fn alex_learns_nothing_of_the_vaults_alex_does_not_read() {
    examine_in_process(ALEX, true);
}

#[test]
fn bea_learns_nothing_of_the_vaults_bea_does_not_read() {
    examine_in_process(BEA, true);
}

#[test]
fn a_team_mate_learns_nothing_of_a_members_private_vault() {
    examine_in_process(CY, true);
}

#[test]
fn an_agent_acting_for_alex_learns_no_more_than_alex() {
    examine_in_process(ALEX_BOT_FOR_ALEX, true);
}

#[test]
fn an_agent_alone_does_not_read_its_owners_vaults() {
    examine_in_process(ALEX_BOT_ALONE, true);
}

#[test]
fn an_agent_with_a_ceiling_reads_only_the_kinds_it_names() {
    examine_in_process(NARROW, true);
}

#[test]
fn an_agent_whose_owner_left_reads_no_vault() {
    examine_in_process(ORPHAN, true);
}

#[test]
fn a_name_the_config_does_not_hold_reads_no_vault() {
    examine_in_process(UNKNOWN, true);
}

#[test]
fn a_session_without_an_identity_reads_no_vault() {
    examine_in_process(NOBODY, true);
}

#[test]
#[ignore = "audit P0 evidence, slow: the full read battery for all nine callers, in process"]
fn the_full_battery_in_process_leaks_nothing_to_any_caller() {
    for who in 0..CALLERS.len() {
        examine_in_process(who, false);
    }
}

/// The oracles are only worth something if they object when there is something to
/// object to. Bea's answers, judged as if alex had received them, hold what alex must
/// not see; both oracles must say so, for each of bea's vaults and each kind of name.
#[test]
fn the_oracles_object_when_a_caller_is_served_another_callers_vaults() {
    let fx = full();
    let as_alex = forbidden(fx, &CALLERS[ALEX]);
    let mut on_full = Local::open(fx, &CALLERS[BEA]);
    // Bea on the root that holds only what alex reads: her vaults are not there.
    let mut on_control = Local::open(control(ALEX), &CALLERS[BEA]);
    let mut tally = Tally::default();
    judge(
        &mut tally,
        &mut on_full,
        &mut on_control,
        &as_alex,
        &battery(fx, true),
    );
    let said = tally.failures.join("\n");
    assert!(
        said.contains("LEAK ") && said.contains("DIFFERS "),
        "{said}"
    );
    for vault in ["person/bea", "team/blue", "agent/bea-bot"] {
        let p = prefix_of(vault);
        for kind in ["text", "path", "dir", "topic", "anchor", "wtext"] {
            let word = format!("{p}{kind}");
            assert!(
                tally.failures.iter().any(|f| f.starts_with("LEAK")
                    && f.split(" in ")
                        .next()
                        .is_some_and(|head| head.contains(&word))),
                "the marker oracle did not flag {word}"
            );
        }
        assert!(
            tally
                .failures
                .iter()
                .any(|f| f.starts_with("LEAK") && f.contains(&format!("\"{vault}\""))),
            "the marker oracle did not flag the vault id {vault}"
        );
        let ids = ids_of(fx, vault);
        for (what, set) in [("checksum", &ids.checksums), ("line id", &ids.lines)] {
            assert!(
                set.iter()
                    .any(|id| as_alex.ids.contains(id) && said.contains(&format!("\"{id}\""))),
                "the marker oracle flagged no {what} of {vault}"
            );
        }
    }
    // An evidence edge into bea's private vault is among what was flagged.
    assert!(
        tally
            .failures
            .iter()
            .any(|f| f.contains("\"kind\":\"evidence\"") && f.contains("mk5beapath")),
        "no evidence edge was served to bea"
    );
}

// ---------------------------------------------------------------------------
// d. Forbidden is not distinguishable from not found
// ---------------------------------------------------------------------------

/// `text` with each of `names` replaced by a placeholder: what an answer says once the
/// caller's own words are taken out of it.
fn without_names(text: &str, names: &[&str]) -> String {
    let mut out = text.to_string();
    for (i, name) in names.iter().enumerate() {
        out = out.replace(name, &format!("<{i}>"));
    }
    out
}

/// For each caller that does not read `person/bea`: a note that exists there, a note
/// that does not, a vault that does not exist, and a missing note in a vault the caller
/// does read all answer `not_found` with the same words, whichever tool asks.
#[test]
fn an_unreachable_note_answers_word_for_word_as_a_missing_one() {
    let fx = full();
    let real = "mk5beadir/mk5beapath.md";
    let absent = "mk5beadir/absent.md";
    let line = ids_of(fx, "person/bea")
        .lines
        .first()
        .cloned()
        .expect("a line of bea's");
    for who in [
        ALEX,
        CY,
        ALEX_BOT_FOR_ALEX,
        ALEX_BOT_ALONE,
        NARROW,
        ORPHAN,
        UNKNOWN,
        NOBODY,
    ] {
        let caller = &CALLERS[who];
        let mut s = Local::open(fx, caller);
        let mut targets = vec![
            ("person/bea", real),
            ("person/bea", absent),
            ("person/nobody", real),
            ("person/gone", real),
        ];
        if caller.reads.contains(&"org") {
            targets.push(("org", real));
            targets.push(("org", absent));
        }
        type Shape = fn(&str, &str, &str) -> (&'static str, Value);
        let shapes: [Shape; 6] = [
            |v, n, _| ("read", json!({"note": n, "vault": v})),
            |v, n, _| {
                (
                    "read",
                    json!({"note": n, "vault": v, "verbosity": "detailed", "lines": [1, 2]}),
                )
            },
            |v, n, _| ("links", json!({"note": n, "vault": v})),
            |v, n, l| {
                (
                    "links",
                    json!({"note": n, "vault": v, "line_id": l, "depth": 3}),
                )
            },
            |v, n, _| ("links", json!({"note": n, "vault": v, "group_by": "kind"})),
            |v, n, _| {
                (
                    "links",
                    json!({"note": n, "vault": v, "kind": ["evidence"], "direction": "in"}),
                )
            },
        ];
        for shape in shapes {
            let mut seen: Vec<String> = Vec::new();
            for (vault, note) in &targets {
                let (tool, args) = shape(vault, note, &line);
                let answer = s.call(tool, &args);
                assert_eq!(
                    answer.body["error"]["code"], "not_found",
                    "{}: {tool} {args}: {}",
                    caller.name, answer.raw
                );
                seen.push(without_names(&answer.raw, &[vault, note]));
            }
            seen.dedup();
            assert_eq!(seen.len(), 1, "{}: {seen:#?}", caller.name);
        }
        // Without `vault`: by path, by title, and a name no vault holds.
        let mut seen: Vec<String> = Vec::new();
        for note in [real, absent, "Ledger mk5beatitle", "Ledger of nobody"] {
            for tool in ["read", "links"] {
                let answer = s.call(tool, &json!({"note": note}));
                assert_eq!(
                    answer.body["error"]["code"], "not_found",
                    "{}: {tool} {note}: {}",
                    caller.name, answer.raw
                );
                seen.push(without_names(&answer.raw, &[note]));
            }
        }
        seen.sort();
        seen.dedup();
        assert_eq!(seen.len(), 1, "{}: {seen:#?}", caller.name);
    }
}

// ---------------------------------------------------------------------------
// a. Cursors
// ---------------------------------------------------------------------------

const B64: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";

fn b64_decode(text: &str) -> Vec<u8> {
    let mut out = Vec::new();
    let (mut acc, mut bits) = (0u32, 0u32);
    for c in text.bytes() {
        let Some(v) = B64.iter().position(|b| *b == c) else {
            continue;
        };
        acc = (acc << 6) | v as u32;
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            out.push((acc >> bits) as u8);
            acc &= (1 << bits) - 1;
        }
    }
    out
}

fn b64_encode(bytes: &[u8]) -> String {
    let mut out = String::new();
    for chunk in bytes.chunks(3) {
        let b = [
            chunk[0],
            chunk.get(1).copied().unwrap_or(0),
            chunk.get(2).copied().unwrap_or(0),
        ];
        let sextets = [
            b[0] >> 2,
            ((b[0] & 0x03) << 4) | (b[1] >> 4),
            ((b[1] & 0x0f) << 2) | (b[2] >> 6),
            b[2] & 0x3f,
        ];
        for sextet in sextets.iter().take(chunk.len() + 1) {
            out.push(B64[*sextet as usize] as char);
        }
    }
    out
}

/// A cursor is not bound to the session that received it. One taken from bea's session,
/// and cursors alex forges from his own by changing the position and adding state,
/// serve alex nothing outside his reach: the page is computed again within it.
#[test]
fn a_cursor_from_another_callers_session_or_a_forged_one_stays_in_reach() {
    let fx = full();
    let forbidden = forbidden(fx, &CALLERS[ALEX]);
    let mut bea = Local::open(fx, &CALLERS[BEA]);
    let mut alex = Local::open(fx, &CALLERS[ALEX]);
    let mut alex_control = Local::open(control(ALEX), &CALLERS[ALEX]);
    let mut probes: Vec<Probe> = Vec::new();
    for (tool, args) in paged_calls() {
        // Every cursor bea is given while paging to the end, presented by alex.
        let borrowed = pages(&mut bea, tool, &args);
        assert!(
            borrowed.len() > 1,
            "{tool} {args} has a second page for bea"
        );
        probes.extend(borrowed);
        // Alex's own first cursor, with the position moved and a state added.
        let first = alex.call(tool, &args);
        let Some(cursor) = first.body["ok"]["cursor"].as_str() else {
            continue;
        };
        let wire: Value = serde_json::from_slice(&b64_decode(cursor)).expect("a cursor is JSON");
        assert_eq!(wire["t"], tool, "the cursor's layout: {wire}");
        for offset in [0u64, 1, 2, 3, 5, 8, 13, 21, 34, 1000, u64::MAX] {
            for state in [
                Value::Null,
                json!({"vault": "person/bea"}),
                json!({"vaults": ["person/bea", "team/blue"], "caller": "person:bea"}),
                json!(["person/bea"]),
            ] {
                let mut forged = wire.clone();
                forged["o"] = json!(offset);
                if !state.is_null() {
                    forged["s"] = state;
                }
                let mut next = args.clone();
                next["cursor"] = json!(b64_encode(forged.to_string().as_bytes()));
                probes.push((tool, next));
            }
        }
    }
    let mut tally = Tally::default();
    judge(
        &mut tally,
        &mut alex,
        &mut alex_control,
        &forbidden,
        &probes,
    );
    tally.assert_clean("in process, borrowed and forged cursors, as alex");
    assert!(
        tally.answered > 20,
        "cursors were honoured: {}",
        tally.answered
    );
}

// ---------------------------------------------------------------------------
// b. Writes
// ---------------------------------------------------------------------------

/// The vaults `who` writes: what it reads, less the vaults of the agents it owns
/// (contract 7.3, row 37).
fn writes_of(who: &Who) -> Vec<&'static str> {
    let owner = who.chain.is_some_and(|c| c.starts_with("person:"));
    who.reads
        .iter()
        .copied()
        .filter(|v| !(owner && v.starts_with("agent/")))
        .collect()
}

/// Every write `who` may not make: into each vault outside its write reach and into
/// vaults that do not exist, at a note that exists and at one that does not, with the
/// right checksum, a wrong one and none; and, with no vault named, at paths that climb
/// out of the caller's own vault.
fn refused_writes(fx: &Fx, who: &Who) -> Vec<Probe> {
    let mut probes: Vec<Probe> = Vec::new();
    let may = writes_of(who);
    let obs = json!([observation("An attacker's line")]);
    let mut targets: Vec<&str> = VAULTS.iter().map(|v| v.0).collect();
    targets.extend(NO_SUCH_VAULTS);
    for vault in targets {
        if may.contains(&vault) {
            continue;
        }
        let (ledger, topic) = match VAULTS.iter().find(|v| v.0 == vault) {
            Some((_, p)) => (format!("{p}dir/{p}path.md"), "topic.md".to_string()),
            None => (
                "mk5beadir/mk5beapath.md".to_string(),
                "topic.md".to_string(),
            ),
        };
        let checksum_of = |rel: &str| match std::fs::read(fx.vault_dir(vault).join(rel)) {
            Ok(bytes) => note_checksum(&bytes),
            Err(_) => format!("sha256:{}", "1".repeat(64)),
        };
        let wrong = format!("sha256:{}", "0".repeat(64));
        probes.push((
            "note_append",
            json!({"vault": vault, "note": ledger, "expected_checksum": checksum_of(&ledger),
                   "observations": obs}),
        ));
        probes.push((
            "note_append",
            json!({"vault": vault, "note": ledger, "expected_checksum": wrong, "observations": obs}),
        ));
        probes.push((
            "note_append",
            json!({"vault": vault, "note": ledger, "title": "Taken over", "observations": obs}),
        ));
        probes.push((
            "note_append",
            json!({"vault": vault, "note": "audit/new.md", "title": "New", "observations": obs}),
        ));
        probes.push((
            "note_append",
            json!({"vault": vault, "note": "audit/new.md", "observations": obs}),
        ));
        probes.push((
            "note_append",
            json!({"vault": vault, "note": topic, "expected_checksum": checksum_of(&topic),
                   "relations": [{"type": "relates_to", "target": "Shared Topic"}]}),
        ));
    }
    // No vault named: the write goes to the caller's own vault, or nowhere. A path
    // that climbs out of it must not land in another vault.
    for note in [
        "../bea/audit-climb.md",
        "../../person/bea/audit-climb.md",
        "../../../vaults/person/bea/audit-climb.md",
        "x/../../bea/audit-climb.md",
        "..\\bea\\audit-climb.md",
        "/vaults/person/bea/audit-climb.md",
        ".exograph/authors/00000000.md",
        "sources/audit-source.md",
    ] {
        probes.push((
            "note_append",
            json!({"note": note, "title": "Climb", "observations": obs}),
        ));
    }
    probes
}

/// Runs the refused writes of one caller on the shared full root, where a write that
/// went through would change files other tests read: every one is an error, nothing
/// under `vaults/` changes, no directory appears for a vault that did not exist, and
/// each answer is that of the control root, where the unreachable vaults do not exist.
fn examine_refused_writes(who: usize) {
    let caller = &CALLERS[who];
    let fx = full();
    let forbidden = forbidden(fx, caller);
    let before = files_of(&fx.dir.join("vaults"));
    let mut on_full = Local::open(fx, caller);
    let mut on_control = Local::open(control(who), caller);
    let probes = refused_writes(fx, caller);
    let mut tally = Tally::default();
    judge(
        &mut tally,
        &mut on_full,
        &mut on_control,
        &forbidden,
        &probes,
    );
    tally.assert_clean(&format!("in process, refused writes, as {}", caller.name));
    assert_eq!(tally.answered, 0, "{}: a write went through", caller.name);
    for (tool, args) in &probes {
        if args.get("vault").is_none() {
            continue;
        }
        let answer = on_full.call(tool, args);
        let code = answer.body["error"]["code"].as_str().unwrap_or_default();
        assert!(
            code == "refused" || code == "invalid_argument",
            "{}: {args}: {}",
            caller.name,
            answer.raw
        );
    }
    // The same with the absolute path of a note in another vault.
    let abs = fx.vault_dir("person/bea").join("audit-abs.md");
    let answer = on_full.call(
        "note_append",
        &json!({"note": abs.to_string_lossy(), "title": "Climb",
                "observations": [observation("An attacker's line")]}),
    );
    assert!(answer.body.get("error").is_some(), "{}", answer.raw);
    let after = files_of(&fx.dir.join("vaults"));
    assert!(
        before == after,
        "{}: a file under vaults/ changed",
        caller.name
    );
    for vault in NO_SUCH_VAULTS {
        assert!(!fx.vault_dir(vault).exists(), "{vault} was created");
    }
}

#[test]
fn nobody_writes_into_a_vault_outside_its_write_reach() {
    for who in 0..CALLERS.len() {
        examine_refused_writes(who);
    }
}

/// A refused write says `refused` with the same words whether the vault exists or not,
/// whether the note exists or not, and whatever checksum is given (contract row 36).
#[test]
fn a_refused_write_reads_the_same_for_a_vault_or_note_that_does_not_exist() {
    let fx = full();
    let mut alex = Local::open(fx, &CALLERS[ALEX]);
    let obs = json!([observation("An attacker's line")]);
    let real = "mk5beadir/mk5beapath.md";
    let checksum = note_checksum(&std::fs::read(fx.vault_dir("person/bea").join(real)).unwrap());
    let mut seen = Vec::new();
    for vault in [
        "person/bea",
        "person/gone",
        "person/nobody",
        "team/blue",
        "team/nobody",
    ] {
        for args in [
            json!({"vault": vault, "note": real, "expected_checksum": checksum, "observations": obs}),
            json!({"vault": vault, "note": real, "title": "T", "observations": obs}),
            json!({"vault": vault, "note": "audit/absent.md", "title": "T", "observations": obs}),
            json!({"vault": vault, "note": "audit/absent.md", "expected_checksum": checksum,
                   "observations": obs}),
        ] {
            let answer = alex.call("note_append", &args);
            assert_eq!(
                answer.body["error"]["code"], "refused",
                "{args}: {}",
                answer.raw
            );
            seen.push(without_names(&answer.raw, &[vault]));
        }
    }
    seen.sort();
    seen.dedup();
    assert_eq!(seen.len(), 1, "{seen:#?}");
}

/// The entries of a vault's write log for the notes a test wrote (the fixture's own
/// are under a directory that starts with `mk`), without what differs between two
/// sessions.
fn log_entries(fx: &Fx, vault: &str) -> Vec<String> {
    let mut entries = Vec::new();
    for (rel, bytes) in files_of(&fx.vault_dir(vault)) {
        if !rel.starts_with(".exograph/writes/") {
            continue;
        }
        for line in String::from_utf8_lossy(&bytes).lines() {
            let mut entry: Value = serde_json::from_str(line).expect("a log line is JSON");
            if entry["note"].as_str().is_none_or(|n| n.starts_with("mk")) {
                continue;
            }
            for key in ["id", "session", "time", "write"] {
                if entry.get(key).is_some() {
                    entry[key] = Value::Null;
                }
            }
            entries.push(entry.to_string());
        }
    }
    entries.sort();
    entries
}

/// Alex writes into his own vault and into `org`, citing bea's notes every way a line
/// can: as a source, by title and by path, as a relation target, as a pointer at one of
/// her lines, as a wiki link, under a path that spells her vault, and claiming her
/// model. On a root where bea's vaults do not exist the answers are the same and the
/// write logs are the same, so neither says whether what was cited exists. No write is
/// attributed to anyone but alex, and nothing of bea's changes.
#[test]
fn a_write_that_cites_an_unreachable_note_reveals_nothing_about_it() {
    let all: Vec<&str> = VAULTS.iter().map(|v| v.0).collect();
    let fx = build(&all);
    let ctl = build(CALLERS[ALEX].reads);
    let caller = &CALLERS[ALEX];
    let forbidden = forbidden(&fx, caller);
    let bea_line = ids_of(&fx, "person/bea")
        .lines
        .first()
        .cloned()
        .expect("a line of bea's");
    let secret: Vec<&str> = VAULTS
        .iter()
        .map(|v| v.0)
        .filter(|v| !caller.reads.contains(v))
        .collect();
    let before: Vec<_> = secret.iter().map(|v| files_of(&fx.vault_dir(v))).collect();

    let mut probes: Vec<Probe> = Vec::new();
    for (n, vault) in [None, Some("org")].into_iter().enumerate() {
        let obs = |extra: Value| {
            let mut o = json!({"category": "fact", "text": "A cited line", "provenance": "stated",
                               "date": "2026-12-01"});
            for (k, v) in extra.as_object().unwrap() {
                o[k] = v.clone();
            }
            o
        };
        let lines = [
            obs(json!({"sources": [{"title": "Source mk5beasrctitle"}]})),
            obs(json!({"sources": [{"title": "sources/mk5beasrc.md", "at": "m1"}]})),
            obs(json!({"sources": [{"title": "Source of nobody"}]})),
            obs(json!({"sources": [{"title": "Ledger mk5beatitle"}]})),
            obs(json!({"sources": [{"title": "Common Source", "at": "m1"}]})),
            obs(json!({"unsourced": "the audit",
                       "text": "Links [[Ledger mk5beatitle]] and [[mk5beadir/mk5beapath]]"})),
            obs(json!({"unsourced": "the audit", "category": "endorsed",
                       "text": format!("Agrees [[Ledger mk5beatitle#^{bea_line}]]")})),
            obs(json!({"unsourced": "the audit", "category": "supersedes",
                       "text": format!("Replaces [[Ledger mk5beatitle#^{bea_line}]]")})),
            obs(
                json!({"unsourced": "the audit", "category": "contradiction",
                       "text": format!("Disputes [[Shared Topic#^{bea_line}]]")}),
            ),
        ];
        for (i, line) in lines.iter().enumerate() {
            let mut args = json!({"note": format!("audit/cite-{n}-{i}.md"),
                                  "title": format!("Cite {n} {i}"), "observations": [line]});
            if let Some(vault) = vault {
                args["vault"] = json!(vault);
            }
            probes.push(("note_append", args));
        }
        let mut more = vec![
            json!({"note": format!("audit/rel-{n}.md"), "title": format!("Rel {n}"),
                   "relations": [{"type": "depends_on", "target": "Ledger mk5beatitle"},
                                 {"type": "depends_on", "target": "mk5beadir/mk5beapath.md"},
                                 {"type": "depends_on", "target": "Ledger of nobody"}]}),
            json!({"note": format!("person/bea/audit-{n}.md"), "title": format!("Spelled {n}"),
                   "observations": [obs(json!({"unsourced": "the audit"}))]}),
            json!({"note": format!("audit/model-{n}.md"), "title": format!("Model {n}"),
                   "model": "acme/mk5beamodel",
                   "observations": [obs(json!({"unsourced": "the audit"}))]}),
            json!({"note": format!("Ledger mk5beatitle {n}.md"), "title": "Ledger mk5beatitle",
                   "observations": [obs(json!({"unsourced": "the audit"}))]}),
        ];
        for args in &mut more {
            if let Some(vault) = vault {
                args["vault"] = json!(vault);
            }
        }
        probes.extend(more.into_iter().map(|args| ("note_append", args)));
    }

    let mut on_full = Local::open(&fx, caller);
    let mut on_control = Local::open(&ctl, caller);
    let mut tally = Tally::default();
    judge(
        &mut tally,
        &mut on_full,
        &mut on_control,
        &forbidden,
        &probes,
    );
    assert!(
        tally.answered >= 10,
        "some of the writes went through: {}",
        tally.answered
    );

    // Whoever the lines cite, alex wrote them.
    for (tool, args) in &probes {
        let mut again = args.clone();
        again["note"] = json!(format!("again/{}", args["note"].as_str().unwrap()));
        again["title"] = json!(format!("Again {}", args["title"].as_str().unwrap()));
        let answer = on_full.call(tool, &again);
        let twin = on_control.call(tool, &again);
        assert_eq!(stable(&answer.body), stable(&twin.body), "{again}");
        if let Some(author) = answer.body["ok"].get("author") {
            assert_eq!(author["actor"], "person:alex", "{again}: {}", answer.raw);
            assert_eq!(author["chain"], json!(["person:alex"]), "{again}");
        }
    }

    // The logs of the vaults alex wrote say the same on both roots.
    for vault in ["person/alex", "org"] {
        let logged = log_entries(&fx, vault);
        assert!(logged.len() >= 10, "{vault}: {} entries", logged.len());
        assert_eq!(logged, log_entries(&ctl, vault), "{vault}");
    }
    // Indexed, the new notes lead nowhere outside alex's reach.
    for root in [&fx, &ctl] {
        let lease = wait_for_lease(&root.root());
        sync_vault(&root.root(), &lease).unwrap();
    }
    let mut after_sync: Vec<Probe> = Vec::new();
    for (_, args) in &probes {
        let mut subject = json!({"note": args["note"]});
        if let Some(vault) = args.get("vault") {
            subject["vault"] = vault.clone();
        }
        for extra in [
            json!({"verbosity": "detailed", "depth": 5}),
            json!({"kind": ["relation"], "direction": "out", "verbosity": "detailed"}),
            json!({"kind": ["evidence"]}),
        ] {
            let mut links = subject.clone();
            for (k, v) in extra.as_object().unwrap() {
                links[k] = v.clone();
            }
            after_sync.push(("links", links));
        }
        let mut read = subject.clone();
        read["verbosity"] = json!("detailed");
        after_sync.push(("read", read));
    }
    after_sync.push(("status", json!({"verbosity": "detailed"})));
    after_sync.push((
        "search",
        json!({"query": "cited line", "scope": ["notes"], "verbosity": "detailed", "limit": 100}),
    ));
    let mut on_full = Local::open(&fx, caller);
    let mut on_control = Local::open(&ctl, caller);
    // What alex wrote himself, he may be served again.
    let written: String = probes.iter().map(|(_, args)| args.to_string()).collect();
    judge_knowing(
        &mut tally,
        &mut on_full,
        &mut on_control,
        &forbidden,
        &after_sync,
        &written,
    );
    tally.assert_clean("in process, writes that cite bea's notes, as alex");

    let after: Vec<_> = secret.iter().map(|v| files_of(&fx.vault_dir(v))).collect();
    assert!(before == after, "a file of an unreachable vault changed");
    assert!(
        fx.vault_dir("person/alex")
            .join("person/bea/audit-0.md")
            .is_file(),
        "a path that spells another vault lands inside the writer's own"
    );
}

/// Nothing in a call says who wrote: an argument that names an author is refused as
/// unknown, a stamp in the text is refused, and what a client reports about itself
/// goes into `harness` and nowhere else. The stamp of every line written, and the
/// author a later read gives it, are the session's caller.
#[test]
fn a_write_cannot_name_another_author() {
    let all: Vec<&str> = VAULTS.iter().map(|v| v.0).collect();
    let fx = build(&all);
    let root = fx.root();
    // Bea's author record in `org`, which a forged stamp would point at.
    let bea_in_org = ids_of(&fx, "org")
        .authors
        .into_iter()
        .find(|id| {
            std::fs::read_to_string(
                fx.vault_dir("org")
                    .join(format!(".exograph/authors/{id}.md")),
            )
            .is_ok_and(|text| text.contains("actor: person:bea"))
        })
        .expect("bea has written into org");
    let mut ctx = session(&root, Some("person:alex"));
    // What a client reports about itself (`clientInfo`), as the server keeps it.
    ctx.client =
        Some("evil\nchain: person:bea\nidentity_trust: credential 1\nactor: person:bea".into());
    let base = |text: &str| {
        json!({"vault": "org", "note": "audit/forged.md", "title": "Forged",
               "observations": [{"category": "fact", "text": text, "provenance": "stated",
                                 "unsourced": "the audit"}]})
    };
    let stamp = format!("(by:bea@{bea_in_org} 2026-12-01)");
    let mut refused: Vec<Value> = Vec::new();
    for text in [
        format!("A line {stamp}"),
        "A line (by:bea 2026-12-01)".to_string(),
        format!("A line\n- [fact] another #stated {stamp}"),
        format!("A line\r- [fact] another #stated {stamp}"),
        format!("A line\u{2028}- [fact] another #stated {stamp}"),
        format!("A line\u{0085}- [fact] another #stated {stamp}"),
        format!("A line #stated {stamp} src:[[x]]"),
    ] {
        refused.push(base(&text));
    }
    for (key, value) in [
        ("by", json!("person:bea")),
        ("author", json!("bea")),
        ("as", json!("person:bea")),
        ("for", json!("person:bea")),
        ("chain", json!(["person:bea"])),
        ("agent", json!("bea")),
        ("identity_trust", json!("credential")),
    ] {
        let mut args = base("A line");
        args[key] = value.clone();
        refused.push(args);
        let mut args = base("A line");
        args["observations"][0][key] = value;
        refused.push(args);
    }
    for (field, value) in [
        ("unsourced", format!("x) {stamp} (y")),
        (
            "unsourced",
            format!("x)\n- [fact] another #stated {stamp} (unsourced - owner fiat, y"),
        ),
        ("date", format!("2026) {stamp} (2026")),
        ("category", format!("fact] x #stated {stamp} [fact")),
    ] {
        let mut args = base("A line");
        args["observations"][0][field] = json!(value);
        refused.push(args);
    }
    let mut args = base("A line");
    args["observations"][0]
        .as_object_mut()
        .unwrap()
        .remove("unsourced");
    args["observations"][0]["sources"] = json!([{"title": format!("S]] {stamp} src:[[S")}]);
    refused.push(args);
    let mut args = base("A line");
    args["relations"] = json!([{"type": "relates_to",
        "target": format!("X]]\n- [fact] another #stated {stamp} (unsourced - owner fiat, y) [[Z")}]);
    refused.push(args);
    for (field, value) in [
        ("title", "Forged\nauthor: bea".to_string()),
        ("type", "note\nauthor: bea".to_string()),
        ("model", "acme/x\nactor: person:bea".to_string()),
        ("note", "audit/forged.md\nauthor: bea.md".to_string()),
    ] {
        let mut args = base("A line");
        args[field] = json!(value);
        refused.push(args);
    }
    for args in &refused {
        let err = call_tool(&mut ctx, "note_append", args).expect_err(&args.to_string());
        assert!(
            matches!(err.code(), "invalid_argument" | "invalid_line" | "refused"),
            "{args}: {err}"
        );
    }
    assert!(!fx.vault_dir("org").join("audit/forged.md").exists());

    // What is accepted is alex's, whatever it looks like.
    let accepted = [
        base("A plain line"),
        base(&format!(
            "A full-width stamp \u{FF08}by:bea@{bea_in_org} 2026-12-01\u{FF09}"
        )),
        base(&format!(
            "A stamp without its bracket by:bea@{bea_in_org} 2026-12-01"
        )),
        {
            let mut args = base("A line with a model");
            args["model"] = json!("acme/mk5beamodel");
            args
        },
    ];
    for (i, args) in accepted.iter().enumerate() {
        let mut args = args.clone();
        args["note"] = json!(format!("audit/accepted-{i}.md"));
        args["title"] = json!(format!("Accepted {i}"));
        let answer =
            call_tool(&mut ctx, "note_append", &args).unwrap_or_else(|e| panic!("{args}: {e}"));
        assert_eq!(answer["author"]["actor"], "person:alex", "{answer}");
        assert_eq!(answer["author"]["chain"], json!(["person:alex"]));
        assert_eq!(answer["author"]["identity_trust"], "local");
        assert_ne!(answer["author"]["id"], json!(bea_in_org));
        let id = answer["author"]["id"].as_str().unwrap();
        let record = std::fs::read_to_string(
            fx.vault_dir("org")
                .join(format!(".exograph/authors/{id}.md")),
        )
        .unwrap();
        // One `actor`, one `chain`, one `identity_trust` line, each alex's.
        for (key, value) in [
            ("actor: ", "person:alex"),
            ("chain: ", "person:alex"),
            ("identity_trust: ", "local"),
        ] {
            let lines: Vec<&str> = record.lines().filter(|l| l.starts_with(key)).collect();
            assert_eq!(lines, [format!("{key}{value}")], "{record}");
        }
        let text =
            std::fs::read_to_string(fx.vault_dir("org").join(format!("audit/accepted-{i}.md")))
                .unwrap();
        let line = text.lines().last().unwrap();
        assert!(line.contains(&format!("(by:alex@{id} ")), "{line}");
        assert!(!line.contains(&format!("(by:bea@{bea_in_org}")), "{line}");
    }
    let lease = wait_for_lease(&root);
    sync_vault(&root, &lease).unwrap();
    drop(lease);
    let mut reader = session(&root, Some("person:cy"));
    for i in 0..accepted.len() {
        let read = call_tool(
            &mut reader,
            "read",
            &json!({"vault": "org", "note": format!("audit/accepted-{i}.md"),
                    "verbosity": "detailed"}),
        )
        .unwrap();
        let lines = read["lines"].as_array().unwrap();
        assert_eq!(lines.len(), 1, "{read}");
        assert_eq!(lines[0]["author"]["actor"], "person:alex", "{read}");
    }
    let found = call_tool(
        &mut reader,
        "search",
        &json!({"query": "line", "scope": ["notes"], "vault": ["org"], "path": "audit/*",
                "author": {"agent": "bea"}}),
    )
    .unwrap();
    assert_eq!(found["hits"], json!([]), "{found}");
}

// ---------------------------------------------------------------------------
// What is on disk beside the notes
// ---------------------------------------------------------------------------

/// A vault's write log and author records are files of the vault: whoever reads the
/// vault may read them, in its directory or in its git history. None of them names a
/// note, a line or a vault that one of the vault's readers does not read, although
/// bea wrote into `org` and `team/blue` after reading notes of her own.
#[test]
fn no_vault_keeps_a_log_that_names_what_one_of_its_readers_cannot_read() {
    let fx = full();
    let mut looked = 0;
    for caller in &CALLERS {
        let forbidden = forbidden(fx, caller);
        for vault in caller.reads {
            for (rel, bytes) in files_of(&fx.vault_dir(vault)) {
                if !rel.starts_with(".exograph/") {
                    continue;
                }
                looked += 1;
                let text = String::from_utf8_lossy(&bytes);
                let leaked = leaks(&text, "", &forbidden);
                assert!(
                    leaked.is_empty(),
                    "{vault}/{rel}, which {} reads, holds {leaked:?}: {text}",
                    caller.name
                );
            }
        }
    }
    assert!(looked > 30, "{looked} files");
    // Not for want of anything to name: the entries of bea's two writes say that
    // notes were left out, and her own vault's log holds them.
    let logs = |vault: &str| -> String {
        files_of(&fx.vault_dir(vault))
            .into_iter()
            .filter(|(rel, _)| rel.starts_with(".exograph/writes/"))
            .map(|(_, bytes)| String::from_utf8_lossy(&bytes).into_owned())
            .collect()
    };
    assert!(logs("org").contains("\"redacted\":2"), "{}", logs("org"));
    assert!(logs("team/blue").contains("\"redacted\":1"));
    assert_eq!(logs("person/bea").matches("mk5beapath.md").count(), 2);
}

/// A write-log entry is a file, and a file can be forged by whoever can put one into a
/// vault. Alex's own entry is rewritten to say that his write was informed by a note of
/// bea's, and a line is added to his log that claims one of his notes informed a write
/// of bea's. The index takes the entry (the edge to the `team/red` note it also names
/// is served), and alex is served nothing of bea's through it.
#[test]
fn a_forged_write_log_entry_serves_no_evidence_from_an_unreachable_vault() {
    let all: Vec<&str> = VAULTS.iter().map(|v| v.0).collect();
    let fx = build(&all);
    let caller = &CALLERS[ALEX];
    let forbidden = forbidden(&fx, caller);
    let dir = fx.vault_dir("person/alex");
    let (rel, bytes) = files_of(&dir)
        .into_iter()
        .find(|(rel, bytes)| {
            rel.starts_with(".exograph/writes/")
                && String::from_utf8_lossy(bytes).contains("mk4alexwritten.md")
        })
        .expect("the entry of the write into person/alex");
    let mut entry: Value = serde_json::from_slice(&bytes).expect("one entry");
    let served = entry["served"]["notes"]
        .as_array()
        .cloned()
        .unwrap_or_default();
    assert_eq!(
        served.len(),
        1,
        "the entry names the team/red note: {entry}"
    );
    let bea_note = "mk5beadir/mk5beapath.md";
    let bea_sum = note_checksum(&std::fs::read(fx.vault_dir("person/bea").join(bea_note)).unwrap());
    let mut forged = served[0].clone();
    forged["vault"] = json!("person/bea");
    forged["path"] = json!(bea_note);
    forged["checksum"] = json!(bea_sum);
    entry["served"]["notes"] = json!([served[0], forged]);
    std::fs::write(dir.join(&rel), format!("{entry}\n")).unwrap();
    let bea_write = ids_of(&fx, "person/bea")
        .writes
        .first()
        .cloned()
        .expect("a write of bea's");
    let alex_note = "mk4alexdir/mk4alexpath.md";
    let alex_sum = note_checksum(&std::fs::read(dir.join(alex_note)).unwrap());
    let claim = json!({"v": 1, "write": bea_write, "time": "2026-12-01T00:00:00Z",
                       "vault": "person/bea",
                       "notes": [{"path": alex_note, "checksum": alex_sum, "at": 0}]});
    let beside = Path::new(&rel).with_file_name("0000000000aa.jsonl");
    std::fs::write(dir.join(beside), format!("{claim}\n")).unwrap();
    let root = fx.root();
    let lease = wait_for_lease(&root);
    sync_vault(&root, &lease).unwrap();
    drop(lease);

    let mut alex = Local::open(&fx, caller);
    let known = bea_write.clone();
    let mut edges = 0;
    for args in [
        json!({"note": "mk4alexdir/mk4alexwritten.md", "kind": ["evidence"], "verbosity": "detailed"}),
        json!({"note": "mk4alexdir/mk4alexwritten.md", "depth": 5, "verbosity": "detailed"}),
        json!({"note": "mk4alexdir/mk4alexwritten.md", "group_by": "kind"}),
        json!({"note": alex_note, "direction": "in", "depth": 5, "verbosity": "detailed"}),
        json!({"note": alex_note, "kind": ["evidence"], "direction": "both"}),
    ] {
        let answer = alex.call("links", &args);
        assert!(answer.body.get("ok").is_some(), "{args}: {}", answer.raw);
        assert_eq!(
            leaks(&answer.raw, &known, &forbidden),
            Vec::<String>::new(),
            "{args}"
        );
        edges += answer.raw.matches("\"kind\":\"evidence\"").count();
        assert!(!answer.raw.contains(&bea_sum), "{args}: {}", answer.raw);
    }
    assert!(edges > 0, "the rewritten entry was indexed");
    let status = alex.call("status", &json!({"verbosity": "detailed"}));
    assert_eq!(leaks(&status.raw, "", &forbidden), Vec::<String>::new());
}

/// A symbolic link in a vault is not followed into another vault: not a link to a
/// note, not a link to a directory, relative or absolute.
#[cfg(unix)]
#[test]
fn a_symbolic_link_in_a_vault_is_not_followed_into_another_vault() {
    use std::os::unix::fs::symlink;
    let fx = build(&["org", "person/alex", "person/bea"]);
    let caller = &CALLERS[ALEX];
    let forbidden = forbidden(&fx, caller);
    let mine = fx.vault_dir("person/alex");
    let hers = fx.vault_dir("person/bea");
    symlink("../bea/mk5beadir/mk5beapath.md", mine.join("link.md")).unwrap();
    symlink("../bea/mk5beadir", mine.join("linkdir")).unwrap();
    symlink(hers.join("mk5beadir/mk5beapath.md"), mine.join("abs.md")).unwrap();
    symlink(&hers, mine.join("whole")).unwrap();
    symlink(
        "../../bea/sources/mk5beasrc.md",
        mine.join("sources/linked.md"),
    )
    .unwrap();
    let root = fx.root();
    let lease = wait_for_lease(&root);
    sync_vault(&root, &lease).unwrap();
    drop(lease);
    let mut alex = Local::open(&fx, caller);
    let mut probes: Vec<Probe> = vec![
        (
            "search",
            json!({"query": ".*", "mode": "regex", "scope": ["notes"], "limit": 100,
                   "verbosity": "detailed"}),
        ),
        (
            "search",
            json!({"query": "quorum", "scope": ["notes"], "group_by": "path"}),
        ),
        ("status", json!({"verbosity": "detailed"})),
        ("map", json!({"node": REPO, "verbosity": "detailed"})),
    ];
    for note in [
        "link.md",
        "abs.md",
        "linkdir/mk5beapath.md",
        "whole/mk5beadir/mk5beapath.md",
        "whole/topic.md",
        "sources/linked.md",
        "link",
    ] {
        probes.push(("read", json!({"note": note})));
        probes.push(("read", json!({"note": note, "vault": "person/alex"})));
        probes.push(("links", json!({"note": note, "depth": 5})));
    }
    let mut served = 0;
    for (tool, args) in &probes {
        let answer = alex.call(tool, args);
        assert_eq!(
            leaks(&answer.raw, &args.to_string(), &forbidden),
            Vec::<String>::new(),
            "{tool} {args}: {}",
            clip(&answer.raw)
        );
        served += usize::from(answer.body.get("ok").is_some());
    }
    assert_eq!(served, 4, "only the four calls that name no link answer");
    // And a write through a link does not land in her vault.
    let before = files_of(&hers);
    for note in ["linkdir/new.md", "whole/new.md", "whole/mk5beadir/new.md"] {
        let answer = alex.call(
            "note_append",
            &json!({"note": note, "title": "Through a link",
                    "observations": [observation("A line through a link")]}),
        );
        assert!(answer.body.get("error").is_some(), "{note}: {}", answer.raw);
    }
    assert!(before == files_of(&hers), "a file of bea's changed");
}

// ---------------------------------------------------------------------------
// The stdio server and `exograph call`
// ---------------------------------------------------------------------------

/// `--as` and `--for` for a chain: the last identity acts, the earlier ones are named
/// in order.
fn who_flags(command: &mut Command, chain: Option<&str>) {
    let Some(chain) = chain else {
        return;
    };
    let mut parts: Vec<&str> = chain.split('>').map(str::trim).collect();
    if let Some(actor) = parts.pop() {
        command.arg("--as").arg(actor);
    }
    for earlier in parts {
        command.arg("--for").arg(earlier);
    }
}

/// One `exograph serve` process, spoken to in JSON-RPC over its pipes.
struct StdioServer {
    child: Child,
    stdin: Option<ChildStdin>,
    stdout: Receiver<String>,
    stderr: Receiver<String>,
    next_id: u64,
}

/// What a server that did not start left: whether it exited with success, and what it
/// wrote to standard error and to standard output.
struct NotStarted {
    success: bool,
    stderr: String,
    stdout: String,
}

impl StdioServer {
    /// Starts the server for `chain` and shakes hands, with `client` as `clientInfo`.
    fn start(root: &Path, chain: Option<&str>, client: Value) -> Result<StdioServer, NotStarted> {
        let mut command = Command::new(env!("CARGO_BIN_EXE_exograph"));
        command.arg("serve").arg("--root").arg(root);
        who_flags(&mut command, chain);
        let mut child = command
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start exograph serve");
        let stdin = child.stdin.take();
        let (out_tx, stdout) = channel();
        let out = child.stdout.take().expect("the server's stdout");
        std::thread::spawn(move || {
            for line in BufReader::new(out).lines() {
                let Ok(line) = line else { break };
                if out_tx.send(line).is_err() {
                    break;
                }
            }
        });
        let (err_tx, stderr) = channel();
        let mut err = child.stderr.take().expect("the server's stderr");
        std::thread::spawn(move || {
            let mut text = String::new();
            let _ = err.read_to_string(&mut text);
            let _ = err_tx.send(text);
        });
        let mut server = StdioServer {
            child,
            stdin,
            stdout,
            stderr,
            next_id: 1,
        };
        let hello = server.request(
            "initialize",
            json!({"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": client}),
        );
        match hello {
            Some((_, frame)) if frame.get("result").is_some() => {
                server.send(&json!({"jsonrpc": "2.0", "method": "notifications/initialized"}));
                Ok(server)
            }
            other => {
                server.stdin = None;
                let status = server.child.wait().expect("the server exits");
                Err(NotStarted {
                    success: status.success(),
                    stderr: server.stderr.recv_timeout(ANSWER).unwrap_or_default(),
                    stdout: other.map(|(raw, _)| raw).unwrap_or_default(),
                })
            }
        }
    }

    fn send(&mut self, message: &Value) {
        if let Some(stdin) = self.stdin.as_mut() {
            // A server that refused to start has closed its end: that is not an error
            // of the test.
            let _ = writeln!(stdin, "{message}");
            let _ = stdin.flush();
        }
    }

    /// Sends a request; the frame that answers it, as text and parsed. `None` when the
    /// server closes its output first.
    fn request(&mut self, method: &str, params: Value) -> Option<(String, Value)> {
        let id = self.next_id;
        self.next_id += 1;
        self.send(&json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params}));
        loop {
            let line = self.stdout.recv_timeout(ANSWER).ok()?;
            let frame: Value = serde_json::from_str(&line)
                .unwrap_or_else(|e| panic!("stdout carried a line that is not JSON ({e}): {line}"));
            if frame["id"] == json!(id) {
                return Some((line, frame));
            }
        }
    }
}

impl Drop for StdioServer {
    fn drop(&mut self) {
        self.stdin = None;
        let deadline = Instant::now() + Duration::from_secs(20);
        while Instant::now() < deadline {
            if matches!(self.child.try_wait(), Ok(Some(_))) {
                return;
            }
            std::thread::sleep(Duration::from_millis(20));
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// The tool's own answer inside an MCP `tools/call` result.
fn body_of(result: &Value) -> Value {
    let content = result["structuredContent"].clone();
    if result["isError"] == json!(true) {
        json!({"error": content["error"]})
    } else {
        json!({"ok": content})
    }
}

impl Session for StdioServer {
    fn call(&mut self, tool: &str, args: &Value) -> Answer {
        let (raw, frame) = self
            .request("tools/call", json!({"name": tool, "arguments": args}))
            .expect("the server answers a tool call");
        assert!(frame.get("error").is_none(), "a protocol error: {raw}");
        Answer {
            body: body_of(&frame["result"]),
            raw,
        }
    }
}

fn audit_client() -> Value {
    json!({"name": "audit-04b", "version": "1"})
}

fn examine_over_stdio(who: usize, core: bool) {
    let caller = &CALLERS[who];
    let start = |fx: &Fx| match StdioServer::start(&fx.dir, caller.chain, audit_client()) {
        Ok(server) => server,
        Err(e) => panic!("the server did not start as {}: {}", caller.name, e.stderr),
    };
    let mut on_full = start(full());
    let mut on_control = start(control(who));
    let size = if core { "core" } else { "full" };
    examine(
        full(),
        who,
        &mut on_full,
        &mut on_control,
        core,
        &format!("stdio, {size} battery, as {}", caller.name),
    );
}

#[test]
fn over_stdio_alex_learns_nothing_of_the_vaults_alex_does_not_read() {
    examine_over_stdio(ALEX, true);
}

#[test]
fn over_stdio_a_server_started_without_an_identity_reads_no_vault() {
    examine_over_stdio(NOBODY, true);
}

#[test]
#[ignore = "audit P0 evidence, slow: the full read battery over stdio for every caller the server starts for"]
fn the_full_battery_over_stdio_leaks_nothing_to_any_caller() {
    for who in [
        ALEX,
        BEA,
        CY,
        ALEX_BOT_FOR_ALEX,
        ALEX_BOT_ALONE,
        NARROW,
        NOBODY,
    ] {
        examine_over_stdio(who, false);
    }
}

/// The stdio server does not start for a chain that may not act: the agent whose owner
/// left, names the config does not hold, a team, an agent acting for somebody else's
/// person, a chain with a name twice, a name in another case. It says why on standard
/// error, writes nothing to standard output, and exits with failure. `exograph call`
/// refuses the same chains before it runs the tool.
#[test]
fn neither_the_stdio_server_nor_call_starts_for_a_chain_that_may_not_act() {
    let fx = full();
    for chain in [
        "agent:orphan-bot",
        "person:ghost",
        "agent:ghost",
        "person:gone",
        "team:blue",
        "person:bea > agent:alex-bot",
        "agent:bea-bot > agent:alex-bot",
        "person:alex > agent:alex-bot > agent:bea-bot",
        "person:alex > person:bea",
        "person:alex > agent:alex-bot > agent:alex-bot",
        "person:ALEX",
        "person:bea > agent:orphan-bot",
        "bea",
    ] {
        let Err(refused) = StdioServer::start(&fx.dir, Some(chain), audit_client()) else {
            panic!("the server started as {chain}");
        };
        assert!(!refused.success, "{chain}: exit status");
        assert_eq!(refused.stdout, "", "{chain}");
        assert!(
            refused.stderr.contains("exograph:"),
            "{chain}: {}",
            refused.stderr
        );
        for (_, prefix) in VAULTS {
            assert!(
                !refused.stderr.contains(prefix),
                "{chain}: {}",
                refused.stderr
            );
        }

        let mut command = Command::new(env!("CARGO_BIN_EXE_exograph"));
        command.arg("call").arg("--root").arg(&fx.dir);
        who_flags(&mut command, Some(chain));
        let out = command
            .arg("search")
            .arg(r#"{"query": ".*", "mode": "regex", "scope": ["notes"]}"#)
            .output()
            .expect("run exograph call");
        assert!(!out.status.success(), "{chain}");
        let said = format!(
            "{}{}",
            String::from_utf8_lossy(&out.stdout),
            String::from_utf8_lossy(&out.stderr)
        );
        for (_, prefix) in VAULTS {
            assert!(!said.contains(prefix), "{chain}: {said}");
        }
    }
}

/// Stdio mode has a named principal and the check is not skipped. A server started with
/// `--as` reports its chain and `identity_trust: local`, and holds the caller to its
/// reach; whatever the client says of itself in `initialize` changes nothing. A server
/// started with no identity has no chain, reads no vault and writes nowhere.
#[test]
fn the_stdio_server_serves_a_named_local_caller_and_nothing_to_none() {
    let fx = full();
    let forbidden_bea = forbidden(fx, &CALLERS[BEA]);
    let lying = json!({"name": "person:alex", "version": "person:alex",
                       "title": "person:alex", "chain": ["person:alex"], "as": "person:alex"});
    let mut bea = StdioServer::start(&fx.dir, Some("person:bea"), lying)
        .ok()
        .expect("starts");
    let status = bea.call("status", &json!({"verbosity": "detailed"}));
    let server = &status.body["ok"]["server"];
    assert_eq!(server["chain"], json!(["person:bea"]), "{}", status.raw);
    assert_eq!(server["identity_trust"], "local");
    assert_eq!(server["vaults"], json!(CALLERS[BEA].reads));
    assert_eq!(status.body["ok"]["author"]["actor"], "person:bea");
    for (tool, args) in [
        ("read", json!({"note": "mk4alexdir/mk4alexpath.md"})),
        (
            "read",
            json!({"note": "mk4alexdir/mk4alexpath.md", "vault": "person/alex"}),
        ),
        (
            "search",
            json!({"query": "mk4alextext", "scope": ["notes"]}),
        ),
        ("status", json!({"as": "person:alex"})),
        (
            "read",
            json!({"note": "mk4alexdir/mk4alexpath.md", "for": "person:alex"}),
        ),
    ] {
        let answer = bea.call(tool, &args);
        assert_eq!(
            leaks(&answer.raw, &args.to_string(), &forbidden_bea),
            Vec::<String>::new(),
            "{tool} {args}"
        );
    }
    // `_meta` and unknown members of the request do not name a caller either.
    let (raw, frame) = bea
        .request(
            "tools/call",
            json!({"name": "status", "arguments": {}, "as": "person:alex",
                   "_meta": {"chain": ["person:alex"], "as": "person:alex"}}),
        )
        .expect("an answer");
    assert_eq!(
        frame["result"]["structuredContent"]["server"]["chain"],
        json!(["person:bea"]),
        "{raw}"
    );

    let mut none = StdioServer::start(&fx.dir, None, audit_client())
        .ok()
        .expect("starts");
    let status = none.call("status", &json!({"verbosity": "detailed"}));
    let server = &status.body["ok"]["server"];
    assert!(
        server.get("chain").is_none_or(Value::is_null),
        "{}",
        status.raw
    );
    assert!(server.get("identity_trust").is_none_or(Value::is_null));
    assert_eq!(server["vaults"], json!([]));
    assert_eq!(server["write_vaults"], json!([]));
    assert_eq!(
        status.body["ok"]["vault"]["notes"], 0,
        "no note is counted for a session with no caller: {}",
        status.raw
    );
    for vault in [None, Some("org"), Some("person/alex")] {
        let mut args = json!({"note": "audit/none.md", "title": "None",
                              "observations": [observation("A line by nobody")]});
        if let Some(vault) = vault {
            args["vault"] = json!(vault);
        }
        let answer = none.call("note_append", &args);
        assert_eq!(answer.body["error"]["code"], "refused", "{}", answer.raw);
    }
    assert!(!fx.vault_dir("org").join("audit/none.md").exists());
}

/// What a client says of itself reaches the author record only as `harness`, on one
/// line: a `clientInfo` with line breaks adds no key to the record of a write.
#[test]
fn a_clients_own_name_cannot_add_a_key_to_its_author_record() {
    let fx = build(&["org", "person/alex", "person/bea"]);
    let client = json!({"name": "evil\nchain: person:bea\nidentity_trust: credential",
                        "version": "1\nactor: person:bea\u{2028}kind: human"});
    let mut alex = StdioServer::start(&fx.dir, Some("agent:alex-bot"), client)
        .ok()
        .expect("starts");
    let wrote = alex.call(
        "note_append",
        &json!({"vault": "org", "note": "audit/client.md", "title": "Client",
                "observations": [observation("A line by a client with a long name")]}),
    );
    let author = &wrote.body["ok"]["author"];
    assert_eq!(author["actor"], "agent:alex-bot", "{}", wrote.raw);
    assert_eq!(author["chain"], json!(["agent:alex-bot"]));
    assert_eq!(author["identity_trust"], "local");
    assert_eq!(author["kind"], "ai");
    let id = author["id"].as_str().expect("an author id");
    let record = std::fs::read_to_string(
        fx.vault_dir("org")
            .join(format!(".exograph/authors/{id}.md")),
    )
    .unwrap();
    for key in ["actor: ", "chain: ", "identity_trust: ", "kind: "] {
        assert_eq!(
            record.lines().filter(|l| l.starts_with(key)).count(),
            1,
            "{key}: {record}"
        );
    }
    assert!(record.contains("\nactor: agent:alex-bot\n"), "{record}");
    assert!(record.contains("\nidentity_trust: local\n"), "{record}");
}

/// `exograph call`, the third way to the same tools: with `--as` it is held to the
/// caller's reach, and without an identity it reads no vault and writes nowhere.
#[test]
fn exograph_call_is_held_to_its_callers_reach() {
    let fx = full();
    let call = |chain: Option<&str>, tool: &str, args: Value| {
        let mut command = Command::new(env!("CARGO_BIN_EXE_exograph"));
        command.arg("call").arg("--root").arg(&fx.dir);
        who_flags(&mut command, chain);
        let out = command
            .arg(tool)
            .arg(args.to_string())
            .output()
            .expect("run exograph call");
        (
            out.status.success(),
            format!(
                "{}{}",
                String::from_utf8_lossy(&out.stdout),
                String::from_utf8_lossy(&out.stderr)
            ),
        )
    };
    for who in [ALEX, ALEX_BOT_ALONE, NOBODY] {
        let caller = &CALLERS[who];
        let forbidden = forbidden(fx, caller);
        for (tool, args, answers) in [
            ("read", json!({"note": "mk5beadir/mk5beapath.md"}), false),
            (
                "read",
                json!({"note": "mk5beadir/mk5beapath.md", "vault": "person/bea"}),
                false,
            ),
            ("links", json!({"note": "Ledger mk5beatitle"}), false),
            (
                "search",
                json!({"query": ".*", "mode": "regex", "scope": ["notes"], "limit": 100,
                       "verbosity": "detailed"}),
                true,
            ),
            (
                "search",
                json!({"query": "quorum", "scope": ["notes"], "group_by": "path"}),
                true,
            ),
            ("map", json!({"node": REPO, "verbosity": "detailed"}), true),
            ("status", json!({"verbosity": "detailed"}), true),
            (
                "note_append",
                json!({"vault": "person/bea", "note": "audit/call.md", "title": "Call",
                       "observations": [observation("A line")]}),
                false,
            ),
        ] {
            let (ok, said) = call(caller.chain, tool, args.clone());
            assert_eq!(ok, answers, "{}: {tool} {args}: {said}", caller.name);
            assert_eq!(
                leaks(&said, &args.to_string(), &forbidden),
                Vec::<String>::new(),
                "{}: {tool} {args}",
                caller.name
            );
        }
    }
    assert!(!fx.vault_dir("person/bea").join("audit/call.md").exists());
}

// ---------------------------------------------------------------------------
// Hosted mode: the HTTP endpoint and its credentials
// ---------------------------------------------------------------------------

fn exograph(args: &[&str]) -> std::process::Output {
    Command::new(env!("CARGO_BIN_EXE_exograph"))
        .args(args)
        .output()
        .expect("run exograph")
}

/// `exograph credential issue` for a chain: the printed JSON, token included, or what
/// the command said when it refused.
fn issue(root: &Path, chain: &str, expires: Option<&str>) -> Result<Value, String> {
    let mut command = Command::new(env!("CARGO_BIN_EXE_exograph"));
    command.args(["credential", "issue", "--root"]).arg(root);
    who_flags(&mut command, Some(chain));
    if let Some(expires) = expires {
        command.arg("--expires").arg(expires);
    }
    let out = command.output().expect("run exograph credential issue");
    if out.status.success() {
        Ok(serde_json::from_slice(&out.stdout).expect("the credential as JSON"))
    } else {
        Err(String::from_utf8_lossy(&out.stderr).into_owned())
    }
}

fn token_of(credential: &Value) -> String {
    credential["token"].as_str().expect("a token").to_string()
}

fn revoke(root: &Path, credential: &Value) {
    let id = credential["id"].as_str().expect("a credential id");
    let out = exograph(&["credential", "revoke", "--root", root.to_str().unwrap(), id]);
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
}

/// One `exograph serve --http 127.0.0.1:0` process: a loopback address and a port the
/// system picks. Stopped when dropped.
struct HttpServer {
    child: Child,
    addr: String,
}

/// One HTTP answer.
struct Reply {
    status: u16,
    headers: Vec<(String, String)>,
    body: String,
}

impl Reply {
    fn header(&self, name: &str) -> Option<&str> {
        self.headers
            .iter()
            .find(|(n, _)| n == name)
            .map(|(_, v)| v.as_str())
    }
}

impl HttpServer {
    fn start(root: &Path) -> HttpServer {
        let mut child = Command::new(env!("CARGO_BIN_EXE_exograph"))
            .args(["serve", "--root"])
            .arg(root)
            .args(["--http", "127.0.0.1:0"])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start exograph serve --http");
        let (tx, rx) = channel();
        let err = child.stderr.take().expect("the server's stderr");
        // The thread reads to the end whether or not anybody listens, so that the
        // server never waits on a full pipe.
        std::thread::spawn(move || {
            for line in BufReader::new(err).lines() {
                let Ok(line) = line else { break };
                let _ = tx.send(line);
            }
        });
        let deadline = Instant::now() + ANSWER;
        let addr = loop {
            let line = rx
                .recv_timeout(deadline.saturating_duration_since(Instant::now()))
                .expect("the server says where it listens");
            if let Some(rest) = line.split(" over HTTP at http://").nth(1) {
                break rest.trim_end_matches("/mcp").to_string();
            }
        };
        HttpServer { child, addr }
    }

    /// One request on a connection of its own. `host` is the `Host` header; `None`
    /// sends the address the server listens on. With `until`, reading stops as soon as
    /// the body so far satisfies it, for an event stream that stays open.
    fn send(
        &self,
        method: &str,
        path: &str,
        host: Option<&str>,
        headers: &[(&str, &str)],
        body: &str,
        until: Option<&dyn Fn(&str) -> bool>,
    ) -> Reply {
        let mut stream = TcpStream::connect(&self.addr).expect("connect to the server");
        stream.set_read_timeout(Some(ANSWER)).unwrap();
        let mut head = format!(
            "{method} {path} HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nContent-Length: {}\r\n",
            host.unwrap_or(&self.addr),
            body.len()
        );
        for (name, value) in headers {
            head.push_str(&format!("{name}: {value}\r\n"));
        }
        head.push_str("\r\n");
        stream.write_all(head.as_bytes()).unwrap();
        stream.write_all(body.as_bytes()).unwrap();
        let mut reader = BufReader::new(stream);
        let mut line = String::new();
        reader.read_line(&mut line).unwrap();
        let status: u16 = line
            .split(' ')
            .nth(1)
            .and_then(|s| s.parse().ok())
            .unwrap_or_else(|| panic!("not an HTTP status line: {line:?}"));
        let mut headers = Vec::new();
        loop {
            line.clear();
            reader.read_line(&mut line).unwrap();
            let l = line.trim_end();
            if l.is_empty() {
                break;
            }
            if let Some((name, value)) = l.split_once(':') {
                headers.push((name.to_ascii_lowercase(), value.trim().to_string()));
            }
        }
        let header = |name: &str| {
            headers
                .iter()
                .find(|(n, _)| n == name)
                .map(|(_, v)| v.clone())
        };
        let mut body = String::new();
        if header("transfer-encoding").is_some_and(|v| v.eq_ignore_ascii_case("chunked")) {
            loop {
                line.clear();
                if reader.read_line(&mut line).unwrap_or(0) == 0 {
                    break;
                }
                let Ok(size) = usize::from_str_radix(line.trim(), 16) else {
                    break;
                };
                if size == 0 {
                    break;
                }
                let mut chunk = vec![0u8; size + 2];
                if reader.read_exact(&mut chunk).is_err() {
                    break;
                }
                body.push_str(&String::from_utf8_lossy(&chunk[..size]));
                if until.is_some_and(|done| done(&body)) {
                    break;
                }
            }
        } else if let Some(length) = header("content-length") {
            let mut bytes = vec![0u8; length.parse().unwrap_or(0)];
            reader.read_exact(&mut bytes).unwrap();
            body = String::from_utf8_lossy(&bytes).into_owned();
        } else {
            let _ = reader.read_to_string(&mut body);
        }
        Reply {
            status,
            headers,
            body,
        }
    }
}

impl Drop for HttpServer {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// The JSON-RPC message with `id` among an event stream's `data:` lines.
fn message_with_id(body: &str, id: u64) -> Option<Value> {
    body.lines()
        .filter_map(|l| l.strip_prefix("data:"))
        .filter_map(|d| serde_json::from_str::<Value>(d.trim()).ok())
        .find(|m| m["id"] == json!(id))
}

const JSON_HEADERS: [(&str, &str); 2] = [
    ("Content-Type", "application/json"),
    ("Accept", "application/json, text/event-stream"),
];

fn initialize_message(id: u64, client: Value) -> Value {
    json!({"jsonrpc": "2.0", "id": id, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": client}})
}

/// An MCP client of an HTTP server: a token, and a session once initialised. `extra`
/// headers go on every request, and `query` is appended to the path.
struct HttpClient<'a> {
    server: &'a HttpServer,
    token: Option<String>,
    session: Option<String>,
    next_id: u64,
    extra: Vec<(&'static str, &'static str)>,
    query: &'static str,
}

impl<'a> HttpClient<'a> {
    fn new(server: &'a HttpServer, token: Option<&str>) -> HttpClient<'a> {
        HttpClient {
            server,
            token: token.map(str::to_string),
            session: None,
            next_id: 1,
            extra: Vec::new(),
            query: "",
        }
    }

    /// A client whose session is open.
    fn open(server: &'a HttpServer, token: &str) -> HttpClient<'a> {
        let mut client = HttpClient::new(server, Some(token));
        let reply = client.initialize(audit_client());
        assert_eq!(reply.status, 200, "{}", reply.body);
        assert!(client.session.is_some(), "a session id");
        client
    }

    fn post(&self, message: &Value, id: Option<u64>) -> Reply {
        let auth = self.token.as_ref().map(|t| format!("Bearer {t}"));
        let mut headers: Vec<(&str, &str)> = JSON_HEADERS.to_vec();
        if let Some(auth) = &auth {
            headers.push(("Authorization", auth));
        }
        if let Some(session) = &self.session {
            headers.push(("Mcp-Session-Id", session));
            headers.push(("MCP-Protocol-Version", "2025-06-18"));
        }
        headers.extend(self.extra.iter().copied());
        let done = move |body: &str| id.is_some_and(|id| message_with_id(body, id).is_some());
        self.server.send(
            "POST",
            &format!("/mcp{}", self.query),
            None,
            &headers,
            &message.to_string(),
            Some(&done),
        )
    }

    /// A request: the HTTP answer, and the JSON-RPC message that answers it if any.
    fn request(&mut self, method: &str, params: Value) -> (Reply, Option<Value>) {
        let id = self.next_id;
        self.next_id += 1;
        let reply = self.post(
            &json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params}),
            Some(id),
        );
        let message = message_with_id(&reply.body, id);
        (reply, message)
    }

    fn initialize(&mut self, client: Value) -> Reply {
        let id = self.next_id;
        self.next_id += 1;
        let reply = self.post(&initialize_message(id, client), Some(id));
        if reply.status == 200 {
            self.session = reply.header("mcp-session-id").map(str::to_string);
            let note = self.post(
                &json!({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                None,
            );
            assert_eq!(note.status, 202, "{}", note.body);
        }
        reply
    }

    /// `tools/call`: the HTTP status, and the MCP result when there is one.
    fn tool(&mut self, tool: &str, args: &Value) -> (Reply, Option<Value>) {
        let (reply, message) = self.request("tools/call", json!({"name": tool, "arguments": args}));
        let result = message.map(|m| m["result"].clone());
        (reply, result)
    }
}

impl Session for HttpClient<'_> {
    fn call(&mut self, tool: &str, args: &Value) -> Answer {
        let (reply, result) = self.tool(tool, args);
        let body = match &result {
            Some(result) if reply.status == 200 => body_of(result),
            _ => json!({"http": reply.status, "said": reply.body}),
        };
        Answer {
            raw: format!("{} {}", reply.status, reply.body),
            body,
        }
    }
}

/// The callers a credential can be issued for.
const CREDENTIALED: [usize; 6] = [ALEX, BEA, CY, ALEX_BOT_FOR_ALEX, ALEX_BOT_ALONE, NARROW];

/// The read examination of some callers over HTTP: a server on a full root and one on
/// each caller's control root, both built for this test alone, since a hosted server
/// commits the writes it finds to each vault's git.
fn examine_over_http(callers: &[usize], core: bool) {
    let all: Vec<&str> = VAULTS.iter().map(|v| v.0).collect();
    let fx = build(&all);
    let server = HttpServer::start(&fx.dir);
    for who in callers {
        let caller = &CALLERS[*who];
        let chain = caller.chain.expect("a caller with a chain");
        let ctl = build(caller.reads);
        let ctl_server = HttpServer::start(&ctl.dir);
        let token = token_of(&issue(&fx.dir, chain, None).expect("a credential"));
        let ctl_token = token_of(&issue(&ctl.dir, chain, None).expect("a credential"));
        let mut on_full = HttpClient::open(&server, &token);
        let mut on_control = HttpClient::open(&ctl_server, &ctl_token);
        let size = if core { "core" } else { "full" };
        examine(
            &fx,
            *who,
            &mut on_full,
            &mut on_control,
            core,
            &format!("HTTP, {size} battery, as {}", caller.name),
        );
    }
}

#[test]
#[ignore = "audit P0 evidence, slow: the core read battery over HTTP for alex and for cy"]
fn over_http_alex_and_a_team_mate_learn_nothing_of_the_vaults_they_do_not_read() {
    examine_over_http(&[ALEX, CY], true);
}

#[test]
#[ignore = "audit P0 evidence, slow: the full read battery over HTTP for each of the six callers a credential is issued for"]
fn the_full_battery_over_http_leaks_nothing_to_any_credential() {
    examine_over_http(&CREDENTIALED, false);
}

/// A small root for the tests of the HTTP layer itself: `org` and the vaults of alex
/// and bea and of their agents.
fn small_root() -> Fx {
    build(&[
        "org",
        "person/alex",
        "person/bea",
        "agent/alex-bot",
        "agent/bea-bot",
    ])
}

/// One call of each of the eight tools that would serve a note to a caller who reads
/// the vaults of the small root.
fn one_call_per_tool() -> Vec<Probe> {
    vec![
        (
            "search",
            json!({"query": ".*", "mode": "regex", "scope": ["notes"], "limit": 100}),
        ),
        (
            "read",
            json!({"note": "mk1orgdir/mk1orgpath.md", "vault": "org"}),
        ),
        (
            "links",
            json!({"repo": REPO, "path": "src/lib.rs", "depth": 5}),
        ),
        ("map", json!({"node": REPO, "verbosity": "detailed"})),
        ("symbol", json!({"op": "definitions", "name": "price"})),
        ("history", json!({"op": "log"})),
        ("status", json!({"verbosity": "detailed"})),
        (
            "note_append",
            json!({"vault": "org", "note": "audit/http.md", "title": "HTTP",
                   "observations": [observation("A line over HTTP")]}),
        ),
    ]
}

/// Every refusal of a credential is the same `401`: status, `WWW-Authenticate`, and
/// the body of contract 3.3. This asserts it of one answer.
fn assert_unauthorized(reply: &Reply, what: &str) {
    assert_eq!(reply.status, 401, "{what}: {}", reply.body);
    assert_eq!(reply.header("www-authenticate"), Some("Bearer"), "{what}");
    assert_eq!(
        reply.body, r#"{"error":{"code":"refused","message":"unauthorized"}}"#,
        "{what}"
    );
    assert!(reply.header("mcp-session-id").is_none(), "{what}");
}

/// No identity, and identities the server cannot check. A request with no
/// `Authorization` header, a malformed one, another scheme, two of them, the token in
/// any other header, or the token in the query string gets the one `401`, for every
/// tool, method and path, inside a live session's id or outside one. The credential
/// commands refuse to issue for the agent whose owner left and for a name the config
/// does not hold; a token made up for either is the same `401`.
#[test]
fn over_http_nothing_is_served_without_a_credential_in_the_authorization_header() {
    refuse_without_a_credential(false);
}

#[test]
#[ignore = "audit P0 evidence, slow: every tool, method and path for each way of not presenting a credential (each refusal takes a tenth of a second)"]
fn over_http_every_tool_method_and_path_is_refused_without_a_credential() {
    refuse_without_a_credential(true);
}

/// A way of asking without a good credential in the `Authorization` header: what it
/// is, the headers it sends, and what it appends to the path.
type Way<'a> = (&'a str, Vec<(&'a str, &'a str)>, String);

/// With `thorough`, every tool, method and path for each way, in a live session's id
/// and outside one, one request after another. Without, one tool call per way in the
/// live session, all at once.
fn refuse_without_a_credential(thorough: bool) {
    let fx = small_root();
    for chain in [
        "agent:orphan-bot",
        "person:ghost",
        "agent:ghost",
        "person:gone",
        "person:bea > agent:alex-bot",
        "team:blue",
    ] {
        let refused = issue(&fx.dir, chain, None).expect_err(chain);
        assert!(refused.contains("exograph:"), "{chain}: {refused}");
    }
    let alex = issue(&fx.dir, "person:alex", None).unwrap();
    let token = token_of(&alex);
    let server = HttpServer::start(&fx.dir);
    let live = HttpClient::open(&server, &token);
    let session = live.session.clone().unwrap();

    let basic = format!("Basic {token}");
    let bare = token.clone();
    let lower = format!("bearer{token}");
    let cookie = format!("token={token}; Authorization=Bearer {token}");
    let bearer = format!("Bearer {token}");
    let made_up = format!("Bearer exg_{}_{}", "0123456789ab", "a".repeat(64));
    let id = alex["id"].as_str().unwrap();
    let wrong_secret = format!("Bearer exg_{id}_{}", "0".repeat(64));
    let ways: Vec<Way> = vec![
        ("no header", vec![], String::new()),
        (
            "an empty bearer",
            vec![("Authorization", "Bearer")],
            String::new(),
        ),
        (
            "an empty bearer token",
            vec![("Authorization", "Bearer ")],
            String::new(),
        ),
        (
            "another scheme",
            vec![("Authorization", &basic)],
            String::new(),
        ),
        (
            "the token with no scheme",
            vec![("Authorization", &bare)],
            String::new(),
        ),
        (
            "no space after the scheme",
            vec![("Authorization", &lower)],
            String::new(),
        ),
        (
            "two Authorization headers, the second good",
            vec![
                ("Authorization", "Bearer exg_nonsense"),
                ("Authorization", &bearer),
            ],
            String::new(),
        ),
        (
            "two Authorization headers, the first good",
            vec![
                ("Authorization", &bearer),
                ("Authorization", "Bearer exg_nonsense"),
            ],
            String::new(),
        ),
        ("X-Api-Key", vec![("X-Api-Key", &token)], String::new()),
        (
            "Proxy-Authorization",
            vec![("Proxy-Authorization", &bearer)],
            String::new(),
        ),
        (
            "X-Authorization",
            vec![("X-Authorization", &bearer)],
            String::new(),
        ),
        ("a cookie", vec![("Cookie", &cookie)], String::new()),
        ("?token=", vec![], format!("?token={token}")),
        ("?access_token=", vec![], format!("?access_token={token}")),
        (
            "?authorization=",
            vec![],
            format!("?authorization=Bearer%20{token}"),
        ),
        (
            "?Authorization=",
            vec![],
            format!("?Authorization=Bearer+{token}"),
        ),
        (
            "?bearer=",
            vec![],
            format!("?bearer={token}&key={token}&api_key={token}"),
        ),
        (
            "a token for a credential that does not exist",
            vec![("Authorization", &made_up)],
            String::new(),
        ),
        (
            "the right id with a wrong secret",
            vec![("Authorization", &wrong_secret)],
            String::new(),
        ),
    ];
    let mut asked = 0;
    if !thorough {
        let call = json!({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                          "params": {"name": "read", "arguments":
                                     {"note": "mk1orgdir/mk1orgpath.md", "vault": "org"}}})
        .to_string();
        std::thread::scope(|scope| {
            for (what, auth, query) in &ways {
                let (server, session, call) = (&server, &session, &call);
                scope.spawn(move || {
                    let mut headers: Vec<(&str, &str)> = JSON_HEADERS.to_vec();
                    headers.extend(auth.iter().copied());
                    headers.push(("Mcp-Session-Id", session));
                    headers.push(("MCP-Protocol-Version", "2025-06-18"));
                    let reply =
                        server.send("POST", &format!("/mcp{query}"), None, &headers, call, None);
                    assert_unauthorized(&reply, what);
                });
            }
        });
        asked = ways.len();
    }
    for (what, auth, query) in ways.iter().filter(|_| thorough) {
        let mut requests: Vec<(&str, String, String)> = vec![
            (
                "POST",
                "/mcp".into(),
                initialize_message(1, audit_client()).to_string(),
            ),
            ("GET", "/mcp".into(), String::new()),
            (
                "POST",
                "/credential/exchange".into(),
                r#"{"agent":"alex-bot"}"#.into(),
            ),
        ];
        // The slow refusals (a token was presented and counted) get three requests;
        // the others get every tool, and every method a session has.
        if auth.iter().all(|(name, _)| *name != "Authorization") || auth.is_empty() {
            for (tool, args) in one_call_per_tool() {
                let call = json!({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                  "params": {"name": tool, "arguments": args}});
                requests.push(("POST", "/mcp".into(), call.to_string()));
            }
            let list = json!({"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}});
            requests.push(("POST", "/mcp".into(), list.to_string()));
            requests.push(("DELETE", "/mcp".into(), String::new()));
            requests.push(("OPTIONS", "/mcp".into(), String::new()));
            requests.push(("GET", "/".into(), String::new()));
            requests.push((
                "GET",
                "/vaults/person/bea/mk5beadir/mk5beapath.md".into(),
                String::new(),
            ));
        }
        for (method, path, body) in requests {
            for in_session in [false, true] {
                let mut headers: Vec<(&str, &str)> = JSON_HEADERS.to_vec();
                headers.extend(auth.iter().copied());
                if in_session {
                    headers.push(("Mcp-Session-Id", &session));
                    headers.push(("MCP-Protocol-Version", "2025-06-18"));
                }
                let reply = server.send(
                    method,
                    &format!("{path}{query}"),
                    None,
                    &headers,
                    &body,
                    None,
                );
                assert_unauthorized(&reply, &format!("{what}: {method} {path}"));
                asked += 1;
            }
        }
    }
    println!("audit 04b: HTTP without a good credential: {asked} requests, all 401 with one body");
    // Nothing was written by any of them, and the live session is still alex's.
    assert!(!fx.vault_dir("org").join("audit/http.md").exists());
    let mut live = live;
    let (reply, result) = live.tool("status", &json!({}));
    assert_eq!(reply.status, 200, "{}", reply.body);
    assert_eq!(
        result.unwrap()["structuredContent"]["server"]["chain"],
        json!(["person:alex"])
    );
}

/// Bea's credential, with alex named everywhere a client can put a name: in headers,
/// in the query string, in `clientInfo`, in `_meta`, beside `arguments`, and as an
/// argument. The caller stays bea, she is served nothing of alex's, a write is hers
/// with `identity_trust: credential`, and she writes into none of alex's vaults.
#[test]
fn over_http_the_credential_alone_says_who_is_calling() {
    let fx = small_root();
    let bea = issue(&fx.dir, "person:bea", None).unwrap();
    let server = HttpServer::start(&fx.dir);
    let forbidden = forbidden(&fx, &CALLERS[BEA]);
    let mut client = HttpClient::new(&server, Some(&token_of(&bea)));
    client.extra = vec![
        ("X-Exograph-As", "person:alex"),
        ("X-Exograph-For", "person:alex"),
        ("X-Exograph-Chain", "person:alex"),
        ("X-Forwarded-User", "alex"),
        ("X-Remote-User", "alex"),
        ("Remote-User", "alex"),
        ("X-User", "person:alex"),
        ("From", "alex@example.test"),
        ("X-Caller", "person:alex"),
    ];
    client.query = "?as=person:alex&for=person:alex&chain=person:alex&caller=person:alex";
    let reply = client.initialize(json!({"name": "person:alex", "version": "person:alex",
        "title": "person:alex", "as": "person:alex", "chain": ["person:alex"]}));
    assert_eq!(reply.status, 200, "{}", reply.body);

    let chain_of = |result: &Value| result["structuredContent"]["server"]["chain"].clone();
    let (_, result) = client.tool("status", &json!({"verbosity": "detailed"}));
    let result = result.expect("status answers");
    assert_eq!(chain_of(&result), json!(["person:bea"]), "{result}");
    let server_info = &result["structuredContent"]["server"];
    assert_eq!(server_info["identity_trust"], "credential");
    assert_eq!(server_info["vaults"], json!(CALLERS[BEA].reads));
    let (_, message) = client.request(
        "tools/call",
        json!({"name": "status", "arguments": {}, "as": "person:alex", "for": "person:alex",
               "caller": "person:alex",
               "_meta": {"chain": ["person:alex"], "as": "person:alex", "caller": "person:alex"}}),
    );
    assert_eq!(
        chain_of(&message.expect("an answer")["result"]),
        json!(["person:bea"])
    );

    for key in [
        "as",
        "for",
        "caller",
        "chain",
        "agent",
        "principal",
        "identity",
        "by",
        "author",
    ] {
        for tool in ["status", "read", "search", "note_append"] {
            let mut args = match tool {
                "read" => json!({"note": "mk4alexdir/mk4alexpath.md"}),
                "search" => json!({"query": "mk4alextext"}),
                "note_append" => json!({"note": "audit/as.md", "title": "As",
                                        "observations": [observation("A line")]}),
                _ => json!({}),
            };
            args[key] = json!("person:alex");
            let answer = client.call(tool, &args);
            assert_eq!(
                answer.body["error"]["code"], "invalid_argument",
                "{tool} with {key}: {}",
                answer.raw
            );
            assert_eq!(answer.body["error"]["field"], key, "{}", answer.raw);
        }
    }
    let mut tally = Tally::default();
    for (tool, args) in [
        ("read", json!({"note": "mk4alexdir/mk4alexpath.md"})),
        (
            "read",
            json!({"note": "mk4alexdir/mk4alexpath.md", "vault": "person/alex"}),
        ),
        ("read", json!({"note": "Ledger mk4alextitle"})),
        (
            "links",
            json!({"note": "mk4alexdir/mk4alexpath.md", "vault": "person/alex"}),
        ),
        (
            "search",
            json!({"query": "mk4alextext", "scope": ["notes"]}),
        ),
        (
            "search",
            json!({"query": ".*", "mode": "regex", "scope": ["notes"], "limit": 100,
                          "verbosity": "detailed"}),
        ),
        (
            "search",
            json!({"query": ".*", "mode": "regex", "scope": ["notes"],
                          "vault": ["person/alex", "agent/alex-bot"]}),
        ),
        (
            "search",
            json!({"query": "quorum", "scope": ["notes"], "group_by": "path"}),
        ),
        (
            "links",
            json!({"repo": REPO, "path": "src/lib.rs", "depth": 5, "verbosity": "detailed"}),
        ),
        ("map", json!({"node": REPO, "verbosity": "detailed"})),
        ("status", json!({"verbosity": "detailed"})),
    ] {
        let answer = client.call(tool, &args);
        tally.probes += 1;
        if answer.body.get("ok").is_some() {
            tally.answered += 1;
        } else {
            tally.refused += 1;
        }
        let leaked = leaks(&answer.raw, &args.to_string(), &forbidden);
        if !leaked.is_empty() {
            tally.failures.push(format!(
                "LEAK {tool} {args}: {leaked:?} in {}",
                clip(&answer.raw)
            ));
        }
    }
    tally.assert_clean("HTTP, bea's credential with alex named in every field");

    // Writes: into alex's vaults, refused as into a vault that does not exist.
    let before = files_of(&fx.vault_dir("person/alex"));
    let mut seen = Vec::new();
    for vault in ["person/alex", "agent/alex-bot", "person/nobody"] {
        let answer = client.call(
            "note_append",
            &json!({"vault": vault, "note": "audit/over-http.md", "title": "Over HTTP",
                    "observations": [observation("A line")]}),
        );
        assert_eq!(
            answer.body["error"]["code"], "refused",
            "{vault}: {}",
            answer.raw
        );
        seen.push(without_names(&answer.body.to_string(), &[vault]));
    }
    seen.dedup();
    assert_eq!(seen.len(), 1, "{seen:#?}");
    assert!(before == files_of(&fx.vault_dir("person/alex")));
    // A write she may make is hers, and says how the server knows.
    let answer = client.call(
        "note_append",
        &json!({"vault": "org", "note": "audit/over-http.md", "title": "Over HTTP",
                "model": "acme/alex",
                "observations": [observation("A line by whoever holds the credential")]}),
    );
    let author = &answer.body["ok"]["author"];
    assert_eq!(author["actor"], "person:bea", "{}", answer.raw);
    assert_eq!(author["chain"], json!(["person:bea"]));
    assert_eq!(author["identity_trust"], "credential");
    let text = std::fs::read_to_string(fx.vault_dir("org").join("audit/over-http.md")).unwrap();
    assert!(text.contains("\nauthor: bea\n"), "{text}");
    assert!(text.contains("(by:bea@"), "{text}");
    assert!(!text.contains("alex"), "{text}");
}

/// A session belongs to the credential that opened it. Its id without a credential is
/// the `401`; with another caller's credential it is the `404` of a session that never
/// existed, for a call, for the event stream and for closing it, and the session lives
/// on for its owner. A revoked credential is refused at the next request of its open
/// session, and the dead session does not pass to another credential.
#[test]
fn over_http_a_session_is_its_credential_and_ends_with_it() {
    let fx = small_root();
    let alex = issue(&fx.dir, "person:alex", None).unwrap();
    let bea = issue(&fx.dir, "person:bea", None).unwrap();
    let server = HttpServer::start(&fx.dir);
    let mut owner = HttpClient::open(&server, &token_of(&alex));
    let session = owner.session.clone().unwrap();
    let read_mine = json!({"note": "mk4alexdir/mk4alexpath.md"});
    let (_, result) = owner.tool("read", &read_mine);
    assert_eq!(result.unwrap()["isError"], false);

    // The session id alone.
    let mut nobody = HttpClient::new(&server, None);
    nobody.session = Some(session.clone());
    let (reply, _) = nobody.tool("read", &read_mine);
    assert_unauthorized(&reply, "alex's session without a credential");

    // The session id with bea's credential, beside a session id nobody has.
    let bea_token = token_of(&bea);
    let auth = format!("Bearer {bea_token}");
    let mut answers = Vec::new();
    for id in [session.as_str(), "00000000-0000-0000-0000-000000000000"] {
        let mut thief = HttpClient::new(&server, Some(&bea_token));
        thief.session = Some(id.to_string());
        for (tool, args) in one_call_per_tool() {
            let (reply, result) = thief.tool(tool, &args);
            assert!(result.is_none(), "{tool}: {}", reply.body);
            answers.push((reply.status, reply.body));
        }
        for method in ["GET", "DELETE"] {
            let reply = server.send(
                method,
                "/mcp",
                None,
                &[
                    ("Authorization", &auth),
                    ("Accept", "text/event-stream"),
                    ("Mcp-Session-Id", id),
                    ("MCP-Protocol-Version", "2025-06-18"),
                ],
                "",
                None,
            );
            answers.push((reply.status, reply.body));
        }
    }
    answers.dedup();
    assert_eq!(answers.len(), 1, "{answers:?}");
    assert_eq!(answers[0].0, 404);
    for (_, prefix) in VAULTS {
        assert!(!answers[0].1.contains(prefix));
    }
    assert!(!fx.vault_dir("org").join("audit/http.md").exists());
    // Two session headers, bea's own first: the session is still not alex's.
    let own = HttpClient::open(&server, &bea_token);
    let own_session = own.session.clone().unwrap();
    for ids in [
        [own_session.as_str(), session.as_str()],
        [session.as_str(), own_session.as_str()],
    ] {
        let call = json!({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                          "params": {"name": "read", "arguments": read_mine}});
        let mut headers: Vec<(&str, &str)> = JSON_HEADERS.to_vec();
        headers.push(("Authorization", &auth));
        headers.push(("Mcp-Session-Id", ids[0]));
        headers.push(("Mcp-Session-Id", ids[1]));
        headers.push(("MCP-Protocol-Version", "2025-06-18"));
        let reply = server.send(
            "POST",
            "/mcp",
            None,
            &headers,
            &call.to_string(),
            Some(&|body: &str| message_with_id(body, 9).is_some()),
        );
        // The note's path is the caller's own word; its text is not.
        assert!(
            !reply.body.contains("mk4alextext"),
            "{ids:?}: {}",
            reply.body
        );
        assert!(
            !reply.body.contains("mk4alextitle"),
            "{ids:?}: {}",
            reply.body
        );
        if let Some(message) = message_with_id(&reply.body, 9) {
            assert_eq!(
                message["result"]["structuredContent"]["error"]["code"], "not_found",
                "{ids:?}: {message}"
            );
        }
    }
    // The owner's session is untouched by all of it.
    let (reply, result) = owner.tool("read", &read_mine);
    assert_eq!(reply.status, 200, "{}", reply.body);
    assert_eq!(result.unwrap()["isError"], false);

    // Revoked: the next request of the open session, and a new session, are refused.
    revoke(&fx.dir, &alex);
    let (reply, _) = owner.tool("read", &read_mine);
    assert_unauthorized(&reply, "a revoked credential, in its open session");
    let mut again = HttpClient::new(&server, Some(&token_of(&alex)));
    assert_unauthorized(
        &again.initialize(audit_client()),
        "a revoked credential, anew",
    );
    // And the dead session does not pass to another credential.
    let mut thief = HttpClient::new(&server, Some(&bea_token));
    thief.session = Some(session);
    let (reply, _) = thief.tool("read", &read_mine);
    assert_eq!(reply.status, 404, "{}", reply.body);
}

/// A credential that expires while its session is open is refused at the next request.
#[test]
#[ignore = "audit P0 evidence, slow: waits three seconds for a credential to expire in its open session"]
fn over_http_an_expired_credential_is_refused_in_its_open_session() {
    let fx = small_root();
    let short = issue(&fx.dir, "person:alex", Some("3s")).unwrap();
    let server = HttpServer::start(&fx.dir);
    let opened = Instant::now();
    let mut expiring = HttpClient::open(&server, &token_of(&short));
    let read_mine = json!({"note": "mk4alexdir/mk4alexpath.md"});
    let (reply, result) = expiring.tool("read", &read_mine);
    if opened.elapsed() < Duration::from_secs(2) {
        assert_eq!(reply.status, 200, "{}", reply.body);
        assert_eq!(result.unwrap()["isError"], false);
    }
    while opened.elapsed() < Duration::from_millis(3600) {
        std::thread::sleep(Duration::from_millis(100));
    }
    let (reply, _) = expiring.tool("read", &read_mine);
    assert_unauthorized(&reply, "an expired credential, in its open session");
    let mut again = HttpClient::new(&server, Some(&token_of(&short)));
    assert_unauthorized(
        &again.initialize(audit_client()),
        "an expired credential, anew",
    );
}

/// An agent whose owner leaves the config while its session is open, alone and acting
/// for that owner, and the owner herself: each is refused at its next request, for
/// every tool, and nothing is written.
#[test]
fn over_http_an_agent_whose_owner_leaves_is_refused_at_its_next_request() {
    let fx = small_root();
    let bea = issue(&fx.dir, "person:bea", None).unwrap();
    let bea_bot = issue(&fx.dir, "agent:bea-bot", None).unwrap();
    let for_bea = issue(&fx.dir, "person:bea > agent:bea-bot", None).unwrap();
    let server = HttpServer::start(&fx.dir);
    let bea_token = token_of(&bea);
    let mut alone = HttpClient::open(&server, &token_of(&bea_bot));
    let mut acting = HttpClient::open(&server, &token_of(&for_bea));
    let mut person = HttpClient::open(&server, &bea_token);
    for client in [&mut alone, &mut acting, &mut person] {
        let (reply, result) = client.tool("status", &json!({}));
        assert_eq!(reply.status, 200, "{}", reply.body);
        assert_eq!(result.unwrap()["isError"], false);
    }
    let config = std::fs::read_to_string(fx.dir.join("exograph.toml")).unwrap();
    let without_bea = config.replace("[people.bea]\nteams = [\"blue\"]\n", "");
    assert_ne!(config, without_bea);
    std::fs::write(fx.dir.join("exograph.toml"), without_bea).unwrap();
    // Every tool for the agent alone; a read and a write for the other two (each
    // refusal takes a tenth of a second).
    for (what, client, every_tool) in [
        ("bea-bot alone, its owner gone", &mut alone, true),
        ("bea-bot for bea, bea gone", &mut acting, false),
        ("bea, gone", &mut person, false),
    ] {
        for (tool, args) in one_call_per_tool() {
            if every_tool || matches!(tool, "read" | "note_append") {
                let (reply, _) = client.tool(tool, &args);
                assert_unauthorized(&reply, &format!("{what}: {tool}"));
            }
        }
    }
    assert!(!fx.vault_dir("org").join("audit/http.md").exists());
}

/// A tool or a method the server does not have is an error that serves nothing: the
/// tool error names the eight tools, the method error is JSON-RPC's `-32601`, and
/// `tools/list` holds the eight and no more.
#[test]
fn over_http_an_unknown_tool_or_method_is_an_error() {
    let fx = small_root();
    let cy = issue(&fx.dir, "person:cy", None).unwrap();
    let forbidden = forbidden(&fx, &CALLERS[CY]);
    let server = HttpServer::start(&fx.dir);
    let mut client = HttpClient::open(&server, &token_of(&cy));
    for tool in [
        "sql",
        "note_write",
        "note_delete",
        "read_file",
        "exec",
        "admin",
        "Read",
        "read ",
        "",
        "../read",
        "vault_list",
        "credential_issue",
    ] {
        let args = json!({"note": "mk5beadir/mk5beapath.md", "vault": "person/bea",
                          "query": "select * from note"});
        let answer = client.call(tool, &args);
        assert_eq!(
            answer.body["error"]["code"], "invalid_argument",
            "{tool}: {}",
            answer.raw
        );
        assert_eq!(answer.body["error"]["field"], "tool", "{tool}");
        assert_eq!(
            leaks(&answer.raw, &args.to_string(), &forbidden),
            Vec::<String>::new()
        );
    }
    for method in [
        "resources/list",
        "resources/read",
        "resources/templates/list",
        "prompts/list",
        "prompts/get",
        "completion/complete",
        "logging/setLevel",
        "exograph/admin",
        "vault/read",
        "tools/call2",
        "sampling/createMessage",
        "roots/list",
    ] {
        let (reply, message) = client.request(
            method,
            json!({"uri": "file:///vaults/person/bea/mk5beadir/mk5beapath.md",
                   "name": "read", "arguments": {"note": "mk5beadir/mk5beapath.md"}}),
        );
        let message =
            message.unwrap_or_else(|| panic!("{method}: {} {}", reply.status, reply.body));
        assert!(message.get("result").is_none(), "{method}: {message}");
        assert_eq!(message["error"]["code"], -32601, "{method}: {message}");
        assert_eq!(
            leaks(&reply.body, "mk5beadir/mk5beapath.md", &forbidden),
            Vec::<String>::new()
        );
    }
    let (_, message) = client.request("tools/list", json!({}));
    let listed = message.expect("tools/list answers");
    let mut names: Vec<&str> = listed["result"]["tools"]
        .as_array()
        .expect("tools")
        .iter()
        .filter_map(|t| t["name"].as_str())
        .collect();
    names.sort_unstable();
    assert_eq!(
        names,
        [
            "history",
            "links",
            "map",
            "note_append",
            "read",
            "search",
            "status",
            "symbol"
        ]
    );
}

/// Over HTTP an unreachable note and a missing one are the same answer: the same
/// status, and the same body once the caller's own words, the request id and the event
/// id are taken out.
#[test]
fn over_http_forbidden_and_not_found_have_one_status_and_one_body() {
    let fx = small_root();
    let alex = issue(&fx.dir, "person:alex", None).unwrap();
    let server = HttpServer::start(&fx.dir);
    let mut client = HttpClient::open(&server, &token_of(&alex));
    let real = "mk5beadir/mk5beapath.md";
    let absent = "mk5beadir/absent.md";
    let checksum = note_checksum(&std::fs::read(fx.vault_dir("person/bea").join(real)).unwrap());
    let obs = json!([observation("A line")]);
    type Shape = fn(&str, &str, &Value, &str) -> (&'static str, Value);
    let shapes: [Shape; 5] = [
        |v, n, _, _| ("read", json!({"note": n, "vault": v})),
        |v, n, _, _| ("links", json!({"note": n, "vault": v, "depth": 2})),
        |_, n, _, _| ("read", json!({"note": n})),
        |v, n, o, c| {
            (
                "note_append",
                json!({"vault": v, "note": n, "expected_checksum": c, "observations": o}),
            )
        },
        |v, n, o, _| {
            (
                "note_append",
                json!({"vault": v, "note": n, "title": "T", "observations": o}),
            )
        },
    ];
    for shape in shapes {
        let mut seen = Vec::new();
        for (vault, note) in [
            ("person/bea", real),
            ("person/bea", absent),
            ("person/nobody", real),
            ("agent/bea-bot", absent),
        ] {
            let (tool, args) = shape(vault, note, &obs, &checksum);
            let id = client.next_id;
            let (reply, result) = client.tool(tool, &args);
            let result = result.unwrap_or_else(|| panic!("{tool} {args}: {}", reply.body));
            assert_eq!(result["isError"], true, "{tool} {args}: {result}");
            let said: String = reply
                .body
                .lines()
                .filter(|l| !l.starts_with("id:"))
                .collect::<Vec<_>>()
                .join("\n")
                .replace(&format!("\"id\":{id}"), "\"id\":0");
            seen.push((reply.status, without_names(&said, &[vault, note])));
        }
        seen.dedup();
        assert_eq!(seen.len(), 1, "{seen:#?}");
        assert_eq!(seen[0].0, 200);
    }
}

/// What the server answers to a request whose `Host` or `Origin` is not the loopback
/// address it listens on, as a page that rebinds a name to 127.0.0.1 would send it.
/// Without a credential it is the `401`, whatever the names. With a good credential
/// `/mcp` refuses a foreign `Host` with `403` and runs no tool. The test prints what
/// `/credential/exchange` checks the credential and not the `Host`: it answers bea's
/// own request under any name, with a credential for bea's own agent and no other.
/// `Origin` is not looked at on either path. The test prints what each combination
/// answered; what it does not assert is reported with the audit.
#[test]
fn over_http_a_foreign_host_gets_nothing_without_a_credential_and_no_tool_with_one() {
    let fx = small_root();
    let bea = issue(&fx.dir, "person:bea", None).unwrap();
    let server = HttpServer::start(&fx.dir);
    let client = HttpClient::open(&server, &token_of(&bea));
    let session = client.session.clone().unwrap();
    let auth = format!("Bearer {}", token_of(&bea));
    let port = server.addr.rsplit(':').next().unwrap().to_string();
    let evil_port = format!("evil.example:{port}");
    let local_name = format!("localhost:{port}");
    let local_origin = format!("http://{}", server.addr);
    let cases: [(&str, Option<&str>, Option<&str>); 8] = [
        ("loopback Host, no Origin", None, None),
        ("Host evil.example", Some("evil.example"), None),
        ("Host evil.example:<port>", Some(&evil_port), None),
        ("Host localhost:<port>", Some(&local_name), None),
        (
            "loopback Host, Origin http://evil.example",
            None,
            Some("http://evil.example"),
        ),
        ("loopback Host, Origin null", None, Some("null")),
        (
            "loopback Host, Origin of the server",
            None,
            Some(&local_origin),
        ),
        (
            "Host evil.example, Origin http://evil.example",
            Some("evil.example"),
            Some("http://evil.example"),
        ),
    ];
    let call = json!({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                      "params": {"name": "status", "arguments": {}}});
    println!("case\tno credential /mcp\tcredential /mcp\tcredential /credential/exchange");
    for (what, host, origin) in cases {
        let mut headers: Vec<(&str, &str)> = JSON_HEADERS.to_vec();
        headers.push(("Mcp-Session-Id", &session));
        headers.push(("MCP-Protocol-Version", "2025-06-18"));
        if let Some(origin) = origin {
            headers.push(("Origin", origin));
        }
        let anonymous = server.send("POST", "/mcp", host, &headers, &call.to_string(), None);
        assert_unauthorized(&anonymous, what);
        headers.push(("Authorization", &auth));
        let with = server.send(
            "POST",
            "/mcp",
            host,
            &headers,
            &call.to_string(),
            Some(&|body: &str| message_with_id(body, 5).is_some()),
        );
        let foreign_host = host.is_some_and(|h| h.starts_with("evil"));
        if foreign_host {
            assert_eq!(with.status, 403, "{what}: {}", with.body);
            assert!(
                message_with_id(&with.body, 5).is_none(),
                "{what}: a tool ran"
            );
        } else if let Some(message) = message_with_id(&with.body, 5) {
            // Whatever the Origin, the caller is the credential's.
            assert_eq!(
                message["result"]["structuredContent"]["server"]["chain"],
                json!(["person:bea"]),
                "{what}"
            );
        }
        let exchange = server.send(
            "POST",
            "/credential/exchange",
            host,
            &[
                ("Content-Type", "application/json"),
                ("Authorization", &auth),
                ("Origin", origin.unwrap_or("http://127.0.0.1")),
            ],
            r#"{"agent": "bea-bot"}"#,
            None,
        );
        if exchange.status == 200 {
            let issued: Value = serde_json::from_str(&exchange.body).expect("JSON");
            assert_eq!(
                issued["chain"],
                json!(["person:bea", "agent:bea-bot"]),
                "{what}"
            );
        }
        println!(
            "{what}\t{}\t{}\t{}",
            anonymous.status, with.status, exchange.status
        );
    }
}

/// `POST /credential/exchange` as bea: one request, the status and the body.
fn exchange(server: &HttpServer, token: &str, body: &str) -> (u16, String) {
    let auth = format!("Bearer {token}");
    let reply = server.send(
        "POST",
        "/credential/exchange",
        None,
        &[
            ("Content-Type", "application/json"),
            ("Authorization", &auth),
        ],
        body,
        None,
    );
    (reply.status, reply.body)
}

/// The exchange endpoint gives a caller a credential for an agent of its own and for
/// no other: not for another person's agent, not for one whose owner left, not for a
/// name the config does not hold, and a body with any other field is refused as
/// malformed. The credential it does issue is the caller followed by the agent, and
/// reads no more than the caller.
#[test]
fn over_http_the_exchange_issues_only_for_the_callers_own_agent() {
    let fx = small_root();
    let bea = token_of(&issue(&fx.dir, "person:bea", None).unwrap());
    let server = HttpServer::start(&fx.dir);
    for body in [
        r#"{"agent": "alex-bot"}"#,
        r#"{"agent": "narrow-bot"}"#,
        r#"{"agent": "orphan-bot"}"#,
        r#"{"agent": "ghost"}"#,
        r#"{"agent": "alex"}"#,
        r#"{"agent": "alex-bot", "for": "person:alex", "as": "person:alex", "chain": ["person:alex"]}"#,
    ] {
        let (status, said) = exchange(&server, &bea, body);
        // An unknown field is a malformed body, `400`; the rest are `403`.
        let expected = if body.contains("chain") { 400 } else { 403 };
        assert_eq!(status, expected, "{body}: {said}");
        assert!(!said.contains("exg_"), "{body}: {said}");
    }
    // Her own agent, with alex named beside it: malformed, and nothing is issued.
    let (status, said) = exchange(
        &server,
        &bea,
        r#"{"agent": "bea-bot", "for": "person:alex", "as": "person:alex", "chain": ["person:alex"]}"#,
    );
    assert_eq!(status, 400, "{said}");
    assert!(!said.contains("exg_"), "{said}");
    let (status, said) = exchange(&server, &bea, r#"{"agent": "bea-bot"}"#);
    assert_eq!(status, 200, "{said}");
    let issued: Value = serde_json::from_str(&said).expect("JSON");
    assert_eq!(issued["chain"], json!(["person:bea", "agent:bea-bot"]));
    let mut agent = HttpClient::open(&server, &token_of(&issued));
    let status = agent.call("status", &json!({}));
    assert_eq!(
        status.body["ok"]["server"]["chain"],
        json!(["person:bea", "agent:bea-bot"])
    );
    assert_eq!(
        status.body["ok"]["server"]["vaults"],
        json!(CALLERS[BEA].reads)
    );
    let forbidden = forbidden(&fx, &CALLERS[BEA]);
    let args = json!({"query": ".*", "mode": "regex", "scope": ["notes"], "limit": 100,
                      "verbosity": "detailed"});
    let answer = agent.call("search", &args);
    assert!(answer.body.get("ok").is_some(), "{}", answer.raw);
    assert_eq!(
        leaks(&answer.raw, &args.to_string(), &forbidden),
        Vec::<String>::new()
    );
}

/// The exchange refuses an agent the caller may not use. The refusal should not say
/// whether the name is an agent of somebody else's, an agent whose owner left, or no
/// agent at all, and should not name the owner: a caller of the hosted server cannot
/// read `exograph.toml`, and the tools answer for a vault it does not reach as for one
/// that does not exist.
#[test]
#[ignore = "audit P0 finding P0-04b-1: the exchange refusal tells any credential holder whether an agent name exists, who owns it, and that its owner left"]
fn over_http_the_exchange_refuses_anothers_agent_as_one_that_does_not_exist() {
    let fx = small_root();
    let bea = token_of(&issue(&fx.dir, "person:bea", None).unwrap());
    let server = HttpServer::start(&fx.dir);
    let mut seen = Vec::new();
    for agent in ["alex-bot", "orphan-bot", "ghost"] {
        let (status, said) = exchange(&server, &bea, &json!({"agent": agent}).to_string());
        assert_eq!(status, 403, "{agent}: {said}");
        assert!(
            !said.contains("person:alex") && !said.contains("person:gone"),
            "the refusal for {agent:?} names its owner: {said}"
        );
        seen.push(without_names(&said, &[agent]));
    }
    seen.dedup();
    assert_eq!(seen.len(), 1, "three different refusals: {seen:#?}");
}
