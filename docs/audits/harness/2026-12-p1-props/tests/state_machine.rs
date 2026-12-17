//! Audit P1, check 1.9: sequence-level tests of the vault write and read path, written
//! on commit b0ae803 with proptest 1.12.0 and proptest-state-machine 0.9.0 (both MIT OR
//! Apache-2.0).
//!
//! A reference model (notes per vault as lists of lines, who may read and write which
//! vault, what the index last saw) runs side by side with a real root in a temporary
//! directory: real files, real `git init` for each new vault, and the real tools through
//! `exograph::mcp::call_tool`, the one entry point every surface goes through. Seven
//! sessions over six chains (a person twice, as two processes of one person would be;
//! a person's agent; a team's agent acting for a member, under a ceiling; that agent as
//! itself) are open at once, all of them readers of the index.
//!
//! Transitions: `note_append` with a fresh checksum, with none, without a title, with a
//! stale one; a retry of the last landed call, byte for byte, from any session; a
//! write lost between its log line and its note (the note's bytes put back, as a crash
//! after the log line leaves it); `read` of a note, with and without `vault`; `search`
//! of the notes for one word; a sync; `rm -rf index/`.
//!
//! Properties checked after every transition:
//! - **round trip**: every answer, and every refusal, is the one the model predicts; a
//!   `read` returns exactly the lines the model holds, in order;
//! - **idempotent write**: a retry of a landed write is refused and the note keeps one
//!   copy of the lines; after a lost write, the retry lands and the index credits its
//!   lines to the retry's write id (contract 5.2 and rule 73);
//! - **index equals scan**: at each sync the files hold what the model holds; while no
//!   file changed since that sync, a `search` answers exactly the lines a brute-force
//!   scan of the files found, in the caller's reach, each with the write id the model
//!   credits, and a `read` at `detailed` credits each line to the same write as the
//!   model. (After a file changed, `search` checks each candidate against the file as
//!   it is now, so only its reach is checked then.)
//! - **path containment**: no file or directory under the temporary directory changes
//!   outside the vault written (plus `.lock`, and the read lines contract 5.2 puts in
//!   the logs of vaults the session was served); a refused call and every read change
//!   nothing.
//!
//! Session ids are fixed (12 hex digits, as the server draws them) instead of random,
//! and the model draws which of alice's two sessions sorts first, so that a failure
//! shrinks and replays the same way. A run whose calls straddle a second boundary can
//! still differ, because the write log orders entries by second, then session id.
//!
//! Run from this directory (`docs/audits/harness/2026-12-p1-props/`):
//!
//! ```text
//! cargo test --locked -- --nocapture                      # 64 cases
//! PROPTEST_CASES=512 cargo test --locked -- --nocapture   # the audit's run
//! EXO_PROPS_STATS=<file> ...                              # also writes counts of what ran
//! ```
//!
//! A failure is shrunk to a minimal sequence and saved under `proptest-regressions/`,
//! which is replayed first on every later run.

use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};

use exograph::access::{Caller, Chain};
use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::{TestRoot, wait_for_lease};
use exograph::store::{SyncOptions, sync_all};
use proptest::prelude::*;
use proptest::strategy::Union;
use proptest::test_runner::FileFailurePersistence;
use proptest_state_machine::{ReferenceStateMachine, StateMachineTest, prop_state_machine};
use serde_json::{Value, json};

// ---------------------------------------------------------------------------------------
// The organisation
// ---------------------------------------------------------------------------------------

const CONFIG: &str = r#"schema = 2
organisation = "acme"

[people.alice]
teams = ["red"]

[people.bob]
teams = ["red"]

[people.carol]

[agents.helper]
owner = "person:alice"

[agents.scribe]
owner = "team:red"
teams = ["red"]
ceiling = ["org", "team"]
"#;

/// The chains, by index. The actor is the last identity: its name is in every stamp.
const CHAINS: [&str; 6] = [
    "person:alice",
    "person:bob",
    "person:carol",
    "person:alice > agent:helper",
    "person:bob > agent:scribe",
    "agent:scribe",
];
const ACTORS: [&str; 6] = ["alice", "bob", "carol", "helper", "scribe", "scribe"];

/// The sessions, by index: the chain of each. Sessions 0 and 1 are two processes of
/// alice's.
const SESSIONS: [usize; 7] = [0, 0, 1, 2, 3, 4, 5];

const VAULTS: [&str; 7] = [
    "org",
    "team/red",
    "person/alice",
    "person/bob",
    "person/carol",
    "agent/helper",
    "agent/scribe",
];

const NOTES: [&str; 3] = ["n0.md", "d/n1.md", "n2.md"];
const WORDS: [&str; 6] = ["amber", "birch", "cobalt", "dune", "ember", "fjord"];

/// What a chain reads and writes (contract 7.3), written out by hand from the table of
/// docs/ARCHITECTURE.md and the config above: not computed by the crate.
fn reach(chain: usize) -> (&'static [&'static str], &'static [&'static str]) {
    match chain {
        // alice: rw org, team/red, person/alice; reads the vaults of helper (hers) and
        // scribe (her team's).
        0 | 3 => (
            &["org", "team/red", "person/alice"],
            &["agent/helper", "agent/scribe"],
        ),
        1 => (&["org", "team/red", "person/bob"], &["agent/scribe"]),
        2 => (&["org", "person/carol"], &[]),
        // bob's reach cut to the kinds org and team by scribe's ceiling.
        4 => (&["org", "team/red"], &[]),
        5 => (&["org", "team/red", "agent/scribe"], &[]),
        _ => unreachable!(),
    }
}

