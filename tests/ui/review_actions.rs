//! What a review action leaves behind, and what it refuses when the page is out of
//! date. Every request goes over HTTP to the binary under test, so the same checks work
//! against an installed release and a local binary.
//!
//! - Accept, correct and dismiss add one line and a write record of the person; a
//!   correction is the text the person confirmed. The line they review keeps its bytes
//!   and its author. Once indexed, the review takes it out of the inbox for good: also
//!   after the index is deleted and built again.
//! - A draft made before the note changed is `stale_checksum` for every action while
//!   its line is still there and unreviewed. No line and no write record is made, the
//!   write session stays open, and a fresh draft in it succeeds.
//! - Of two people with the same draft, the second is refused, and adds no line
//!   and no write record.
//! - A page of the inbox is never silently partial: a cursor expires when a note of the
//!   queue changes, and an item too long for an answer says that it was cut. Its draft,
//!   which no write could take, is refused rather than cut. A line past the first 2,000
//!   of its note is drafted and accepted like any other.

use super::{Server, hosted, issue, sync, write};
use exo_hash::line_id;
use serde_json::{Value, json};
use std::path::Path;

struct Org(tempfile::TempDir);

impl Org {
    fn root(&self) -> &Path {
        self.0.path()
    }
    fn write(&self, vault: &str, path: &str, body: &str) {
        write(self.root(), vault, path, body);
    }
    fn sync(&self) {
        sync(self.root());
    }
}

fn org() -> Org {
    let o = Org(tempfile::tempdir().unwrap());
    std::fs::write(
        o.root().join("exograph.toml"),
        r#"schema = 2
organisation = "larkspur"
[people.bob]
[people.carol]
[agents.juno]
owner = "team:platform"
teams = ["platform"]
"#,
    )
    .unwrap();
    o.write(
        "org",
        "sources/interview.md",
        "---\ntitle: Interview\n---\n# Interview\n",
    );
    o.write(
        "org",
        "handbook.md",
        "---\ntitle: handbook\n---\n# handbook\n",
    );
    o
}

struct Answer {
    status: u16,
    body: String,
}

impl Answer {
    fn json(&self) -> Value {
        serde_json::from_str(&self.body).unwrap()
    }
}

impl Server {
    fn review_get(&self, path: &str, token: &str) -> Answer {
        let (status, body) = self.send("GET", path, token, "");
        Answer { status, body }
    }
}

/// A query string value, percent-encoded.
pub fn encode(text: &str) -> String {
    let mut out = String::new();
    for byte in text.bytes() {
        if byte.is_ascii_alphanumeric() || b"-._~".contains(&byte) {
            out.push(byte as char);
        } else {
            out.push_str(&format!("%{byte:02X}"));
        }
    }
    out
}

/// An agent's line, as `note_append` stamps one.
const AGENT_LINE: &str =
    "- [idea] Batch the pages #hunch (by:juno 2026-02-01) (unsourced - owner fiat, planning)";
const ACTIONS: [&str; 3] = ["accept", "correct", "dismiss"];

fn body(title: &str, line: &str) -> String {
    format!(
        "---\ntitle: {title}\n---\n# {title}\n\n## Observations\n\n{line}\n\n## Relations\n\n- relates_to [[handbook]]\n"
    )
}

fn text_of(o: &Org, note: &str) -> String {
    std::fs::read_to_string(o.root().join("vaults/org").join(note)).unwrap()
}

/// One person at one server, in one write session.
struct Tab<'a> {
    server: &'a Server,
    token: String,
    session: String,
}

