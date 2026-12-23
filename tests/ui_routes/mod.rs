//! What the tests of the views' read routes (`GET /api/graph`, `GET /api/review`)
//! share: the organisation of `tests/ui_api.rs` (ten vaults, six callers whose reach
//! contract 7.3 fixes), with notes that give each route something to show, the built
//! server, and an HTTP client.
//!
//! Every vault holds one note with a word only it has, a cited line and a line with no
//! tag (a defect). `org` adds folders, a source, a citation, a dated `#inferred` line,
//! an endorsed `#hunch`, a line with no evidence, lines by a person and by an agent,
//! anchors that are `unresolved`, `gone` and `changed`, a drifted line a `[supersedes]`
//! line replaces, one an `[endorsed]` line with a sound anchor to the same code clears,
//! and one an `[endorsed]` line anchored elsewhere does not. `team/platform` adds a
//! relation and an unreviewed `#hunch`. `person/carol` holds [`MANY`] more notes, so a
//! vault takes two pages.

#[path = "../ui_binary/mod.rs"]
mod ui_binary;

use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::sync::mpsc::{Receiver, channel};
use std::time::{Duration, Instant};

use exograph::access::{Caller, Chain};
use exograph::git::testkit::TestRepo;
use exograph::mcp::Ctx;
use exograph::store::testkit::TestRoot;
use exograph::store::{SyncOptions, sync_all};
use exograph::util::line_id;
use serde_json::Value;

pub const ANSWER: Duration = Duration::from_secs(60);

pub const REPO: &str = "example.test/acme/payments";
/// A repository no config names: an anchor into it is `unresolved`.
pub const ELSEWHERE: &str = "example.test/other/legacy";

/// The organisation of `tests/ui_api.rs`, and a `[legacy]` kind for alice, so a line
/// stamped `by:alice` is a human's.
const ORG: &str = r#"schema = 2
organisation = "larkspur"

[people.alice]
teams = ["platform"]

[people.bob]
teams = ["finance"]

[people.carol]

[agents.alice-assistant]
owner = "person:alice"

[agents.narrow]
owner = "person:alice"
ceiling = ["person"]

[agents.juno]
owner = "team:platform"
teams = ["platform"]

[agents.ledger-bot]
owner = "team:finance"
teams = ["finance"]

[agents.bob-assistant]
owner = "person:bob"

[agents.orphan]
owner = "person:dave"

[legacy]
alice = "human"
"#;

/// One note per vault: the vault, the note's path, and a word only that note holds.
pub const NOTES: [(&str, &str, &str); 10] = [
    ("org", "handbook.md", "orgword"),
    ("team/platform", "oncall.md", "teamword"),
    ("team/finance", "ledger.md", "financeword"),
    ("person/alice", "vendor.md", "aliceword"),
    ("person/bob", "diary.md", "bobword"),
    ("person/carol", "carol.md", "carolword"),
    ("person/dave", "left.md", "daveword"),
    ("agent/juno", "plan.md", "junoword"),
    ("agent/ledger-bot", "books.md", "ledgerword"),
    ("agent/orphan", "sealed.md", "orphanword"),
];

/// The notes `person/carol` holds beside its own, under `many/`.
pub const MANY: usize = 230;

/// A caller: its chain, and the vaults contract 7.3 says it reads.
pub struct Who {
    pub chain: &'static str,
    pub reads: &'static [&'static str],
}

const BOB_READS: &[&str] = &[
    "agent/bob-assistant",
    "agent/ledger-bot",
    "org",
    "person/bob",
    "team/finance",
];

pub const CALLERS: [Who; 6] = [
    Who {
        chain: "person:carol",
        reads: &["org", "person/carol"],
    },
    Who {
        chain: "person:bob",
        reads: BOB_READS,
    },
    Who {
        chain: "person:alice",
        reads: &[
            "agent/alice-assistant",
            "agent/juno",
            "agent/narrow",
            "org",
            "person/alice",
            "team/platform",
        ],
    },
    Who {
        chain: "agent:juno",
        reads: &["agent/juno", "org", "team/platform"],
    },
    Who {
        chain: "person:alice > agent:narrow",
        reads: &["person/alice"],
    },
    Who {
        chain: "person:bob > agent:ledger-bot",
        reads: BOB_READS,
    },
];