fn can_write(chain: usize, vault: &str) -> bool {
    reach(chain).0.contains(&vault)
}

fn can_read(chain: usize, vault: &str) -> bool {
    let (rw, r) = reach(chain);
    rw.contains(&vault) || r.contains(&vault)
}

fn readable(chain: usize) -> Vec<String> {
    let mut all: Vec<String> = VAULTS
        .iter()
        .filter(|v| can_read(chain, v))
        .map(|v| v.to_string())
        .collect();
    all.sort();
    all
}

/// Where a write that names no vault goes: the chain's own private vault.
fn default_vault(chain: usize) -> &'static str {
    match chain {
        0 | 3 => "person/alice",
        1 | 4 => "person/bob",
        2 => "person/carol",
        5 => "agent/scribe",
        _ => unreachable!(),
    }
}

fn title_of(note: &str) -> String {
    format!("T {}", note.trim_end_matches(".md").replace('/', " "))
}

// ---------------------------------------------------------------------------------------
// The reference model
// ---------------------------------------------------------------------------------------

#[derive(Clone, Debug, PartialEq, Eq)]
struct Line {
    chain: usize,
    text: String,
    /// The write the index must credit: session and that session's write number.
    write: (usize, u32),
}

#[derive(Clone, Debug, PartialEq, Eq)]
struct Note {
    /// The chain that created it: its actor is the `author` of the frontmatter.
    creator: usize,
    lines: Vec<Line>,
}

impl Note {
    /// The bytes of a note follow from its creator and its lines (same title, same day),
    /// so two states with the same key have the same checksum.
    fn key(&self) -> Shape {
        (
            self.creator,
            self.lines
                .iter()
                .map(|l| (l.chain, l.text.clone()))
                .collect(),
        )
    }
}

type Key = (String, String);

type Code = &'static str;

/// A note as the bytes see it: its creator and its lines as (chain, text).
type Shape = (usize, Vec<(usize, String)>);

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Mode {
    /// Read the note first; pass its checksum, or create it with a title when it is not
    /// there.
    Guarded,
    /// A title and no checksum.
    Unguarded,
    /// Neither a title nor a checksum.
    NoTitle,
    /// A well-formed checksum the note never had, and no title.
    Stale,
}

#[derive(Clone, Debug)]
enum Transition {
    Append {
        session: usize,
        vault: Option<usize>,
        note: usize,
        observations: Vec<Vec<usize>>,
        mode: Mode,
    },
    /// The last call that landed, sent again byte for byte by `session`.
    Retry {
        session: usize,
    },
    /// The last landed write is undone as a crash between its log line and its note
    /// leaves it: the note's old bytes (or no note) and the log line.
    LoseLastWrite,
    Read {
        session: usize,
        vault: Option<usize>,
        note: usize,
    },
    Search {
        session: usize,
        word: usize,
    },
    Sync,
    DeleteIndex,
}

/// What the model says the system holds as a note to send in a retry.
#[derive(Clone, Debug)]
struct Sent {
    /// The `vault` argument: `None` sends none, so the write goes to the default vault
    /// of whichever session sends it.
    vault: Option<String>,
    note: String,
    texts: Vec<String>,
    /// `Some(state)`: the call carries the checksum of the note in that state.
    expected: Option<Shape>,
    title: bool,
}

/// The outcome the model predicts for the last transition.
#[derive(Clone, Debug, PartialEq, Eq)]
enum Expect {
    Nothing,
    /// A landed write: its vault, note, and the write number.
    Wrote {
        vault: String,
        note: String,
        seq: u32,
        guarded_read: bool,
    },
    /// A refusal with this code. `guarded_read`: the session read the note first.
    Failed {
        code: &'static str,
        guarded_read: bool,
    },
    /// A read: `Ok(vault, lines)` or an error code.
    Read(Result<(String, Vec<(usize, String)>), Code>),
    /// A search: `None` when there is no index.
    Search(Option<()>),
}

#[derive(Clone, Debug)]
struct Model {
    /// Which of alice's two sessions has the id that sorts first. The log orders the
    /// entries of one second by session id; the server draws ids at random, and the
    /// harness draws this instead so that a failure shrinks and replays the same way.
    alice_swapped: bool,
    notes: BTreeMap<Key, Note>,
    seq: [u32; SESSIONS.len()],
    /// The notes as the last sync saw them; `None` with no index.
    indexed: Option<BTreeMap<Key, Note>>,
    /// A note changed since the last sync. `search` verifies each candidate the index
    /// gives against the file as it is now, so its answer is compared with the scan
    /// only while no file changed.
    dirty: bool,
    last_sent: Option<Sent>,
    undo: Option<(Key, Option<Note>)>,
    /// The vaults each session was served a note from, before the transition.
    served: Vec<BTreeSet<String>>,
    /// `served` as it was before the last transition.
    served_before: Vec<BTreeSet<String>>,
    expect: Expect,
}

