//! What the tests share: the fixture vault loaded from disk, generated vaults, and
//! the chains of a test organisation.

use std::collections::BTreeMap;
use std::path::PathBuf;

use exo_access::{OrgBuilder, Reach};
use exo_hash::{line_id, note_checksum};
use exo_write::authors::implicit_author;
use exo_write::logline::{Entry, ReadEntry};
use exo_write::store::{Root, RootState};
use exo_write::{AgentMeta, AuthorKind, Config, NoteRead, ReadSet};

use crate::build::{VaultInput, VaultLog, World};
use crate::tests::fixture::FILES;

pub const PAYMENTS: &str = "example.test/acme/payments";
pub const COMMIT: &str = "3c9d0e1f2a3b4c5d6e7f8a9b0c1d2e3f4a5b6c7d";
pub const VAULT: &str = "person/alex";

/// The configuration the fixture vault was written under (the reference's
/// `tests/vault_fixture/mod.rs`, `CONFIG`).
pub fn fixture_config() -> Config {
    let mut b = OrgBuilder::new();
    b.person("alex", &[]).unwrap();
    b.agent("claude-code", Some("person:alex"), &[], None)
        .unwrap();
    b.agent("research-bot", Some("person:alex"), &[], None)
        .unwrap();
    let mut config = Config::new("alex", b.finish().unwrap());
    config.repo_ids = vec![PAYMENTS.to_string()];
    config.legacy.insert("claude".to_string(), AuthorKind::Ai);
    config.legacy.insert("alex".to_string(), AuthorKind::Human);
    config.agent_meta.insert(
        "claude-code".to_string(),
        AgentMeta {
            kind: AuthorKind::Ai,
            model: None,
            harness: None,
        },
    );
    config.agent_meta.insert(
        "research-bot".to_string(),
        AgentMeta {
            kind: AuthorKind::Ai,
            model: Some("example/research-1".to_string()),
            harness: Some("research-harness".to_string()),
        },
    );
    config
}

/// A directory of its own under the system's temporary directory, removed on drop.
pub struct TempDir {
    pub path: PathBuf,
}

impl TempDir {
    pub fn new(name: &str) -> TempDir {
        let path = std::env::temp_dir().join(format!("exo_notes_{}_{name}", std::process::id()));
        let _ = std::fs::remove_dir_all(&path);
        std::fs::create_dir_all(&path).unwrap();
        TempDir { path }
    }
}

impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.path);
    }
}

/// Writes the fixture vault as `person/alex` of a root at `dir`.
pub fn write_fixture(dir: &std::path::Path) {
    for (rel, content) in FILES {
        let path = dir.join("vaults").join(VAULT).join(rel);
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(path, *content).unwrap();
    }
}

/// The fixture vault, read from disk the way a server reads it.
pub fn fixture_world<'c>(config: &'c Config, name: &str) -> World<'c> {
    let tmp = TempDir::new(name);
    write_fixture(&tmp.path);
    let state = RootState::new();
    let root = Root::open(&tmp.path, config, &state).unwrap();
    let mut world = World::new(config);
    crate::load::load_root(&root, &mut world).unwrap();
    world
}

/// The content of a fixture file.
pub fn fixture_file(rel: &str) -> &'static str {
    for (path, content) in FILES {
        if *path == rel {
            return content;
        }
    }
    panic!("no fixture file {rel}");
}

// ---------------------------------------------------------------------------
// A test organisation, and vaults generated for it
// ---------------------------------------------------------------------------

/// xorshift64*.
pub struct Rng(pub u64);

impl Rng {
    pub fn next(&mut self) -> u64 {
        self.0 ^= self.0 >> 12;
        self.0 ^= self.0 << 25;
        self.0 ^= self.0 >> 27;
        self.0.wrapping_mul(0x2545_F491_4F6C_DD1D)
    }

    pub fn below(&mut self, n: usize) -> usize {
        if n == 0 {
            0
        } else {
            (self.next() % n as u64) as usize
        }
    }

    pub fn chance(&mut self, pct: usize) -> bool {
        self.below(100) < pct
    }
}

pub const VAULTS: [&str; 7] = [
    "agent/claude-code",
    "org",
    "person/alex",
    "person/blake",
    "person/casey",
    "team/billing",
    "team/platform",
];

pub const LEDGER: &str = "example.test/acme/ledger";