impl<'a> Tab<'a> {
    fn open(server: &'a Server, o: &Org, person: &str) -> Tab<'a> {
        let token = issue(o.root(), person, None);
        let (status, body) = server.send("POST", "/api/session/new", &token, "{}");
        let opened = Answer { status, body };
        assert_eq!(opened.status, 200, "{}", opened.body);
        let session = opened.json()["session"].as_str().unwrap().to_string();
        Tab {
            server,
            token,
            session,
        }
    }

    fn post(&self, path: &str, body: &Value) -> Answer {
        let (status, body) = self.server.request(
            "POST",
            path,
            &self.token,
            &body.to_string(),
            Some(&self.session),
        );
        Answer { status, body }
    }

    fn draft(&self, note: &str, line: &str) -> Value {
        let got = self.post(
            "/api/review/draft",
            &json!({"vault": "org", "note": note, "line_id": line_id(line)}),
        );
        assert_eq!(got.status, 200, "{}", got.body);
        got.json()
    }

    /// Sends `action` with what `draft` showed.
    fn act(&self, action: &str, draft: &Value) -> Answer {
        let mut request = json!({
            "vault": draft["vault"],
            "note": draft["note"],
            "line_id": draft["line_id"],
            "expected_checksum": draft["expected_checksum"],
            "unsourced": "review inbox",
        });
        if action == "correct" {
            request["text"] = draft["text"].clone();
        }
        self.post(&format!("/api/review/{action}"), &request)
    }
}

/// The items of `org`'s notes under `folder`, over every page.
fn inbox(server: &Server, token: &str, folder: &str) -> Vec<Value> {
    let mut found = Vec::new();
    let mut next = String::new();
    loop {
        let got = server.review_get(&format!("/api/review?limit=200{next}"), token);
        assert_eq!(got.status, 200, "{}", got.body);
        let page = got.json();
        for item in page["items"].as_array().unwrap() {
            if item["vault"] == "org" && item["note"].as_str().unwrap().starts_with(folder) {
                found.push(item.clone());
            }
        }
        assert_eq!(page["more"], page.get("cursor").is_some(), "{page}");
        match page["cursor"].as_str() {
            Some(cursor) => next = format!("&cursor={}", encode(cursor)),
            None => return found,
        }
    }
}

fn error_code(answer: &Answer) -> String {
    answer.json()["error"]["code"].as_str().unwrap().to_string()
}

/// Every record in `org`'s write log, which the first write makes.
fn write_records(o: &Org) -> Vec<Value> {
    let mut records = Vec::new();
    let writes = o.root().join("vaults/org/.exograph/writes");
    if !writes.exists() {
        return records;
    }
    for month in std::fs::read_dir(writes).unwrap() {
        for file in std::fs::read_dir(month.unwrap().path()).unwrap() {
            let log = std::fs::read_to_string(file.unwrap().path()).unwrap();
            records.extend(log.lines().map(|l| serde_json::from_str(l).unwrap()));
        }
    }
    records
}

#[test]
fn each_action_adds_one_line_of_its_person_and_keeps_the_agents_line() {
    let o = org();
    for action in ACTIONS {
        o.write(
            "org",
            &format!("acted/{action}.md"),
            &body(action, AGENT_LINE),
        );
    }
    o.sync();
    let server = hosted(o.root());
    let token = issue(o.root(), "person:carol", None);
    let harness = super::check_status(&server, &token);
    let listed = inbox(&server, &token, "acted/");
    assert_eq!(listed.len(), ACTIONS.len(), "{listed:?}");
    let mut written = Vec::new();
    for action in ACTIONS {
        let note = format!("acted/{action}.md");
        let before = text_of(&o, &note);
        let tab = Tab::open(&server, &o, "person:carol");
        let mut draft = tab.draft(&note, AGENT_LINE);
        // The person edits the correction before confirming it.
        let edited = draft["text"]
            .as_str()
            .unwrap()
            .replace("Batch", "Never batch");
        assert!(edited.contains("Never batch"), "{edited}");
        draft["text"] = json!(edited);
        let got = tab.act(action, &draft);
        assert_eq!(got.status, 200, "{action}: {}", got.body);
        let answer = got.json();
        assert_eq!(answer["author"]["kind"], "human", "{action}: {answer}");
        assert_eq!(answer["author"]["chain"], json!(["person:carol"]));
        assert_eq!(answer["author"]["harness"], harness);
        assert_eq!(answer["author"]["identity_trust"], "credential");
        assert!(answer["author"].get("model").is_none(), "{answer}");
        let author = answer["author"]["id"].as_str().unwrap();
        // The id the log keeps is that of the person's own record.
        let record = text_of(&o, &format!(".exograph/authors/{author}.md"));
        assert!(record.contains("person:carol"), "{record}");
        assert!(record.contains("kind: human"), "{record}");
        assert!(
            record.contains(&format!("harness: {harness}\n")),
            "{record}"
        );
        written.push((note.clone(), author.to_string()));

        // The one new line is the person's. Without it the note is what it was.
        let after = text_of(&o, &note);
        let line = answer["text"][0].as_str().unwrap();
        assert_eq!(after.matches(line).count(), 1, "{action}: {after}");
        assert_eq!(after.replacen(&format!("{line}\n"), "", 1), before);
        assert!(line.contains(" #stated (by:carol@"), "{line}");
        assert!(!line.contains("juno") && !line.contains("#hunch"), "{line}");
        let category = if action == "correct" {
            "supersedes"
        } else {
            "endorsed"
        };
        assert!(line.starts_with(&format!("- [{category}] ")), "{line}");
        let pointer = format!("[[{action}#^{}]]", line_id(AGENT_LINE));
        let says = match action {
            "accept" => format!("Accepted {pointer}"),
            "correct" => edited,
            _ => format!("Dismissed {pointer}"),
        };
        assert!(line.contains(&says) && line.contains(&pointer), "{line}");
    }
    // One record of the person for each action.
    let mut logged: Vec<(String, String)> = write_records(&o)
        .iter()
        .map(|record| {
            let field = |name: &str| record[name].as_str().unwrap().to_string();
            (field("note"), field("author"))
        })
        .collect();
    logged.sort();
    written.sort();
    assert_eq!(logged, written);
    drop(server);

    // Reviewed for good: the next index has no such item, nor has one built anew.
    for rebuilt in [false, true] {
        if rebuilt {
            std::fs::remove_dir_all(o.root().join("index")).unwrap();
        }
        o.sync();
        let server = hosted(o.root());
        let token = issue(o.root(), "person:carol", None);
        assert_eq!(inbox(&server, &token, "acted/"), Vec::<Value>::new());
        // The agent's line is still served, as the agent's.
        for action in ACTIONS {
            let (status, read) = server.api(
                &token,
                "read",
                &json!({"vault":"org","note":format!("acted/{action}.md"), "verbosity":"detailed"}),
            );
            assert_eq!(status, 200, "{read}");
            let line = &read["lines"][0];
            assert_eq!(line["loc"]["line_id"], line_id(AGENT_LINE), "{line}");
            assert_eq!(line["provenance"], "hunch", "{line}");
            assert!(line["author"].to_string().contains("juno"), "{line}");
            let replaced = line["superseded_by"]
                .as_array()
                .is_some_and(|by| !by.is_empty());
            assert_eq!(replaced, action == "correct", "{line}");
        }
    }
}

#[test]
fn a_stale_draft_writes_nothing_and_a_fresh_one_in_the_same_session_does() {
    let o = org();
    for action in ACTIONS {
        o.write(
            "org",
            &format!("stale/{action}.md"),
            &body(action, AGENT_LINE),
        );
    }
    o.sync();
    let server = hosted(o.root());
    for action in ACTIONS {
        let note = format!("stale/{action}.md");
        let tab = Tab::open(&server, &o, "person:carol");
        let old = tab.draft(&note, AGENT_LINE);
        // Another writer adds a line that leaves the reviewed line as it is.
        let changed = text_of(&o, &note).replace(
            AGENT_LINE,
            &format!("{AGENT_LINE}\n- [fact] Added meanwhile #stated"),
        );
        o.write("org", &note, &changed);
        let records = write_records(&o);
        let refused = tab.act(action, &old);
        assert_eq!(refused.status, 409, "{action}: {}", refused.body);
        assert_eq!(error_code(&refused), "stale_checksum");
        assert_eq!(text_of(&o, &note), changed, "{action}");
        assert_eq!(write_records(&o), records, "{action}");

        let fresh = tab.draft(&note, AGENT_LINE);
        assert_ne!(fresh["expected_checksum"], old["expected_checksum"]);
        assert_eq!(fresh["text"], old["text"]);
        let done = tab.act(action, &fresh);
        assert_eq!(done.status, 200, "{action}: {}", done.body);

        // A draft of a line that was then edited away names no line.
        o.write("org", &note, &body(action, "- [idea] Rewritten #hunch"));
        let tab = Tab::open(&server, &o, "person:carol");
        let records = write_records(&o);
        let gone = tab.act(action, &fresh);
        assert_eq!(gone.status, 404, "{action}: {}", gone.body);
        assert_eq!(error_code(&gone), "not_found");
        assert!(gone.body.contains(&line_id(AGENT_LINE)), "{}", gone.body);
        assert_eq!(
            text_of(&o, &note),
            body(action, "- [idea] Rewritten #hunch")
        );
        assert_eq!(write_records(&o), records, "{action}");
    }
}

#[test]
fn the_second_reviewer_of_a_line_is_refused() {
    let o = org();
    let mut notes = Vec::new();
    for first in ACTIONS {
        for second in ACTIONS {
            let note = format!("twice/{first}-{second}.md");
            o.write(
                "org",
                &note,
                &body(&format!("{first} {second}"), AGENT_LINE),
            );
            notes.push((first, second, note));
        }
    }
    o.sync();
    let server = hosted(o.root());
    for (first, second, note) in notes {
        let carol = Tab::open(&server, &o, "person:carol");
        let bob = Tab::open(&server, &o, "person:bob");
        let (hers, his) = (carol.draft(&note, AGENT_LINE), bob.draft(&note, AGENT_LINE));
        assert_eq!(hers, his);
        let done = carol.act(first, &hers);
        assert_eq!(done.status, 200, "{first}: {}", done.body);
        let after = text_of(&o, &note);
        let records = write_records(&o);
        let late = bob.act(second, &his);
        assert_eq!(late.status, 400, "{first} {second}: {}", late.body);
        assert!(
            late.body.contains("not in the review inbox"),
            "{}",
            late.body
        );
        // Also with a draft that holds the current checksum.
        let late = bob.act(second, &bob.draft(&note, AGENT_LINE));
        assert_eq!(late.status, 400, "{first} {second}: {}", late.body);
        assert!(
            late.body.contains("not in the review inbox"),
            "{}",
            late.body
        );
        assert_eq!(text_of(&o, &note), after);
        assert_eq!(write_records(&o), records, "{first} {second}");
    }
}

#[test]
fn an_inbox_page_expires_or_says_it_was_cut_and_a_late_line_is_drafted_whole() {
    let o = org();
    let huge = format!("- [idea] {} #hunch", "wide ".repeat(60_000));
    let last = "- [idea] The last row #hunch";
    let mut rows: Vec<String> = (0..2_500)
        .map(|i| format!("- [fact] Row {i} src:[[Interview]] #stated"))
        .collect();
    rows.push(last.to_string());
    o.write(
        "org",
        "whole/huge.md",
        &body("Huge", &format!("{huge}\n- [idea] After it #hunch")),
    );
    o.write("org", "whole/long.md", &body("Long", &rows.join("\n")));
    o.sync();
    let server = hosted(o.root());
    let tab = Tab::open(&server, &o, "person:carol");

    // Every item is listed once, over as many pages as they need.
    let items = inbox(&server, &tab.token, "whole/");
    let after = "- [idea] After it #hunch";
    let expected = [line_id(&huge), line_id(after), line_id(last)];
    for kind in ["defect", "inference"] {
        let ids: Vec<&str> = items
            .iter()
            .filter(|i| i["kind"] == kind)
            .map(|i| i["line_id"].as_str().unwrap())
            .collect();
        assert_eq!(ids, expected, "{kind}");
    }

    // Alone on its page, the huge item is cut, and the answer says so.
    let mut next = String::new();
    let cut = loop {
        let got = server.review_get(
            &format!("/api/review?kind=inference&limit=1{next}"),
            &tab.token,
        );
        assert_eq!(got.status, 200, "{}", got.body);
        let page = got.json();
        let item = &page["items"][0];
        if item["line_id"] == line_id(&huge) {
            break page;
        }
        assert!(page.get("cut").is_none(), "{page}");
        next = format!("&cursor={}", encode(page["cursor"].as_str().unwrap()));
    };
    assert_eq!(cut["cut"], true);
    let shown = cut["items"][0]["text"].as_str().unwrap();
    assert!(shown.len() < huge.len() && shown.starts_with("- [idea] wide "));

    // No line that long can be written, so its draft is refused rather than cut.
    let long = tab.post(
        "/api/review/draft",
        &json!({"vault": "org", "note": "whole/huge.md", "line_id": line_id(&huge)}),
    );
    assert_eq!(long.status, 422, "{}", long.body);
    assert_eq!(error_code(&long), "invalid_line");

    // The rest of a list whose notes changed is refused, not served shifted.
    let first = server.review_get("/api/review?limit=1", &tab.token).json();
    let rest = format!(
        "/api/review?limit=1&cursor={}",
        encode(first["cursor"].as_str().unwrap())
    );
    assert_eq!(server.review_get(&rest, &tab.token).status, 200);
    let note = text_of(&o, "whole/huge.md");
    o.write(
        "org",
        "whole/huge.md",
        &format!("{note}\nOne more line of prose\n"),
    );
    let expired = server.review_get(&rest, &tab.token);
    assert_eq!(expired.status, 410, "{}", expired.body);
    assert_eq!(error_code(&expired), "cursor_expired");

    // A line past what one read serves is drafted and accepted like any other.
    let before = text_of(&o, "whole/long.md");
    let draft = tab.draft("whole/long.md", last);
    assert_eq!(draft["original_text"], last);
    let done = tab.act("accept", &draft);
    assert_eq!(done.status, 200, "{}", done.body);
    let line = done.json()["text"][0].as_str().unwrap().to_string();
    assert!(line.contains(&format!("#^{}]]", line_id(last))), "{line}");
    let after = text_of(&o, "whole/long.md");
    assert_eq!(after.matches(&line).count(), 1);
    assert_eq!(after.replacen(&format!("{line}\n"), "", 1), before);
}

/// A valid pinned anchor must be compared to HEAD, not reported as unresolved.
#[test]
fn review_marks_a_resolved_changed_anchor() {
    let repo = tempfile::tempdir().unwrap();
    let git = |args: &[&str]| {
        let child = super::output(
            std::process::Command::new("git")
                .current_dir(repo.path())
                .env("GIT_CONFIG_NOSYSTEM", "1")
                .env("GIT_CONFIG_GLOBAL", "/dev/null")
                .args([
                    "-c",
                    "user.name=Example",
                    "-c",
                    "user.email=example@example.test",
                ])
                .args(args),
        );
        assert!(child.status.success(), "{child:?}");
        String::from_utf8(child.stdout).unwrap().trim().to_string()
    };
    git(&["init", "-q", "-b", "main"]);
    let file = repo.path().join("price.rs");
    std::fs::write(&file, "pub const PRICE: u32 = 10;\n").unwrap();
    git(&["add", "price.rs"]);
    git(&["commit", "-qm", "First price"]);
    let commit = git(&["rev-parse", "HEAD"]);
    std::fs::write(file, "pub const PRICE: u32 = 12;\n").unwrap();
    git(&["commit", "-qam", "Update price"]);

    let o = org();
    let config = o.root().join("exograph.toml");
    let before = std::fs::read_to_string(&config).unwrap();
    let id = "example.test/acme/payments";
    std::fs::write(
        config,
        format!(
            "{before}\n[[repo]]\nurl = {:?}\nid = {id:?}\nrefs = [\"HEAD\"]\n",
            repo.path()
        ),
    )
    .unwrap();
    let anchor = format!("code://{id}/price.rs#L1@{commit}");
    o.write(
        "org",
        "pricing.md",
        &body(
            "Price",
            &format!("- [fact] The price was ten {anchor} #stated"),
        ),
    );
    let out = super::output(
        std::process::Command::new(super::binary())
            .args(["sync", "--root"])
            .arg(o.root()),
    );
    assert!(out.status.success(), "{out:?}");
    let token = issue(o.root(), "person:carol", None);
    let server = hosted(o.root());
    let got = server.review_get("/api/review?kind=drift", &token);
    assert_eq!(got.status, 200, "{}", got.body);
    let page = got.json();
    assert_eq!(page["items"][0]["note"], "pricing.md", "{page}");
    assert!(
        page["items"][0]["reason"]
            .as_str()
            .unwrap()
            .starts_with(&format!("changed {anchor}")),
        "{page}"
    );
}