fn append_outcome(
    model: &Model,
    session: usize,
    vault: &str,
    note: &str,
    has_title: bool,
    expected: Option<Option<Shape>>,
) -> Result<(), &'static str> {
    // `expected`: None = no checksum; Some(None) = a checksum of no state of the note;
    // Some(Some(state)) = the checksum of the note in that state.
    let chain = SESSIONS[session];
    if !can_write(chain, vault) {
        return Err("refused");
    }
    let current = model.notes.get(&(vault.to_string(), note.to_string()));
    match (current, has_title, &expected) {
        (Some(_), true, _) => Err("invalid_argument"),
        // A checksum for a note that is not there: not_found, before the title.
        (None, false, Some(_)) => Err("not_found"),
        (None, false, None) => Err("invalid_argument"),
        (Some(n), false, Some(Some(state))) if n.key() == *state => Ok(()),
        (Some(_), false, _) => Err("stale_checksum"),
        (None, true, None) => Ok(()),
        // A title with a checksum is refused by the rules before anything else; the
        // harness never sends that.
        (None, true, Some(_)) => Err("invalid_argument"),
    }
}

impl Model {
    fn land(&mut self, session: usize, vault: &str, note: &str, texts: &[String]) -> u32 {
        self.seq[session] += 1;
        let seq = self.seq[session];
        let chain = SESSIONS[session];
        let key = (vault.to_string(), note.to_string());
        let before = self.notes.get(&key).cloned();
        let entry = self.notes.entry(key.clone()).or_insert(Note {
            creator: chain,
            lines: Vec::new(),
        });
        for text in texts {
            entry.lines.push(Line {
                chain,
                text: text.clone(),
                write: (session, seq),
            });
        }
        self.undo = Some((key, before));
        self.dirty = true;
        seq
    }
}

/// The test. `NARROW = false` draws from every session, vault, note and word above.
/// `NARROW = true` draws only alice's two sessions, her own vault, one note and two
/// words, with guarded writes, retries and lost writes: the sequences in which two
/// sessions of one chain write the same lines, which the wide run reaches too rarely
/// to find in 512 cases.
struct Props<const NARROW: bool>;

/// The transitions of the narrow test.
fn narrow_transitions(state: &Model) -> BoxedStrategy<Transition> {
    let session = 0..2usize;
    let mut arms: Vec<(u32, BoxedStrategy<Transition>)> = vec![
        (
            6,
            (session.clone(), 0..2usize)
                .prop_map(|(session, word)| Transition::Append {
                    session,
                    vault: None,
                    note: 0,
                    observations: vec![vec![word]],
                    mode: Mode::Guarded,
                })
                .boxed(),
        ),
        (
            2,
            session
                .clone()
                .prop_map(|session| Transition::Read {
                    session,
                    vault: None,
                    note: 0,
                })
                .boxed(),
        ),
        (
            2,
            (session.clone(), 0..2usize)
                .prop_map(|(session, word)| Transition::Search { session, word })
                .boxed(),
        ),
        (2, Just(Transition::Sync).boxed()),
    ];
    if state.last_sent.is_some() {
        arms.push((
            3,
            session
                .prop_map(|session| Transition::Retry { session })
                .boxed(),
        ));
    }
    if state.undo.is_some() {
        arms.push((3, Just(Transition::LoseLastWrite).boxed()));
    }
    Union::new_weighted(arms).boxed()
}

impl<const NARROW: bool> ReferenceStateMachine for Props<NARROW> {
    type State = Model;
    type Transition = Transition;

    fn init_state() -> BoxedStrategy<Model> {
        any::<bool>()
            .prop_map(|alice_swapped| Model {
                alice_swapped,
                notes: BTreeMap::new(),
                seq: [0; SESSIONS.len()],
                indexed: None,
                dirty: false,
                last_sent: None,
                undo: None,
                served: vec![BTreeSet::new(); SESSIONS.len()],
                served_before: vec![BTreeSet::new(); SESSIONS.len()],
                expect: Expect::Nothing,
            })
            .boxed()
    }

