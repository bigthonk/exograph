//! Tests over histories held in memory: no repository, no git.

use std::collections::HashSet;

use exo_git::{ChangeStatus, Oid};

use crate::blame::blame;
use crate::codec::{CodecError, decode, encode};
use crate::contrib::AuthorKind;
use crate::delta::{NoSymbols, SyntaxExtractor};
use crate::ingest::{build, extend, refresh_notes};
use crate::lookup::Lookup;
use crate::model::{AI_NOTES_REF, DEFAULT_MAX_TEXT_BYTES, Index, Touch};
use crate::pickaxe::{Needles, ScanFrom, pickaxe};
use crate::postings::{RUN_KIND, path_key, run_from, symbol_key};
use crate::query::{
    AuthorFilter, HistoryQuery, ResolvedAs, View, WhenBound, activity, author_keys, churn, commit,
    log, owners, resolve_when, signals,
};
use crate::source::{Error, Source};
use crate::testkit::MemRepo;

const REPO: &str = "example.test/acme/shop";
const REF: &str = "refs/heads/main";

/// xorshift64*.
struct Rng(u64);

impl Rng {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 >> 12;
        self.0 ^= self.0 << 25;
        self.0 ^= self.0 >> 27;
        self.0.wrapping_mul(0x2545_F491_4F6C_DD1D)
    }

    fn below(&mut self, n: usize) -> usize {
        (self.next() % n as u64) as usize
    }
}

struct Story {
    repo: MemRepo,
    c1: Oid,
    c2: Oid,
    b1: Oid,
    b2: Oid,
    c3: Oid,
    c4: Oid,
    c5: Oid,
}

/// ```text
///   c1 -- c2 ------ c3 (merge) -- c4 -- c5
///     \            /
///      b1 ------ b2
/// ```
fn story() -> Story {
    let mut repo = MemRepo::new();
    repo.time = 1_700_000_000; // 2023-11-14T22:13:20Z
    repo.write("src/lib.rs", b"fn price() -> u32 {\n    1\n}\n");
    repo.write("README.md", b"# Shop\n");
    let c1 = repo.commit_work("Initial import\n\nThe first files.\n");
    repo.write(
        "src/lib.rs",
        b"fn price() -> u32 {\n    2\n}\n\nfn round(x: u32) -> u32 {\n    x\n}\n",
    );
    let c2 = repo.commit_work("Add rounding\n\nCo-authored-by: Claude <noreply@anthropic.com>\n");

    repo.checkout(&c1);
    repo.name = String::from("Bob");
    repo.email = String::from("bob@old.test");
    repo.time = 1_700_000_030;
    repo.write("src/net.rs", b"fn fetch() {\n}\n");
    let b1 = repo.commit_work("Add the fetcher");
    repo.time = 1_700_000_200;
    repo.write(
        "src/net.rs",
        b"fn fetch() {\n    retry();\n}\n\nfn retry() {\n}\n",
    );
    let b2 = repo.commit_work("Retry fetches");

    repo.checkout(&c2);
    repo.name = String::from("Ada");
    repo.email = String::from("ada@example.test");
    repo.time = 1_700_000_300;
    let c3 = repo.merge(&b2, "Merge branch 'net'");
    repo.remove("README.md");
    repo.write(".mailmap", b"Bob Builder <bob@new.test> <bob@old.test>\n");
    repo.write("CODEOWNERS", b"# owners\n*.rs @ada\nsrc/net.rs @bob @ada\n");
    repo.time = 1_702_000_000; // 2023-12-08
    let c4 = repo.commit_work("Drop the readme; add owners");
    repo.write("logo.bin", b"\x89PNG\x00\x01");
    repo.write_mode(
        "src/lib.rs",
        b"fn price() -> u32 {\n    2\n}\n\nfn round(x: u32) -> u32 {\n    x\n}\n",
        0o100755,
    );
    let c5 = repo.commit_work("Add a logo");
    Story {
        repo,
        c1,
        c2,
        b1,
        b2,
        c3,
        c4,
        c5,
    }
}

fn built(repo: &mut MemRepo, head: &Oid) -> (Index, Lookup) {
    let (index, _) = build(repo, &mut SyntaxExtractor, head, DEFAULT_MAX_TEXT_BYTES).unwrap();
    let lookup = Lookup::new(&index);
    (index, lookup)
}

fn view<'a>(index: &'a Index, lookup: &'a Lookup, repo: &'a mut MemRepo) -> View<'a, MemRepo> {
    View {
        index,
        lookup,
        source: repo,
        repo_id: REPO,
        ref_name: REF,
    }
}

fn query() -> HistoryQuery {
    HistoryQuery {
        limit: 100,
        ..HistoryQuery::default()
    }
}

fn oids(commits: &[crate::query::Commit]) -> Vec<Oid> {
    commits.iter().map(|c| c.oid).collect()
}

// ---------------------------------------------------------------------------
// The index
// ---------------------------------------------------------------------------

#[test]
fn the_rows_of_a_small_history() {
    let mut s = story();
    let (index, stats) = build(
        &mut s.repo,
        &mut SyntaxExtractor,
        &s.c5,
        DEFAULT_MAX_TEXT_BYTES,
    )
    .unwrap();
    assert_eq!(
        (stats.commits, stats.rewritten, stats.skipped),
        (7, false, 0)
    );
    // Chain commits oldest first; what the merge brings in goes just before it, by time.
    let order: Vec<Oid> = index.commits.iter().map(|c| c.oid).collect();
    assert_eq!(order, [s.c1, s.c2, s.b1, s.b2, s.c3, s.c4, s.c5]);
    let chain: Vec<Oid> = index
        .chain
        .iter()
        .map(|seq| index.commits[*seq as usize].oid)
        .collect();
    assert_eq!(chain, [s.c1, s.c2, s.c3, s.c4, s.c5]);
    assert_eq!(index.head(), Some(s.c5));
    assert_eq!(index.parents_of(4), [s.c2, s.b2]);
    assert_eq!(
        index.strings.get(index.commits[0].subject),
        "Initial import"
    );
    assert_eq!(
        index.strings.get(index.commits[2].author_email),
        "bob@old.test"
    );
    for oid in &order {
        let seq = index.commit_seq(oid).unwrap();
        assert_eq!(index.commits[seq as usize].oid, *oid);
    }
    assert_eq!(index.commit_seq(&s.repo.add_blob(b"x")), None);

    let changes = |seq: u32| -> Vec<(String, &'static str, Option<(u64, u64)>)> {
        index
            .changes_of(seq)
            .iter()
            .map(|c| {
                (
                    index.strings.get(c.path).to_string(),
                    c.status.letter(),
                    c.lines,
                )
            })
            .collect()
    };
    let row = |p: &str, st: &'static str, l: Option<(u64, u64)>| (p.to_string(), st, l);
    assert_eq!(
        changes(0),
        [
            row("README.md", "A", Some((1, 0))),
            row("src/lib.rs", "A", Some((3, 0)))
        ]
    );
    assert_eq!(changes(1), [row("src/lib.rs", "M", Some((5, 1)))]);
    assert_eq!(changes(3), [row("src/net.rs", "M", Some((4, 0)))]);
    // The merge against its first parent: everything the branch brought.
    assert_eq!(changes(4), [row("src/net.rs", "A", Some((6, 0)))]);
    assert_eq!(
        changes(5),
        [
            row(".mailmap", "A", Some((1, 0))),
            row("CODEOWNERS", "A", Some((3, 0))),
            row("README.md", "D", Some((0, 1)))
        ]
    );
    // A binary file has no line counts; a change of the mode alone has none to count.
    assert_eq!(
        changes(6),
        [
            row("logo.bin", "A", None),
            row("src/lib.rs", "M", Some((0, 0)))
        ]
    );

    let touches = |seq: u32| -> Vec<(String, String, &'static str)> {
        index
            .touches_of(seq)
            .iter()
            .map(|t| {
                let key = &index.symkeys[t.key as usize];
                (
                    index.strings.get(key.path).to_string(),
                    index.strings.get(key.qname).to_string(),
                    t.touch.letter(),
                )
            })
            .collect()
    };
    let t = |p: &str, q: &str, l: &'static str| (p.to_string(), q.to_string(), l);
    assert_eq!(touches(0), [t("src/lib.rs", "price", "A")]);
    assert_eq!(
        touches(1),
        [t("src/lib.rs", "price", "M"), t("src/lib.rs", "round", "A")]
    );
    assert_eq!(touches(2), [t("src/net.rs", "fetch", "A")]);
    assert_eq!(
        touches(3),
        [t("src/net.rs", "fetch", "M"), t("src/net.rs", "retry", "A")]
    );
    assert_eq!(
        touches(4),
        [t("src/net.rs", "fetch", "A"), t("src/net.rs", "retry", "A")]
    );
    assert!(touches(5).is_empty() && touches(6).is_empty());
    assert_eq!(index.symkeys.len(), 4);
    assert_eq!(index.symkey("src/net.rs", "retry", "function"), Some(3));
    assert_eq!(index.symkey("src/net.rs", "retry", "method"), None);

    assert_eq!(index.contribs.len(), 1);
    let contrib = &index.contribs[0];
    assert_eq!(
        (contrib.commit, contrib.ord, contrib.kind, contrib.tier),
        (1, 0, AuthorKind::Ai, 3)
    );
    assert_eq!(
        index.strings.get(contrib.email.unwrap()),
        "noreply@anthropic.com"
    );
    assert!(index.skipped.is_empty());
    assert_eq!(index.notes, crate::model::NoteRows::default());
}