impl Who {
    /// The fixture's vaults this caller does not read.
    pub fn unreadable(&self) -> Vec<&'static str> {
        NOTES
            .iter()
            .map(|(vault, _, _)| *vault)
            .filter(|vault| !self.reads.contains(vault))
            .collect()
    }

    /// A session of this caller, as `exograph ui` opens one.
    pub fn ctx(&self, o: &Org) -> Ctx {
        let caller = Caller::local(Chain::parse(self.chain).unwrap());
        Ctx::open_as(o.t.root.clone(), Some(caller), false).unwrap()
    }

    /// Fails when `answer` names a vault this caller does not read, or holds a word or
    /// a note path only such a vault has.
    pub fn assert_nothing_unreadable(&self, answer: &Value, what: &str) {
        let text = answer.to_string();
        for (vault, path, word) in NOTES {
            if self.reads.contains(&vault) {
                continue;
            }
            for secret in [format!("\"{vault}\""), word.to_string(), path.to_string()] {
                assert!(
                    !text.contains(&secret),
                    "{} {what}: holds {secret} of {vault}: {text}",
                    self.chain
                );
            }
        }
    }
}

pub struct Org {
    _tmp: tempfile::TempDir,
    pub t: TestRoot,
}

impl Org {
    /// Writes a note file, which the next [`Org::sync`] indexes.
    pub fn write(&self, vault: &str, path: &str, body: &str) {
        let file = self.t.root.dir().join("vaults").join(vault).join(path);
        std::fs::create_dir_all(file.parent().unwrap()).unwrap();
        std::fs::write(&file, body).unwrap();
    }

    pub fn sync(&self) {
        let lease = self.t.lease();
        let report = sync_all(&self.t.root, &lease, &SyncOptions::default()).unwrap();
        assert!(report.ok(), "{report:?}");
        drop(lease);
        ui_binary::sync_candidate(self.root());
    }

    pub fn root(&self) -> &Path {
        self.t.root.dir()
    }
}

fn note(title: &str, observations: &[String], relations: &[&str]) -> String {
    let mut body = format!("---\ntitle: {title}\n---\n# {title}\n\n## Observations\n\n");
    for line in observations {
        body.push_str(line);
        body.push('\n');
    }
    if !relations.is_empty() {
        body.push_str("\n## Relations\n\n");
        for line in relations {
            body.push_str(line);
            body.push('\n');
        }
    }
    body
}