    fn transitions(state: &Model) -> BoxedStrategy<Transition> {
        if NARROW {
            return narrow_transitions(state);
        }
        let session = 0..SESSIONS.len();
        let note = 0..NOTES.len();
        let words = proptest::collection::vec(0..WORDS.len(), 1..=3);
        let observations = proptest::collection::vec(words, 1..=2);
        let mode = prop_oneof![
            6 => Just(Mode::Guarded),
            2 => Just(Mode::Unguarded),
            1 => Just(Mode::NoTitle),
            1 => Just(Mode::Stale),
        ];
        // Mostly a vault the session may write, sometimes any vault or none.
        let append = (session.clone(), observations, mode, note.clone())
            .prop_flat_map(|(session, observations, mode, note)| {
                let writable: Vec<usize> = (0..VAULTS.len())
                    .filter(|v| can_write(SESSIONS[session], VAULTS[*v]))
                    .collect();
                let vault = prop_oneof![
                    7 => proptest::sample::select(writable).prop_map(Some),
                    3 => proptest::option::weighted(0.7, 0..VAULTS.len()),
                ];
                (
                    Just(session),
                    vault,
                    Just(note),
                    Just(observations.clone()),
                    Just(mode),
                )
            })
            .prop_map(
                |(session, vault, note, observations, mode)| Transition::Append {
                    session,
                    vault,
                    note,
                    observations,
                    mode,
                },
            );
        let any_read = (
            session.clone(),
            proptest::option::weighted(0.5, 0..VAULTS.len()),
            note.clone(),
        )
            .prop_map(|(session, vault, note)| Transition::Read {
                session,
                vault,
                note,
            })
            .boxed();
        // Mostly a note that is there, by some session, named with or without its vault.
        let existing: Vec<(usize, usize)> = state
            .notes
            .keys()
            .map(|(v, n)| {
                (
                    VAULTS.iter().position(|x| x == v).unwrap(),
                    NOTES.iter().position(|x| x == n).unwrap(),
                )
            })
            .collect();
        let read = if existing.is_empty() {
            any_read
        } else {
            let known = (
                session.clone(),
                proptest::sample::select(existing),
                any::<bool>(),
            )
                .prop_map(|(session, (vault, note), named)| Transition::Read {
                    session,
                    vault: named.then_some(vault),
                    note,
                });
            prop_oneof![2 => any_read, 3 => known].boxed()
        };
        let mut arms: Vec<(u32, BoxedStrategy<Transition>)> = vec![
            (8, append.boxed()),
            (4, read),
            (
                3,
                (session.clone(), 0..WORDS.len())
                    .prop_map(|(session, word)| Transition::Search { session, word })
                    .boxed(),
            ),
            (3, Just(Transition::Sync).boxed()),
            (1, Just(Transition::DeleteIndex).boxed()),
        ];
        if state.last_sent.is_some() {
            arms.push((
                2,
                session
                    .prop_map(|session| Transition::Retry { session })
                    .boxed(),
            ));
        }
        if state.undo.is_some() {
            arms.push((2, Just(Transition::LoseLastWrite).boxed()));
        }
        Union::new_weighted(arms).boxed()
    }

    fn preconditions(state: &Model, transition: &Transition) -> bool {
        match transition {
            Transition::Retry { .. } => state.last_sent.is_some(),
            Transition::LoseLastWrite => state.undo.is_some(),
            _ => true,
        }
    }

    fn apply(mut state: Model, transition: &Transition) -> Model {
        state.served_before = state.served.clone();
        state.expect = Expect::Nothing;
        match transition {
            Transition::Append {
                session,
                vault,
                note,
                observations,
                mode,
            } => {
                let chain = SESSIONS[*session];
                let vault_arg = *vault;
                let vault = vault.map_or(default_vault(chain), |v| VAULTS[v]);
                let note = NOTES[*note];
                let texts = texts_of(observations);
                let key = (vault.to_string(), note.to_string());
                let exists = state.notes.contains_key(&key);
                let guarded_read = *mode == Mode::Guarded && can_read(chain, vault) && exists;
                if guarded_read {
                    state.served[*session].insert(vault.to_string());
                }
                let (has_title, expected) = match mode {
                    Mode::Guarded if guarded_read => (false, Some(Some(state.notes[&key].key()))),
                    Mode::Guarded => (true, None),
                    Mode::Unguarded => (true, None),
                    Mode::NoTitle => (false, None),
                    Mode::Stale => (false, Some(None)),
                };
                match append_outcome(&state, *session, vault, note, has_title, expected.clone()) {
                    Ok(()) => {
                        let seq = state.land(*session, vault, note, &texts);
                        state.last_sent = Some(Sent {
                            vault: vault_arg.map(|v| VAULTS[v].to_string()),
                            note: note.to_string(),
                            texts,
                            expected: expected.flatten(),
                            title: has_title,
                        });
                        state.expect = Expect::Wrote {
                            vault: vault.to_string(),
                            note: note.to_string(),
                            seq,
                            guarded_read,
                        };
                    }
                    Err(code) => {
                        state.expect = Expect::Failed { code, guarded_read };
                    }
                }
            }
            Transition::Retry { session } => {
                let sent = state.last_sent.clone().expect("precondition");
                let vault = sent
                    .vault
                    .clone()
                    .unwrap_or_else(|| default_vault(SESSIONS[*session]).to_string());
                let expected = if sent.title {
                    None
                } else {
                    Some(sent.expected.clone())
                };
                match append_outcome(&state, *session, &vault, &sent.note, sent.title, expected) {
                    Ok(()) => {
                        let seq = state.land(*session, &vault, &sent.note, &sent.texts);
                        state.expect = Expect::Wrote {
                            vault: vault.clone(),
                            note: sent.note.clone(),
                            seq,
                            guarded_read: false,
                        };
                        // The same arguments stay the last ones sent.
                    }
                    Err(code) => {
                        state.expect = Expect::Failed {
                            code,
                            guarded_read: false,
                        };
                    }
                }
            }
            Transition::LoseLastWrite => {
                let (key, before) = state.undo.take().expect("precondition");
                state.dirty = true;
                match before {
                    Some(note) => {
                        state.notes.insert(key, note);
                    }
                    None => {
                        state.notes.remove(&key);
                    }
                }
            }
            Transition::Read {
                session,
                vault,
                note,
            } => {
                let chain = SESSIONS[*session];
                let note = NOTES[*note];
                let candidates: Vec<&str> = match vault {
                    Some(v) => vec![VAULTS[*v]],
                    None => VAULTS.to_vec(),
                };
                let found: Vec<&str> = candidates
                    .into_iter()
                    .filter(|v| {
                        can_read(chain, v)
                            && state.notes.contains_key(&(v.to_string(), note.to_string()))
                    })
                    .collect();
                state.expect = Expect::Read(match found.as_slice() {
                    [] => Err("not_found"),
                    [v] => {
                        state.served[*session].insert(v.to_string());
                        Ok((
                            v.to_string(),
                            state.notes[&(v.to_string(), note.to_string())].key().1,
                        ))
                    }
                    _ => Err("ambiguous"),
                });
            }
            Transition::Search { session, word } => {
                let chain = SESSIONS[*session];
                state.expect = Expect::Search(state.indexed.as_ref().map(|_| ()));
                if let Some(indexed) = &state.indexed {
                    for ((vault, _), n) in indexed {
                        if can_read(chain, vault)
                            && n.lines
                                .iter()
                                .any(|l| l.text.split(' ').any(|w| w == WORDS[*word]))
                        {
                            state.served[*session].insert(vault.clone());
                        }
                    }
                }
            }
            Transition::Sync => {
                state.indexed = Some(state.notes.clone());
                state.dirty = false;
            }
            Transition::DeleteIndex => {
                state.indexed = None;
            }
        }
        state
    }
}