#[test]
fn an_index_without_symbols() {
    let mut s = story();
    let (index, _) = build(&mut s.repo, &mut NoSymbols, &s.c5, DEFAULT_MAX_TEXT_BYTES).unwrap();
    assert!(index.symkeys.is_empty() && index.touches.is_empty());
    assert_eq!(index.changes.len(), 11);
    // Another extractor cannot extend it.
    let err = extend(index, &mut s.repo, &mut SyntaxExtractor, &s.c5).unwrap_err();
    assert_eq!(err.code(), "invalid_argument");
}

#[test]
fn oversize_missing_and_retyped_contents() {
    let mut repo = MemRepo::new();
    repo.write("big.txt", b"0123456789\n0123456789\n");
    repo.write("a.rs", b"fn a() {}\n");
    repo.write_missing("gone.rs", b"fn gone() {}\n");
    let c1 = repo.commit_work("one");
    repo.write_mode("a.rs", b"target", 0o120000);
    let c2 = repo.commit_work("a link");
    let (index, _) = build(&mut repo, &mut SyntaxExtractor, &c2, 16).unwrap();
    let rows: Vec<(&str, &str, Option<(u64, u64)>)> = index
        .changes
        .iter()
        .map(|c| (index.strings.get(c.path), c.status.letter(), c.lines))
        .collect();
    assert_eq!(
        rows,
        [
            ("a.rs", "A", Some((1, 0))),
            ("big.txt", "A", None),
            ("gone.rs", "A", None),
            // Each side of a type change is one whole stretch.
            ("a.rs", "T", Some((1, 1))),
        ]
    );
    assert_eq!(
        index.touches.len(),
        2,
        "a added, then deleted with the file's type"
    );
    assert_eq!(index.touches[1].touch, Touch::Deleted);
    assert_eq!(index.commit_seq(&c1), Some(0));
}

#[test]
fn a_tree_past_the_budget_is_a_commit_without_its_change() {
    let mut repo = MemRepo::new();
    repo.write("a.rs", b"fn a() {}\n");
    let c1 = repo.commit_work("one");
    repo.write("b.rs", b"fn b() {}\n");
    let c2 = repo.commit_work("two");
    repo.write("c.rs", b"fn c() {}\n");
    let c3 = repo.commit_work("three");
    repo.make_bomb(&c2);
    let (index, stats) =
        build(&mut repo, &mut SyntaxExtractor, &c3, DEFAULT_MAX_TEXT_BYTES).unwrap();
    // c2 itself, and c3 whose first parent is c2, have no change to read.
    assert_eq!(stats.skipped, 2);
    assert_eq!(index.skipped, [1, 2]);
    assert_eq!(index.commits.len(), 3);
    assert_eq!(index.changes.len(), 1);
    let bytes = encode(&index).unwrap();
    assert_eq!(decode(&bytes).unwrap(), index);
    // Extending gives the same rows as building.
    let (first, _) = build(&mut repo, &mut SyntaxExtractor, &c1, DEFAULT_MAX_TEXT_BYTES).unwrap();
    let (extended, _) = extend(first, &mut repo, &mut SyntaxExtractor, &c3).unwrap();
    assert_eq!(encode(&extended).unwrap(), bytes);
}

#[test]
fn a_history_that_starts_at_a_missing_parent() {
    let mut s = story();
    s.repo.forget_commit(&s.b1);
    let (index, _) = build(
        &mut s.repo,
        &mut SyntaxExtractor,
        &s.c5,
        DEFAULT_MAX_TEXT_BYTES,
    )
    .unwrap();
    let order: Vec<Oid> = index.commits.iter().map(|c| c.oid).collect();
    assert_eq!(order, [s.c1, s.c2, s.b2, s.c3, s.c4, s.c5]);
    // b2's first parent is not there: it has no change rows.
    assert!(index.changes_of(2).is_empty());
    assert_eq!(index.parents_of(2), [s.b1]);
    assert_eq!(decode(&encode(&index).unwrap()).unwrap(), index);
    assert_eq!(
        build(&mut s.repo, &mut SyntaxExtractor, &s.b1, 1)
            .unwrap_err()
            .code(),
        "not_found"
    );
}

// ---------------------------------------------------------------------------
// Notes
// ---------------------------------------------------------------------------

fn note_for(tool: &str, path: &str) -> Vec<u8> {
    format!(
        "{path}\n  s_aaaaaaaaaaaaaa::t_1 1-2,5\n---\n{{\"schema_version\":\"authorship/3.0.0\",\"sessions\":{{\"s_aaaaaaaaaaaaaa\":{{\"agent_id\":{{\"tool\":\"{tool}\",\"id\":\"1\",\"model\":\"m-1\"}}}}}}}}\n"
    )
    .into_bytes()
}

fn note_path(oid: &Oid, fanout: bool) -> String {
    let hex = oid.to_hex();
    if fanout {
        format!("{}/{}", &hex[..2], &hex[2..])
    } else {
        hex
    }
}