/// The root, with its repository mirrored and every vault indexed.
pub fn org() -> Org {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("up"));
    repo.write("src/lib.rs", "pub fn price() -> u32 {\n    1\n}\n");
    repo.write("src/old.rs", "pub fn old() {}\n");
    repo.write(
        "src/moving.rs",
        "pub fn help() {}\npub const RATE: u32 = 1;\n",
    );
    let commit = repo.commit("Add price").to_hex();
    // The head: old.rs is gone and both lines of moving.rs changed; lib.rs is as it was.
    repo.remove("src/old.rs");
    repo.write(
        "src/moving.rs",
        "pub fn assist() {}\npub const RATE: u32 = 2;\n",
    );
    let head = repo.commit("Move things").to_hex();
    let config = format!(
        "{ORG}\n[[repo]]\nurl = {:?}\nid = {REPO:?}\nrefs = [\"HEAD\"]\n",
        repo.url()
    );
    let o = Org {
        t: TestRoot::with_config(tmp.path().join("root"), &config),
        _tmp: tmp,
    };
    for (vault, path, word) in NOTES {
        let body = note(
            &format!("Title {word}"),
            &[
                format!(
                    "- [fact] The {word} rule cites code://{REPO}/src/lib.rs#L1@{commit} #stated"
                ),
                format!("- [fact] The {word} gap"),
            ],
            &["- relates_to [[handbook]]"],
        );
        o.write(vault, path, &body);
    }

    let older =
        format!("- [fact] The older path is code://{ELSEWHERE}/src/b.rs#L1@{commit} #stated");
    let hunch = "- [idea] The refund window may grow #hunch (unsourced - owner fiat, planning)";
    o.write(
        "org",
        "sources/interview.md",
        "---\ntitle: Interview\n---\n# Interview\n\nWhat the owner said.\n",
    );
    o.write(
        "org",
        "guides/policies.md",
        &note(
            "Policies",
            &[
                "- [decision] Refunds take 30 days #stated (by:alex 2026-01-10) src:[[Interview]] @m1 (2026-01-10)".into(),
                "- [fact] @effective[2025-01-01,2025-06-01) The old price was 40 #inferred src:[[Interview]]".into(),
                hunch.into(),
                "- [fact] Nothing stands behind this #stated".into(),
            ],
            &["- depends_on [[handbook]]"],
        ),
    );
    o.write(
        "org",
        "guides/checks.md",
        &note(
            "Checks",
            &[format!(
                "- [endorsed] Checked with the owner [[Policies#^{}]] #stated (unsourced - owner fiat, review)",
                line_id(hunch)
            )],
            &[],
        ),
    );
    o.write(
        "org",
        "drift.md",
        &note(
            "Drift",
            &[
                format!(
                    "- [fact] The legacy path is code://{ELSEWHERE}/src/a.rs#L1@{commit} #stated"
                ),
                older.clone(),
                format!(
                    "- [supersedes] It moved to code://{REPO}/src/lib.rs#L1@{commit} [[Drift#^{}]] #stated",
                    line_id(&older)
                ),
            ],
            &[],
        ),
    );
    // Drift of each kind, and its two ways out: an [endorsed] line with a sound anchor
    // to the same target clears it; one whose anchor names other code does not.
    let moved = format!(
        "- [fact] The helper is code://{REPO}/src/moving.rs#L1@{commit} #stated (by:juno 2026-02-01)"
    );
    let rate = format!("- [fact] The rate is code://{REPO}/src/moving.rs#L2@{commit} #stated");
    o.write(
        "org",
        "code.md",
        &note(
            "Code",
            &[
                format!(
                    "- [fact] The old module is code://{REPO}/src/old.rs#L1@{commit} #stated (by:alice 2026-02-01)"
                ),
                moved.clone(),
                format!(
                    "- [endorsed] Still right code://{REPO}/src/moving.rs#L1@{head} [[Code#^{}]] #stated",
                    line_id(&moved)
                ),
                rate.clone(),
                format!(
                    "- [endorsed] Checked code://{REPO}/src/lib.rs#L1@{commit} [[Code#^{}]] #stated",
                    line_id(&rate)
                ),
            ],
            &[],
        ),
    );
    o.write(
        "team/platform",
        "runbook.md",
        &note(
            "Runbook",
            &["- [idea] Pages could be batched #hunch".into()],
            &["- relates_to [[oncall]]"],
        ),
    );
    for i in 0..MANY {
        o.write(
            "person/carol",
            &format!("many/n{i:03}.md"),
            &note(
                &format!("Many {i}"),
                &[format!(
                    "- [fact] Item {i} cites code://{REPO}/src/lib.rs#L1@{commit} #stated"
                )],
                &[],
            ),
        );
    }
    o.sync();
    o
}

// ---------------------------------------------------------------------------
// The server and a raw HTTP client
// ---------------------------------------------------------------------------

pub struct Server {
    child: Child,
    addr: String,
    /// `exograph ui`: the token of the link it printed.
    pub token: Option<String>,
    /// Behind a lock so a test can send requests from several threads at once.
    log: Mutex<Receiver<String>>,
}

pub struct Answer {
    pub status: u16,
    headers: Vec<(String, String)>,
    pub body: String,
}

impl Answer {
    pub fn header(&self, name: &str) -> Option<&str> {
        self.headers
            .iter()
            .find(|(n, _)| n == name)
            .map(|(_, v)| v.as_str())
    }

    pub fn json(&self) -> Value {
        serde_json::from_str(&self.body)
            .unwrap_or_else(|e| panic!("not JSON ({e}): {} {}", self.status, self.body))
    }
}

impl Server {
    fn start(
        args: &[&str],
        root: &Path,
        ready: impl Fn(&str) -> Option<(String, Option<String>)>,
    ) -> Server {
        let mut child = Command::new(ui_binary::binary())
            .args(&args[..1])
            .arg("--root")
            .arg(root)
            .args(&args[1..])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .expect("start exograph");
        let (tx, rx) = channel();
        let err = child.stderr.take().unwrap();
        // The server's log is read to its end, so the server never waits on a full pipe.
        std::thread::spawn(move || {
            for line in BufReader::new(err).lines() {
                let Ok(line) = line else { break };
                let _ = tx.send(line);
            }
        });
        // Held from here on, so that a panic below still stops the server.
        let mut server = Server {
            child,
            addr: String::new(),
            token: None,
            log: Mutex::new(rx),
        };
        let deadline = Instant::now() + ANSWER;
        loop {
            let line = server
                .log
                .lock()
                .unwrap()
                .recv_timeout(deadline.saturating_duration_since(Instant::now()))
                .expect("the server says where it listens");
            if let Some((addr, token)) = ready(&line) {
                server.addr = addr;
                server.token = token;
                return server;
            }
        }
    }