fn texts_of(observations: &[Vec<usize>]) -> Vec<String> {
    observations
        .iter()
        .map(|o| o.iter().map(|w| WORDS[*w]).collect::<Vec<_>>().join(" "))
        .collect()
}

// ---------------------------------------------------------------------------------------
// The system under test
// ---------------------------------------------------------------------------------------

/// One observation line of a file, as a brute-force scan reads it.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
struct Scanned {
    vault: String,
    note: String,
    line: u64,
    raw: String,
    actor: String,
    text: String,
}

#[derive(Clone, Debug, PartialEq, Eq)]
enum Entry {
    Dir,
    File(Vec<u8>),
    Link(PathBuf),
}

struct Sut {
    tmp: tempfile::TempDir,
    t: TestRoot,
    sessions: Vec<Ctx>,
    last_args: Option<Value>,
    undo: Option<(PathBuf, Option<Vec<u8>>)>,
    scan: Option<Vec<Scanned>>,
    files: BTreeMap<PathBuf, Entry>,
}

fn snapshot(base: &Path) -> BTreeMap<PathBuf, Entry> {
    fn walk(base: &Path, dir: &Path, out: &mut BTreeMap<PathBuf, Entry>) {
        let Ok(read) = std::fs::read_dir(dir) else {
            return;
        };
        for item in read.flatten() {
            let path = item.path();
            let rel = path.strip_prefix(base).unwrap().to_path_buf();
            if rel == Path::new("root/index") {
                continue;
            }
            let Ok(meta) = std::fs::symlink_metadata(&path) else {
                continue;
            };
            if meta.file_type().is_symlink() {
                out.insert(rel, Entry::Link(std::fs::read_link(&path).unwrap()));
            } else if meta.is_dir() {
                out.insert(rel, Entry::Dir);
                walk(base, &path, out);
            } else {
                out.insert(rel, Entry::File(std::fs::read(&path).unwrap_or_default()));
            }
        }
    }
    let mut out = BTreeMap::new();
    walk(base, base, &mut out);
    out
}

fn changed(a: &BTreeMap<PathBuf, Entry>, b: &BTreeMap<PathBuf, Entry>) -> Vec<PathBuf> {
    let keys: BTreeSet<&PathBuf> = a.keys().chain(b.keys()).collect();
    keys.into_iter()
        .filter(|k| a.get(*k) != b.get(*k))
        .cloned()
        .collect()
}

/// The observation lines of every note of every vault, read straight from the files.
fn scan(root: &Path) -> Vec<Scanned> {
    fn walk(dir: &Path, rel: &str, out: &mut Vec<(String, PathBuf)>) {
        let Ok(read) = std::fs::read_dir(dir) else {
            return;
        };
        for item in read.flatten() {
            let name = item.file_name().to_string_lossy().to_string();
            if name.starts_with('.') || (rel.is_empty() && name == "sources") {
                continue;
            }
            let path = item.path();
            let sub = if rel.is_empty() {
                name.clone()
            } else {
                format!("{rel}/{name}")
            };
            if path.is_dir() {
                walk(&path, &sub, out);
            } else if name.ends_with(".md") {
                out.push((sub, path));
            }
        }
    }
    let mut lines = Vec::new();
    for vault in VAULTS {
        let mut files = Vec::new();
        walk(&root.join("vaults").join(vault), "", &mut files);
        for (note, path) in files {
            let text = std::fs::read_to_string(&path).unwrap();
            for (i, raw) in text.lines().enumerate() {
                let Some(rest) = raw.strip_prefix("- [fact] ") else {
                    continue;
                };
                let text = rest.split(" #stated").next().unwrap().to_string();
                let actor = raw
                    .split("(by:")
                    .nth(1)
                    .and_then(|s| s.split('@').next())
                    .unwrap_or("")
                    .to_string();
                lines.push(Scanned {
                    vault: vault.to_string(),
                    note: note.clone(),
                    line: i as u64 + 1,
                    raw: raw.to_string(),
                    actor,
                    text,
                });
            }
        }
    }
    lines.sort();
    lines
}

fn code_of(result: &exograph::Result<Value>) -> &'static str {
    match result {
        Ok(_) => "ok",
        Err(e) => e.code(),
    }
}