#[test]
fn notes_become_contrib_and_attr_rows_and_follow_the_ref() {
    let mut s = story();
    let n1 = s.repo.commit_tree(
        &[
            (
                note_path(&s.c2, true).as_str(),
                note_for("claude", "src/lib.rs").as_slice(),
            ),
            (
                note_path(&s.b1, false).as_str(),
                note_for("codex", "src/net.rs").as_slice(),
            ),
            ("not-a-commit", b"x"),
        ],
        "notes",
    );
    s.repo.set_ref(AI_NOTES_REF, &n1);
    let (index, _) = build(
        &mut s.repo,
        &mut SyntaxExtractor,
        &s.c5,
        DEFAULT_MAX_TEXT_BYTES,
    )
    .unwrap();
    assert_eq!(index.notes.head, Some(n1));
    let rows: Vec<(u32, u32, &str, u8)> = index
        .notes
        .contribs
        .iter()
        .map(|c| {
            (
                c.commit,
                c.ord,
                index.notes.strings.get(c.tool.unwrap()),
                c.tier,
            )
        })
        .collect();
    // c2 has a trailer row already: its note row is ord 1.
    assert_eq!(rows, [(1, 1, "claude", 2), (2, 0, "codex", 2)]);
    let attrs: Vec<(u32, &str, u32, u32, u32)> = index
        .notes
        .attrs
        .iter()
        .map(|a| {
            (
                a.commit,
                index.notes.strings.get(a.path),
                a.start_line,
                a.end_line,
                a.contrib_ord,
            )
        })
        .collect();
    assert_eq!(
        attrs,
        [
            (1, "src/lib.rs", 1, 2, 1),
            (1, "src/lib.rs", 5, 5, 1),
            (2, "src/net.rs", 1, 2, 0),
            (2, "src/net.rs", 5, 5, 0)
        ]
    );
    assert_eq!(index.attrs_of(2).len(), 2);
    let bytes = encode(&index).unwrap();
    assert_eq!(decode(&bytes).unwrap(), index);

    // The ref moves: the rows are written again, and equal a build's.
    let mut index = index;
    let n2 = s.repo.commit_tree(
        &[(
            note_path(&s.c4, false).as_str(),
            note_for("cursor", "CODEOWNERS").as_slice(),
        )],
        "notes 2",
    );
    s.repo.set_ref(AI_NOTES_REF, &n2);
    assert!(refresh_notes(&mut index, &mut s.repo).unwrap());
    assert!(!refresh_notes(&mut index, &mut s.repo).unwrap());
    let (fresh, _) = build(
        &mut s.repo,
        &mut SyntaxExtractor,
        &s.c5,
        DEFAULT_MAX_TEXT_BYTES,
    )
    .unwrap();
    assert_eq!(encode(&index).unwrap(), encode(&fresh).unwrap());
    assert_eq!(index.notes.contribs.len(), 1);

    // A notes tree past the budget: no rows, and the commit is recorded.
    let n3 = s.repo.commit_tree(&[("x", b"y")], "notes 3");
    s.repo.set_ref(AI_NOTES_REF, &n3);
    s.repo.make_bomb(&n3);
    assert!(refresh_notes(&mut index, &mut s.repo).unwrap());
    assert_eq!((index.notes.head, index.notes.skipped), (None, Some(n3)));
    assert!(index.notes.contribs.is_empty());
    assert_eq!(decode(&encode(&index).unwrap()).unwrap(), index);

    // The ref goes away.
    s.repo.remove_ref(AI_NOTES_REF);
    assert!(refresh_notes(&mut index, &mut s.repo).unwrap());
    assert_eq!(index.notes, crate::model::NoteRows::default());
}

// ---------------------------------------------------------------------------
// Extending equals rebuilding
// ---------------------------------------------------------------------------

const PATHS: [&str; 6] = [
    "src/a.rs",
    "src/b.rs",
    "lib/c.py",
    "docs/notes.md",
    "src/deep/d.rs",
    "bin.dat",
];

fn random_content(rng: &mut Rng, path: &str) -> Vec<u8> {
    let mut out = String::new();
    let n = 1 + rng.below(5);
    for _ in 0..n {
        let name = ["alpha", "beta", "gamma", "delta", "price"][rng.below(5)];
        let body = rng.below(4);
        if path.ends_with(".rs") {
            out.push_str(&format!("fn {name}() {{\n    {body};\n}}\n\n"));
        } else if path.ends_with(".py") {
            out.push_str(&format!("def {name}():\n    return {body}\n\n"));
        } else if path.ends_with(".dat") {
            out.push_str(&format!("{name}\0{body}\n"));
        } else {
            out.push_str(&format!("{name} {body}\n"));
        }
    }
    out.into_bytes()
}

/// A random history. Returns the repository and every commit made, in the order made.
fn random_history(seed: u64, steps: usize) -> (MemRepo, Vec<Oid>) {
    let mut rng = Rng(seed.wrapping_mul(0x9E37_79B9_7F4A_7C15) | 1);
    let mut repo = MemRepo::new();
    let people = [
        ("Ada", "ada@example.test"),
        ("Bob", "bob@old.test"),
        ("BOB", "Bob@New.test"),
    ];
    let mut made: Vec<Oid> = Vec::new();
    let mut tips: Vec<Oid> = Vec::new();
    repo.write("src/a.rs", b"fn alpha() {\n}\n");
    repo.write(".mailmap", b"Bob Builder <bob@new.test> <bob@old.test>\n");
    let root = repo.commit_work("root");
    made.push(root);
    tips.push(root);
    for step in 0..steps {
        let action = rng.below(10);
        let (name, email) = people[rng.below(people.len())];
        repo.name = String::from(name);
        repo.email = String::from(email);
        // Committer times do not have to rise.
        if rng.below(5) == 0 {
            repo.time -= 500;
        }
        if action < 2 && made.len() > 1 {
            // A branch from an older commit.
            let from = made[rng.below(made.len())];
            repo.checkout(&from);
        } else if action < 4 && tips.len() > 1 {
            // A merge of another tip.
            let other = tips[rng.below(tips.len())];
            if rng.below(2) == 0 {
                let path = PATHS[rng.below(PATHS.len())];
                let content = random_content(&mut rng, path);
                repo.write(path, &content);
            }
            let merged = repo.merge(&other, &format!("Merge {step}"));
            made.push(merged);
            tips.push(merged);
            continue;
        }
        let edits = 1 + rng.below(3);
        for _ in 0..edits {
            let path = PATHS[rng.below(PATHS.len())];
            if rng.below(6) == 0 {
                repo.remove(path);
            } else {
                let content = random_content(&mut rng, path);
                if rng.below(8) == 0 {
                    repo.write_mode(path, &content, 0o100755);
                } else {
                    repo.write(path, &content);
                }
            }
        }
        let trailer = match rng.below(5) {
            0 => "\n\nCo-authored-by: Claude <noreply@anthropic.com>\n",
            1 => "\n\nAssisted-by: Cursor\nCo-authored-by: Bob <bob@old.test>\n",
            _ => "",
        };
        let oid = repo.commit_work(&format!("Step {step}{trailer}"));
        made.push(oid);
        tips.push(oid);
    }
    (repo, made)
}

fn on_chain(repo: &mut MemRepo, tip: &Oid, wanted: &Oid) -> bool {
    let (chain, _) = crate::source::first_parent_chain(repo, tip, None).unwrap();
    chain.contains(wanted)
}

#[test]
fn extending_equals_rebuilding_byte_for_byte() {
    for seed in 1..=40u64 {
        let (mut repo, made) = random_history(seed, 24);
        let mut rng = Rng(seed ^ 0xABCD_EF01);
        let mut index: Option<Index> = None;
        let mut at = 0usize;
        let mut note_commits: Vec<Oid> = Vec::new();
        for round in 0..6 {
            // Any commit may be the next head: forwards, backwards or sideways.
            let next = if round < 4 {
                (at + 1 + rng.below(8)).min(made.len() - 1)
            } else {
                rng.below(made.len())
            };
            // The notes ref moves, stays or goes between pushes.
            match rng.below(4) {
                0 => {
                    let target = made[rng.below(made.len())];
                    note_commits.push(target);
                    let mut files: Vec<(String, Vec<u8>)> = Vec::new();
                    for (i, oid) in note_commits.iter().enumerate() {
                        let path = note_path(oid, i % 2 == 0);
                        if !files.iter().any(|f| f.0 == path) {
                            files.push((
                                path,
                                note_for(["claude", "codex"][i % 2], PATHS[i % PATHS.len()]),
                            ));
                        }
                    }
                    let refs: Vec<(&str, &[u8])> = files
                        .iter()
                        .map(|f| (f.0.as_str(), f.1.as_slice()))
                        .collect();
                    let notes = repo.commit_tree(&refs, &format!("notes {round}"));
                    repo.set_ref(AI_NOTES_REF, &notes);
                }
                1 => repo.remove_ref(AI_NOTES_REF),
                _ => {}
            }
            let head = made[next];
            let (fresh, _) = build(
                &mut repo,
                &mut SyntaxExtractor,
                &head,
                DEFAULT_MAX_TEXT_BYTES,
            )
            .unwrap();
            let fresh_bytes = encode(&fresh).unwrap();
            if let Some(old) = index.take() {
                let old_head = old.head().unwrap();
                let old_commits = old.commits.len();
                let (extended, stats) =
                    extend(old, &mut repo, &mut SyntaxExtractor, &head).unwrap();
                assert_eq!(extended, fresh, "seed {seed} round {round}");
                assert_eq!(
                    encode(&extended).unwrap(),
                    fresh_bytes,
                    "seed {seed} round {round}"
                );
                let appended = on_chain(&mut repo, &head, &old_head);
                assert_eq!(stats.rewritten, !appended, "seed {seed} round {round}");
                if appended {
                    assert_eq!(stats.commits as usize, fresh.commits.len() - old_commits);
                }
            }
            // The bytes read back to the same index, and the same bytes again.
            let decoded = decode(&fresh_bytes).unwrap();
            assert_eq!(decoded, fresh);
            assert_eq!(encode(&decoded).unwrap(), fresh_bytes);
            // The runs of two halves stack to the run of the whole.
            check_runs(&fresh, (fresh.commits.len() / 2) as u32);
            index = Some(fresh);
            at = next;
        }
    }
}