/// Three people in two teams, and four agents: one of a person, one of a team, one
/// whose ceiling keeps it to its owner's vault, one of a person in no team.
pub fn org_config() -> Config {
    let mut b = OrgBuilder::new();
    b.person("alex", &["platform"]).unwrap();
    b.person("blake", &["platform", "billing"]).unwrap();
    b.person("casey", &[]).unwrap();
    b.agent("claude-code", Some("person:alex"), &[], None)
        .unwrap();
    b.agent("team-bot", Some("team:platform"), &["platform"], None)
        .unwrap();
    b.agent("narrow", Some("person:blake"), &[], Some(&["person"]))
        .unwrap();
    b.agent("human-tool", Some("person:casey"), &[], None)
        .unwrap();
    let mut config = Config::new("alex", b.finish().unwrap());
    config.repo_ids = vec![PAYMENTS.to_string(), LEDGER.to_string()];
    config.legacy.insert("old-bot".to_string(), AuthorKind::Ai);
    config.legacy.insert("alex".to_string(), AuthorKind::Human);
    config
}

/// Every chain the organisation accepts among: an identity alone, an identity for a
/// person, and an identity for an agent for a person; with its read reach.
pub fn chains(config: &Config) -> Vec<(String, Reach)> {
    let people = [
        "person:alex",
        "person:blake",
        "person:casey",
        "person:nobody",
    ];
    let agents = [
        "agent:claude-code",
        "agent:team-bot",
        "agent:narrow",
        "agent:human-tool",
    ];
    let mut actors: Vec<&str> = Vec::new();
    actors.extend_from_slice(&people);
    actors.extend_from_slice(&agents);
    let mut fors: Vec<Option<String>> = vec![None];
    for p in people {
        fors.push(Some(p.to_string()));
        for a in agents {
            fors.push(Some(format!("{p} > {a}")));
        }
    }
    let mut out = Vec::new();
    for actor in &actors {
        for for_ in &fors {
            let caller = match exo_access::caller_from_flags(&config.org, actor, for_.as_deref()) {
                Ok(caller) => caller,
                Err(_) => continue,
            };
            let reach = exo_access::reach(&config.org, &caller.chain).unwrap();
            out.push((format!("{actor} for {for_:?}"), reach));
        }
    }
    out
}

const WORDS: [&str; 24] = [
    "pricing",
    "ledger",
    "refund",
    "window",
    "retry",
    "policy",
    "migration",
    "settlement",
    "rate",
    "limit",
    "limiter",
    "burst",
    "queue",
    "worker",
    "timeout",
    "token",
    "tokens",
    "price",
    "prices",
    "backoff",
    "quarter",
    "cache",
    "lookup",
    "quotes",
];

fn words(rng: &mut Rng, max: usize) -> String {
    let n = 2 + rng.below(max);
    let mut out = String::new();
    for i in 0..n {
        if i > 0 {
            out.push(' ');
        }
        out.push_str(WORDS[rng.below(WORDS.len())]);
    }
    out
}

fn anchor(rng: &mut Rng) -> String {
    let file = ["src/price.rs", "src/a.rs", "src/ledger/entry.rs"][rng.below(3)];
    match rng.below(5) {
        0 => format!("code://{PAYMENTS}/{file}#Client.price@{COMMIT}"),
        1 => format!("code://{PAYMENTS}@{COMMIT}"),
        2 => format!(
            "code://{PAYMENTS}/{file}#L{}-L{}@{COMMIT}",
            5 + rng.below(20),
            30 + rng.below(20)
        ),
        3 => format!("code://{LEDGER}/{file}@{COMMIT}"),
        _ => format!("code://{PAYMENTS}/{file}@{}", &COMMIT[..9]),
    }
}