/// The observation lines of a note's text: (actor, text) in file order.
fn lines_of_text(text: &str) -> Vec<(String, String)> {
    text.lines()
        .filter_map(|raw| {
            let rest = raw.strip_prefix("- [fact] ")?;
            let body = rest.split(" #stated").next()?.to_string();
            let actor = raw.split("(by:").nth(1)?.split('@').next()?.to_string();
            Some((actor, body))
        })
        .collect()
}

fn model_lines(lines: &[(usize, String)]) -> Vec<(String, String)> {
    lines
        .iter()
        .map(|(c, t)| (ACTORS[*c].to_string(), t.clone()))
        .collect()
}

static COUNTS: [AtomicUsize; 13] = [const { AtomicUsize::new(0) }; 13];
const COUNT_NAMES: [&str; 13] = [
    "cases",
    "transitions",
    "append landed",
    "append refused",
    "retry landed",
    "retry refused",
    "lost writes",
    "reads ok",
    "reads refused",
    "searches answered",
    "search hits checked",
    "syncs",
    "read lines credited checked",
];

fn count(i: usize, n: usize) {
    COUNTS[i].fetch_add(n, Ordering::Relaxed);
}

fn write_counts() {
    if let Ok(path) = std::env::var("EXO_PROPS_STATS") {
        let text: String = COUNT_NAMES
            .iter()
            .zip(&COUNTS)
            .map(|(n, c)| format!("{n}\t{}\n", c.load(Ordering::Relaxed)))
            .collect();
        let _ = std::fs::write(path, text);
    }
}

impl Sut {
    fn root_dir(&self) -> PathBuf {
        self.t.root.dir().to_path_buf()
    }

    fn write_id(&self, (session, seq): (usize, u32)) -> String {
        format!("{}.{}", self.sessions[session].session, seq)
    }

    /// Checks that only the paths `allowed` accepts changed since the last look.
    fn contained(&mut self, what: &str, allowed: &dyn Fn(&str) -> bool) {
        let now = snapshot(self.tmp.path());
        let moved = changed(&self.files, &now);
        let bad: Vec<String> = moved
            .iter()
            .map(|p| p.to_string_lossy().to_string())
            .filter(|p| !allowed(p))
            .collect();
        assert!(
            bad.is_empty(),
            "path containment: {what} changed {bad:?} (all changes: {moved:?})"
        );
        self.files = now;
    }

    fn append(&mut self, session: usize, args: &Value) -> exograph::Result<Value> {
        let vault = args["vault"]
            .as_str()
            .map(str::to_string)
            .unwrap_or_else(|| default_vault(SESSIONS[session]).to_string());
        let path = self
            .root_dir()
            .join("vaults")
            .join(&vault)
            .join(args["note"].as_str().unwrap());
        let before = std::fs::read(&path).ok();
        let result = call_tool(&mut self.sessions[session], "note_append", args);
        if result.is_ok() {
            self.undo = Some((path, before));
        }
        result
    }

    fn check_write(&mut self, result: exograph::Result<Value>, session: usize, ref_state: &Model) {
        let served_before = ref_state.served_before[session].clone();
        match &ref_state.expect {
            Expect::Wrote {
                vault, note, seq, ..
            } => {
                let answer = result.unwrap_or_else(|e| {
                    panic!("round trip: the model expected a landed write, got {e:?}")
                });
                assert_eq!(answer["vault"], json!(vault), "{answer}");
                assert_eq!(answer["note"], json!(note), "{answer}");
                assert_eq!(
                    answer["write_id"],
                    json!(self.write_id((session, *seq))),
                    "{answer}"
                );
                let vault = vault.clone();
                self.contained("a landed write", &|p: &str| {
                    let v = format!("root/vaults/{vault}");
                    let kind = vault.split('/').next().unwrap();
                    p == "root/.lock"
                        || p == v
                        || p.starts_with(&format!("{v}/"))
                        || p == format!("root/vaults/{kind}")
                        || served_before.iter().any(|u| {
                            let ex = format!("root/vaults/{u}/.exograph");
                            p == ex || p.starts_with(&format!("{ex}/writes"))
                        })
                });
            }
            Expect::Failed { code, .. } => {
                assert_eq!(
                    code_of(&result),
                    *code,
                    "round trip: the model expected {code}, got {result:?}"
                );
                self.contained("a refused write", &|p: &str| p == "root/.lock");
            }
            other => panic!("model: {other:?} after a write"),
        }
    }
}

impl<const NARROW: bool> StateMachineTest for Props<NARROW> {
    type SystemUnderTest = Sut;
    type Reference = Props<NARROW>;

    fn init_test(ref_state: &Model) -> Sut {
        count(0, 1);
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::with_config(tmp.path().join("root"), CONFIG);
        let sessions = SESSIONS
            .iter()
            .enumerate()
            .map(|(i, c)| {
                let caller = Caller::local(Chain::parse(CHAINS[*c]).unwrap());
                let mut ctx = Ctx::open_as(t.root.clone(), Some(caller), false).unwrap();
                // A fixed id of the server's form (12 lowercase hex digits) in place of
                // the random one, so that a case replays: the ids sort in session
                // order, with alice's two swapped when the model says so.
                let rank = match (i, ref_state.alice_swapped) {
                    (0, true) => 1,
                    (1, true) => 0,
                    _ => i,
                };
                ctx.session = format!("5e55{rank:08x}");
                ctx
            })
            .collect();
        let files = snapshot(tmp.path());
        Sut {
            tmp,
            t,
            sessions,
            last_args: None,
            undo: None,
            scan: None,
            files,
        }
    }