/// The index holds exactly what its head reaches, each commit after its parents.
#[test]
fn commit_numbers_respect_ancestry() {
    for seed in 1..=20u64 {
        let (mut repo, made) = random_history(seed, 30);
        let head = *made.last().unwrap();
        let (index, _) = build(&mut repo, &mut NoSymbols, &head, DEFAULT_MAX_TEXT_BYTES).unwrap();
        let reach = crate::source::ancestors(&mut repo, &head).unwrap();
        assert_eq!(index.commits.len(), reach.len());
        for seq in 0..index.commits.len() as u32 {
            assert!(reach.contains(&index.commits[seq as usize].oid));
            // Every parent is there. (Not always before its child: what a chain commit
            // brings in is ordered by committer time, which need not rise.)
            for parent in index.parents_of(seq) {
                assert!(index.commit_seq(parent).is_some());
            }
        }
        let mut last = None;
        for seq in &index.chain {
            assert!(last < Some(*seq));
            last = Some(*seq);
        }
    }
}

fn check_runs(index: &Index, split: u32) {
    let whole = run_from(index, 0);
    assert_eq!(whole.kind, RUN_KIND);
    let whole_bytes = exo_text::run::encode_run(&whole).unwrap();
    let mut older = run_from(index, 0);
    older.ids.retain(|id| *id < u64::from(split));
    for entry in &mut older.entries {
        entry.1.retain(|id| *id < u64::from(split));
    }
    older.entries.retain(|entry| !entry.1.is_empty());
    let newer = run_from(index, split);
    let files = vec![
        exo_text::run::encode_run(&older).unwrap(),
        exo_text::run::encode_run(&newer).unwrap(),
    ];
    let mut stack = exo_text::store::mem_stack(&files, RUN_KIND).unwrap();
    let mut one = exo_text::store::mem_stack(&[whole_bytes], RUN_KIND).unwrap();
    // Every path and every symbol: the run's answer is the index's.
    let mut paths: HashSet<u32> = HashSet::new();
    for row in &index.changes {
        paths.insert(row.path);
    }
    for path in paths {
        let mut expected: Vec<u64> = Vec::new();
        for row in &index.changes {
            if row.path == path {
                expected.push(u64::from(row.commit));
            }
        }
        let key = path_key(index.strings.get(path));
        assert_eq!(stack.lookup(&key).unwrap(), expected);
        assert_eq!(one.lookup(&key).unwrap(), expected);
    }
    let lookup = Lookup::new(index);
    for (id, key) in index.symkeys.iter().enumerate() {
        let expected: Vec<u64> = lookup
            .commits_touching(id as u32)
            .iter()
            .map(|t| u64::from(t.1))
            .collect();
        let run_key = symbol_key(
            index.strings.get(key.path),
            index.strings.get(key.qname),
            index.strings.get(key.kind),
        );
        assert_eq!(stack.lookup(&run_key).unwrap(), expected);
    }
    assert!(stack.lookup(&path_key("no/such/path")).unwrap().is_empty());
}

// ---------------------------------------------------------------------------
// The codec
// ---------------------------------------------------------------------------

/// Writes the sums again after a test has changed a section, so that the checks behind
/// the sums are what refuses the bytes.
fn reseal(bytes: &mut [u8]) {
    let sections = 17;
    let mut at = 40 + sections * 16 + 8;
    for i in 0..sections {
        let entry = 40 + i * 16;
        let len = u64::from_le_bytes(bytes[entry..entry + 8].try_into().unwrap()) as usize;
        if len > bytes.len() || at + len > bytes.len() {
            break;
        }
        let sum = exo_text::run::fnv1a(&bytes[at..at + len]);
        bytes[entry + 8..entry + 16].copy_from_slice(&sum.to_le_bytes());
        at += len;
    }
    let header_end = 40 + sections * 16;
    let sum = exo_text::run::fnv1a(&bytes[..header_end]);
    bytes[header_end..header_end + 8].copy_from_slice(&sum.to_le_bytes());
}

fn story_bytes() -> (Index, Vec<u8>) {
    let mut s = story();
    let n1 = s.repo.commit_tree(
        &[(
            note_path(&s.c2, true).as_str(),
            note_for("claude", "src/lib.rs").as_slice(),
        )],
        "notes",
    );
    s.repo.set_ref(AI_NOTES_REF, &n1);
    let (index, _) = build(
        &mut s.repo,
        &mut SyntaxExtractor,
        &s.c5,
        DEFAULT_MAX_TEXT_BYTES,
    )
    .unwrap();
    let bytes = encode(&index).unwrap();
    (index, bytes)
}

#[test]
fn an_empty_index_round_trips() {
    let index = Index::new(7, 3);
    let bytes = encode(&index).unwrap();
    assert_eq!(decode(&bytes).unwrap(), index);
    assert_eq!(bytes.len(), 40 + 17 * 16 + 8 + 1 + 40);
}

#[test]
fn every_truncation_and_every_flipped_bit_is_refused() {
    let (index, bytes) = story_bytes();
    assert_eq!(decode(&bytes).unwrap(), index);
    for len in 0..bytes.len() {
        assert!(decode(&bytes[..len]).is_err(), "truncated to {len}");
    }
    let mut longer = bytes.clone();
    longer.push(0);
    assert_eq!(decode(&longer), Err(CodecError::Length));
    let mut copy = bytes.clone();
    for at in 0..bytes.len() {
        for bit in [0u8, 3, 7] {
            copy[at] ^= 1 << bit;
            assert!(decode(&copy).is_err(), "bit {bit} of byte {at}");
            copy[at] ^= 1 << bit;
        }
    }
    assert_eq!(decode(b"EXOHIST1"), Err(CodecError::Length));
    assert_eq!(
        decode(b"NOTANIDX________________________________________"),
        Err(CodecError::Magic)
    );
}

#[test]
fn bytes_with_good_sums_and_bad_rows_are_refused_without_a_panic() {
    let (index, bytes) = story_bytes();
    let body = 40 + 17 * 16 + 8;
    let mut accepted = 0u32;
    // Every byte of every section set to a few other values, the sums written again:
    // the result is an error, or bytes that decode to an index that encodes to exactly
    // them (a different, valid index: another time, another id, another count).
    for at in body..bytes.len() {
        for value in [0u8, 1, 2, 0x7f, 0xff] {
            if bytes[at] == value {
                continue;
            }
            let mut copy = bytes.clone();
            copy[at] = value;
            reseal(&mut copy);
            if let Ok(other) = decode(&copy) {
                accepted += 1;
                assert_ne!(other, index);
                assert_eq!(encode(&other).unwrap(), copy, "byte {at} set to {value}");
                // What decodes can be queried and extended without a panic.
                let lookup = Lookup::new(&other);
                let mut repo = story().repo;
                let mut v = view(&other, &lookup, &mut repo);
                let _ = log(&mut v, &query(), None);
                let mut q = query();
                q.first_parent = true;
                q.detailed = true;
                q.path = Some(String::from("src"));
                q.symbol = Some(String::from("price"));
                let _ = log(&mut v, &q, None);
                q.group_by = Some(String::from("path"));
                let _ = activity(&mut v, &q);
            }
        }
    }
    assert!(accepted > 0);
}