    /// `exograph serve --http 127.0.0.1:0 --ui`.
    pub fn hosted(root: &Path) -> Server {
        Server::start(&["serve", "--http", "127.0.0.1:0", "--ui"], root, |line| {
            let rest = line.split(" over HTTP at http://").nth(1)?;
            Some((rest.trim_end_matches("/mcp").to_string(), None))
        })
    }

    /// `exograph ui --as <person> --port 0`.
    pub fn local(root: &Path, person: &str) -> Server {
        Server::start(&["ui", "--as", person, "--port", "0"], root, |line| {
            let link = line.split("open this link to use the UI: ").nth(1)?;
            let (base, token) = link.trim().split_once("/#token=")?;
            Some((
                base.trim_start_matches("http://").to_string(),
                Some(token.to_string()),
            ))
        })
    }

    /// One request on a connection of its own.
    pub fn send(&self, method: &str, path: &str, token: Option<&str>) -> Answer {
        self.send_body(method, path, token, None, &[])
    }

    /// One request with an optional body and extra headers.
    pub fn send_body(
        &self,
        method: &str,
        path: &str,
        token: Option<&str>,
        body: Option<&str>,
        extra: &[(&str, &str)],
    ) -> Answer {
        let mut stream = TcpStream::connect(&self.addr).unwrap();
        stream.set_read_timeout(Some(ANSWER)).unwrap();
        let payload = body.unwrap_or("");
        let mut head = format!(
            "{method} {path} HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nContent-Length: {}\r\n",
            self.addr,
            payload.len()
        );
        if let Some(token) = token {
            head.push_str(&format!("Authorization: Bearer {token}\r\n"));
        }
        if body.is_some() {
            head.push_str("Content-Type: application/json\r\n");
        }
        for (name, value) in extra {
            head.push_str(&format!("{name}: {value}\r\n"));
        }
        head.push_str("\r\n");
        stream.write_all(head.as_bytes()).unwrap();
        if !payload.is_empty() {
            stream.write_all(payload.as_bytes()).unwrap();
        }
        let mut reader = BufReader::new(stream);
        let mut line = String::new();
        reader.read_line(&mut line).unwrap();
        let status: u16 = line.split(' ').nth(1).unwrap().parse().unwrap();
        let mut headers = Vec::new();
        loop {
            line.clear();
            reader.read_line(&mut line).unwrap();
            let Some((name, value)) = line.trim_end().split_once(':') else {
                break;
            };
            headers.push((name.to_ascii_lowercase(), value.trim().to_string()));
        }
        let mut answer = String::new();
        let length = headers
            .iter()
            .find(|(n, _)| n == "content-length")
            .map(|(_, v)| v.parse::<usize>().unwrap());
        if method == "HEAD" {
        } else if let Some(length) = length {
            let mut bytes = vec![0u8; length];
            reader.read_exact(&mut bytes).unwrap();
            answer = String::from_utf8(bytes).unwrap();
        } else {
            reader.read_to_string(&mut answer).unwrap();
        }
        Answer {
            status,
            headers,
            body: answer,
        }
    }

    /// `GET <path>` with `token`.
    pub fn get(&self, path: &str, token: &str) -> Answer {
        self.send("GET", path, Some(token))
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// `exograph credential issue --as <chain's actor> --for ...`: the token.
pub fn issue(root: &Path, chain: &str) -> String {
    let identities: Vec<&str> = chain.split(" > ").collect();
    let (actor, before) = identities.split_last().unwrap();
    let mut args = vec![
        "credential",
        "issue",
        "--root",
        root.to_str().unwrap(),
        "--as",
        actor,
    ];
    for earlier in before {
        args.extend(["--for", earlier]);
    }
    let out = Command::new(ui_binary::binary())
        .args(&args)
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let printed: Value = serde_json::from_slice(&out.stdout).unwrap();
    printed["token"].as_str().unwrap().to_string()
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