    fn apply(mut sut: Sut, ref_state: &Model, transition: Transition) -> Sut {
        count(1, 1);
        match transition {
            Transition::Append {
                session,
                vault,
                note,
                observations,
                mode,
            } => {
                let chain = SESSIONS[session];
                let vault_name = vault.map_or(default_vault(chain), |v| VAULTS[v]);
                let note = NOTES[note];
                let mut args = json!({
                    "note": note,
                    "observations": texts_of(&observations)
                        .iter()
                        .map(|t| json!({"category": "fact", "text": t, "provenance": "stated", "unsourced": "agent"}))
                        .collect::<Vec<_>>(),
                });
                if let Some(v) = vault {
                    args["vault"] = json!(VAULTS[v]);
                }
                let mut guarded_read = false;
                match mode {
                    Mode::Guarded => {
                        // A client reads the note for its checksum; when it is not
                        // there, it creates it.
                        let read = call_tool(
                            &mut sut.sessions[session],
                            "read",
                            &json!({"note": note, "vault": vault_name}),
                        );
                        match read {
                            Ok(r) => {
                                guarded_read = true;
                                args["expected_checksum"] = r["loc"]["checksum"].clone();
                            }
                            Err(e) => {
                                assert_eq!(e.code(), "not_found", "guarded read: {e:?}");
                                args["title"] = json!(title_of(note));
                            }
                        }
                    }
                    Mode::Unguarded => args["title"] = json!(title_of(note)),
                    Mode::NoTitle => {}
                    Mode::Stale => {
                        args["expected_checksum"] = json!(format!("sha256:{}", "0".repeat(64)))
                    }
                }
                let model_read = match &ref_state.expect {
                    Expect::Wrote { guarded_read, .. } | Expect::Failed { guarded_read, .. } => {
                        *guarded_read
                    }
                    _ => false,
                };
                assert_eq!(guarded_read, model_read, "round trip: the guarded read");
                let result = sut.append(session, &args);
                if result.is_ok() {
                    sut.last_args = Some(args);
                    count(2, 1);
                } else {
                    count(3, 1);
                }
                sut.check_write(result, session, ref_state);
            }
            Transition::Retry { session } => {
                let args = sut.last_args.clone().expect("a call landed");
                let result = sut.append(session, &args);
                count(if result.is_ok() { 4 } else { 5 }, 1);
                sut.check_write(result, session, ref_state);
            }
            Transition::LoseLastWrite => {
                count(6, 1);
                let (path, before) = sut.undo.take().expect("a write landed");
                match before {
                    Some(bytes) => std::fs::write(&path, bytes).unwrap(),
                    None => std::fs::remove_file(&path).unwrap(),
                }
                sut.files = snapshot(sut.tmp.path());
            }
            Transition::Read {
                session,
                vault,
                note,
            } => {
                let mut args = json!({"note": NOTES[note]});
                if let Some(v) = vault {
                    args["vault"] = json!(VAULTS[v]);
                }
                // While the index matches the files, read at `detailed`, which annotates
                // each line from the index with the write it credits.
                let fresh = ref_state.indexed.is_some() && !ref_state.dirty;
                if fresh {
                    args["verbosity"] = json!("detailed");
                }
                let result = call_tool(&mut sut.sessions[session], "read", &args);
                let Expect::Read(expected) = &ref_state.expect else {
                    panic!("model: {:?} after a read", ref_state.expect)
                };
                match expected {
                    Ok((vault, lines)) => {
                        count(7, 1);
                        let answer = result.unwrap_or_else(|e| {
                            panic!("round trip: read {args} expected lines, got {e:?}")
                        });
                        assert_eq!(answer["loc"]["vault"], json!(vault), "{answer}");
                        assert_eq!(answer["truncated"], json!(false), "{answer}");
                        assert_eq!(
                            lines_of_text(answer["text"].as_str().unwrap()),
                            model_lines(lines),
                            "round trip: read {args} as session {session}"
                        );
                        if fresh {
                            let want: Vec<String> = ref_state.notes
                                [&(vault.clone(), NOTES[note].to_string())]
                                .lines
                                .iter()
                                .map(|l| sut.write_id(l.write))
                                .collect();
                            let got: Vec<String> = answer["lines"]
                                .as_array()
                                .unwrap()
                                .iter()
                                .map(|l| l["write_id"].as_str().unwrap_or("").to_string())
                                .collect();
                            count(12, got.len());
                            assert_eq!(
                                got, want,
                                "idempotent write: the write each line of {args} is credited to"
                            );
                        }
                    }
                    Err(code) => {
                        count(8, 1);
                        assert_eq!(
                            code_of(&result),
                            *code,
                            "read {args} as session {session}: {result:?}"
                        );
                    }
                }
                sut.contained("a read", &|_| false);
            }
            Transition::Search { session, word } => {
                let chain = SESSIONS[session];
                let result = call_tool(
                    &mut sut.sessions[session],
                    "search",
                    &json!({"query": WORDS[word], "scope": ["notes"], "verbosity": "detailed", "limit": 200}),
                );
                match (&ref_state.indexed, &sut.scan) {
                    (None, _) => {
                        assert_eq!(code_of(&result), "not_indexed", "{result:?}");
                    }
                    (Some(_), Some(_)) if ref_state.dirty => {
                        // Files changed since the sync: only the reach is checked.
                        let answer = result
                            .unwrap_or_else(|e| panic!("search {} failed: {e:?}", WORDS[word]));
                        assert_eq!(answer["vaults"], json!(readable(chain)), "{answer}");
                        for h in answer["hits"].as_array().unwrap() {
                            let v = h["loc"]["vault"].as_str().unwrap();
                            assert!(can_read(chain, v), "cross-scope hit {h}");
                        }
                    }
                    (Some(indexed), Some(scan)) => {
                        count(9, 1);
                        let answer = result.unwrap_or_else(|e| {
                            panic!("index equals scan: search {} failed: {e:?}", WORDS[word])
                        });
                        assert_eq!(answer["vaults"], json!(readable(chain)), "{answer}");
                        assert_eq!(answer["more"], json!(false), "{answer}");
                        // What the scan of the files found at the last sync, in reach.
                        let mut want: Vec<(String, String, u64, String, String)> = Vec::new();
                        for s in scan {
                            if !can_read(chain, &s.vault)
                                || !s.text.split(' ').any(|w| w == WORDS[word])
                            {
                                continue;
                            }
                            // The k-th observation of the note is the model's k-th line.
                            let k = scan
                                .iter()
                                .filter(|o| {
                                    o.vault == s.vault && o.note == s.note && o.line < s.line
                                })
                                .count();
                            let line = &indexed[&(s.vault.clone(), s.note.clone())].lines[k];
                            want.push((
                                s.vault.clone(),
                                s.note.clone(),
                                s.line,
                                s.raw.clone(),
                                sut.write_id(line.write),
                            ));
                        }
                        want.sort();
                        let mut got: Vec<(String, String, u64, String, String)> = answer["hits"]
                            .as_array()
                            .unwrap()
                            .iter()
                            .map(|h| {
                                (
                                    h["loc"]["vault"].as_str().unwrap().to_string(),
                                    h["loc"]["note"].as_str().unwrap().to_string(),
                                    h["loc"]["lines"][0].as_u64().unwrap(),
                                    h["text"][0].as_str().unwrap_or("").to_string(),
                                    h["line"]["write_id"].as_str().unwrap_or("").to_string(),
                                )
                            })
                            .collect();
                        got.sort();
                        count(10, got.len());
                        assert_eq!(
                            got, want,
                            "index equals scan: search {:?} as session {session}",
                            WORDS[word]
                        );
                    }
                    (Some(_), None) => panic!("harness: an index without a scan"),
                }
                sut.contained("a search", &|_| false);
            }
            Transition::Sync => {
                count(11, 1);
                let lease = wait_for_lease(&sut.t.root);
                let report = sync_all(&sut.t.root, &lease, &SyncOptions::default()).unwrap();
                drop(lease);
                assert!(report.ok(), "{report:?}");
                let scanned = scan(&sut.root_dir());
                // The files hold what the model holds.
                let indexed = ref_state.indexed.as_ref().unwrap();
                let mut from_files: BTreeMap<Key, Vec<(String, String)>> = BTreeMap::new();
                for s in &scanned {
                    from_files
                        .entry((s.vault.clone(), s.note.clone()))
                        .or_default()
                        .push((s.actor.clone(), s.text.clone()));
                }
                let from_model: BTreeMap<Key, Vec<(String, String)>> = indexed
                    .iter()
                    .map(|(k, n)| (k.clone(), model_lines(&n.key().1)))
                    .collect();
                assert_eq!(from_files, from_model, "round trip: the files at a sync");
                sut.scan = Some(scanned);
                sut.contained("a sync", &|_| false);
            }
            Transition::DeleteIndex => {
                let index = sut.root_dir().join("index");
                if index.exists() {
                    std::fs::remove_dir_all(&index).unwrap();
                }
                sut.scan = None;
                sut.contained("rm -rf index/", &|_| false);
            }
        }
        sut
    }

    fn teardown(_sut: Sut, _ref_state: Model) {
        write_counts();
    }
}

/// The number of cases: `PROPTEST_CASES`, else 64.
fn cases() -> u32 {
    std::env::var("PROPTEST_CASES")
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(64)
}

prop_state_machine! {
    #![proptest_config(ProptestConfig {
        cases: cases(),
        max_shrink_iters: 4096,
        failure_persistence: Some(Box::new(FileFailurePersistence::Direct(
            "proptest-regressions/state_machine.txt",
        ))),
        .. ProptestConfig::default()
    })]

    #[test]
    fn vault_sequences_agree_with_the_model(sequential 1..60 => Props<false>);
}

prop_state_machine! {
    #![proptest_config(ProptestConfig {
        cases: cases(),
        max_shrink_iters: 4096,
        failure_persistence: Some(Box::new(FileFailurePersistence::Direct(
            "proptest-regressions/narrow.txt",
        ))),
        .. ProptestConfig::default()
    })]

    /// Fails on b0ae803: audit findings P1-09-1 and P1-09-2. Its shrunk sequences are in
    /// proptest-regressions/narrow.txt and replay first.
    #[test]
    fn two_sessions_of_one_chain_agree_with_the_model(sequential 1..30 => Props<true>);
}