#[test]
fn rows_that_contradict_one_another_are_named() {
    let (index, _) = story_bytes();
    let refused = |change: &dyn Fn(&mut Index)| -> CodecError {
        let mut broken = index.clone();
        change(&mut broken);
        decode(&encode(&broken).unwrap()).unwrap_err()
    };
    let value = |e: CodecError| match e {
        CodecError::Value(text) => text,
        other => panic!("{other:?}"),
    };
    assert_eq!(
        value(refused(&|i| i.chain.swap(0, 1))),
        "a chain that does not start at its oldest commit"
    );
    assert_eq!(
        value(refused(&|i| i.chain[2] = 3)),
        "a chain that does not follow first parents"
    );
    assert_eq!(
        value(refused(&|i| i.by_oid.swap(0, 1))),
        "an id lookup out of order, or a commit stored twice"
    );
    assert_eq!(
        value(refused(&|i| i.changes.swap(0, 1))),
        "change rows out of order"
    );
    assert_eq!(
        value(refused(&|i| i.changes[0].old = i.changes[0].new)),
        "a change whose sides do not fit its status"
    );
    assert_eq!(
        value(refused(&|i| i.changes[0].path = 9999)),
        "a change of a commit or a path that does not exist"
    );
    assert_eq!(
        value(refused(&|i| i.touches.swap(1, 2))),
        "touch rows out of order"
    );
    assert_eq!(
        value(refused(&|i| i.touches[0].key = 1)),
        "symbol keys that are not numbered by first touch"
    );
    assert_eq!(
        value(refused(&|i| i.symkeys_sorted.swap(0, 1))),
        "a symbol lookup out of order, or a symbol key stored twice"
    );
    assert_eq!(
        value(refused(&|i| i.symkeys[1] = i.symkeys[0])),
        "a symbol lookup out of order, or a symbol key stored twice"
    );
    assert_eq!(
        value(refused(&|i| i.contribs[0].ord = 1)),
        "contrib rows that do not count up"
    );
    assert_eq!(
        value(refused(&|i| i.contribs[0].tier = 0)),
        "a tier or a flag that does not exist"
    );
    assert_eq!(
        value(refused(&|i| i.notes.contribs[0].ord = 0)),
        "contrib rows that do not count up"
    );
    assert_eq!(
        value(refused(&|i| i.notes.attrs[0].contrib_ord = 0)),
        "an attr row of a contributor that does not exist"
    );
    assert_eq!(
        value(refused(&|i| i.notes.attrs[0].start_line = 0)),
        "an attr row that is not a line range"
    );
    assert_eq!(
        value(refused(&|i| i.notes.head = None)),
        "note rows without the notes commit they describe"
    );
    assert_eq!(
        value(refused(&|i| i.skipped = vec![2, 1])),
        "skipped commits out of order or out of range"
    );
    assert_eq!(
        value(refused(&|i| i.commits[3].parents_end = 0)),
        "parent offsets that run backwards or past the end"
    );
    assert_eq!(
        value(refused(&|i| i.commits[0].subject = 9999)),
        "a string id out of range"
    );
    assert_eq!(
        value(refused(&|i| i.chain.clear())),
        "commits without a chain, or a chain without commits"
    );
    // A touch of a path the commit did not change.
    assert_eq!(
        value(refused(&|i| {
            let moved = i.changes.remove(1);
            assert_eq!(i.strings.get(moved.path), "src/lib.rs");
        })),
        "a touch in a path the commit did not change"
    );
}

#[test]
fn other_versions_are_named() {
    let (_, bytes) = story_bytes();
    let mut copy = bytes.clone();
    copy[8] = 2;
    assert_eq!(decode(&copy), Err(CodecError::Version(2)));
    let mut copy = bytes.clone();
    copy[12] = 9;
    assert_eq!(decode(&copy), Err(CodecError::ParserSet(9)));
    let mut copy = bytes;
    copy[20] = 21;
    assert!(matches!(decode(&copy), Err(CodecError::Value(_))));
}

#[test]
fn random_bytes_never_panic() {
    let (_, bytes) = story_bytes();
    let mut rng = Rng(77);
    for _ in 0..300 {
        let mut copy = bytes.clone();
        for _ in 0..1 + rng.below(6) {
            let at = rng.below(copy.len());
            copy[at] = rng.next() as u8;
        }
        if rng.below(2) == 0 {
            reseal(&mut copy);
        }
        let _ = decode(&copy);
        let cut = rng.below(copy.len());
        let _ = decode(&copy[..cut]);
    }
}

// ---------------------------------------------------------------------------
// Queries
// ---------------------------------------------------------------------------

#[test]
fn log_in_both_orders_with_paging() {
    let mut s = story();
    let (index, lookup) = built(&mut s.repo, &s.c5);
    let mut v = view(&index, &lookup, &mut s.repo);
    let mut q = query();
    q.first_parent = true;
    assert_eq!(
        oids(&log(&mut v, &q, None).unwrap()),
        [s.c5, s.c4, s.c3, s.c2, s.c1]
    );
    // Every non-merge commit, newest committer time first.
    q.first_parent = false;
    assert_eq!(
        oids(&log(&mut v, &q, None).unwrap()),
        [s.c5, s.c4, s.b2, s.c2, s.b1, s.c1]
    );
    // Pages of two, each after the last commit of the one before.
    q.limit = 2;
    let mut seen = Vec::new();
    let mut after: Option<Oid> = None;
    loop {
        let page = log(&mut v, &q, after.as_ref()).unwrap();
        if page.is_empty() {
            break;
        }
        after = Some(page[page.len() - 1].oid);
        seen.extend(oids(&page));
    }
    assert_eq!(seen, [s.c5, s.c4, s.b2, s.c2, s.b1, s.c1]);
    q.first_parent = true;
    assert_eq!(oids(&log(&mut v, &q, Some(&s.c4)).unwrap()), [s.c3, s.c2]);
    // A cursor that is not in the range.
    assert_eq!(
        log(&mut v, &q, Some(&s.b1)).unwrap_err().code(),
        "cursor_expired"
    );
    q.first_parent = false;
    assert_eq!(
        log(&mut v, &q, Some(&s.c3)).unwrap_err().code(),
        "cursor_expired",
        "a merge is not visited"
    );
    q.limit = 0;
    assert!(log(&mut v, &q, None).unwrap().is_empty());
}

#[test]
fn log_by_path_symbol_and_range() {
    let mut s = story();
    let (index, lookup) = built(&mut s.repo, &s.c5);
    let mut v = view(&index, &lookup, &mut s.repo);
    let mut q = query();
    q.path = Some(String::from("src/net.rs"));
    // The merge took the path as its second parent had it: `git log -- path` drops it.
    assert_eq!(oids(&log(&mut v, &q, None).unwrap()), [s.b2, s.b1]);
    q.first_parent = true;
    assert_eq!(oids(&log(&mut v, &q, None).unwrap()), [s.c3]);
    q.path = Some(String::from("src"));
    assert_eq!(
        oids(&log(&mut v, &q, None).unwrap()),
        [s.c5, s.c3, s.c2, s.c1]
    );
    q.path = Some(String::from("**/*.md"));
    assert_eq!(oids(&log(&mut v, &q, None).unwrap()), [s.c4, s.c1]);
    q.path = Some(String::from("nothing/here"));
    assert!(log(&mut v, &q, None).unwrap().is_empty());

    q.path = None;
    q.symbol = Some(String::from("fetch"));
    assert_eq!(oids(&log(&mut v, &q, None).unwrap()), [s.c3]);
    q.first_parent = false;
    assert_eq!(oids(&log(&mut v, &q, None).unwrap()), [s.b2, s.b1]);
    q.symbol = Some(String::from("price"));
    q.path = Some(String::from("src/net.rs"));
    assert!(log(&mut v, &q, None).unwrap().is_empty());
    q.path = Some(String::from("src/*.rs"));
    assert_eq!(oids(&log(&mut v, &q, None).unwrap()), [s.c2, s.c1]);

    // since is exclusive and hides what it reaches; until is inclusive.
    let mut q = query();
    q.first_parent = true;
    q.since = Some(s.c2);
    q.until = Some(s.c4);
    assert_eq!(oids(&log(&mut v, &q, None).unwrap()), [s.c4, s.c3]);
    q.first_parent = false;
    assert_eq!(oids(&log(&mut v, &q, None).unwrap()), [s.c4, s.b2, s.b1]);
    // since off the chain: the chain down to what it reaches.
    q.first_parent = true;
    q.since = Some(s.b1);
    assert_eq!(oids(&log(&mut v, &q, None).unwrap()), [s.c4, s.c3, s.c2]);
    // until off the chain: its own first-parent chain.
    q.since = None;
    q.until = Some(s.b2);
    assert_eq!(oids(&log(&mut v, &q, None).unwrap()), [s.b2, s.b1, s.c1]);
    q.since = Some(s.c1);
    assert_eq!(oids(&log(&mut v, &q, None).unwrap()), [s.b2, s.b1]);
    assert_eq!(oids(&log(&mut v, &q, Some(&s.b2)).unwrap()), [s.b1]);
    q.since = Some(s.c2);
    assert_eq!(oids(&log(&mut v, &q, None).unwrap()), [s.b2, s.b1]);
}