/// Vaults for [`org_config`]: in each, sources, derived notes with legacy stamps,
/// citations, anchors, relations and supersessions, the same titles and paths in
/// every vault, and a write log whose entries were served code and notes of this
/// and of other vaults. No text holds the id of a vault.
pub fn generated(config: &Config, seed: u64) -> Vec<VaultInput> {
    let mut rng = Rng(seed | 1);
    let mut inputs: Vec<VaultInput> = Vec::new();
    // (vault, path, checksum) of every note, for read-sets.
    let mut all: Vec<(String, String, String)> = Vec::new();
    for (v, vault) in VAULTS.iter().enumerate() {
        if rng.chance(8) {
            continue;
        }
        let mut notes: Vec<(String, Vec<u8>)> = Vec::new();
        for s in 0..2 {
            let mut text = format!("---\ntitle: Source {s}\n---\n# Source {s}\n\n");
            for m in 0..4 + rng.below(4) {
                text.push_str(&format!("m{m} {}\n", words(&mut rng, 6)));
            }
            notes.push((format!("sources/s{s}.md"), text.into_bytes()));
        }
        // (title, line id) of the lines written so far in this vault.
        let mut known: Vec<(String, String)> = Vec::new();
        let mut log = VaultLog::default();
        for who in ["claude-code", "team-bot"] {
            let author = implicit_author(config, who);
            log.records.insert(author.id.clone(), author);
        }
        let ids: Vec<String> = log.records.keys().cloned().collect();
        let n_notes = 3 + rng.below(4);
        for n in 0..n_notes {
            let title = if n == 0 {
                "Topic".to_string()
            } else {
                format!("Topic {n}")
            };
            let mut text = format!(
                "---\ntitle: {title}\ntype: note\nauthor: alex\n---\n# {title}\n\n## Observations\n\n"
            );
            let mut lines: Vec<String> = Vec::new();
            for _ in 0..2 + rng.below(5) {
                let stamp = match rng.below(4) {
                    0 => " (by:alex 2026-03-02)",
                    1 => " (by:old-bot 2026-09-14)",
                    2 => " (by:claude-code 2026-10-01)",
                    _ => "",
                };
                let tag = ["#stated", "#inferred", "#hunch", ""][rng.below(4)];
                let mut body = words(&mut rng, 7);
                let mut category = ["fact", "decision", "risk", "idea"][rng.below(4)];
                if rng.chance(30) && !known.is_empty() {
                    let (t, id) = known[rng.below(known.len())].clone();
                    let id = if rng.chance(10) {
                        "0123456789ab".to_string()
                    } else {
                        id
                    };
                    body = format!("{body} [[{t}#^{id}]]");
                    category =
                        ["supersedes", "superseded", "endorsed", "contradiction"][rng.below(4)];
                }
                if rng.chance(35) {
                    body = format!("{body} {}", anchor(&mut rng));
                }
                let evidence = match rng.below(3) {
                    0 => format!(" src:[[Source {}]] @m{}", rng.below(3), rng.below(5)),
                    1 => " (unsourced - owner fiat, standup)".to_string(),
                    _ => String::new(),
                };
                let date = [
                    "",
                    " (2026-03-02)",
                    " (2026-09)",
                    " @effective(2026-01-01..2026-07-01)",
                ][rng.below(4)];
                let line = format!("- [{category}] {body} {tag}{stamp}{evidence}{date}");
                known.push((title.clone(), line_id(&line)));
                lines.push(line.clone());
                text.push_str(&line);
                text.push('\n');
            }
            text.push_str("\n## Relations\n\n");
            for _ in 0..rng.below(3) {
                text.push_str(&format!(
                    "- {} [[{}]]\n",
                    ["relates_to", "part_of"][rng.below(2)],
                    ["Topic", "Topic 1", "Topic 2", "Source 0", "Missing"][rng.below(5)]
                ));
            }
            let path = format!("notes/n{n}.md");
            let bytes = text.into_bytes();
            // A write that landed some of the note's lines.
            if rng.chance(60) {
                let mut served = ReadSet::default();
                for _ in 0..rng.below(3) {
                    served.code.push(anchor(&mut rng));
                }
                if rng.chance(40) {
                    served.commits.push(format!("code://{PAYMENTS}@{COMMIT}"));
                }
                for _ in 0..rng.below(3) {
                    if all.is_empty() {
                        break;
                    }
                    let (nv, np, sum) = all[rng.below(all.len())].clone();
                    served.notes.push(NoteRead {
                        vault: nv,
                        path: np,
                        checksum: sum,
                    });
                }
                if rng.chance(50) {
                    served
                        .tools
                        .insert("read".to_string(), 1 + rng.below(5) as u64);
                }
                let take = 1 + rng.below(lines.len());
                let n_entry = log.entries.len() as u64 + 1;
                log.entries.push(Entry {
                    id: format!("5e55{v:04}0000.{n_entry}"),
                    session: format!("5e55{v:04}0000"),
                    n: n_entry,
                    order: Some(n_entry),
                    time: 1_796_000_000 + n_entry as i64,
                    author: ids[rng.below(ids.len())].clone(),
                    note: path.clone(),
                    before: None,
                    after: Some(note_checksum(&bytes)),
                    lines: lines[..take].to_vec(),
                    served,
                });
            }
            all.push((vault.to_string(), path.clone(), note_checksum(&bytes)));
            notes.push((path, bytes));
        }
        inputs.push(VaultInput {
            vault: vault.to_string(),
            notes,
            log,
        });
    }
    // Read lines: notes of one vault served to a write of another, in the holder's log.
    let mut writes: Vec<(String, String)> = Vec::new();
    for input in &inputs {
        for e in &input.log.entries {
            writes.push((input.vault.clone(), e.id.clone()));
        }
    }
    let mut extra: BTreeMap<usize, Vec<ReadEntry>> = BTreeMap::new();
    for h in 0..inputs.len() {
        for _ in 0..rng.below(4) {
            if writes.is_empty() {
                break;
            }
            let (wv, wid) = writes[rng.below(writes.len())].clone();
            let note = &inputs[h].notes[rng.below(inputs[h].notes.len())];
            extra.entry(h).or_default().push(ReadEntry {
                write: wid,
                vault: wv,
                notes: vec![(rng.below(3) as u64, note.0.clone(), note_checksum(&note.1))],
            });
        }
    }
    for (h, reads) in extra {
        inputs[h].log.reads = reads;
    }
    inputs
}
