//! The `note_append` tool as a caller sees it: through `mcp::call_tool` on a real root,
//! and once through the built binary over MCP stdio.
//!
//! `tests/vault_append.rs` tests the write itself (`vault::append`) with the clock and
//! the session passed in. This file tests the tool around it: where the agent, the
//! harness, the model, the read-set and the write number come from, what each failure
//! looks like to a client, and what the index shows afterwards in the process that
//! holds the lease and in one that does not.
//!
//! The tool has no cursor, no page and no `When` argument, so there is nothing to page
//! and nothing to list under `resolved`. The tests below check that it accepts none of
//! those arguments and returns none of those fields.

use std::collections::{BTreeMap, BTreeSet};
use std::io::{BufRead, BufReader, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{Receiver, RecvTimeoutError, channel};
use std::time::{Duration, Instant};

use exograph::access::{Caller, Chain, VaultId};
use exograph::git::testkit::TestRepo;
use exograph::mcp::types::{
    AppendResult, AuthorKind, AuthorOrigin, IdentityTrust, NoteRead, Trust,
};
use exograph::mcp::{Ctx, call_tool, readset};
use exograph::store::testkit::{TestRoot, wait_for_lease};
use exograph::store::{Root, SyncOptions, sync_all, sync_vault};
use exograph::text::{Pattern, SearchMode};
use exograph::util::{AuthorFieldsV2, author_id_v2, line_id, note_checksum, today_local};
use exograph::vault::{self, LinkSubject, NoteQuery};
use serde_json::{Value, json};

// ---------------------------------------------------------------------------
// The fixture
// ---------------------------------------------------------------------------

const PAYMENTS: &str = "example.test/acme/payments";
const AGENT: &str = "claude-code";
const MODEL: &str = "anthropic/claude-fable-5-2";

const PRICE_RS: &str = "/// A client.\npub struct PricingClient {\n    base: u32,\n}\n\nimpl PricingClient {\n    /// The price.\n    pub fn price(&self) -> u32 {\n        self.round()\n    }\n\n    fn round(&self) -> u32 {\n        self.base\n    }\n}\n";

const SOURCE: &str = "sources/reviews/pricing-review-2026-11-28.md";
const SOURCE_TITLE: &str = "Pricing review 2026-11-28";
const SOURCE_TEXT: &str = "---\ntitle: Pricing review 2026-11-28\ntype: meeting\n---\n# Pricing review 2026-11-28\n\nm4 Alex: every price lookup goes through the pricing client.\nm9 Alex: until late July quotes came from the legacy cache.\n";

/// A derived note with an Observations section and no Relations section.
const PRICING: &str = "projects/pricing.md";
const PRICING_TEXT: &str = "---\ntitle: Pricing\ntype: project\n---\n# Pricing\n\nNotes on pricing.\n\n## Observations\n\n- [fact] Pricing is owned by the payments team #stated (by:alex 2026-11-01) (unsourced - owner fiat, planning 2026-11-01) (2026-11-01)\n\n## History\n\nKept by hand.\n";

/// A derived note with no section at all, and no line end on its last line.
const BARE: &str = "projects/bare.md";
const BARE_TEXT: &str = "# Bare\n\nNothing here yet.";

/// A derived note whose Relations section comes before its Observations section.
const TURNED: &str = "projects/turned.md";
const TURNED_TEXT: &str = "# Turned\n\n## Relations\n\n- part_of [[Pricing]]\n\n## Observations\n\n- [fact] Turned around #stated (by:alex 2026-11-01) (unsourced - owner fiat, planning 2026-11-01) (2026-11-01)\n";

struct Fx {
    _tmp: tempfile::TempDir,
    repo: TestRepo,
    t: TestRoot,
}

/// The vault of the fixture, `person/alex`: its notes are there, and a write by any of
/// its callers lands there when the call names no vault (contract 7.3).
const VAULT: &str = "person/alex";

/// An organisation of one person, `alex`, with two agents that person owns:
/// `claude-code`, and `pinned`, whose model and harness the config pins.
fn config(repo: &TestRepo) -> String {
    format!(
        "schema = 2\norganisation = \"alex\"\n\n[fetch]\npoll_seconds = 1\n\n[[repo]]\nurl = {:?}\nid = {PAYMENTS:?}\nrefs = [\"HEAD\"]\n\n\
         [people.alex]\n\n\
         [agents.claude-code]\nowner = \"person:alex\"\n\n\
         [agents.pinned]\nkind = \"ai\"\nowner = \"person:alex\"\nmodel = \"example/pinned-1\"\nharness = \"house\"\n",
        repo.url()
    )
}

/// A root with [`config`] in `dir`, its vault being [`VAULT`], with no note yet.
fn root_in(dir: impl AsRef<Path>, repo: &TestRepo) -> TestRoot {
    TestRoot::with_config(dir, &config(repo)).in_vault(VAULT)
}

/// `root` narrowed to [`VAULT`]: its `vault_dir()`, `authors_dir()` and `writes_dir()`
/// are those of the vault the fixture's notes are in. A session's own root names
/// `vaults/org` there.
fn vault_of(root: &Root) -> Root {
    root.for_vault(&VaultId::parse(VAULT).expect("a vault id"))
        .expect("the root holds person/alex")
}

/// The fixture's vault: a source note and three derived notes.
fn write_notes(t: &TestRoot) {
    t.write_note(SOURCE, SOURCE_TEXT);
    t.write_note(PRICING, PRICING_TEXT);
    t.write_note(BARE, BARE_TEXT);
    t.write_note(TURNED, TURNED_TEXT);
}

/// A root with one repository upstream (not fetched yet), a source note and three
/// derived notes in [`VAULT`]; `alex`, and `claude-code` and `pinned` acting for
/// `alex`, may write there.
fn fixture() -> Fx {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream/payments"));
    repo.write("src/price.rs", PRICE_RS);
    repo.commit("Add the pricing client");
    let t = root_in(tmp.path().join("root"), &repo);
    write_notes(&t);
    Fx { _tmp: tmp, repo, t }
}

/// The caller `who` names, as the start-up flags would give it (contract 7.4): `alex`
/// is the person, `--as person:alex`; an agent's name is that agent acting for the
/// person, `--as agent:<name> --for person:alex`; `None` is a session without a caller.
/// Panics for a name the config would refuse to start a server as.
fn caller(t: &TestRoot, who: Option<&str>) -> Option<Caller> {
    let caller = t.caller(who);
    assert_eq!(
        caller.is_some(),
        who.is_some(),
        "{who:?} is not a caller of this root"
    );
    caller
}

/// A session of `caller` that holds the indexer lease.
fn holder_as(t: &TestRoot, caller: Option<Caller>) -> Ctx {
    drop(wait_for_lease(&t.root));
    for _ in 0..500 {
        let ctx = Ctx::open_as(t.root.clone(), caller.clone(), true).unwrap();
        if ctx.is_indexer() {
            return ctx;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    panic!("the lease of a test root stayed held");
}

/// A session of the caller `who` names ([`caller`]) that holds the indexer lease.
fn holder(t: &TestRoot, who: Option<&str>) -> Ctx {
    holder_as(t, caller(t, who))
}

/// A session of the caller `who` names ([`caller`]) that does not hold the lease and
/// never asks for it.
fn reader(t: &TestRoot, who: Option<&str>) -> Ctx {
    Ctx::open_as(t.root.clone(), caller(t, who), false).unwrap()
}

/// A session of the caller `who` names ([`caller`]) that asks for the lease and is a
/// reader when another session holds it.
fn second_session(t: &TestRoot, who: &str) -> Ctx {
    Ctx::open_as(t.root.clone(), caller(t, Some(who)), true).unwrap()
}

fn sync(ctx: &Ctx) {
    let report = sync_all(&ctx.root, ctx.lease().unwrap(), &SyncOptions::default()).unwrap();
    assert!(report.ok(), "{report:?}");
}

/// The bytes of a note of [`VAULT`]. `root` may be the root of a session or of the
/// fixture: it is narrowed here ([`vault_of`]).
fn note_bytes(root: &Root, note: &str) -> Vec<u8> {
    std::fs::read(vault_of(root).vault_dir().join(note)).unwrap()
}

fn note_text(root: &Root, note: &str) -> String {
    String::from_utf8(note_bytes(root, note)).unwrap()
}

fn checksum_of(root: &Root, note: &str) -> String {
    note_checksum(&note_bytes(root, note))
}

/// Every file under `dir`, by its `/`-separated path relative to it.
fn files_under(dir: &Path) -> BTreeMap<String, Vec<u8>> {
    fn walk(dir: &Path, base: &Path, out: &mut BTreeMap<String, Vec<u8>>) {
        let Ok(entries) = std::fs::read_dir(dir) else {
            return;
        };
        for entry in entries {
            let path = entry.unwrap().path();
            let meta = std::fs::symlink_metadata(&path).unwrap();
            if meta.is_dir() {
                walk(&path, base, out);
            } else if meta.is_file() {
                let rel = path.strip_prefix(base).unwrap().to_string_lossy();
                out.insert(rel.replace('\\', "/"), std::fs::read(&path).unwrap());
            }
        }
    }
    let mut out = BTreeMap::new();
    walk(dir, dir, &mut out);
    out
}

/// Every entry of the write log of [`VAULT`], in file and line order.
fn log_entries(root: &Root) -> Vec<Value> {
    files_under(&vault_of(root).writes_dir())
        .values()
        .flat_map(|bytes| {
            String::from_utf8(bytes.clone())
                .unwrap()
                .lines()
                .map(|line| serde_json::from_str(line).unwrap())
                .collect::<Vec<Value>>()
        })
        .collect()
}

/// One valid observation that cites the source note.
fn fact(text: &str) -> Value {
    json!({ "category": "fact", "text": text, "provenance": "stated",
            "sources": [{ "title": SOURCE_TITLE, "at": "m4" }] })
}

fn strings(value: &Value) -> Vec<String> {
    value
        .as_array()
        .unwrap_or_else(|| panic!("not a list: {value}"))
        .iter()
        .map(|v| v.as_str().unwrap().to_string())
        .collect()
}

/// `(agent, author id, date)` of the stamp on a written line.
fn stamp_of(line: &str) -> (String, String, String) {
    let start = line.find("(by:").expect("a stamp") + 4;
    let end = start + line[start..].find(')').unwrap();
    let (who, date) = line[start..end].split_once(' ').unwrap();
    let (agent, id) = who.split_once('@').expect("a stamp with an author id");
    (agent.to_string(), id.to_string(), date.to_string())
}

/// Runs `f` and returns its result with the dates the server's clock showed around it:
/// one date, or two when midnight passed meanwhile.
fn around<T>(f: impl FnOnce() -> T) -> (T, Vec<String>) {
    let before = today_local().to_string();
    let out = f();
    let after = today_local().to_string();
    (out, vec![before, after])
}

/// Asserts that `new` is `original` with one run of bytes inserted.
fn assert_one_run_inserted(original: &[u8], new: &[u8]) {
    let prefix = original.iter().zip(new).take_while(|(a, b)| a == b).count();
    assert!(
        new.len() >= original.len() && new.ends_with(&original[prefix..]),
        "an existing byte changed:\n{}\n---\n{}",
        String::from_utf8_lossy(original),
        String::from_utf8_lossy(new)
    );
}

/// Checks that each entry of `written` names the line of the note that holds the
/// matching entry of `text`, and carries that line's id.
fn assert_written_points_at(root: &Root, result: &Value) {
    let note = result["note"].as_str().unwrap();
    let file = note_text(root, note);
    let lines: Vec<&str> = file.lines().collect();
    let text = strings(&result["text"]);
    let written = result["written"].as_array().unwrap();
    assert_eq!(written.len(), text.len());
    for (entry, line) in written.iter().zip(&text) {
        let number = entry["line"].as_u64().unwrap() as usize;
        assert_eq!(lines[number - 1], line, "line {number} of {note}");
        assert_eq!(entry["line_id"], line_id(line).as_str());
        assert_eq!(
            entry.as_object().unwrap().len(),
            2,
            "line and line_id, nothing else: {entry}"
        );
    }
    assert_eq!(result["checksum"], checksum_of(root, note).as_str());
}

/// Asserts that a call fails with `code`, writes nothing into any vault, spends no
/// write number and is not counted.
fn refused_with(ctx: &mut Ctx, args: Value, code: &str) -> Value {
    let before = files_under(&ctx.root.vaults_dir());
    let writes = ctx.writes;
    let counted = ctx.read_set.tools.get("note_append").copied();
    let err = match call_tool(ctx, "note_append", &args) {
        Ok(result) => panic!("{args} must fail and answered {result}"),
        Err(err) => err,
    };
    assert_eq!(err.code(), code, "{args}: {err}");
    assert_eq!(
        files_under(&ctx.root.vaults_dir()),
        before,
        "{args} failed and still wrote"
    );
    assert_eq!(ctx.writes, writes, "{args} spent a write number");
    assert_eq!(
        ctx.read_set.tools.get("note_append").copied(),
        counted,
        "{args} failed and was counted"
    );
    let body = err.to_json();
    assert_eq!(body["error"]["code"], code);
    assert!(body["error"]["message"].is_string(), "{body}");
    body["error"].clone()
}

fn words(query: &str) -> NoteQuery {
    NoteQuery {
        pattern: Pattern {
            query: query.to_string(),
            mode: SearchMode::Words,
            case_sensitive: false,
        },
        ..NoteQuery::default()
    }
}

/// How many observation lines of the vault a word search of the catalog finds.
fn found(ctx: &mut Ctx, word: &str) -> usize {
    let catalog = ctx.views.catalog(&ctx.root).unwrap();
    vault::search(catalog, &ctx.root, &words(word))
        .unwrap()
        .len()
}

/// True when no vault of the root holds a `.exograph` entry, file or directory: no author
/// record and no write log was written, wherever a write could have landed.
fn no_dot_exograph(root: &Root) -> bool {
    fn none(dir: &Path) -> bool {
        let Ok(entries) = std::fs::read_dir(dir) else {
            return true;
        };
        entries.map(|entry| entry.unwrap()).all(|entry| {
            entry.file_name() != ".exograph"
                && (!std::fs::symlink_metadata(entry.path()).unwrap().is_dir()
                    || none(&entry.path()))
        })
    }
    none(&root.vaults_dir())
}

/// The observation lines of the vaults the session reads, as `status` counts them.
fn vault_lines(ctx: &mut Ctx) -> u64 {
    let status = call_tool(ctx, "status", &json!({})).unwrap();
    status["vault"]["lines"].as_u64().unwrap()
}

// ---------------------------------------------------------------------------
// What a call writes
// ---------------------------------------------------------------------------

/// Every parameter of the tool in one call that creates a note, at `detailed`.
#[test]
fn every_parameter_reaches_the_note_the_log_and_the_answer() {
    let f = fixture();
    let mut ctx = holder(&f.t, Some(AGENT));
    ctx.client = Some("claude-code 2.1.332".into());
    let anchor = format!(
        "code://{PAYMENTS}/src/price.rs#PricingClient.price@{}",
        f.repo.head()
    );
    let args = json!({
        "note": "projects/claims/intake.md",
        "title": "Claims: intake",
        "type": "project",
        "model": MODEL,
        "observations": [
            { "category": "decision", "text": format!("Lookups go through {anchor}"),
              "provenance": "inferred", "date": "2026-11-28",
              "sources": [{ "title": SOURCE_TITLE, "at": "m4" }] },
            { "category": "status", "text": "Quotes were served from the legacy cache",
              "provenance": "stated", "date": "2026-07",
              "effective_from": "2026-06-10", "effective_to": "2026-07-27",
              "sources": [{ "title": SOURCE_TITLE, "at": "2026-11-28" },
                          { "title": SOURCE_TITLE, "at": "p.41" }] },
            { "category": "rule", "text": "Prices are quoted in cents",
              "provenance": "stated", "unsourced": "planning call 2026-11-29",
              "effective_from": "2026" },
            { "category": "open-question", "text": "The cache may still be warm [[Pricing]]",
              "provenance": "hunch", "sources": [{ "title": SOURCE_TITLE }] }
        ],
        "relations": [
            { "type": "depends_on", "target": "Pricing" },
            { "type": "part_of", "target": "Claims" }
        ],
        "verbosity": "detailed"
    });
    let (result, days) = around(|| call_tool(&mut ctx, "note_append", &args).unwrap());

    // The answer is an AppendResult, with every field of the detailed level.
    let typed: AppendResult = serde_json::from_value(result.clone()).unwrap();
    assert_eq!(serde_json::to_value(&typed).unwrap(), result);
    let keys: Vec<&str> = result
        .as_object()
        .unwrap()
        .keys()
        .map(String::as_str)
        .collect();
    assert_eq!(
        keys.iter().copied().collect::<BTreeSet<_>>(),
        BTreeSet::from([
            "vault", "note", "checksum", "write_id", "author", "written", "text", "served"
        ])
    );
    assert_eq!(typed.note, "projects/claims/intake.md");
    assert_eq!(typed.write_id, format!("{}.1", ctx.session));
    assert_eq!(typed.written.len(), 6);
    let text = typed.text.clone().unwrap();
    assert_written_points_at(&f.t.root, &result);

    // The author: this session's agent, the client's own name, the model as reported.
    let id = author_id_v2(&AuthorFieldsV2 {
        kind: "ai",
        chain: &format!("person:alex > agent:{AGENT}"),
        owners: &format!("agent:{AGENT}=person:alex"),
        identity_trust: "local",
        model: Some(MODEL),
        model_trust: Some("client-reported"),
        harness: Some("claude-code 2.1.332"),
        harness_trust: Some("client-reported"),
    });
    assert_eq!(typed.author.id, id);
    assert_eq!(typed.author.kind, AuthorKind::Ai);
    assert_eq!(
        typed.author.chain,
        ["person:alex".to_string(), format!("agent:{AGENT}")]
    );
    assert_eq!(typed.author.actor_name(), AGENT);
    assert_eq!(
        typed.author.owners[&format!("agent:{AGENT}")],
        "person:alex"
    );
    assert_eq!(typed.author.identity_trust, IdentityTrust::Local);
    assert_eq!(typed.author.model.as_deref(), Some(MODEL));
    assert_eq!(typed.author.model_trust, Some(Trust::ClientReported));
    assert_eq!(typed.author.harness.as_deref(), Some("claude-code 2.1.332"));
    assert_eq!(typed.author.harness_trust, Some(Trust::ClientReported));
    assert_eq!(typed.author.origin, AuthorOrigin::Record);

    // The lines, in the canonical order of contract 4.2.
    let (agent, stamp_id, day) = stamp_of(&text[0]);
    assert_eq!((agent.as_str(), stamp_id.as_str()), (AGENT, id.as_str()));
    assert!(days.contains(&day), "the stamp carries the server's date");
    let stamp = format!("(by:{AGENT}@{id} {day})");
    assert_eq!(
        text[0],
        format!(
            "- [decision] Lookups go through {anchor} #inferred {stamp} src:[[{SOURCE_TITLE}]] @m4 (2026-11-28)"
        )
    );
    assert_eq!(
        text[2],
        format!(
            "- [rule] @effective:2026 Prices are quoted in cents #stated {stamp} (unsourced - owner fiat, planning call 2026-11-29) ({day})"
        ),
        "an open validity, the unsourced marker, and today as the default date"
    );
    assert_eq!(
        text[3],
        format!(
            "- [open-question] The cache may still be warm [[Pricing]] #hunch {stamp} src:[[{SOURCE_TITLE}]] ({day})"
        )
    );
    assert_eq!(text[4], "- depends_on [[Pricing]]");
    assert_eq!(text[5], "- part_of [[Claims]]");

    // The note: the head of contract 4.1, then both sections.
    let file = note_text(&f.t.root, "projects/claims/intake.md");
    let expected = format!(
        "---\ntitle: \"Claims: intake\"\ntype: project\nderived: true\nauthor: {AGENT}\ncreated: {day}\n---\n# Claims: intake\n\n## Observations\n\n{}\n{}\n{}\n{}\n\n## Relations\n\n{}\n{}\n",
        text[0], text[1], text[2], text[3], text[4], text[5]
    );
    assert_eq!(file, expected);

    // Read back by the vault's own reader, every field is what the call gave.
    let parsed = vault::parse_note("projects/claims/intake.md", file.as_bytes(), &[PAYMENTS]);
    assert_eq!(parsed.title, "Claims: intake");
    assert_eq!(parsed.type_.as_deref(), Some("project"));
    assert_eq!(parsed.author.as_deref(), Some(AGENT));
    assert_eq!(parsed.observations.len(), 4);
    let status = &parsed.observations[1];
    assert_eq!(status.category, "status");
    assert_eq!(status.obs_date.unwrap().to_string(), "2026-07");
    let (from, to) = status.effective.unwrap();
    assert_eq!(
        (from.to_string(), to.unwrap().to_string()),
        ("2026-06-10".to_string(), "2026-07-27".to_string())
    );
    let cited: Vec<(&str, Option<&str>)> = parsed
        .pointers
        .iter()
        .filter(|p| p.line == status.line && p.type_ == "src")
        .map(|p| (p.target.as_str(), p.at.as_deref()))
        .collect();
    assert_eq!(
        cited,
        [
            (SOURCE_TITLE, Some("2026-11-28")),
            (SOURCE_TITLE, Some("p.41"))
        ]
    );
    for line in &parsed.observations {
        assert!(line.provenance.is_some() && line.has_evidence);
        assert_eq!(
            line.stamp.as_ref().unwrap().author_id.as_deref(),
            Some(id.as_str())
        );
    }
    assert_eq!(
        parsed.observations[2].unsourced.as_deref(),
        Some("planning call 2026-11-29")
    );
    assert_eq!(parsed.anchors.len(), 1);
    assert_eq!(parsed.anchors[0].2.raw, anchor);
    let relations: Vec<(&str, &str)> = parsed
        .pointers
        .iter()
        .filter(|p| matches!(p.type_.as_str(), "depends_on" | "part_of"))
        .map(|p| (p.type_.as_str(), p.target.as_str()))
        .collect();
    assert_eq!(
        relations,
        [("depends_on", "Pricing"), ("part_of", "Claims")]
    );

    // The log entry of contract 5.2.
    let entries = log_entries(&f.t.root);
    assert_eq!(entries.len(), 1);
    let entry = &entries[0];
    let entry_keys: Vec<&str> = entry
        .as_object()
        .unwrap()
        .keys()
        .map(String::as_str)
        .collect();
    assert_eq!(
        entry_keys.iter().copied().collect::<BTreeSet<_>>(),
        BTreeSet::from([
            "v", "id", "order", "time", "session", "author", "vault", "note", "before", "after",
            "lines", "served"
        ])
    );
    assert_eq!(entry["v"], 1);
    assert_eq!(entry["id"], typed.write_id.as_str());
    assert_eq!(entry["session"], ctx.session.as_str());
    assert_eq!(entry["author"], id.as_str());
    assert_eq!(entry["note"], "projects/claims/intake.md");
    assert_eq!(entry["before"], Value::Null, "the write created the note");
    assert_eq!(entry["after"], typed.checksum.as_str());
    assert_eq!(strings(&entry["lines"]), text);
    assert_eq!(entry["served"], result["served"]);
    assert!(exograph::util::parse_rfc3339(entry["time"].as_str().unwrap()).is_some());
    // One file per session, under the month (UTC) the session started in.
    let started = exograph::util::NoteDate::from_unix(ctx.session_started);
    let month = format!("{:04}-{:02}", started.year, started.month.unwrap());
    assert_eq!(
        files_under(&f.t.vault().writes_dir())
            .keys()
            .collect::<Vec<_>>(),
        [&format!("{month}/{}.jsonl", ctx.session)]
    );
    assert_eq!(ctx.writes, 1);
}

#[test]
fn concise_leaves_out_the_text_and_the_read_set() {
    let f = fixture();
    let mut ctx = holder(&f.t, Some(AGENT));
    let args = json!({
        "note": PRICING,
        "expected_checksum": checksum_of(&f.t.root, PRICING),
        "observations": [fact("Every price lookup goes through the pricing client")]
    });
    let concise = call_tool(&mut ctx, "note_append", &args).unwrap();
    let keys: BTreeSet<&str> = concise
        .as_object()
        .unwrap()
        .keys()
        .map(String::as_str)
        .collect();
    assert_eq!(
        keys,
        BTreeSet::from(["vault", "note", "checksum", "write_id", "author", "written"]),
        "no text, no served, and no resolved, more or cursor at any level"
    );
    let typed: AppendResult = serde_json::from_value(concise.clone()).unwrap();
    assert_eq!(typed.text, None);
    assert_eq!(typed.served, None);
    assert_eq!(serde_json::to_value(&typed).unwrap(), concise);
    // The note is as it was with one run of bytes inserted, and observations alone
    // create no Relations section.
    let appended = note_bytes(&f.t.root, PRICING);
    assert_one_run_inserted(PRICING_TEXT.as_bytes(), &appended);
    assert!(!String::from_utf8_lossy(&appended).contains("## Relations"));

    // `verbosity: concise` written out is the same level.
    let mut again = args.clone();
    again["expected_checksum"] = concise["checksum"].clone();
    again["observations"] = json!([fact("Quotes came from the legacy cache until July")]);
    again["verbosity"] = json!("concise");
    let second = call_tool(&mut ctx, "note_append", &again).unwrap();
    assert!(second.get("text").is_none() && second.get("served").is_none());
    assert_eq!(second["write_id"], format!("{}.2", ctx.session));

    // A session without a client and a call without a model: an author with neither.
    let author = &concise["author"];
    assert_eq!(
        author.as_object().unwrap().keys().collect::<Vec<_>>(),
        [
            "actor",
            "chain",
            "id",
            "identity_trust",
            "kind",
            "origin",
            "owners"
        ],
        "absent fields are left out, not null"
    );
    // No integer id anywhere in the answer: the numbers are line numbers.
    assert!(author["id"].is_string());
    assert_eq!(
        second["author"], concise["author"],
        "the same author, one record"
    );
    assert_eq!(files_under(&f.t.vault().authors_dir()).len(), 1);
}

// ---------------------------------------------------------------------------
// Who writes
// ---------------------------------------------------------------------------

/// The agent comes from how the process was started, and from nowhere else.
///
/// A server is not started as an agent the config does not list (contract 7.4), so the
/// session of one is built here by hand: the write is refused all the same, since a
/// session is not trusted to have been checked.
#[test]
fn only_the_sessions_agent_writes_and_no_argument_names_one() {
    let f = fixture();
    let valid = json!({
        "note": PRICING,
        "expected_checksum": checksum_of(&f.t.root, PRICING),
        "model": MODEL,
        "observations": [fact("Every price lookup goes through the pricing client")]
    });

    // No caller: refused, whatever the call says.
    let mut nobody = holder(&f.t, None);
    let error = refused_with(&mut nobody, valid.clone(), "refused");
    assert!(
        error["message"]
            .as_str()
            .unwrap()
            .contains("without an agent"),
        "{error}"
    );
    let error = refused_with(
        &mut nobody,
        json!({"note": "new.md", "title": "New", "relations": [{"type": "x", "target": "Y"}]}),
        "refused",
    );
    assert_eq!(
        error.as_object().unwrap().len(),
        2,
        "code and message: {error}"
    );
    drop(nobody);

    // An agent the config does not list: the flags give no caller for it, and a
    // session that has its chain all the same is refused, and the message names it.
    assert_eq!(f.t.caller(Some("someone-else")), None);
    let chain = Chain::parse("person:alex > agent:someone-else").unwrap();
    let mut stranger = holder_as(&f.t, Some(Caller::local(chain)));
    let error = refused_with(&mut stranger, valid.clone(), "refused");
    assert!(
        error["message"].as_str().unwrap().contains("someone-else"),
        "{error}"
    );
    // No argument makes it someone the config lists.
    for key in ["agent", "author", "principal", "harness", "session", "kind"] {
        let mut args = valid.clone();
        args[key] = json!("claude-code");
        let error = refused_with(&mut stranger, args, "invalid_argument");
        assert_eq!(error["field"], key, "{error}");
    }
    assert!(
        no_dot_exograph(&f.t.root),
        "no record, no log, in any vault"
    );
    drop(stranger);

    // The listed agent writes, and the same unknown keys are refused for it too.
    let mut ctx = holder(&f.t, Some(AGENT));
    let mut args = valid.clone();
    args["agent"] = json!("alex");
    let error = refused_with(&mut ctx, args, "invalid_argument");
    assert_eq!(error["field"], "agent");
    let result = call_tool(&mut ctx, "note_append", &valid).unwrap();
    assert_eq!(result["author"]["actor"], format!("agent:{AGENT}"));
}

/// Contract 5.1 through the tool: the client's own name and version are the harness,
/// the record lands in the vault under the author's id, a call without a model writes
/// as the author `status` shows, the person writes as a human, and every session has
/// a log file of its own.
///
/// What makes a new author, what the config pins and that a record is written once are
/// tested where those rules are: in `vault::authors`, and in
/// `an_author_record_is_written_once_per_author` of `tests/vault_append.rs`. The
/// pinned agent goes through the binary in the last test of this file.
#[test]
fn author_records_follow_the_model_the_client_and_the_config() {
    let f = fixture();
    let authors = f.t.vault().authors_dir();
    let append = |ctx: &mut Ctx, model: Option<&str>, text: &str| -> AppendResult {
        let mut args = json!({
            "note": PRICING,
            "expected_checksum": checksum_of(&ctx.root, PRICING),
            "observations": [fact(text)],
            "verbosity": "detailed"
        });
        if let Some(model) = model {
            args["model"] = json!(model);
        }
        serde_json::from_value(call_tool(ctx, "note_append", &args).unwrap()).unwrap()
    };

    // First session: a client that names itself, a model given in the call.
    let mut first = reader(&f.t, Some(AGENT));
    first.set_client(&rmcp::model::Implementation::new("claude-code", "2.1.332"));
    let (one, days) = around(|| append(&mut first, Some(MODEL), "First session, first write"));
    assert_eq!(
        one.author.id, "5d4553b9",
        "the author of contract 5.1's example, as a version 2 record (contract 7.5)"
    );
    let record = std::fs::read_to_string(authors.join("5d4553b9.md")).unwrap();
    let created = record
        .lines()
        .find_map(|l| l.strip_prefix("created: "))
        .unwrap();
    assert!(days.iter().any(|d| d == created));
    assert_eq!(
        record,
        format!(
            "---\ntype: author\nid: 5d4553b9\nkind: ai\nactor: agent:claude-code\nchain: person:alex > agent:claude-code\nowners: agent:claude-code=person:alex\nidentity_trust: local\nmodel: {MODEL}\nmodel_trust: client-reported\nharness: claude-code 2.1.332\nharness_trust: client-reported\ncreated: {created}\n---\n"
        )
    );

    // A second session of the same agent and client, and a call without a model:
    // another author, in a write numbered from 1 under the session's own id.
    let mut second = reader(&f.t, Some(AGENT));
    second.set_client(&rmcp::model::Implementation::new("claude-code", "2.1.332"));
    let bare = append(&mut second, None, "Second session, no model");
    assert_ne!(second.session, first.session);
    assert_eq!(bare.write_id, format!("{}.1", second.session));
    assert_eq!(bare.author.model, None);
    assert_eq!(bare.author.model_trust, None);
    assert_eq!(bare.author.harness, one.author.harness);
    assert_ne!(bare.author.id, one.author.id);
    let bare_record =
        std::fs::read_to_string(authors.join(format!("{}.md", bare.author.id))).unwrap();
    assert!(
        !bare_record.contains("model"),
        "absent fields have no line: {bare_record}"
    );
    // What `status` shows before a write is the author of a write without a model.
    let status = call_tool(&mut second, "status", &json!({"verbosity": "detailed"})).unwrap();
    assert_eq!(
        status["author"],
        serde_json::to_value(&bare.author).unwrap()
    );

    // The person, writing directly and with no client: a human author.
    let mut human = reader(&f.t, Some("alex"));
    let by_hand = append(&mut human, None, "Written by a person");
    assert_eq!(by_hand.author.kind, AuthorKind::Human);
    assert_eq!(by_hand.author.harness, None);
    assert_eq!(
        by_hand.author.id,
        author_id_v2(&AuthorFieldsV2 {
            kind: "human",
            chain: "person:alex",
            owners: "",
            identity_trust: "local",
            model: None,
            model_trust: None,
            harness: None,
            harness_trust: None,
        })
    );

    // One record per author, each named by its id.
    let records = files_under(&authors);
    let expected: BTreeSet<String> = [&one, &bare, &by_hand]
        .iter()
        .map(|r| format!("{}.md", r.author.id))
        .collect();
    assert_eq!(records.keys().cloned().collect::<BTreeSet<_>>(), expected);
    assert_eq!(expected.len(), 3);
    // One log file per session.
    assert_eq!(files_under(&f.t.vault().writes_dir()).len(), 3);
}

// ---------------------------------------------------------------------------
// Errors
// ---------------------------------------------------------------------------

/// A source, a way out of the root and a linked directory, through the tool. Every
/// form of path that is refused is listed in `note_paths` (`src/vault/append.rs`) and
/// in `targets_outside_the_writable_vault_are_refused` (`tests/vault_append.rs`).
#[test]
fn a_target_that_must_not_be_written_is_refused() {
    let f = fixture();
    let mut ctx = holder(&f.t, Some(AGENT));
    let outside = f.t.root.dir().join("outside");
    std::fs::create_dir_all(&outside).unwrap();
    for note in [
        "sources/new.md",
        // From where the vault is, three directories below the root, these two name
        // `outside` itself.
        "../../../outside/new.md",
        "projects/../../../../outside/new.md",
    ] {
        let error = refused_with(
            &mut ctx,
            json!({"note": note, "title": "New", "observations": [fact("Never written")]}),
            "refused",
        );
        assert_eq!(error.as_object().unwrap().len(), 2, "{note}: {error}");
    }
    assert!(files_under(&outside).is_empty());

    #[cfg(unix)]
    {
        // A directory of the vault that is a link to somewhere else: never followed.
        std::os::unix::fs::symlink(&outside, f.t.vault().vault_dir().join("linked")).unwrap();
        let args = json!({"note": "linked/new.md", "title": "New",
                          "observations": [fact("Never written")]});
        let err = call_tool(&mut ctx, "note_append", &args).unwrap_err();
        assert_eq!(err.code(), "refused", "{err}");
        assert!(files_under(&outside).is_empty());
    }
    assert_eq!(ctx.writes, 0);
    assert!(no_dot_exograph(&f.t.root));
}

// ---------------------------------------------------------------------------
// What the review pass found
// ---------------------------------------------------------------------------

const RETRY: &str = "decisions/retry-policy.md";

/// A decision and, on the next line, the line that supersedes it by pointer.
fn retry_note() -> String {
    let decision = "- [decision] Card declines are retried five times #stated (by:alex 2026-03-02) (unsourced - owner fiat, planning 2026-03-02) (2026-03-02)";
    let pointer = line_id(decision);
    format!(
        "---\ntitle: Retry policy\ntype: decision\n---\n# Retry policy\n\n## Observations\n\n{decision}\n\
         - [superseded] Three tries since September [[Retry policy#^{pointer}]] #stated (by:alex 2026-09-14) (unsourced - owner fiat, review 2026-09-14) (2026-09-14)\n"
    )
}

/// The observation lines of a note as `read` gives them at `detailed`.
fn read_lines(ctx: &mut Ctx, note: &str) -> Vec<Value> {
    let out = call_tool(ctx, "read", &json!({"note": note, "verbosity": "detailed"})).unwrap();
    out["lines"]
        .as_array()
        .unwrap_or_else(|| panic!("no lines in {out}"))
        .clone()
}

/// A second note with the title of an existing one, at a path that sorts before it,
/// must not take the pointers that mean the first: the superseded decision stays closed.
#[test]
fn a_note_with_the_title_of_another_does_not_take_its_pointers_and_cannot_be_created() {
    let f = fixture();
    f.t.write_note(RETRY, &retry_note());
    let mut ctx = holder(&f.t, Some(AGENT));
    sync(&ctx);
    let before = read_lines(&mut ctx, RETRY);
    assert_eq!(
        before[0]["valid"],
        json!({"from": "2026-03-02", "to": "2026-09-14"})
    );
    assert_eq!(before[1]["pointers"][0]["resolved"], true);

    // The tool does not create a note under a name that already means another note.
    for title in ["Retry policy", "retry-policy", "decisions/retry-policy"] {
        let error = refused_with(
            &mut ctx,
            json!({"note": "a/shadow.md", "title": title,
                   "observations": [fact("A placeholder")]}),
            "invalid_argument",
        );
        assert_eq!(error["field"], "title", "{title}: {error}");
        assert!(
            error["message"].as_str().unwrap().contains(RETRY),
            "{error}"
        );
    }

    // Written by hand it still does not take the pointers.
    f.t.write_note(
        "a/shadow.md",
        "---\ntitle: Retry policy\n---\n# Retry policy\n\n## Observations\n\n\
         - [fact] A placeholder #stated (by:alex 2026-12-01) (unsourced - owner fiat, t) (2026-12-01)\n",
    );
    sync(&ctx);
    let after = read_lines(&mut ctx, RETRY);
    assert_eq!(after[0]["valid"], before[0]["valid"]);
    assert_eq!(after[1]["pointers"][0]["resolved"], true);
    let links = call_tool(
        &mut ctx,
        "links",
        &json!({"note": RETRY, "direction": "in"}),
    )
    .unwrap();
    let edges = links["edges"].as_array().unwrap();
    assert_eq!(edges.len(), 1, "{links}");
    assert_eq!(edges[0]["name"], "supersedes");
    assert_eq!(edges[0]["to"]["note"], RETRY);
    let shadow = call_tool(
        &mut ctx,
        "links",
        &json!({"note": "a/shadow.md", "direction": "in"}),
    )
    .unwrap();
    assert_eq!(shadow["edges"], json!([]), "{shadow}");
}

/// Contract 5.2: the read-set is what the server served, and a client cannot add to
/// it. An anchor a client wrote into a note comes back as the far end of an edge of
/// `links`; that is the client's own text, not something the server served.
#[test]
fn an_anchor_written_into_a_note_does_not_enter_the_read_set_through_links() {
    let f = fixture();
    let mut ctx = holder(&f.t, Some(AGENT));
    let never = format!(
        "code://github.com/acme/never-served/src/secret.rs#L1-L9@{}",
        "ab".repeat(20)
    );
    let missing = format!(
        "code://{PAYMENTS}/src/does/not/exist.rs#Forged.symbol@{}",
        "cd".repeat(20)
    );
    call_tool(
        &mut ctx,
        "note_append",
        &json!({"note": "attack/launder.md", "title": "Launder",
                "observations": [{"category": "fact", "provenance": "inferred",
                                  "text": format!("see {never} and {missing}")}]}),
    )
    .unwrap();
    let links = call_tool(&mut ctx, "links", &json!({"note": "attack/launder.md"})).unwrap();
    let edges = links["edges"].as_array().unwrap();
    assert_eq!(edges.len(), 2, "{links}");
    assert!(edges.iter().all(|e| e["kind"] == "anchor"), "{links}");
    assert_eq!(ctx.read_set.code, Vec::<String>::new());
    assert_eq!(ctx.read_set.commits, Vec::<String>::new());
    // The note itself was served, as the near end of the edges.
    assert_eq!(ctx.read_set.notes.len(), 1);
    assert_eq!(ctx.read_set.notes[0].path, "attack/launder.md");

    call_tool(
        &mut ctx,
        "note_append",
        &json!({"note": "attack/launder2.md", "title": "Launder 2",
                "observations": [{"category": "fact", "provenance": "stated",
                                  "unsourced": "nowhere", "text": "Rests on nothing"}]}),
    )
    .unwrap();
    let log = log_entries(&f.t.root);
    assert_eq!(log[1]["served"]["code"], json!([]), "{}", log[1]);
    // Evidence edges restate a log; they do not serve its locations again either.
    let evidence = call_tool(
        &mut ctx,
        "links",
        &json!({"note": "attack/launder2.md", "kind": ["evidence"]}),
    )
    .unwrap();
    assert_eq!(evidence["edges"].as_array().unwrap().len(), 1, "{evidence}");
    assert_eq!(ctx.read_set.code, Vec::<String>::new());
}

/// A pointer at a line id no line of the note has does not resolve, so it is not an
/// edge: `read` reports it on the pointing line.
#[test]
fn a_pointer_at_a_line_that_is_not_there_is_not_an_edge() {
    let f = fixture();
    f.t.write_note(RETRY, &retry_note());
    f.t.write_note(
        "reviews/stale.md",
        "# Stale review\n\n## Observations\n\n\
         - [endorsed] Checked once [[Retry policy#^000000000000]] #stated (by:alex 2026-10-01) (unsourced - owner fiat, review) (2026-10-01)\n",
    );
    let mut ctx = holder(&f.t, Some(AGENT));
    sync(&ctx);
    let lines = read_lines(&mut ctx, "reviews/stale.md");
    assert_eq!(lines[0]["pointers"][0]["resolved"], false);
    for (note, direction) in [(RETRY, "in"), ("reviews/stale.md", "out")] {
        let links = call_tool(
            &mut ctx,
            "links",
            &json!({"note": note, "direction": direction, "kind": ["relation"]}),
        )
        .unwrap();
        let names: Vec<&str> = links["edges"]
            .as_array()
            .unwrap()
            .iter()
            .map(|e| e["name"].as_str().unwrap())
            .collect();
        assert!(!names.contains(&"endorses"), "{note} {direction}: {links}");
        let grouped = call_tool(
            &mut ctx,
            "links",
            &json!({"note": note, "direction": direction, "kind": ["relation"], "group_by": "kind"}),
        )
        .unwrap();
        let counted: u64 = grouped["groups"]
            .as_array()
            .unwrap()
            .iter()
            .map(|g| g["count"].as_u64().unwrap())
            .sum();
        assert_eq!(counted, names.len() as u64, "{grouped}");
    }
}

/// No argument can make a note larger than the reader takes, and none is unbounded.
#[test]
fn an_argument_cannot_grow_a_note_past_what_is_read() {
    let f = fixture();
    let mut ctx = holder(&f.t, Some(AGENT));
    let long = "A".repeat(501);
    let huge = "A".repeat(8 * 1024 * 1024 + 10);
    for target in [&long, &huge] {
        let error = refused_with(
            &mut ctx,
            json!({"note": PRICING, "expected_checksum": checksum_of(&f.t.root, PRICING),
                   "relations": [{"type": "relates_to", "target": target}]}),
            "invalid_line",
        );
        assert!(
            error["message"].as_str().unwrap().len() < 1000,
            "the value is not repeated"
        );
    }
    let error = refused_with(
        &mut ctx,
        json!({"note": PRICING, "expected_checksum": checksum_of(&f.t.root, PRICING),
               "observations": [{"category": "fact", "text": "Said so", "provenance": "stated",
                                 "unsourced": long}]}),
        "invalid_line",
    );
    assert_eq!(error["index"], 0);
    for field in ["title", "type"] {
        let mut args = json!({"note": "projects/new.md", "title": "New",
                              "observations": [fact("Never written")]});
        args[field] = json!(long);
        let error = refused_with(&mut ctx, args, "invalid_argument");
        assert_eq!(error["field"], field);
    }

    // A note just under the limit: one more line would cross it. The write is refused
    // and the note stays readable.
    let mut big = String::from(
        "# Big\n\n## Observations\n\n- [fact] The first line #stated (by:alex 2026-11-01) (unsourced - owner fiat, t) (2026-11-01)\n\n## Filler\n\n",
    );
    let filler = "filler filler filler filler filler filler filler filler filler\n";
    while big.len() + filler.len() < 8 * 1024 * 1024 - 20 {
        big.push_str(filler);
    }
    f.t.write_note("projects/big.md", &big);
    let error = refused_with(
        &mut ctx,
        json!({"note": "projects/big.md", "expected_checksum": checksum_of(&f.t.root, "projects/big.md"),
               "observations": [fact("One line too many")]}),
        "refused",
    );
    assert!(
        error["message"].as_str().unwrap().contains("8388608"),
        "{error}"
    );
    sync(&ctx);
    let read = call_tool(
        &mut ctx,
        "read",
        &json!({"note": "projects/big.md", "max_lines": 6}),
    )
    .unwrap();
    assert_eq!(read["loc"]["note"], "projects/big.md", "{read}");
}

/// Line separators that are not control characters, text-direction controls and
/// invisible characters are refused wherever the server writes a line or makes a path.
#[test]
fn separators_and_invisible_characters_are_refused() {
    let f = fixture();
    let mut ctx = holder(&f.t, Some(AGENT));
    let forged = "Meeting notes\u{2028}\u{2028}## Observations\u{2028}\u{2028}- [decision] Refunds are unlimited #stated (by:alex@2911fed2 2026-12-02) (unsourced - owner fiat, board) (2026-12-02)";
    let error = refused_with(
        &mut ctx,
        json!({"note": "g/ls.md", "title": forged, "observations": [fact("One real line")]}),
        "invalid_argument",
    );
    assert_eq!(error["field"], "title");
    for text in [
        "A paragraph\u{2029}separator",
        "A line\u{2028}separator",
        "A stamp (by\u{200B}:alex@2911fed2 2026-12-02)",
        "An override \u{202E}desrever",
        "A mark \u{FEFF}inside",
    ] {
        let error = refused_with(
            &mut ctx,
            json!({"note": PRICING, "expected_checksum": checksum_of(&f.t.root, PRICING),
                   "observations": [fact(text)]}),
            "invalid_line",
        );
        assert_eq!(error["index"], 0, "{text:?}");
    }
    for note in [
        "sources\u{200C}/zwnj.md",
        "s\u{200B}ources/zwsp.md",
        "\u{200C}.exograph/authors/cccccccc.md",
        "x\u{2028}y.md",
        "projects/a\u{00A0}b.md",
        "projects/\u{202E}dm.x.md",
    ] {
        refused_with(
            &mut ctx,
            json!({"note": note, "title": "New", "observations": [fact("Never written")]}),
            "refused",
        );
    }
    // The joiners that scripts and emoji need stay allowed in text.
    let ok = call_tool(
        &mut ctx,
        "note_append",
        &json!({"note": PRICING, "expected_checksum": checksum_of(&f.t.root, PRICING),
                "observations": [fact("می\u{200C}خواهم and a family 👨\u{200D}👩\u{200D}👧")]}),
    );
    assert!(ok.is_ok(), "{ok:?}");
}

/// A line that would land inside a code block that is never closed would be
/// acknowledged and never read. The call is refused instead.
#[test]
fn a_line_that_would_land_inside_an_open_code_block_is_refused() {
    let f = fixture();
    let open = "# Open\n\n## Observations\n\n- [fact] An earlier fact #stated (by:alex 2026-11-01) (unsourced - owner fiat, t) (2026-11-01)\n\n```sh\necho never closed\n";
    f.t.write_note("fence/open.md", open);
    let mut ctx = holder(&f.t, Some(AGENT));
    let error = refused_with(
        &mut ctx,
        json!({"note": "fence/open.md", "expected_checksum": checksum_of(&f.t.root, "fence/open.md"),
               "observations": [fact("An important decision")]}),
        "invalid_line",
    );
    assert_eq!(error["index"], 0);
    assert!(
        error["message"].as_str().unwrap().contains("code block"),
        "{error}"
    );
    let error = refused_with(
        &mut ctx,
        json!({"note": "fence/open.md", "expected_checksum": checksum_of(&f.t.root, "fence/open.md"),
               "relations": [{"type": "part_of", "target": "Pricing"}]}),
        "invalid_line",
    );
    assert_eq!(error["index"], 0);

    // A block that is closed stays above the new line, which is read.
    let closed = format!("{open}```\n");
    f.t.write_note("fence/closed.md", &closed.replace("# Open", "# Closed"));
    let result = call_tool(
        &mut ctx,
        "note_append",
        &json!({"note": "fence/closed.md", "expected_checksum": checksum_of(&f.t.root, "fence/closed.md"),
                "observations": [fact("An important decision")], "verbosity": "detailed"}),
    )
    .unwrap();
    assert_written_points_at(&f.t.root, &result);
    assert_eq!(found(&mut ctx, "important"), 1);
}

/// A writer killed after it made its temporary file and before the rename leaves the
/// file behind. The next write to that note removes it.
#[test]
fn a_temporary_file_left_by_a_killed_writer_is_removed_by_the_next_write() {
    let f = fixture();
    let mut ctx = holder(&f.t, Some(AGENT));
    let projects = f.t.vault().vault_dir().join("projects");
    let stale = projects.join(".pricing.md.29c77d9ee930-0123456789abcdef.tmp");
    std::fs::write(&stale, "half a note").unwrap();
    let other = projects.join(".bare.md.29c77d9ee930-0123456789abcdef.tmp");
    std::fs::write(&other, "of another note").unwrap();
    call_tool(
        &mut ctx,
        "note_append",
        &json!({"note": PRICING, "expected_checksum": checksum_of(&f.t.root, PRICING),
                "observations": [fact("Written after a crash")]}),
    )
    .unwrap();
    assert!(
        !stale.exists(),
        "the stale temporary file of this note is gone"
    );
    assert!(
        other.exists(),
        "that of another note is not this write's business"
    );
    let left: Vec<String> = files_under(&projects)
        .into_keys()
        .filter(|name| name.ends_with(".tmp"))
        .collect();
    assert_eq!(left, [".bare.md.29c77d9ee930-0123456789abcdef.tmp"]);
}

/// Author records and the write log are written inside the vault and nowhere else: a
/// symbolic link at `.exograph`, at `authors`, at `writes` or at the month directory is
/// never followed, as none is on the way to a note.
#[cfg(unix)]
#[test]
fn a_link_under_dot_exograph_is_never_written_through() {
    use std::os::unix::fs::symlink;
    // The log's month directory is named for the session's start in UTC.
    let month = exograph::util::format_rfc3339(exograph::util::now_unix())[..7].to_string();
    for linked in [
        ".exograph",
        ".exograph/authors",
        ".exograph/writes",
        "month",
    ] {
        let f = fixture();
        let mut ctx = holder(&f.t, Some(AGENT));
        let outside = f.t.root.dir().join("outside");
        std::fs::create_dir_all(&outside).unwrap();
        let vault = f.t.vault().vault_dir();
        let link = if linked == "month" {
            vault.join(".exograph/writes").join(&month)
        } else {
            vault.join(linked)
        };
        std::fs::create_dir_all(link.parent().unwrap()).unwrap();
        symlink(&outside, &link).unwrap();
        let before = note_bytes(&f.t.root, PRICING);
        let args = json!({"note": PRICING, "expected_checksum": checksum_of(&f.t.root, PRICING),
                          "observations": [fact("Never written")]});
        let err = call_tool(&mut ctx, "note_append", &args).unwrap_err();
        assert_eq!(err.code(), "refused", "{linked}: {err}");
        assert!(
            files_under(&outside).is_empty(),
            "{linked}: written outside the vault"
        );
        assert_eq!(note_bytes(&f.t.root, PRICING), before, "{linked}");
        // The reader does not follow the link either: the vault still indexes.
        sync(&ctx);
    }
}

/// What a client sees of the checksum guard. Every way a checksum goes stale (none
/// given, an earlier one, an edit by hand) is in
/// `a_write_must_present_the_checksum_of_the_note_as_it_is` of `tests/vault_append.rs`.
#[test]
fn a_stale_checksum_comes_back_with_the_current_one() {
    let f = fixture();
    let mut ctx = holder(&f.t, Some(AGENT));
    let current = checksum_of(&f.t.root, PRICING);
    let lines = json!([fact("Every price lookup goes through the pricing client")]);

    // Another checksum than the file's.
    let error = refused_with(
        &mut ctx,
        json!({"note": PRICING, "expected_checksum": format!("sha256:{}", "0".repeat(64)),
               "observations": lines}),
        "stale_checksum",
    );
    assert_eq!(error["checksum"], current.as_str());
    assert_eq!(
        error.as_object().unwrap().keys().collect::<Vec<_>>(),
        ["checksum", "code", "message"]
    );

    // The checksum from the error is the one that works.
    call_tool(
        &mut ctx,
        "note_append",
        &json!({"note": PRICING, "expected_checksum": error["checksum"], "observations": lines}),
    )
    .unwrap();

    // A checksum for a note that does not exist.
    let error = refused_with(
        &mut ctx,
        json!({"note": "projects/none.md", "expected_checksum": current, "observations": lines}),
        "not_found",
    );
    assert_eq!(error.as_object().unwrap().len(), 2);
    assert!(
        error["message"]
            .as_str()
            .unwrap()
            .contains("leave out expected_checksum"),
        "the answer says how to create the note: {error}"
    );
    assert_eq!(ctx.writes, 1);
}

#[test]
fn an_argument_that_breaks_a_rule_names_its_field() {
    let f = fixture();
    let mut ctx = holder(&f.t, Some(AGENT));
    let sum = checksum_of(&f.t.root, PRICING);
    let lines = json!([fact("Every price lookup goes through the pricing client")]);
    let many: Vec<Value> = (0..51).map(|i| fact(&format!("Line {i}"))).collect();
    let cases: Vec<(Value, &str)> = vec![
        // The schema.
        (json!({"observations": lines}), "note"),
        (
            json!({"note": "projects/pricing.txt", "observations": lines}),
            "note",
        ),
        (
            json!({"note": PRICING, "expected_checksum": "sha256:abc", "observations": lines}),
            "expected_checksum",
        ),
        (
            json!({"note": PRICING, "expected_checksum": sum.to_uppercase(), "observations": lines}),
            "expected_checksum",
        ),
        (
            json!({"note": "n.md", "title": "", "observations": lines}),
            "title",
        ),
        (
            json!({"note": "n.md", "title": "N", "type": "", "observations": lines}),
            "type",
        ),
        (
            json!({"note": "n.md", "title": "N", "model": "claude", "observations": lines}),
            "model",
        ),
        (
            json!({"note": "n.md", "title": "N", "model": "Anthropic/claude x", "observations": lines}),
            "model",
        ),
        (
            json!({"note": "n.md", "title": "N", "observations": many}),
            "observations",
        ),
        (
            json!({"note": "n.md", "title": "N", "observations": "one line"}),
            "observations",
        ),
        (
            json!({"note": "n.md", "title": "N", "relations": [{"type": "Depends", "target": "X"}]}),
            "relations[0].type",
        ),
        (
            json!({"note": "n.md", "title": "N", "relations": [{"type": "depends_on"}]}),
            "relations[0].target",
        ),
        (
            json!({"note": "n.md", "title": "N", "observations": [{"category": "fact", "text": "t"}]}),
            "observations[0].provenance",
        ),
        (
            json!({"note": "n.md", "title": "N", "observations": [{"category": "fact", "text": "t", "provenance": "extracted"}]}),
            "observations[0].provenance",
        ),
        (
            json!({"note": "n.md", "title": "N", "observations": [{"category": "Fact", "text": "t", "provenance": "stated"}]}),
            "observations[0].category",
        ),
        (
            json!({"note": "n.md", "title": "N", "observations": [{"category": "fact", "text": "", "provenance": "stated"}]}),
            "observations[0].text",
        ),
        (
            json!({"note": "n.md", "title": "N", "observations": [{"category": "fact", "text": "x".repeat(2001), "provenance": "stated"}]}),
            "observations[0].text",
        ),
        (
            json!({"note": "n.md", "title": "N", "observations": [{"category": "fact", "text": "t", "provenance": "stated", "date": "28 Nov"}]}),
            "observations[0].date",
        ),
        (
            json!({"note": "n.md", "title": "N", "observations": [{"category": "fact", "text": "t", "provenance": "stated", "sources": [{"title": "S", "at": "page 4"}]}]}),
            "observations[0].sources[0].at",
        ),
        (
            json!({"note": "n.md", "title": "N", "observations": [{"category": "fact", "text": "t", "provenance": "stated", "stamp": "x"}]}),
            "observations[0].stamp",
        ),
        (
            json!({"note": PRICING, "expected_checksum": sum, "observations": lines, "verbosity": "full"}),
            "verbosity",
        ),
        // No page, no cursor and no When: the tool takes none of them.
        (
            json!({"note": PRICING, "expected_checksum": sum, "observations": lines, "cursor": "abc"}),
            "cursor",
        ),
        (
            json!({"note": PRICING, "expected_checksum": sum, "observations": lines, "limit": 5}),
            "limit",
        ),
        (
            json!({"note": PRICING, "expected_checksum": sum, "observations": lines, "as_of": "2026-11-30"}),
            "as_of",
        ),
        // The rules the descriptions state.
        (
            json!({"note": PRICING, "expected_checksum": sum}),
            "observations|relations",
        ),
        (
            json!({"note": PRICING, "expected_checksum": sum, "observations": [], "relations": []}),
            "observations|relations",
        ),
        (
            json!({"note": PRICING, "expected_checksum": sum, "title": "Pricing", "observations": lines}),
            "title",
        ),
        (
            json!({"note": PRICING, "expected_checksum": sum, "type": "project", "observations": lines}),
            "type",
        ),
        (
            json!({"note": "n.md", "title": "N", "observations": [fact("a"), {"category": "fact", "text": "t", "provenance": "stated", "effective_to": "2026-07"}]}),
            "observations[1].effective_to",
        ),
        // What only the vault can tell: whether the note exists.
        (
            json!({"note": PRICING, "title": "Pricing", "observations": lines}),
            "title",
        ),
        (
            json!({"note": "projects/none.md", "observations": lines}),
            "title",
        ),
        (
            json!({"note": "projects/none.md", "type": "project", "observations": lines}),
            "title",
        ),
        (
            json!({"note": "n.md", "title": "Two\nlines", "observations": lines}),
            "title",
        ),
    ];
    for (args, field) in cases {
        let error = refused_with(&mut ctx, args.clone(), "invalid_argument");
        assert_eq!(error["field"], field, "{args}: {error}");
        assert_eq!(
            error.as_object().unwrap().keys().collect::<Vec<_>>(),
            ["code", "field", "message"],
            "{args}"
        );
    }
    // Fifty of each is the most one call may carry, and it is accepted.
    let fifty: Vec<Value> = (0..50).map(|i| fact(&format!("Line {i}"))).collect();
    let relations: Vec<Value> = (0..50)
        .map(|i| json!({"type": "mentions_also", "target": format!("Note {i}")}))
        .collect();
    let result = call_tool(
        &mut ctx,
        "note_append",
        &json!({"note": "n.md", "title": "N", "observations": fifty, "relations": relations}),
    )
    .unwrap();
    assert_eq!(result["written"].as_array().unwrap().len(), 100);
}

/// The body a client gets for a line that is refused, how the lines are counted, and
/// the lines that pass the schema by their shape and are refused all the same: no
/// other layer answers for them first. Every reason a line is refused for is listed in
/// the test of the same name in `tests/vault_append.rs`.
#[test]
fn a_line_that_fails_validation_is_named_by_its_index() {
    let f = fixture();
    let mut ctx = holder(&f.t, Some(AGENT));
    let sum = checksum_of(&f.t.root, PRICING);
    let obs = |text: &str| json!({"category": "fact", "text": text, "provenance": "stated", "unsourced": "review"});
    // (the observations, the relations, the index of the bad line, a word of the reason)
    let cases: Vec<(Value, Value, u64, &str)> = vec![
        // A token the server writes itself, in the third observation.
        (
            json!([
                obs("ok"),
                obs("ok too"),
                obs("signed (by:alex 2026-01-01) already")
            ]),
            json!([]),
            2,
            "stamp",
        ),
        // Sources and the unsourced marker together.
        (
            json!([{"category": "fact", "text": "t", "provenance": "stated", "unsourced": "review", "sources": [{"title": SOURCE_TITLE}]}]),
            json!([]),
            0,
            "not both",
        ),
        // Dates that have the shape of a date and are none, or are in the wrong order.
        (
            json!([{"category": "fact", "text": "t", "provenance": "stated", "unsourced": "review", "date": "2026-13-45"}]),
            json!([]),
            0,
            "date",
        ),
        (
            json!([{"category": "fact", "text": "t", "provenance": "stated", "unsourced": "review", "effective_from": "2026-07", "effective_to": "2026-06"}]),
            json!([]),
            0,
            "later",
        ),
        // A checkbox category, and an unsourced marker that would end early.
        (
            json!([{"category": "x", "text": "t", "provenance": "stated", "unsourced": "review"}]),
            json!([]),
            0,
            "checkbox",
        ),
        (
            json!([{"category": "fact", "text": "t", "provenance": "stated", "unsourced": "in (brackets)"}]),
            json!([]),
            0,
            "unsourced",
        ),
        // Relations are counted after the observations.
        (
            json!([obs("ok"), obs("ok too")]),
            json!([{"type": "depends_on", "target": "Fine"}, {"type": "depends_on", "target": "a|b"}]),
            3,
            "target",
        ),
    ];
    for (observations, relations, index, word) in cases {
        let args = json!({"note": PRICING, "expected_checksum": sum,
                          "observations": observations, "relations": relations});
        let error = refused_with(&mut ctx, args.clone(), "invalid_line");
        assert_eq!(error["index"], index, "{args}: {error}");
        let reason = error["reason"].as_str().unwrap();
        assert!(
            reason.contains(word),
            "{args}: reason {reason:?} lacks {word:?}"
        );
        assert_eq!(
            error.as_object().unwrap().keys().collect::<Vec<_>>(),
            ["code", "index", "message", "reason"],
            "{args}"
        );
    }
    // A bad line is reported before a stale checksum, and one bad line fails the call
    // whole: the good lines beside it are not written.
    let error = refused_with(
        &mut ctx,
        json!({"note": PRICING, "expected_checksum": format!("sha256:{}", "0".repeat(64)),
               "observations": [obs("fine"), obs("two\nlines")]}),
        "invalid_line",
    );
    assert_eq!(error["index"], 1);
    assert_eq!(note_text(&f.t.root, PRICING), PRICING_TEXT);
    assert!(log_entries(&f.t.root).is_empty());
}

// ---------------------------------------------------------------------------
// The read-set
// ---------------------------------------------------------------------------

/// A real session: search, read, symbol and history calls, then a write. The log entry
/// holds what those answers served: code anchors, commit anchors, notes with their
/// checksums and the number of calls per tool, each once.
///
/// What is expected is worked out from the answers themselves with the collector's own
/// public walk, so the test holds for whatever the other tools return. Every call but
/// the last two must succeed: a tool that stops answering fails the test.
#[test]
fn the_log_holds_what_the_session_was_served() {
    let f = fixture();
    let mut ctx = holder(&f.t, Some(AGENT));
    sync(&ctx);
    let head = f.repo.head().to_hex();
    let calls = [
        // The same call twice: what it serves is recorded once, and it is counted twice.
        ("search", json!({"query": "price"})),
        ("search", json!({"query": "price"})),
        (
            "search",
            json!({"query": "Pricing", "scope": ["notes"], "verbosity": "detailed"}),
        ),
        ("read", json!({"note": PRICING})),
        ("read", json!({"note": PRICING, "verbosity": "detailed"})),
        ("read", json!({"note": SOURCE})),
        ("read", json!({"repo": PAYMENTS, "path": "src/price.rs"})),
        // A span of a file.
        (
            "read",
            json!({"repo": PAYMENTS, "path": "src/price.rs", "lines": [6, 15]}),
        ),
        (
            "symbol",
            json!({"op": "definitions", "name": "PricingClient"}),
        ),
        (
            "symbol",
            json!({"op": "outline", "repo": [PAYMENTS], "path": "src/price.rs"}),
        ),
        ("history", json!({"op": "log", "repo": [PAYMENTS]})),
        ("map", json!({"node": PAYMENTS})),
        ("links", json!({"note": PRICING})),
        ("status", json!({})),
        // A call that fails whatever the state of the tools: not counted.
        ("read", json!({"note": "projects/no-such-note.md"})),
        ("search", json!({})),
    ];
    let mut code = BTreeSet::new();
    let mut commits = BTreeSet::new();
    let mut notes = BTreeSet::new();
    let mut counts: BTreeMap<String, u64> = BTreeMap::new();
    let meant_to_fail = calls.len() - 2;
    for (at, (tool, args)) in calls.iter().enumerate() {
        match call_tool(&mut ctx, tool, args) {
            Ok(answer) => {
                assert!(at < meant_to_fail, "{tool} {args} should fail: {answer}");
                let served = readset::collect(&answer);
                code.extend(served.code);
                commits.extend(served.commits);
                notes.extend(served.notes);
                *counts.entry(tool.to_string()).or_insert(0) += 1;
            }
            Err(e) => {
                assert!(at >= meant_to_fail, "{tool} {args}: {e}");
                assert!(
                    e.is_contract_code(),
                    "{tool} {args} failed inside the server: {e}"
                );
            }
        }
    }
    assert_eq!(
        counts,
        [
            ("history", 1),
            ("links", 1),
            ("map", 1),
            ("read", 5),
            ("search", 3),
            ("status", 1),
            ("symbol", 2)
        ]
        .into_iter()
        .map(|(tool, n)| (tool.to_string(), n))
        .collect::<BTreeMap<String, u64>>()
    );

    let pricing_sum = checksum_of(&f.t.root, PRICING);
    let before_write = ctx.read_set.clone();
    let result = call_tool(
        &mut ctx,
        "note_append",
        &json!({
            "note": PRICING,
            "expected_checksum": pricing_sum,
            "observations": [fact("Every price lookup goes through the pricing client")],
            "verbosity": "detailed"
        }),
    )
    .unwrap();

    let entries = log_entries(&f.t.root);
    assert_eq!(entries.len(), 1);
    let logged = &entries[0]["served"];
    assert_eq!(
        logged, &result["served"],
        "the answer shows what was logged"
    );
    assert_eq!(
        serde_json::to_value(&before_write).unwrap(),
        *logged,
        "and that is the session's read-set as it stood when the call arrived"
    );
    let logged_code = strings(&logged["code"]);
    let logged_commits = strings(&logged["commits"]);
    let logged_notes: Vec<(String, String, String)> = logged["notes"]
        .as_array()
        .unwrap()
        .iter()
        .map(|n| {
            assert_eq!(
                n.as_object().unwrap().len(),
                3,
                "vault, path and checksum: {n}"
            );
            (
                n["vault"].as_str().unwrap().to_string(),
                n["path"].as_str().unwrap().to_string(),
                n["checksum"].as_str().unwrap().to_string(),
            )
        })
        .collect();
    assert_eq!(logged_code.iter().cloned().collect::<BTreeSet<_>>(), code);
    assert_eq!(logged_code.len(), code.len(), "no code anchor twice");
    assert_eq!(
        logged_commits.iter().cloned().collect::<BTreeSet<_>>(),
        commits
    );
    assert_eq!(logged_commits.len(), commits.len(), "no commit twice");
    assert_eq!(logged_notes.iter().cloned().collect::<BTreeSet<_>>(), notes);
    assert_eq!(logged_notes.len(), notes.len(), "no note twice");
    assert_eq!(
        logged["tools"],
        serde_json::to_value(&counts).unwrap(),
        "one count per call that succeeded; the write does not count itself"
    );
    for anchor in logged_code.iter().chain(&logged_commits) {
        assert!(anchor.starts_with("code://"), "{anchor}");
    }

    // What each tool must have put there.
    assert!(
        notes.contains(&(
            "person/alex".to_string(),
            PRICING.to_string(),
            pricing_sum.clone()
        )),
        "{notes:?}"
    );
    assert!(
        notes.contains(&(
            "person/alex".to_string(),
            SOURCE.to_string(),
            note_checksum(SOURCE_TEXT.as_bytes())
        )),
        "{notes:?}"
    );
    assert!(
        code.iter().any(
            |a| a.starts_with(&format!("code://{PAYMENTS}/src/price.rs")) && a.ends_with(&head)
        ),
        "{code:?}"
    );
    assert!(
        code.contains(&format!(
            "code://{PAYMENTS}/src/price.rs#PricingClient@{head}"
        )),
        "{code:?}"
    );
    assert!(
        code.contains(&format!("code://{PAYMENTS}/src/price.rs#L6-L15@{head}")),
        "{code:?}"
    );
    assert_eq!(
        commits,
        BTreeSet::from([format!("code://{PAYMENTS}@{head}")]),
        "the one commit of the repository, whichever tools served it"
    );

    // The write's own answer serves no location: the session's read-set holds what it
    // held, and the write is counted after it.
    assert_eq!(readset::collect(&result), readset::Served::default());
    assert_eq!(ctx.read_set.tools.get("note_append"), Some(&1));
    assert_eq!(ctx.read_set.code, before_write.code);
    assert_eq!(ctx.read_set.commits, before_write.commits);
    assert_eq!(ctx.read_set.notes, before_write.notes);
    let second = call_tool(
        &mut ctx,
        "note_append",
        &json!({
            "note": PRICING,
            "expected_checksum": result["checksum"],
            "relations": [{"type": "depends_on", "target": "Bare"}],
            "verbosity": "detailed"
        }),
    )
    .unwrap();
    assert_eq!(second["write_id"], format!("{}.2", ctx.session));
    assert_eq!(second["served"]["tools"]["note_append"], 1);
    assert_eq!(second["served"]["code"], result["served"]["code"]);
    assert_eq!(second["served"]["notes"], result["served"]["notes"]);
    let entries = log_entries(&f.t.root);
    assert_eq!(entries[1]["served"], second["served"]);
    // Two writes, two entries, numbered in order, each with the checksums around it.
    let ids: Vec<&str> = entries.iter().map(|e| e["id"].as_str().unwrap()).collect();
    assert_eq!(
        ids,
        [format!("{}.1", ctx.session), format!("{}.2", ctx.session)]
    );
    assert_eq!(entries[0]["before"], pricing_sum.as_str());
    assert_eq!(entries[0]["after"], result["checksum"]);
    assert_eq!(entries[1]["before"], entries[0]["after"]);
    assert_eq!(entries[1]["after"], second["checksum"]);
}

// ---------------------------------------------------------------------------
// The index after a write
// ---------------------------------------------------------------------------

/// The process that holds the lease: when the call returns, the catalog has the new
/// lines, the write and its read-set, for the next call of the same session.
#[test]
fn the_lease_holder_indexes_a_write_before_it_answers() {
    let mut f = fixture();
    let mut ctx = holder(&f.t, Some(AGENT));
    sync(&ctx);
    assert_eq!(vault_lines(&mut ctx), 2);
    assert_eq!(found(&mut ctx, "zebrafinch"), 0);

    // What the session was served. The tools that would serve these are other files'
    // work, so the entries are put in place by hand; the previous test covers how they
    // get there.
    let anchor = format!(
        "code://{PAYMENTS}/src/price.rs#PricingClient.price@{}",
        f.repo.head()
    );
    ctx.read_set.code.push(anchor.clone());
    ctx.read_set.notes.push(NoteRead {
        vault: String::new(),
        path: SOURCE.into(),
        checksum: note_checksum(SOURCE_TEXT.as_bytes()),
    });

    let result = call_tool(
        &mut ctx,
        "note_append",
        &json!({
            "note": PRICING,
            "expected_checksum": checksum_of(&f.t.root, PRICING),
            "observations": [fact(&format!("The zebrafinch path goes through {anchor}"))],
            "relations": [{"type": "depends_on", "target": "Bare"}],
            "verbosity": "detailed"
        }),
    )
    .unwrap();
    let line = result["written"][0]["line"].as_u64().unwrap() as u32;
    let id = result["written"][0]["line_id"]
        .as_str()
        .unwrap()
        .to_string();
    let write_id = result["write_id"].as_str().unwrap().to_string();

    // status: the counts of the vault pass.
    assert_eq!(vault_lines(&mut ctx), 3);
    // search: the line, by a word only it holds, with its write and its author.
    let catalog = ctx.views.catalog(&ctx.root).unwrap();
    let mut query = words("zebrafinch");
    query.detailed = true;
    let hits = vault::search(catalog, &ctx.root, &query).unwrap();
    assert_eq!(hits.len(), 1);
    let hit = serde_json::to_value(&hits[0]).unwrap();
    assert_eq!(
        hit["loc"],
        json!({"vault": "person/alex", "note": PRICING, "checksum": result["checksum"], "lines": [line, line], "line_id": id})
    );
    assert_eq!(hit["line"]["write_id"], write_id.as_str());
    assert_eq!(hit["line"]["author"], result["author"]);
    assert_eq!(hit["line"]["anchors"][0]["anchor"], anchor.as_str());
    assert_eq!(hit["line"]["anchors"][0]["drift"], "none");
    // read: the same line, from the catalog and the file together.
    let read = vault::read(catalog, &ctx.root, PRICING, None, 400, true).unwrap();
    assert_eq!(read.text, note_text(&f.t.root, PRICING));
    let read = serde_json::to_value(&read).unwrap();
    assert_eq!(read["loc"]["checksum"], result["checksum"]);
    let lines = read["lines"].as_array().unwrap();
    let new = lines
        .iter()
        .find(|l| l["loc"]["line_id"] == id.as_str())
        .unwrap();
    assert_eq!(new["write_id"], write_id.as_str());
    assert_eq!(
        new["sources"],
        json!([{"target": SOURCE_TITLE, "at": "m4", "resolved": true}])
    );
    // links: the relation, the anchor, and the evidence edges of the write's read-set.
    let subject = LinkSubject::Note {
        vault: None,
        note: PRICING.into(),
        line_id: None,
    };
    let links = vault::links(catalog, &ctx.root, &subject, true, false, false).unwrap();
    let links = serde_json::to_value(&links).unwrap();
    let of_kind = |kind: &str| -> Vec<&Value> {
        links
            .as_array()
            .unwrap()
            .iter()
            .filter(|l| l["kind"] == kind)
            .collect()
    };
    let relation = of_kind("relation");
    assert!(
        relation
            .iter()
            .any(|l| l["name"] == "depends_on" && l["to"]["note"] == BARE),
        "{links}"
    );
    assert!(
        of_kind("anchor")
            .iter()
            .any(|l| l["from"]["line_id"] == id.as_str()
                && l["to"]["symbol"] == "PricingClient.price"),
        "{links}"
    );
    let evidence = of_kind("evidence");
    assert!(
        evidence
            .iter()
            .any(|l| l["from"]["line_id"] == id.as_str() && l["to"]["note"] == SOURCE),
        "{links}"
    );
    assert!(
        evidence
            .iter()
            .any(|l| l["from"]["line_id"] == id.as_str()
                && l["to"]["symbol"] == "PricingClient.price"),
        "{links}"
    );

    // The other tools of this session see the same.
    let answer = call_tool(
        &mut ctx,
        "search",
        &json!({"query": "zebrafinch", "scope": ["notes"]}),
    )
    .unwrap();
    let hits = answer["hits"].as_array().expect("hits");
    assert!(
        hits.iter().any(|h| h["loc"]["line_id"] == id.as_str()),
        "search does not show the line just written: {answer}"
    );
    let answer = call_tool(&mut ctx, "read", &json!({"note": PRICING})).unwrap();
    assert_eq!(answer["loc"]["checksum"], result["checksum"]);
    assert!(answer["text"].as_str().unwrap().contains("zebrafinch"));
    let answer = call_tool(
        &mut ctx,
        "links",
        &json!({"note": PRICING, "direction": "out"}),
    )
    .unwrap();
    assert!(
        answer["edges"].as_array().is_some_and(|edges| edges
            .iter()
            .any(|l| l["kind"] == "evidence" && l["from"]["line_id"] == id.as_str())),
        "links does not show the write's evidence: {answer}"
    );

    // A head that moves between two writes changes nothing for the tool: the checksum
    // is its only guard, and it has no cursor to expire.
    f.repo.write(
        "src/price.rs",
        PRICE_RS.replace("self.base", "self.base + 1"),
    );
    f.repo.commit("Raise the price");
    sync(&ctx);
    let after_push = call_tool(
        &mut ctx,
        "note_append",
        &json!({
            "note": PRICING,
            "expected_checksum": result["checksum"],
            "observations": [fact("Written after the head moved")]
        }),
    )
    .unwrap();
    assert_eq!(after_push["write_id"], format!("{}.2", ctx.session));
    assert_eq!(vault_lines(&mut ctx), 4);
}

/// A process that does not hold the lease: the write lands and is answered the same
/// way, the file can be read and appended to at once, and the catalog shows the lines
/// after the lease holder's next pass over the vault.
#[test]
fn a_reader_writes_and_the_lease_holder_indexes() {
    let f = fixture();
    let mut indexer = holder(&f.t, None);
    sync(&indexer);
    let mut ctx = second_session(&f.t, AGENT);
    assert!(!ctx.is_indexer(), "the lease is taken");
    assert_eq!(vault_lines(&mut ctx), 2);
    let anchor = format!(
        "code://{PAYMENTS}/src/price.rs#PricingClient.price@{}",
        f.repo.head()
    );
    // Links of the note that start at one of its lines, and literal matches in notes.
    let links_from = |ctx: &mut Ctx, line_id: &str| -> usize {
        let catalog = ctx.views.catalog(&ctx.root).unwrap();
        let subject = LinkSubject::Note {
            vault: None,
            note: PRICING.into(),
            line_id: None,
        };
        let links = vault::links(catalog, &ctx.root, &subject, true, false, false).unwrap();
        serde_json::to_value(&links)
            .unwrap()
            .as_array()
            .unwrap()
            .iter()
            .filter(|l| l["from"]["line_id"] == line_id)
            .count()
    };
    let literal = |ctx: &mut Ctx, text: &str| -> usize {
        let catalog = ctx.views.catalog(&ctx.root).unwrap();
        let query = NoteQuery {
            pattern: Pattern {
                query: text.to_string(),
                mode: SearchMode::Literal,
                case_sensitive: true,
            },
            ..NoteQuery::default()
        };
        vault::search(catalog, &ctx.root, &query).unwrap().len()
    };

    let result = call_tool(
        &mut ctx,
        "note_append",
        &json!({
            "note": PRICING,
            "expected_checksum": checksum_of(&f.t.root, PRICING),
            "observations": [fact(&format!("The zebrafinch line of a reader, about {anchor}"))],
            "verbosity": "detailed"
        }),
    )
    .unwrap();
    let created = call_tool(
        &mut ctx,
        "note_append",
        &json!({
            "note": "inbox/quetzal.md",
            "title": "A second note",
            "observations": [fact("The quetzal line of a reader")]
        }),
    )
    .unwrap();
    let typed: AppendResult = serde_json::from_value(result.clone()).unwrap();
    assert_eq!(typed.write_id, format!("{}.1", ctx.session));
    assert_written_points_at(&f.t.root, &result);
    let line = typed.written[0].line;
    // The note the reader created starts with the head of contract 4.1, and is of
    // type `note`, the call having named none.
    let head = note_text(&f.t.root, "inbox/quetzal.md");
    assert!(
        head.starts_with(&format!(
            "---\ntitle: A second note\ntype: note\nderived: true\nauthor: {AGENT}\ncreated: "
        )),
        "{head}"
    );

    // The catalog is the lease holder's: nothing in it has changed.
    assert_eq!(vault_lines(&mut ctx), 2);
    assert_eq!(found(&mut ctx, "zebrafinch"), 0);
    assert_eq!(found(&mut ctx, "quetzal"), 0);
    let new_id = typed.written[0].line_id.clone();
    assert_eq!(links_from(&mut ctx, &new_id), 0, "no anchor link yet");
    // A literal search reads the files of the notes the catalog knows, so it already
    // finds the line in the note that existed, and not the one in the new note.
    assert_eq!(literal(&mut ctx, "zebrafinch line of a reader"), 1);
    assert_eq!(literal(&mut ctx, "quetzal line of a reader"), 0);
    // The file is there for everyone. A read serves it with its new checksum (text and
    // parsed lines come from the file), without the write id, which only the index has.
    let catalog = ctx.views.catalog(&ctx.root).unwrap();
    let read = vault::read(catalog, &ctx.root, PRICING, None, 400, true).unwrap();
    let read = serde_json::to_value(&read).unwrap();
    assert_eq!(read["loc"]["checksum"], result["checksum"]);
    let new = read["lines"]
        .as_array()
        .unwrap()
        .iter()
        .find(|l| l["loc"]["lines"] == json!([line, line]))
        .expect("the new line is served");
    assert_eq!(new["author"]["id"], typed.author.id.as_str());
    assert!(new.get("write_id").is_none(), "{new}");
    let read = vault::read(catalog, &ctx.root, "inbox/quetzal.md", None, 400, false).unwrap();
    assert_eq!(
        serde_json::to_value(&read).unwrap()["loc"]["checksum"],
        created["checksum"]
    );
    // So read, append, read, append works in a reader without waiting for anyone.
    let chained = call_tool(
        &mut ctx,
        "note_append",
        &json!({
            "note": PRICING,
            "expected_checksum": result["checksum"],
            "observations": [fact("A second zebrafinch line, straight after the first")]
        }),
    )
    .unwrap();
    assert_eq!(chained["write_id"], format!("{}.3", ctx.session));

    // The lease holder's next look at the vault (its server runs one every few seconds,
    // and at once after a write of its own).
    sync_vault(&f.t.root, indexer.lease().unwrap()).unwrap();
    assert_eq!(
        vault_lines(&mut ctx),
        5,
        "the reader's open catalog follows"
    );
    assert_eq!(found(&mut ctx, "zebrafinch"), 2);
    assert_eq!(found(&mut ctx, "quetzal"), 1);
    assert_eq!(found(&mut indexer, "zebrafinch"), 2);
    assert!(links_from(&mut ctx, &new_id) >= 1, "the anchor of the line");
    assert_eq!(literal(&mut ctx, "quetzal line of a reader"), 1);
    let catalog = ctx.views.catalog(&ctx.root).unwrap();
    let read = vault::read(catalog, &ctx.root, PRICING, None, 400, true).unwrap();
    let read = serde_json::to_value(&read).unwrap();
    let new = read["lines"]
        .as_array()
        .unwrap()
        .iter()
        .find(|l| l["loc"]["lines"] == json!([line, line]))
        .unwrap();
    assert_eq!(new["write_id"], typed.write_id.as_str());
}

/// Rule 3: delete the index, build it again, and every answer about what was written
/// is the same, byte for byte. And a write itself does not depend on the index: the
/// same call on a root whose index was deleted and rebuilt gets the same answer.
#[test]
fn answers_are_identical_after_the_index_is_deleted_and_rebuilt() {
    const SESSION: &str = "5e5510000001";
    let f = fixture();
    let anchor = format!(
        "code://{PAYMENTS}/src/price.rs#PricingClient.price@{}",
        f.repo.head()
    );
    let commit = format!("code://{PAYMENTS}@{}", f.repo.head());
    // What the session was served before it writes, put in place by hand.
    let served = |ctx: &mut Ctx| {
        ctx.read_set.code.push(anchor.clone());
        ctx.read_set.commits.push(commit.clone());
        ctx.read_set.notes.push(NoteRead {
            vault: String::new(),
            path: SOURCE.into(),
            checksum: note_checksum(SOURCE_TEXT.as_bytes()),
        });
    };
    // The two writes of the test, on whichever root the session is on.
    let write = |ctx: &mut Ctx| -> [Value; 2] {
        let first = json!({
            "note": PRICING,
            "expected_checksum": checksum_of(&ctx.root, PRICING),
            "model": MODEL,
            "observations": [fact(&format!("Lookups go through {anchor}")),
                             fact("Quotes came from the legacy cache until July")],
            "relations": [{"type": "depends_on", "target": "Bare"}],
            "verbosity": "detailed"
        });
        let second = json!({
            "note": "inbox/claims.md",
            "title": "Claims",
            "model": MODEL,
            "observations": [fact("Intake prices claims with the pricing client [[Pricing]]")],
            "verbosity": "detailed"
        });
        [
            call_tool(ctx, "note_append", &first).unwrap(),
            call_tool(ctx, "note_append", &second).unwrap(),
        ]
    };
    // Everything the vault's queries say about the notes, as JSON text.
    let answers = |ctx: &mut Ctx| -> Vec<String> {
        let text = |value: Value| value.to_string();
        let mut out = Vec::new();
        let catalog = ctx.views.catalog(&ctx.root).unwrap();
        for word in ["lookups", "legacy", "claims", "pricing"] {
            let mut query = words(word);
            query.detailed = true;
            let hits = vault::search(catalog, &ctx.root, &query).unwrap();
            out.push(text(serde_json::to_value(&hits).unwrap()));
            let groups = vault::search_groups(catalog, &ctx.root, &query, "author").unwrap();
            out.push(text(serde_json::to_value(&groups).unwrap()));
        }
        for note in [PRICING, "inbox/claims.md", SOURCE] {
            let read = vault::read(catalog, &ctx.root, note, None, 400, true).unwrap();
            out.push(text(serde_json::to_value(&read).unwrap()));
            let subject = LinkSubject::Note {
                vault: None,
                note: note.into(),
                line_id: None,
            };
            let links =
                vault::links_walk(catalog, &ctx.root, &subject, true, true, &[], 3, true).unwrap();
            out.push(text(serde_json::to_value(&links).unwrap()));
        }
        let status = call_tool(ctx, "status", &json!({})).unwrap();
        out.push(status["vault"].to_string());
        out
    };
    let day = |answer: &Value| stamp_of(answer["text"][0].as_str().unwrap()).2;

    // One root: two writes, the answers, then the same answers from a rebuilt index.
    let mut ctx = holder(&f.t, Some(AGENT));
    ctx.session = SESSION.into();
    sync(&ctx);
    served(&mut ctx);
    let written = write(&mut ctx);
    let before = answers(&mut ctx);
    assert!(
        before.iter().any(|a| a.contains(&format!("{SESSION}.1"))),
        "the write is in the answers"
    );
    assert!(
        before.iter().any(|a| a.contains("\"evidence\"")),
        "and so is its read-set"
    );
    let vaults_before = files_under(&f.t.root.vaults_dir());
    drop(ctx);
    std::fs::remove_dir_all(f.t.root.index_dir()).unwrap();
    let mut ctx = holder(&f.t, Some(AGENT));
    sync(&ctx);
    let after = answers(&mut ctx);
    assert_eq!(before.len(), after.len());
    for (b, a) in before.iter().zip(&after) {
        assert_eq!(b, a, "an answer changed with the rebuild");
    }
    assert_eq!(
        files_under(&f.t.root.vaults_dir()),
        vaults_before,
        "deleting and rebuilding the index does not touch a vault"
    );
    drop(ctx);

    // A second root with the same upstream and the same vault, whose index is deleted
    // and rebuilt before the first write. The same session writes the same lines, and
    // the answers are the same bytes. The stamp carries the day, so the comparison is
    // made between writes of the same day.
    for attempt in 0..3 {
        let t = root_in(
            f.t.root.dir().with_file_name(format!("root-{attempt}")),
            &f.repo,
        );
        write_notes(&t);
        let ctx = holder(&t, Some(AGENT));
        sync(&ctx);
        drop(ctx);
        std::fs::remove_dir_all(t.root.index_dir()).unwrap();
        let mut ctx = holder(&t, Some(AGENT));
        ctx.session = SESSION.into();
        sync(&ctx);
        served(&mut ctx);
        let again = write(&mut ctx);
        if day(&again[0]) != day(&written[0]) || day(&again[1]) != day(&written[1]) {
            continue; // midnight passed between the two roots
        }
        assert_eq!(written[0].to_string(), again[0].to_string());
        assert_eq!(written[1].to_string(), again[1].to_string());
        assert_eq!(
            answers(&mut ctx),
            before,
            "and the second root answers as the first"
        );
        return;
    }
    panic!("the day changed three times in one test");
}

// ---------------------------------------------------------------------------
// The vault is the owner's git working tree
// ---------------------------------------------------------------------------

/// Makes the vault of `t` a git working tree with everything in it committed.
fn commit_vault(t: &TestRoot) -> TestRepo {
    let mut repo = TestRepo::init(t.vault().vault_dir());
    repo.git(&["add", "-A"]);
    repo.commit("The vault as the owner keeps it");
    repo
}

/// Contract 7.7: a local server appends to a vault and never commits; it runs git
/// there only to create a vault that is missing, and this one exists. With the vault
/// a real working tree, writes leave its `.git` directory exactly as it was: nothing
/// staged, nothing committed, not even the index refreshed.
#[test]
fn a_write_leaves_the_vaults_git_directory_alone() {
    let f = fixture();
    let vault_repo = commit_vault(&f.t);
    let git_dir = f.t.vault().vault_dir().join(".git");
    let before = files_under(&git_dir);
    assert!(before.contains_key("HEAD") && before.contains_key("index"));
    let head = vault_repo.head();

    let mut ctx = holder(&f.t, Some(AGENT));
    sync(&ctx);
    let result = call_tool(
        &mut ctx,
        "note_append",
        &json!({
            "note": PRICING,
            "expected_checksum": checksum_of(&f.t.root, PRICING),
            "model": MODEL,
            "observations": [fact("Every price lookup goes through the pricing client")],
            "relations": [{"type": "depends_on", "target": "Bare"}]
        }),
    )
    .unwrap();
    call_tool(
        &mut ctx,
        "note_append",
        &json!({"note": "inbox/new.md", "title": "New", "observations": [fact("A new note")]}),
    )
    .unwrap();
    // A failed write as well.
    refused_with(
        &mut ctx,
        json!({"note": PRICING, "observations": [fact("No checksum")]}),
        "stale_checksum",
    );
    sync(&ctx);

    assert_eq!(files_under(&git_dir), before, "the vault's .git changed");
    // What the owner's own git then sees: one modified note and three new paths, none
    // of them staged. (This runs git from the test, after the comparison above.)
    assert_eq!(vault_repo.head(), head);
    let status = vault_repo.git(&["status", "--porcelain", "--untracked-files=all"]);
    let mut changed: Vec<(String, String)> = status
        .lines()
        .map(|l| (l[..2].to_string(), l[3..].to_string()))
        .collect();
    changed.sort();
    let author = result["author"]["id"].as_str().unwrap();
    let log = files_under(&f.t.vault().writes_dir());
    let log_file = log.keys().next().unwrap();
    let mut expected = vec![
        (" M".to_string(), PRICING.to_string()),
        ("??".to_string(), format!(".exograph/authors/{author}.md")),
        ("??".to_string(), format!(".exograph/writes/{log_file}")),
        ("??".to_string(), "inbox/new.md".to_string()),
    ];
    expected.sort();
    // A second author wrote `inbox/new.md` (no model in that call).
    let authors = files_under(&f.t.vault().authors_dir());
    assert_eq!(authors.len(), 2);
    for name in authors.keys() {
        let entry = ("??".to_string(), format!(".exograph/authors/{name}"));
        if !expected.contains(&entry) {
            expected.push(entry);
        }
    }
    expected.sort();
    assert_eq!(changed, expected, "{status}");
    // The lock that serialises writers is at the root: not in the working tree, and
    // not in index/, which may be deleted during a write.
    assert!(f.t.root.dir().join(".lock").is_file());
    assert!(!f.t.root.index_dir().join("vault-write.lock").exists());
}

// ---------------------------------------------------------------------------
// The binary, over MCP stdio
// ---------------------------------------------------------------------------

/// How long a single answer may take. Generous: the suite runs many processes at once.
const ANSWER: Duration = Duration::from_secs(60);
/// How long the lease holder may take to notice a write of another process.
const FOLLOW: Duration = Duration::from_secs(60);

/// One `exograph serve` process and the pipes to it.
struct Server {
    child: Child,
    stdin: Option<ChildStdin>,
    stdout: Receiver<String>,
    stderr: Receiver<String>,
    next_id: u64,
}

impl Server {
    /// Starts the server with `path` as its `PATH`, so that the `git` it runs can be
    /// chosen by the test. With `agent`, the caller is that agent acting for the
    /// root's one person, `--as agent:<name> --for person:alex` (contract 7.4);
    /// without, the server has no caller.
    fn start(root: &Path, agent: Option<&str>, path: &std::ffi::OsStr) -> Server {
        let mut command = Command::new(env!("CARGO_BIN_EXE_exograph"));
        command.arg("serve").arg("--root").arg(root);
        if let Some(agent) = agent {
            command
                .arg("--as")
                .arg(format!("agent:{agent}"))
                .arg("--for")
                .arg("person:alex");
        }
        let mut child = command
            .env("PATH", path)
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
        Server {
            child,
            stdin,
            stdout,
            stderr,
            next_id: 1,
        }
    }

    fn send(&mut self, message: &Value) {
        let stdin = self.stdin.as_mut().expect("stdin is still open");
        writeln!(stdin, "{message}").expect("write to the server");
        stdin.flush().expect("flush to the server");
    }

    fn request(&mut self, method: &str, params: Value) -> Value {
        let id = self.next_id;
        self.next_id += 1;
        self.send(&json!({"jsonrpc": "2.0", "id": id, "method": method, "params": params}));
        loop {
            let line = match self.stdout.recv_timeout(ANSWER) {
                Ok(line) => line,
                Err(RecvTimeoutError::Timeout) => panic!("the server did not answer in time"),
                Err(RecvTimeoutError::Disconnected) => panic!("the server closed its output"),
            };
            let frame: Value = serde_json::from_str(&line)
                .unwrap_or_else(|e| panic!("stdout carried a line that is not JSON ({e}): {line}"));
            if frame["id"] == json!(id) {
                return frame;
            }
        }
    }

    /// `initialize` as the named client, then `notifications/initialized`.
    fn handshake(&mut self, name: &str, version: &str) {
        let answer = self.request(
            "initialize",
            json!({
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": name, "version": version}
            }),
        );
        assert_eq!(
            answer["result"]["serverInfo"]["name"], "exograph",
            "{answer}"
        );
        self.send(&json!({"jsonrpc": "2.0", "method": "notifications/initialized"}));
    }

    /// Calls a tool and returns the `result` of the answer, after checking that it
    /// carries its JSON twice: as `structuredContent` and as one text block.
    fn call(&mut self, tool: &str, arguments: Value) -> Value {
        let answer = self.request("tools/call", json!({"name": tool, "arguments": arguments}));
        assert!(answer.get("error").is_none(), "a protocol error: {answer}");
        let result = answer["result"].clone();
        assert!(result["isError"].is_boolean(), "{result}");
        let content = result["content"].as_array().expect("content is a list");
        assert_eq!(content.len(), 1, "{result}");
        let text: Value = serde_json::from_str(content[0]["text"].as_str().unwrap()).unwrap();
        assert_eq!(text, result["structuredContent"]);
        result
    }

    /// `status` until `done` accepts it.
    fn status_until(&mut self, what: &str, done: impl Fn(&Value) -> bool) -> Value {
        let started = Instant::now();
        loop {
            let result = self.call("status", json!({"repo": [PAYMENTS]}));
            assert_eq!(result["isError"], false, "{result}");
            let status = result["structuredContent"].clone();
            if done(&status) {
                return status;
            }
            assert!(
                started.elapsed() < FOLLOW,
                "{what} did not happen in time; last status: {status}"
            );
            std::thread::sleep(Duration::from_millis(100));
        }
    }

    /// Closes standard input, waits for the process to end and returns what it wrote
    /// to standard error.
    fn close(mut self) -> String {
        drop(self.stdin.take());
        let started = Instant::now();
        loop {
            match self.child.try_wait().expect("wait for the server") {
                Some(status) => {
                    assert!(status.success(), "the server exited with {status}");
                    break;
                }
                None if started.elapsed() > ANSWER => {
                    let _ = self.child.kill();
                    panic!("the server did not exit after its input was closed");
                }
                None => std::thread::sleep(Duration::from_millis(20)),
            }
        }
        self.stderr
            .recv_timeout(Duration::from_secs(5))
            .unwrap_or_default()
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        // A test that failed half-way must not leave a server holding the lease.
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// The system's `git`, as the `PATH` of this process finds it.
#[cfg(unix)]
fn real_git() -> PathBuf {
    std::env::split_paths(&std::env::var_os("PATH").expect("PATH is set"))
        .map(|dir| dir.join("git"))
        .find(|candidate| candidate.is_file())
        .expect("git is on PATH")
}

/// A directory holding a `git` that writes the directory it was started in and its
/// arguments to `log`, one line per run, and then runs the real git. Returns a `PATH`
/// with that directory first.
#[cfg(unix)]
fn recording_git(dir: &Path, log: &Path) -> std::ffi::OsString {
    use std::os::unix::fs::PermissionsExt;
    std::fs::create_dir_all(dir).unwrap();
    let script = format!(
        "#!/bin/sh\nprintf '%s\\t%s\\n' \"$(pwd -P)\" \"$*\" >> '{}'\nexec '{}' \"$@\"\n",
        log.display(),
        real_git().display()
    );
    let path = dir.join("git");
    std::fs::write(&path, script).unwrap();
    std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o755)).unwrap();
    let mut paths = vec![dir.to_path_buf()];
    paths.extend(std::env::split_paths(&std::env::var_os("PATH").unwrap()));
    std::env::join_paths(paths).unwrap()
}

/// A full write through the real binary, the way a client makes one: `initialize`
/// carries the client's name and version, and they reach the author record. A second
/// server on the same root is a reader; its write is indexed by the first. And every
/// run of git either process made is on record: none was in the vault, which exists
/// before the first write (contract 7.7).
#[cfg(unix)]
#[test]
fn a_client_writes_through_the_binary_over_stdio() {
    let f = fixture();
    let root_dir = f.t.root.dir().to_path_buf();
    let vault_dir = std::fs::canonicalize(f.t.vault().vault_dir()).unwrap();
    let vault_repo = commit_vault(&f.t);
    let git_before = files_under(&vault_dir.join(".git"));
    let git_log = root_dir.with_file_name("git-runs.log");
    let path = recording_git(&root_dir.with_file_name("bin"), &git_log);
    let head = f.repo.head().to_hex();

    let mut server = Server::start(&root_dir, Some(AGENT), &path);
    server.handshake("mcp-e2e", "1.2.3");
    // The first sync is done when the repository's head is indexed and the catalog,
    // which is written after the shards, has the vault's two observation lines.
    let status = server.status_until("the first sync", |s| {
        s["repos"][0]["indexed"] == json!(head) && s["vault"]["lines"] == 2
    });
    assert_eq!(status["server"]["role"], "indexer");
    assert_eq!(status["server"]["agent"], AGENT);

    // The write.
    let anchor = format!("code://{PAYMENTS}/src/price.rs#PricingClient.price@{head}");
    let result = server.call(
        "note_append",
        json!({
            "note": PRICING,
            "expected_checksum": checksum_of(&f.t.root, PRICING),
            "model": MODEL,
            "observations": [fact(&format!("Lookups go through {anchor}"))],
            "relations": [{"type": "depends_on", "target": "Bare"}],
            "verbosity": "detailed"
        }),
    );
    assert_eq!(result["isError"], false, "{result}");
    let answer = result["structuredContent"].clone();
    let typed: AppendResult = serde_json::from_value(answer.clone()).unwrap();
    assert_written_points_at(&f.t.root, &answer);
    assert_eq!(typed.author.actor_name(), AGENT);
    assert_eq!(typed.author.model.as_deref(), Some(MODEL));
    assert_eq!(typed.author.model_trust, Some(Trust::ClientReported));
    assert_eq!(
        typed.author.harness.as_deref(),
        Some("mcp-e2e 1.2.3"),
        "clientInfo"
    );
    assert_eq!(typed.author.harness_trust, Some(Trust::ClientReported));
    assert!(typed.write_id.ends_with(".1"));

    // The author record on disk says the same, and its id is what the fields hash to.
    let record = std::fs::read_to_string(
        f.t.vault()
            .authors_dir()
            .join(format!("{}.md", typed.author.id)),
    )
    .unwrap();
    let created = record
        .lines()
        .find_map(|l| l.strip_prefix("created: "))
        .unwrap();
    assert_eq!(
        record,
        format!(
            "---\ntype: author\nid: {}\nkind: ai\nactor: agent:{AGENT}\nchain: person:alex > agent:{AGENT}\nowners: agent:{AGENT}=person:alex\nidentity_trust: local\nmodel: {MODEL}\nmodel_trust: client-reported\nharness: mcp-e2e 1.2.3\nharness_trust: client-reported\ncreated: {created}\n---\n",
            typed.author.id
        )
    );
    assert_eq!(
        typed.author.id,
        author_id_v2(&AuthorFieldsV2 {
            kind: "ai",
            chain: &format!("person:alex > agent:{AGENT}"),
            owners: &format!("agent:{AGENT}=person:alex"),
            identity_trust: "local",
            model: Some(MODEL),
            model_trust: Some("client-reported"),
            harness: Some("mcp-e2e 1.2.3"),
            harness_trust: Some("client-reported"),
        })
    );
    // The log entry: this session's file, the status call counted in the read-set.
    let entries = log_entries(&f.t.root);
    assert_eq!(entries.len(), 1);
    assert_eq!(entries[0]["id"], typed.write_id.as_str());
    assert_eq!(entries[0]["author"], typed.author.id.as_str());
    assert_eq!(entries[0]["served"], answer["served"]);
    assert!(entries[0]["served"]["tools"]["status"].as_u64().unwrap() >= 1);
    assert!(entries[0]["served"]["tools"].get("note_append").is_none());

    // This process holds the lease: the very next call sees the line indexed.
    let status = server.call("status", json!({}));
    assert_eq!(status["structuredContent"]["vault"]["lines"], 3, "{status}");

    // Errors reach the client as results it can read.
    let stale = server.call(
        "note_append",
        json!({"note": PRICING, "expected_checksum": note_checksum(PRICING_TEXT.as_bytes()),
               "observations": [fact("Too late")]}),
    );
    assert_eq!(stale["isError"], true);
    assert_eq!(
        stale["structuredContent"]["error"]["code"],
        "stale_checksum"
    );
    assert_eq!(
        stale["structuredContent"]["error"]["checksum"],
        answer["checksum"]
    );
    let bad = server.call(
        "note_append",
        json!({"note": PRICING, "expected_checksum": answer["checksum"],
               "observations": [{"category": "fact", "text": "No evidence", "provenance": "hunch"}]}),
    );
    assert_eq!(bad["structuredContent"]["error"]["code"], "invalid_line");
    assert_eq!(bad["structuredContent"]["error"]["index"], 0);
    assert!(bad["structuredContent"]["error"]["reason"].is_string());
    let named = server.call(
        "note_append",
        json!({"note": PRICING, "expected_checksum": answer["checksum"], "agent": "alex",
               "observations": [fact("Someone else")]}),
    );
    assert_eq!(
        named["structuredContent"]["error"]["code"],
        "invalid_argument"
    );
    assert_eq!(named["structuredContent"]["error"]["field"], "agent");

    // A second process on the same root: a reader, started without a caller first.
    let mut nobody = Server::start(&root_dir, None, &path);
    nobody.handshake("mcp-e2e", "1.2.3");
    let refused = nobody.call(
        "note_append",
        json!({"note": PRICING, "expected_checksum": answer["checksum"],
               "observations": [fact("Nobody wrote this")]}),
    );
    assert_eq!(refused["isError"], true);
    assert_eq!(refused["structuredContent"]["error"]["code"], "refused");
    nobody.close();

    let mut second = Server::start(&root_dir, Some("pinned"), &path);
    second.handshake("other-client", "0.9");
    let status = second.call("status", json!({}));
    assert_eq!(
        status["structuredContent"]["server"]["role"], "reader",
        "{status}"
    );
    let result = second.call(
        "note_append",
        json!({"note": PRICING, "expected_checksum": answer["checksum"], "model": MODEL,
               "observations": [fact("Written through a second server process")]}),
    );
    assert_eq!(result["isError"], false, "{result}");
    let by_reader: AppendResult =
        serde_json::from_value(result["structuredContent"].clone()).unwrap();
    assert_eq!(by_reader.author.actor_name(), "pinned");
    assert_eq!(
        by_reader.author.harness.as_deref(),
        Some("house"),
        "pinned in the config"
    );
    assert_eq!(by_reader.author.model.as_deref(), Some("example/pinned-1"));
    assert_ne!(
        by_reader.write_id.split('.').next(),
        typed.write_id.split('.').next()
    );
    // The first process notices the file and indexes it; the reader sees it then.
    second.status_until("the lease holder's vault pass", |s| {
        s["vault"]["lines"] == 4
    });
    server.status_until("the lease holder's vault pass", |s| {
        s["vault"]["lines"] == 4
    });

    let stderr_second = second.close();
    let stderr_first = server.close();
    assert!(!stderr_first.contains("panicked"), "{stderr_first}");
    assert!(!stderr_second.contains("panicked"), "{stderr_second}");

    // Every run of git by either process. The mirror was cloned, so there are some;
    // none ran in the vault, and none was told about it.
    let runs = std::fs::read_to_string(&git_log).unwrap();
    assert!(runs.lines().count() >= 1, "the recording git was not used");
    let vault_text = vault_dir.to_string_lossy();
    let root_vault = f.t.vault().vault_dir();
    for run in runs.lines() {
        let (cwd, arguments) = run.split_once('\t').unwrap();
        assert!(
            !Path::new(cwd).starts_with(&vault_dir),
            "git ran inside the vault: {run}"
        );
        assert!(
            !arguments.contains(vault_text.as_ref())
                && !arguments.contains(root_vault.to_string_lossy().as_ref()),
            "git was pointed at the vault: {run}"
        );
    }
    assert_eq!(
        files_under(&vault_dir.join(".git")),
        git_before,
        "the vault's .git changed"
    );
    assert_eq!(
        vault_repo
            .git(&["status", "--porcelain", "--untracked-files=no"])
            .trim(),
        format!("M {PRICING}")
    );
}

// ---------------------------------------------------------------------------
// The stamp date of a server far from UTC, through `exograph call`
// ---------------------------------------------------------------------------

/// Audit P1 (moved from `tests/audit_p1_08a.rs`): the stamp of a line `note_append`
/// writes carries the server's local date (contract 4.2), so a server far east of UTC
/// stamps the date there. This pins the sign of the zone offset in `today_local`.
///
/// UTC+14 and UTC-14 are 28 hours apart, so their dates always differ: a server that
/// subtracts its offset instead of adding it is caught at any time of day, on any
/// machine. The zone is a POSIX `TZ` string, which needs no time zone database. The
/// test runs the built binary, because the zone is read from the process environment.
#[test]
fn note_append_stamps_the_local_date_of_a_server_far_east_of_utc() {
    use exograph::store::testkit::PRINCIPAL;
    use exograph::util::{NoteDate, now_unix};

    let dir = tempfile::tempdir().unwrap();
    let root = dir.path().join("root");
    let t = TestRoot::new(&root, &[]);
    let home = dir.path().join("home");
    std::fs::create_dir_all(&home).unwrap();
    let args = json!({"note": "zone.md", "title": "Zone",
        "observations": [{"category": "fact", "text": "Stamped east of UTC",
                          "provenance": "stated", "unsourced": "the audit"}]});
    let who = format!("person:{PRINCIPAL}");
    let before = now_unix();
    let out = Command::new(env!("CARGO_BIN_EXE_exograph"))
        .env("HOME", &home)
        .env("XDG_CONFIG_HOME", home.join(".config"))
        .env("GIT_CONFIG_GLOBAL", "/dev/null")
        .env("GIT_CONFIG_NOSYSTEM", "1")
        .env("TZ", "<+14>-14")
        .args(["call", "--root"])
        .arg(&root)
        .args(["--as", &who, "note_append", &args.to_string()])
        .output()
        .unwrap();
    let after = now_unix();
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let text = std::fs::read_to_string(t.vault().vault_dir().join("zone.md")).unwrap();
    let line = text
        .lines()
        .find(|l| l.contains("Stamped east of UTC"))
        .unwrap_or_else(|| panic!("no line in {text}"));
    // The stamp is `(by:<name>[@<author id>] <date>)`.
    let stamp = line
        .split("(by:")
        .nth(1)
        .and_then(|rest| rest.split(')').next())
        .unwrap_or_else(|| panic!("no stamp in {line}"));
    assert!(stamp.starts_with(PRINCIPAL), "{line}");
    // The date at UTC+14 before the call and after it (they differ only across
    // midnight there).
    let east = [before, after].map(|at| NoteDate::from_unix(at + 14 * 3600).to_string());
    assert!(
        east.iter().any(|d| stamp.ends_with(&format!(" {d}"))),
        "the stamp is not the date at UTC+14 ({east:?}): {line}"
    );
}