#[test]
fn a_merge_that_changed_the_path_itself_is_kept() {
    let mut repo = MemRepo::new();
    repo.write("a.txt", b"one\n");
    let c1 = repo.commit_work("one");
    repo.write("a.txt", b"ours\n");
    let c2 = repo.commit_work("ours");
    repo.checkout(&c1);
    repo.write("a.txt", b"theirs\n");
    repo.write("b.txt", b"b\n");
    let b1 = repo.commit_work("theirs");
    repo.checkout(&c2);
    repo.write("a.txt", b"both\n");
    let m = repo.merge(&b1, "Merge");
    let (index, lookup) = built(&mut repo, &m);
    let mut v = view(&index, &lookup, &mut repo);
    let mut q = query();
    q.path = Some(String::from("a.txt"));
    assert_eq!(oids(&log(&mut v, &q, None).unwrap()), [m, b1, c2, c1]);
    // b.txt came from one parent unchanged: the merge is not listed for it.
    q.path = Some(String::from("b.txt"));
    assert_eq!(oids(&log(&mut v, &q, None).unwrap()), [b1]);
    // Without a path no merge is listed.
    q.path = None;
    assert_eq!(oids(&log(&mut v, &q, None).unwrap()), [b1, c2, c1]);
    let counted = signals(&mut v, &q).unwrap();
    assert_eq!((counted.commits, counted.with_signal), (3, 0));
}

#[test]
fn log_by_author() {
    let mut s = story();
    let (index, lookup) = built(&mut s.repo, &s.c5);
    let mut v = view(&index, &lookup, &mut s.repo);
    let by = |v: &mut View<'_, MemRepo>, author: AuthorFilter| -> Vec<Oid> {
        let mut q = query();
        q.author = Some(author);
        oids(&log(v, &q, None).unwrap())
    };
    let person = |p: &str| AuthorFilter {
        person: Some(p.to_string()),
        ..AuthorFilter::default()
    };
    // After the mailmap at the head, by name, email or both, whatever the case.
    assert_eq!(by(&mut v, person("bob builder")), [s.b2, s.b1]);
    assert_eq!(by(&mut v, person("BOB@new.test")), [s.b2, s.b1]);
    assert_eq!(
        by(&mut v, person(" Bob Builder <bob@new.test> ")),
        [s.b2, s.b1]
    );
    assert!(by(&mut v, person("bob@old.test")).is_empty());
    assert_eq!(by(&mut v, person("Ada")), [s.c5, s.c4, s.c2, s.c1]);
    let kind = |k: AuthorKind| AuthorFilter {
        kind: Some(k),
        ..AuthorFilter::default()
    };
    assert_eq!(by(&mut v, kind(AuthorKind::Ai)), [s.c2]);
    assert_eq!(
        by(&mut v, kind(AuthorKind::Unknown)),
        [s.c5, s.c4, s.b2, s.b1, s.c1]
    );
    assert!(by(&mut v, kind(AuthorKind::Human)).is_empty());
    let agent = AuthorFilter {
        agent: Some(String::from("claude")),
        ..AuthorFilter::default()
    };
    assert_eq!(by(&mut v, agent), [s.c2]);
    let agent = AuthorFilter {
        agent: Some(String::from("codex")),
        ..AuthorFilter::default()
    };
    assert!(by(&mut v, agent).is_empty());
    let mut q = query();
    q.author = Some(AuthorFilter {
        id: Some(String::from("x")),
        ..AuthorFilter::default()
    });
    match log(&mut v, &q, None).unwrap_err() {
        Error::Invalid { field, .. } => assert_eq!(field, "author.id"),
        other => panic!("{other:?}"),
    }
    q.author = Some(AuthorFilter {
        principal: Some(String::from("x")),
        ..AuthorFilter::default()
    });
    assert_eq!(signals(&mut v, &q).unwrap_err().code(), "invalid_argument");
    q.author = Some(kind(AuthorKind::Ai));
    let counted = signals(&mut v, &q).unwrap();
    assert_eq!((counted.commits, counted.with_signal), (6, 1));
}

#[test]
fn a_detailed_commit() {
    let mut s = story();
    let (index, lookup) = built(&mut s.repo, &s.c5);
    let mut v = view(&index, &lookup, &mut s.repo);
    let found = commit(&mut v, &s.c2, true).unwrap();
    assert_eq!(found.subject, "Add rounding");
    assert_eq!(found.time, 1_700_000_060);
    assert_eq!(
        found.author,
        Some((String::from("Ada"), String::from("ada@example.test")))
    );
    assert_eq!(found.parents.as_deref(), Some([s.c1].as_slice()));
    assert_eq!(
        found.body.as_deref(),
        Some("Co-authored-by: Claude <noreply@anthropic.com>")
    );
    let files = found.files.unwrap();
    assert_eq!(files.len(), 1);
    assert_eq!(
        (
            files[0].path.as_str(),
            files[0].status,
            files[0].added,
            files[0].deleted
        ),
        ("src/lib.rs", ChangeStatus::Modified, Some(5), Some(1))
    );
    let symbols: Vec<(String, Touch)> = found
        .symbols
        .unwrap()
        .into_iter()
        .map(|t| (t.symbol, t.touch))
        .collect();
    assert_eq!(
        symbols,
        [
            (String::from("price"), Touch::Modified),
            (String::from("round"), Touch::Added)
        ]
    );
    let contrib = found.contrib.unwrap();
    assert_eq!(contrib.len(), 1);
    assert_eq!(
        (contrib[0].kind, contrib[0].signal, contrib[0].tier),
        (AuthorKind::Ai, "co-authored-by", 3)
    );
    let brief = commit(&mut v, &s.c2, false).unwrap();
    assert!(brief.author.is_none() && brief.files.is_none() && brief.body.is_none());

    // A commit the index has no row for is read from git, without symbols or contrib.
    v.source.checkout(&s.c1);
    v.source.write("side.rs", b"fn side() {}\n");
    let side = v.source.commit_work("A side branch\n\nNot indexed.");
    let found = commit(&mut v, &side, true).unwrap();
    assert_eq!(found.body.as_deref(), Some("Not indexed."));
    assert_eq!(found.files.as_ref().unwrap().len(), 1);
    assert!(found.symbols.is_none() && found.contrib.is_none());
    let missing = v.source.add_blob(b"nothing");
    assert_eq!(
        commit(&mut v, &missing, false).unwrap_err().code(),
        "not_found"
    );
    // ... and it is not a bound of a walk.
    let mut q = query();
    q.until = Some(side);
    assert_eq!(log(&mut v, &q, None).unwrap_err().code(), "not_indexed");
    q.until = Some(missing);
    assert_eq!(log(&mut v, &q, None).unwrap_err().code(), "not_found");
    q.until = None;
    q.since = Some(missing);
    assert_eq!(log(&mut v, &q, None).unwrap_err().code(), "not_found");
    // A lower bound the index has no row for hides what it reaches all the same.
    q.since = Some(side);
    assert_eq!(
        oids(&log(&mut v, &q, None).unwrap()),
        [s.c5, s.c4, s.b2, s.c2, s.b1]
    );
    q.first_parent = true;
    assert_eq!(
        oids(&log(&mut v, &q, None).unwrap()),
        [s.c5, s.c4, s.c3, s.c2]
    );
}

#[test]
fn when_arguments_resolve_against_the_chain() {
    let mut s = story();
    s.repo.set_ref("refs/tags/v1", &s.c2);
    let (index, lookup) = built(&mut s.repo, &s.c5);
    let mut v = view(&index, &lookup, &mut s.repo);
    for name in ["HEAD", "main", "refs/heads/main", " heads/main "] {
        let found = resolve_when(&mut v, name, WhenBound::Upper).unwrap();
        assert_eq!((found.commit, found.as_), (s.c5, ResolvedAs::Ref), "{name}");
    }
    let found = resolve_when(&mut v, "v1", WhenBound::Upper).unwrap();
    assert_eq!(
        (found.commit, found.as_, found.commit_time),
        (s.c2, ResolvedAs::Ref, 1_700_000_060)
    );
    let hex = s.b1.to_hex();
    let found = resolve_when(&mut v, &hex[..10], WhenBound::Lower).unwrap();
    assert_eq!((found.commit, found.as_), (s.b1, ResolvedAs::Commit));
    let found = resolve_when(&mut v, &hex.to_uppercase(), WhenBound::Lower).unwrap();
    assert_eq!(found.as_, ResolvedAs::Commit);
    // A date: the commit of the chain nearest the head that qualifies.
    let found = resolve_when(&mut v, "2023-11-14", WhenBound::Upper).unwrap();
    assert_eq!((found.commit, found.as_), (s.c3, ResolvedAs::Date));
    let found = resolve_when(&mut v, "2023-11-14T22:14:20Z", WhenBound::Upper).unwrap();
    assert_eq!(found.commit, s.c2);
    let found = resolve_when(&mut v, "2023-11-14T22:14:20Z", WhenBound::Lower).unwrap();
    assert_eq!(found.commit, s.c1, "since a time: the commit before it");
    assert_eq!(
        resolve_when(&mut v, "2023-11-14", WhenBound::Lower)
            .unwrap_err()
            .code(),
        "not_found"
    );
    assert_eq!(
        resolve_when(&mut v, "2020-01-01", WhenBound::Upper)
            .unwrap_err()
            .code(),
        "not_found"
    );
    let err = resolve_when(&mut v, "nonsense", WhenBound::Upper).unwrap_err();
    assert_eq!(
        err.message(),
        format!("\"nonsense\" is not a date, a commit or a ref of {REPO}")
    );
    // A commit the index does not hold.
    v.source.checkout(&s.c1);
    let side = v.source.commit_work("side");
    assert_eq!(
        resolve_when(&mut v, &side.to_hex(), WhenBound::Upper)
            .unwrap_err()
            .code(),
        "not_indexed"
    );
}

#[test]
fn activity_by_every_grouping() {
    let mut s = story();
    let (index, lookup) = built(&mut s.repo, &s.c5);
    let mut v = view(&index, &lookup, &mut s.repo);
    let groups =
        |v: &mut View<'_, MemRepo>, q: &HistoryQuery| -> Vec<(String, u64, u64, u64, u64)> {
            activity(v, q)
                .unwrap()
                .0
                .into_iter()
                .map(|g| (g.key, g.commits, g.added, g.deleted, g.authors))
                .collect()
        };
    let g = |k: &str, c: u64, a: u64, d: u64, n: u64| (k.to_string(), c, a, d, n);
    let mut q = query();
    q.group_by = Some(String::from("author"));
    assert_eq!(
        groups(&mut v, &q),
        [
            g("Ada <ada@example.test>", 4, 13, 2, 1),
            g("Bob Builder <bob@new.test>", 2, 6, 0, 1)
        ]
    );
    q.first_parent = true;
    assert_eq!(
        groups(&mut v, &q),
        [g("Ada <ada@example.test>", 5, 19, 2, 1)]
    );
    q.first_parent = false;
    q.group_by = Some(String::from("repo"));
    assert_eq!(groups(&mut v, &q), [g(REPO, 6, 19, 2, 2)]);
    q.group_by = Some(String::from("month"));
    assert_eq!(
        groups(&mut v, &q),
        [g("2023-11", 4, 15, 1, 2), g("2023-12", 2, 4, 1, 1)]
    );
    q.group_by = Some(String::from("kind"));
    let (found, counted) = activity(&mut v, &q).unwrap();
    assert_eq!(found.len(), 2);
    assert_eq!((found[0].key.as_str(), found[0].commits), ("unknown", 5));
    assert_eq!((found[1].key.as_str(), found[1].commits), ("ai", 1));
    let counted = counted.unwrap();
    assert_eq!((counted.commits, counted.with_signal), (6, 1));
    q.group_by = Some(String::from("path"));
    q.path = Some(String::from("src"));
    assert_eq!(
        groups(&mut v, &q),
        [g("src/lib.rs", 3, 8, 1, 1), g("src/net.rs", 2, 6, 0, 1)]
    );
    q.limit = 1;
    assert_eq!(groups(&mut v, &q), [g("src/lib.rs", 3, 8, 1, 1)]);
    q.group_by = Some(String::from("week"));
    assert_eq!(activity(&mut v, &q).unwrap_err().code(), "invalid_argument");
    q.group_by = None;
    assert_eq!(activity(&mut v, &q).unwrap_err().code(), "invalid_argument");
    // Signals are reported when the author filter is used.
    let mut q = query();
    q.group_by = Some(String::from("repo"));
    assert!(activity(&mut v, &q).unwrap().1.is_none());
    q.author = Some(AuthorFilter {
        kind: Some(AuthorKind::Ai),
        ..AuthorFilter::default()
    });
    let (found, counted) = activity(&mut v, &q).unwrap();
    assert_eq!((found[0].commits, counted.unwrap().commits), (1, 6));
}

#[test]
fn churn_owners_and_author_keys() {
    let mut s = story();
    let (index, lookup) = built(&mut s.repo, &s.c5);
    let mut v = view(&index, &lookup, &mut s.repo);
    let all = churn(&mut v, None).unwrap();
    assert_eq!((all.days, all.commits, all.authors), (90, 5, 1));
    let net = churn(&mut v, Some("src/net.rs")).unwrap();
    assert_eq!((net.commits, net.authors), (1, 1));
    let rules = owners(&mut v).unwrap();
    assert_eq!(rules.len(), 2);
    assert_eq!(
        crate::owners::owners_of(&rules, "src/net.rs"),
        ["@bob", "@ada"]
    );
    assert_eq!(crate::owners::owners_of(&rules, "src/lib.rs"), ["@ada"]);
    assert!(crate::owners::owners_of(&rules, "README.md").is_empty());
    assert_eq!(
        author_keys(&mut v, &[s.b1, s.c1]).unwrap(),
        ["Bob Builder <bob@new.test>", "Ada <ada@example.test>"]
    );
    // An old window: only the head's own 90 days count.
    let mut repo = MemRepo::new();
    repo.write("a", b"1\n");
    repo.commit_work("old");
    repo.time += 91 * 86_400;
    repo.write("a", b"2\n");
    let head = repo.commit_work("new");
    let (index, lookup) = built(&mut repo, &head);
    let mut v = view(&index, &lookup, &mut repo);
    assert_eq!(churn(&mut v, None).unwrap().commits, 1);
}

#[test]
fn blame_names_the_commit_of_every_line() {
    let mut s = story();
    let (index, lookup) = built(&mut s.repo, &s.c5);
    let mut v = view(&index, &lookup, &mut s.repo);
    let mut q = query();
    q.path = Some(String::from("src/lib.rs"));
    let spans: Vec<([u32; 2], Oid, bool)> = blame(&mut v, &q)
        .unwrap()
        .into_iter()
        .map(|b| (b.lines, b.commit.oid, b.cut))
        .collect();
    assert_eq!(
        spans,
        // The closing brace of `price` is matched with the last line, as git does.
        [
            ([1, 1], s.c1, false),
            ([2, 6], s.c2, false),
            ([7, 7], s.c1, false)
        ]
    );
    q.lines = Some([6, 7]);
    let spans: Vec<([u32; 2], Oid)> = blame(&mut v, &q)
        .unwrap()
        .into_iter()
        .map(|b| (b.lines, b.commit.oid))
        .collect();
    assert_eq!(spans, [([6, 6], s.c2), ([7, 7], s.c1)]);
    q.limit = 1;
    assert_eq!(blame(&mut v, &q).unwrap().len(), 1);
    q.limit = 100;
    // Through the merge to the branch commits.
    q.lines = None;
    q.path = Some(String::from("src/net.rs"));
    let spans: Vec<([u32; 2], Oid)> = blame(&mut v, &q)
        .unwrap()
        .into_iter()
        .map(|b| (b.lines, b.commit.oid))
        .collect();
    assert_eq!(spans, [([1, 1], s.b1), ([2, 5], s.b2), ([6, 6], s.b1)]);
    // As of an older commit.
    q.until = Some(s.b1);
    let spans: Vec<([u32; 2], Oid)> = blame(&mut v, &q)
        .unwrap()
        .into_iter()
        .map(|b| (b.lines, b.commit.oid))
        .collect();
    assert_eq!(spans, [([1, 2], s.b1)]);
    q.until = Some(s.c2);
    let err = blame(&mut v, &q).unwrap_err();
    assert_eq!(
        (err.code(), err.message()),
        (
            "not_found",
            format!("no file src/net.rs at commit {}", s.c2).as_str()
        )
    );
    q.until = None;
    q.lines = Some([0, 3]);
    assert_eq!(
        blame(&mut v, &q).unwrap_err().message(),
        "[0, 3] is not a span: lines count from 1 and first must not be after last"
    );
    q.lines = Some([7, 9]);
    assert_eq!(
        blame(&mut v, &q).unwrap_err().message(),
        "line 7 is past the end of src/net.rs, which has 6 lines"
    );
    q.lines = Some([6, 900]);
    assert_eq!(blame(&mut v, &q).unwrap().len(), 1);
    q.path = None;
    assert_eq!(blame(&mut v, &q).unwrap_err().code(), "invalid_argument");
}

#[test]
fn pickaxe_finds_added_and_removed_lines() {
    let mut s = story();
    let (index, lookup) = built(&mut s.repo, &s.c5);
    let mut v = view(&index, &lookup, &mut s.repo);
    let mut q = query();
    let found = |v: &mut View<'_, MemRepo>, q: &HistoryQuery, needles: &[&str]| -> Vec<Oid> {
        let scan = pickaxe(v, q, &Needles::new(needles, false), ScanFrom::Start).unwrap();
        assert!(!scan.truncated && scan.resume.is_none());
        oids(&scan.items)
    };
    assert_eq!(found(&mut v, &q, &["retry"]), [s.b2]);
    q.first_parent = true;
    assert_eq!(found(&mut v, &q, &["retry"]), [s.c3]);
    // `    1` was added by c1 and removed by c2.
    assert_eq!(found(&mut v, &q, &["    1"]), [s.c2, s.c1]);
    // Every word on some changed line of the commit.
    assert_eq!(found(&mut v, &q, &["round", "    2"]), [s.c2]);
    assert!(found(&mut v, &q, &["round", "Shop"]).is_empty());
    assert_eq!(found(&mut v, &q, &["Shop"]), [s.c4, s.c1]);
    q.path = Some(String::from("src"));
    assert!(found(&mut v, &q, &["Shop"]).is_empty());
    q.path = None;
    q.limit = 1;
    assert_eq!(found(&mut v, &q, &["Shop"]), [s.c4]);
    let scan = pickaxe(
        &mut v,
        &q,
        &Needles::new(&["Shop"], false),
        ScanFrom::After(s.c4),
    )
    .unwrap();
    assert_eq!(oids(&scan.items), [s.c1]);
    let scan = pickaxe(
        &mut v,
        &q,
        &Needles::new(&["Shop"], false),
        ScanFrom::At(s.c4),
    )
    .unwrap();
    assert_eq!(oids(&scan.items), [s.c4]);
    let scan = pickaxe(&mut v, &q, &Needles::new(&["shop"], true), ScanFrom::Start).unwrap();
    assert_eq!(oids(&scan.items), [s.c4]);
    q.limit = 0;
    assert!(found(&mut v, &q, &["Shop"]).is_empty());
}

// ---------------------------------------------------------------------------
// The walk against a plain definition of it
// ---------------------------------------------------------------------------

/// `log` as the contract words it, computed from the repository alone.
fn plain_log(repo: &mut MemRepo, head: &Oid, q: &HistoryQuery) -> Vec<Oid> {
    let until = q.until.unwrap_or(*head);
    let hidden = match &q.since {
        Some(since) => crate::source::ancestors(repo, since).unwrap(),
        None => HashSet::new(),
    };
    let spec = q.path.as_deref().map(crate::glob::PathGlob::new);
    let touches = |repo: &mut MemRepo, old: Option<&Oid>, new: &Oid| -> bool {
        let changes = repo.diff_commits(old, new).unwrap();
        match &spec {
            Some(spec) => changes.iter().any(|c| spec.matches(&c.path)),
            None => true,
        }
    };
    let mut out = Vec::new();
    if q.first_parent {
        let (chain, _) = crate::source::first_parent_chain(repo, &until, None).unwrap();
        for oid in chain {
            if hidden.contains(&oid) {
                break;
            }
            let info = repo.commit(&oid).unwrap();
            let changed = repo.diff_commits(info.parents.first(), &oid).unwrap();
            let keep = match &spec {
                Some(spec) => changed.iter().any(|c| spec.matches(&c.path)),
                None => true,
            };
            if keep {
                out.push(oid);
            }
        }
        return out;
    }
    let mut reach: Vec<(i64, Oid)> = Vec::new();
    for oid in crate::source::ancestors(repo, &until).unwrap() {
        if !hidden.contains(&oid) {
            reach.push((repo.commit(&oid).unwrap().committer.time, oid));
        }
    }
    reach.sort_by(|a, b| b.0.cmp(&a.0).then(a.1.cmp(&b.1)));
    for (_, oid) in reach {
        let info = repo.commit(&oid).unwrap();
        let keep = if info.parents.len() > 1 {
            spec.is_some() && info.parents.iter().all(|p| touches(repo, Some(p), &oid))
        } else {
            spec.is_none() || touches(repo, info.parents.first(), &oid)
        };
        if keep {
            out.push(oid);
        }
    }
    out
}

#[test]
fn log_agrees_with_its_definition_on_random_histories() {
    let mut calls = 0;
    for seed in 1..=25u64 {
        let (mut repo, made) = random_history(seed, 30);
        let head = *made.last().unwrap();
        let (index, lookup) = built(&mut repo, &head);
        let reach = crate::source::ancestors(&mut repo, &head).unwrap();
        let mut indexed: Vec<Oid> = made
            .iter()
            .copied()
            .filter(|oid| reach.contains(oid))
            .collect();
        indexed.sort();
        let mut rng = Rng(seed + 1000);
        for _ in 0..40 {
            let mut q = query();
            q.first_parent = rng.below(2) == 0;
            q.path = match rng.below(5) {
                0 => Some(String::from("src")),
                1 => Some(String::from(PATHS[rng.below(PATHS.len())])),
                2 => Some(String::from("**/*.rs")),
                _ => None,
            };
            if rng.below(3) == 0 {
                q.until = Some(indexed[rng.below(indexed.len())]);
            }
            if rng.below(3) == 0 {
                q.since = Some(indexed[rng.below(indexed.len())]);
            }
            let expected = plain_log(&mut repo, &head, &q);
            let mut v = view(&index, &lookup, &mut repo);
            let all = oids(&log(&mut v, &q, None).unwrap());
            assert_eq!(all, expected, "seed {seed} {q:?}");
            // Pages of three give the same list.
            q.limit = 3;
            let mut paged = Vec::new();
            let mut after: Option<Oid> = None;
            loop {
                let page = oids(&log(&mut v, &q, after.as_ref()).unwrap());
                if page.is_empty() {
                    break;
                }
                after = page.last().copied();
                paged.extend(page);
            }
            assert_eq!(paged, expected, "seed {seed} paged {q:?}");
            calls += 1;
        }
    }
    assert_eq!(calls, 1000);
}
