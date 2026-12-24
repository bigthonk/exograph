//! Tests against repositories that the system `git` builds at test time, with git
//! itself as the second opinion, and one over the repository this crate lives in.
//!
//! **cargo only.** These start processes (`std::process::Command`) and write a
//! temporary directory, which Rattle cannot do. They are an integration test, outside
//! `src/`, so Rattle never reads them (its rules take only `src/**`); `src/tests_mem.rs`
//! covers the same code over histories held in memory. Every test returns quietly when
//! there is no `git` to run.

use std::collections::{HashMap, HashSet};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicU32, Ordering};

use exo_git::{Oid, Repo};

use exo_history::blame::blame;
use exo_history::codec::{decode, encode};
use exo_history::delta::SyntaxExtractor;
use exo_history::gitsource::RepoSource;
use exo_history::ingest::{build, extend};
use exo_history::lookup::Lookup;
use exo_history::model::{DEFAULT_MAX_TEXT_BYTES, Index};
use exo_history::pickaxe::{Needles, ScanFrom, pickaxe};
use exo_history::query::{
    AuthorFilter, HistoryQuery, View, WhenBound, activity, author_keys, log, owners, resolve_when,
};

static NEXT: AtomicU32 = AtomicU32::new(0);

struct TempDir(PathBuf);

impl TempDir {
    fn new(tag: &str) -> TempDir {
        let n = NEXT.fetch_add(1, Ordering::SeqCst);
        let dir =
            std::env::temp_dir().join(format!("exo_history-it-{}-{tag}-{n}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        TempDir(dir)
    }
}

impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

fn have_git() -> bool {
    Command::new("git")
        .arg("--version")
        .output()
        .map(|o| o.status.success())
        .unwrap_or(false)
}

/// A working tree that git builds, with a clock and a current author.
struct Work {
    dir: TempDir,
    clock: i64,
    name: String,
    email: String,
}

impl Work {
    fn init(tag: &str) -> Work {
        let w = Work {
            dir: TempDir::new(tag),
            clock: 1_750_000_000,
            name: String::from("Ada Lovelace"),
            email: String::from("ada@example.test"),
        };
        w.git(&["init", "--quiet", "--initial-branch=main"]);
        w
    }

    fn path(&self) -> &Path {
        &self.dir.0
    }

    fn git(&self, args: &[&str]) -> String {
        git_at(
            self.path(),
            args,
            Some((&self.name, &self.email, self.clock)),
        )
    }

    fn who(&mut self, name: &str, email: &str) {
        self.name = String::from(name);
        self.email = String::from(email);
    }

    fn write(&self, path: &str, content: &str) {
        let full = self.path().join(path);
        std::fs::create_dir_all(full.parent().unwrap()).unwrap();
        std::fs::write(full, content).unwrap();
    }

    fn commit(&mut self, message: &str) -> Oid {
        self.clock += 600;
        self.git(&["add", "-A"]);
        self.git(&["commit", "--quiet", "--allow-empty", "-m", message]);
        self.head()
    }

    fn head(&self) -> Oid {
        Oid::from_hex(self.git(&["rev-parse", "HEAD"]).trim()).unwrap()
    }
}

fn git_at(dir: &Path, args: &[&str], who: Option<(&str, &str, i64)>) -> String {
    let mut cmd = Command::new("git");
    cmd.current_dir(dir)
        .env("GIT_CONFIG_GLOBAL", "/dev/null")
        .env("GIT_CONFIG_SYSTEM", "/dev/null")
        .env("GIT_CONFIG_NOSYSTEM", "1")
        .env("GIT_OPTIONAL_LOCKS", "0")
        .env("GIT_TERMINAL_PROMPT", "0");
    if let Some((name, email, clock)) = who {
        cmd.env("GIT_AUTHOR_NAME", name)
            .env("GIT_AUTHOR_EMAIL", email)
            .env("GIT_COMMITTER_NAME", name)
            .env("GIT_COMMITTER_EMAIL", email)
            .env("GIT_AUTHOR_DATE", format!("{clock} +0100"))
            .env("GIT_COMMITTER_DATE", format!("{clock} -0700"));
    }
    let out = cmd.args(args).output().expect("git runs");
    assert!(
        out.status.success(),
        "git {args:?}: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8_lossy(&out.stdout).into_owned()
}

const RUST_1: &str = "pub struct Price {\n    pub cents: u64,\n}\n\nimpl Price {\n    pub fn round(&self) -> u64 {\n        self.cents / 100\n    }\n}\n\npub fn total(items: &[Price]) -> u64 {\n    items.len() as u64\n}\n";
const RUST_2: &str = "pub struct Price {\n    pub cents: u64,\n}\n\nimpl Price {\n    pub fn round(&self) -> u64 {\n        (self.cents + 50) / 100\n    }\n}\n\npub fn total(items: &[Price]) -> u64 {\n    items.len() as u64\n}\n\npub fn average(items: &[Price]) -> u64 {\n    total(items) / 2\n}\n";
const NET_1: &str = "pub fn fetch(url: &str) -> String {\n    String::from(url)\n}\n";
const NET_2: &str = "pub fn fetch(url: &str) -> String {\n    retry(url)\n}\n\nfn retry(url: &str) -> String {\n    String::from(url)\n}\n";
const NOTE: &str = "src/price.rs\n  s_aaaaaaaaaaaaaa::t_1 1-3,7\n---\n{\"schema_version\":\"authorship/3.0.0\",\"sessions\":{\"s_aaaaaaaaaaaaaa\":{\"agent_id\":{\"tool\":\"claude\",\"id\":\"1\",\"model\":\"claude-opus-5\"}}}}";

struct Shop {
    work: Work,
    c2: Oid,
    b1: Oid,
    merge: Oid,
}

/// ```text
///   c1 -- c2 -- c3 ---- m1 -- c4 -- m2 (both sides edit README) -- c5 -- c6
///     \                /        \   /
///      b1 ---------- b2          d1
/// ```
fn shop() -> Shop {
    let mut w = Work::init("shop");
    w.write("src/price.rs", RUST_1);
    w.write("README.md", "# Shop\n\nA shop.\n");
    w.write("notes.txt", "one\ntwo\nthree\n");
    w.commit("Initial import\n\nThe first files of the shop.");
    w.git(&["tag", "v0.1"]);
    w.write("src/price.rs", RUST_2);
    let c2 =
        w.commit("Round half up; add average\n\nCo-authored-by: Claude <noreply@anthropic.com>");
    w.git(&["checkout", "--quiet", "-b", "net", "HEAD~1"]);
    w.who("Bob", "bob@old.test");
    w.write("src/net.rs", NET_1);
    let b1 = w.commit("Add the fetcher");
    w.write("src/net.rs", NET_2);
    w.write("notes.txt", "one\ntwo\nthree\nfour\n");
    w.commit("Retry fetches\n\nAssisted-by: Cursor");
    w.git(&["checkout", "--quiet", "main"]);
    w.who("Ada Lovelace", "ada@example.test");
    w.write(
        "lib.py",
        "LIMIT = 10\n\n\ndef checkout(cart):\n    return len(cart)\n",
    );
    w.commit("A python file");
    w.clock += 600;
    w.git(&[
        "merge",
        "--quiet",
        "--no-ff",
        "net",
        "-m",
        "Merge branch 'net'",
    ]);
    let merge = w.head();
    w.write("README.md", "# Shop\n\nA shop, by Ada.\n");
    w.commit("Ada's readme");
    w.git(&["checkout", "--quiet", "-b", "docs", "HEAD~1"]);
    w.who("Carol", "carol@example.test");
    w.write("README.md", "# Shop\n\nA shop, by Carol.\n");
    w.commit("Carol's readme");
    w.git(&["checkout", "--quiet", "main"]);
    w.who("Ada Lovelace", "ada@example.test");
    // The merge conflicts; its result is neither side's file.
    w.clock += 600;
    let _ = Command::new("git")
        .current_dir(w.path())
        .env("GIT_CONFIG_GLOBAL", "/dev/null")
        .env("GIT_CONFIG_SYSTEM", "/dev/null")
        .args(["merge", "--quiet", "--no-ff", "--no-commit", "docs"])
        .output();
    w.write("README.md", "# Shop\n\nA shop, by both.\n");
    w.git(&["add", "-A"]);
    w.git(&["commit", "--quiet", "-m", "Merge branch 'docs'"]);
    w.write(".mailmap", "Bob Builder <bob@new.test> <bob@old.test>\n");
    w.write(".github/CODEOWNERS", "*.rs @ada\n/src/net.rs @bob @ada\n");
    w.write("logo.bin", "\u{0}\u{1}binary");
    w.git(&["rm", "--quiet", "notes.txt"]);
    w.commit("Mailmap, owners, a logo; drop the notes");
    w.write(
        "src/net.rs",
        &NET_2.replace("String::from(url)", "String::from(url).to_uppercase()"),
    );
    w.commit("Shout");
    w.clock += 600;
    w.git(&["notes", "--ref=ai", "add", "-m", NOTE, &c2.to_hex()]);
    Shop {
        work: w,
        c2,
        b1,
        merge,
    }
}

fn built(repo: &mut Repo, head: &Oid) -> (Index, Lookup) {
    let mut source = RepoSource::new(repo);
    let (index, _) = build(
        &mut source,
        &mut SyntaxExtractor,
        head,
        DEFAULT_MAX_TEXT_BYTES,
    )
    .unwrap();
    let lookup = Lookup::new(&index);
    (index, lookup)
}

fn hexes(text: &str) -> Vec<Oid> {
    text.lines()
        .filter(|l| !l.trim().is_empty())
        .map(|l| Oid::from_hex(l.trim()).unwrap())
        .collect()
}

type Change = (String, String, Option<(u64, u64)>);

/// `git diff --numstat` and `--name-status` of a commit against its first parent.
fn git_changes(dir: &Path, parent: Option<&Oid>, commit: &Oid) -> Vec<Change> {
    const EMPTY_TREE: &str = "4b825dc642cb6eb9a060e54bf8d69288fbee4904";
    let old = parent
        .map(|p| p.to_hex())
        .unwrap_or_else(|| EMPTY_TREE.to_string());
    let new = commit.to_hex();
    let numstat = git_at(
        dir,
        &[
            "diff",
            "--no-renames",
            "--histogram",
            "--numstat",
            &old,
            &new,
        ],
        None,
    );
    let status = git_at(
        dir,
        &["diff", "--no-renames", "--name-status", &old, &new],
        None,
    );
    let mut letters: HashMap<String, String> = HashMap::new();
    for line in status.lines() {
        let (letter, path) = line.split_once('\t').unwrap();
        letters.insert(path.to_string(), letter.to_string());
    }
    let mut out = Vec::new();
    for line in numstat.lines() {
        let parts: Vec<&str> = line.split('\t').collect();
        let lines = match (parts[0].parse::<u64>(), parts[1].parse::<u64>()) {
            (Ok(a), Ok(d)) => Some((a, d)),
            _ => None,
        };
        out.push((parts[2].to_string(), letters[parts[2]].clone(), lines));
    }
    out.sort();
    out
}

#[test]
fn the_index_of_a_repository_git_built_agrees_with_git() {
    if !have_git() {
        return;
    }
    let shop = shop();
    let dir = shop.work.path();
    let mut repo = Repo::open(dir).unwrap();
    let head = shop.work.head();
    let (index, lookup) = built(&mut repo, &head);

    // The chain, and everything the head reaches.
    let mut chain = hexes(&git_at(dir, &["rev-list", "--first-parent", "HEAD"], None));
    chain.reverse();
    let mine: Vec<Oid> = index
        .chain
        .iter()
        .map(|s| index.commits[*s as usize].oid)
        .collect();
    assert_eq!(mine, chain);
    let all: HashSet<Oid> = hexes(&git_at(dir, &["rev-list", "HEAD"], None))
        .into_iter()
        .collect();
    let indexed: HashSet<Oid> = index.commits.iter().map(|c| c.oid).collect();
    assert_eq!(indexed, all);
    assert_eq!(index.commits.len(), 11);

    // Every commit: its header fields and its change against the first parent.
    let mut changes = 0;
    for seq in 0..index.commits.len() as u32 {
        let row = &index.commits[seq as usize];
        let hex = row.oid.to_hex();
        let shown = git_at(
            dir,
            &[
                "show",
                "-s",
                "--format=%P%n%an%n%ae%n%at%n%cn%n%ce%n%ct%n%s",
                &hex,
            ],
            None,
        );
        let fields: Vec<&str> = shown.lines().collect();
        assert_eq!(hexes(&fields[0].replace(' ', "\n")), index.parents_of(seq));
        assert_eq!(fields[1], index.strings.get(row.author_name));
        assert_eq!(fields[2], index.strings.get(row.author_email));
        assert_eq!(fields[3], row.author_time.to_string());
        assert_eq!(fields[4], index.strings.get(row.committer_name));
        assert_eq!(fields[5], index.strings.get(row.committer_email));
        assert_eq!(fields[6], row.commit_time.to_string());
        assert_eq!(
            fields.get(7).copied().unwrap_or(""),
            index.strings.get(row.subject)
        );
        let mine: Vec<Change> = index
            .changes_of(seq)
            .iter()
            .map(|c| {
                (
                    index.strings.get(c.path).to_string(),
                    c.status.letter().to_string(),
                    c.lines,
                )
            })
            .collect();
        assert_eq!(
            mine,
            git_changes(dir, index.parents_of(seq).first(), &row.oid),
            "{hex}"
        );
        changes += mine.len();
    }
    assert_eq!(changes, index.changes.len());

    // Symbols: the second commit changed `round` and added `average`.
    let c2 = index.commit_seq(&shop.c2).unwrap();
    let touched: Vec<(&str, &str, &str)> = index
        .touches_of(c2)
        .iter()
        .map(|t| {
            let key = &index.symkeys[t.key as usize];
            (
                index.strings.get(key.qname),
                index.strings.get(key.kind),
                t.touch.letter(),
            )
        })
        .collect();
    assert!(
        touched.contains(&("Price.round", "method", "M")),
        "{touched:?}"
    );
    assert!(
        touched.contains(&("average", "function", "A")),
        "{touched:?}"
    );
    assert!(!touched.iter().any(|t| t.0 == "total"), "{touched:?}");

    // Trailers and the note.
    let signals: Vec<(u32, u32, &str, u8)> = index
        .contribs
        .iter()
        .map(|c| {
            (
                c.commit,
                c.ord,
                exo_history::contrib::signal_from_code(c.signal).unwrap(),
                c.tier,
            )
        })
        .collect();
    assert_eq!(signals.len(), 2);
    assert_eq!(signals[0], (c2, 0, "co-authored-by", 3));
    assert_eq!(signals[1].2, "assisted-by");
    assert!(index.notes.head.is_some());
    assert_eq!(index.notes.contribs.len(), 1);
    assert_eq!(
        (index.notes.contribs[0].commit, index.notes.contribs[0].ord),
        (c2, 1)
    );
    let attrs: Vec<(u32, u32)> = index
        .notes
        .attrs
        .iter()
        .map(|a| (a.start_line, a.end_line))
        .collect();
    assert_eq!(attrs, [(1, 3), (7, 7)]);

    // The bytes, and growing the index one chain commit at a time.
    let bytes = encode(&index).unwrap();
    assert_eq!(decode(&bytes).unwrap(), index);
    let mut source = RepoSource::new(&mut repo);
    let mut grown: Option<Index> = None;
    for oid in &chain {
        let next = match grown.take() {
            Some(old) => {
                extend(old, &mut source, &mut SyntaxExtractor, oid)
                    .unwrap()
                    .0
            }
            None => {
                build(
                    &mut source,
                    &mut SyntaxExtractor,
                    oid,
                    DEFAULT_MAX_TEXT_BYTES,
                )
                .unwrap()
                .0
            }
        };
        grown = Some(next);
    }
    assert_eq!(encode(&grown.unwrap()).unwrap(), bytes);
    assert_eq!(lookup.by_time.len(), index.commits.len());
}

#[test]
fn the_queries_agree_with_git() {
    if !have_git() {
        return;
    }
    let shop = shop();
    let dir = shop.work.path();
    let mut repo = Repo::open(dir).unwrap();
    let head = shop.work.head();
    let (index, lookup) = built(&mut repo, &head);
    let mut source = RepoSource::new(&mut repo);
    let mut view = View {
        index: &index,
        lookup: &lookup,
        source: &mut source,
        repo_id: "example.test/shop",
        ref_name: "refs/heads/main",
    };
    let ids = |commits: Vec<exo_history::query::Commit>| -> Vec<Oid> {
        commits.iter().map(|c| c.oid).collect()
    };
    let base = HistoryQuery {
        limit: 200,
        ..HistoryQuery::default()
    };

    for path in [
        "README.md",
        "src/net.rs",
        "src",
        "notes.txt",
        "lib.py",
        "src/price.rs",
        ".mailmap",
    ] {
        // Along the first-parent chain: git compares each commit with its first parent.
        let mut q = base.clone();
        q.path = Some(path.to_string());
        q.first_parent = true;
        let expected = hexes(&git_at(
            dir,
            &["log", "--first-parent", "--format=%H", "--", path],
            None,
        ));
        assert_eq!(
            ids(log(&mut view, &q, None).unwrap()),
            expected,
            "first-parent {path}"
        );
        // Everything reachable: the commits that made the change, and a merge only where
        // the path differs from every parent.
        q.first_parent = false;
        // `--full-history` lists a merge that differs from any parent; the contract keeps
        // it only when it differs from all of them, as git's default walk does.
        let mut expected = Vec::new();
        for oid in hexes(&git_at(
            dir,
            &["log", "--full-history", "--format=%H", "--", path],
            None,
        )) {
            let parents = git_at(dir, &["show", "-s", "--format=%P", &oid.to_hex()], None);
            let parents: Vec<&str> = parents.split_whitespace().collect();
            let mut keep = true;
            if parents.len() > 1 {
                for parent in &parents {
                    let changed = git_at(
                        dir,
                        &["diff", "--name-only", parent, &oid.to_hex(), "--", path],
                        None,
                    );
                    if changed.trim().is_empty() {
                        keep = false;
                    }
                }
            }
            if keep {
                expected.push(oid);
            }
        }
        assert_eq!(
            ids(log(&mut view, &q, None).unwrap()),
            expected,
            "all parents {path}"
        );
    }
    // The merge of `docs` is listed for the readme it rewrote, and no merge otherwise.
    let mut q = base.clone();
    q.path = Some(String::from("README.md"));
    assert_eq!(
        log(&mut view, &q, None)
            .unwrap()
            .iter()
            .filter(|c| c.subject.starts_with("Merge"))
            .count(),
        1
    );
    q.path = None;
    let expected = hexes(&git_at(dir, &["log", "--no-merges", "--format=%H"], None));
    assert_eq!(ids(log(&mut view, &q, None).unwrap()), expected);

    // Ranges.
    let mut q = base.clone();
    q.first_parent = true;
    q.since = Some(
        resolve_when(&mut view, "v0.1", WhenBound::Lower)
            .unwrap()
            .commit,
    );
    q.until = Some(shop.merge);
    let range = format!("v0.1..{}", shop.merge);
    let expected = hexes(&git_at(
        dir,
        &["log", "--first-parent", "--format=%H", &range],
        None,
    ));
    assert_eq!(ids(log(&mut view, &q, None).unwrap()), expected);
    q.first_parent = false;
    q.since = Some(shop.b1);
    let range = format!("{}..{}", shop.b1, shop.merge);
    let expected = hexes(&git_at(
        dir,
        &["log", "--no-merges", "--format=%H", &range],
        None,
    ));
    assert_eq!(ids(log(&mut view, &q, None).unwrap()), expected);

    // Authors after the mailmap, as git prints them.
    let every: Vec<Oid> = index.commits.iter().map(|c| c.oid).collect();
    let keys = author_keys(&mut view, &every).unwrap();
    for (oid, key) in every.iter().zip(&keys) {
        let shown = git_at(
            dir,
            &["show", "-s", "--format=%aN <%aE>", &oid.to_hex()],
            None,
        );
        assert_eq!(shown.trim(), key);
    }
    let mut q = base.clone();
    q.author = Some(AuthorFilter {
        person: Some(String::from("bob builder")),
        ..AuthorFilter::default()
    });
    let expected = hexes(&git_at(
        dir,
        &["log", "--no-merges", "--format=%H", "--author=Bob Builder"],
        None,
    ));
    assert_eq!(ids(log(&mut view, &q, None).unwrap()), expected);
    assert_eq!(expected.len(), 2);

    // Activity by author equals `git shortlog` over the non-merge commits.
    let mut q = base.clone();
    q.group_by = Some(String::from("author"));
    let (groups, _) = activity(&mut view, &q).unwrap();
    let shortlog = git_at(dir, &["shortlog", "-sne", "--no-merges", "HEAD"], None);
    let mut expected: Vec<(u64, String)> = shortlog
        .lines()
        .map(|l| {
            let (count, who) = l.trim().split_once('\t').unwrap();
            (count.parse().unwrap(), who.to_string())
        })
        .collect();
    expected.sort_by(|a, b| b.0.cmp(&a.0).then(a.1.cmp(&b.1)));
    let mine: Vec<(u64, String)> = groups.iter().map(|g| (g.commits, g.key.clone())).collect();
    assert_eq!(mine, expected);

    // Blame, line by line.
    for (path, revision) in [
        ("src/net.rs", "HEAD"),
        ("src/price.rs", "HEAD"),
        ("README.md", "HEAD"),
        ("notes.txt", "HEAD~2"),
        ("README.md", "v0.1"),
    ] {
        let rev = Oid::from_hex(git_at(dir, &["rev-parse", revision], None).trim()).unwrap();
        let mut q = base.clone();
        q.path = Some(path.to_string());
        q.until = Some(rev);
        q.limit = 10_000;
        let mut mine: Vec<Oid> = Vec::new();
        for span in blame(&mut view, &q).unwrap() {
            assert!(!span.cut);
            for _ in span.lines[0]..=span.lines[1] {
                mine.push(span.commit.oid);
            }
        }
        let shown = git_at(
            dir,
            &[
                "blame",
                "-l",
                "-s",
                "--root",
                "--histogram",
                revision,
                "--",
                path,
            ],
            None,
        );
        let expected: Vec<Oid> = shown
            .lines()
            .map(|l| Oid::from_hex(&l[..40]).unwrap())
            .collect();
        assert_eq!(mine, expected, "{path} at {revision}");
    }

    // Pickaxe against `git log -G` on the first-parent chain.
    for needle in [
        "retry",
        "to_uppercase",
        "by Carol",
        "average",
        "four",
        "nowhere",
    ] {
        let mut q = base.clone();
        q.first_parent = true;
        let scan = pickaxe(
            &mut view,
            &q,
            &Needles::new(&[needle], false),
            ScanFrom::Start,
        )
        .unwrap();
        let pattern = format!("-G{needle}");
        let expected = hexes(&git_at(
            dir,
            &["log", "--first-parent", "-m", "--format=%H", &pattern],
            None,
        ));
        assert_eq!(ids(scan.items), expected, "{needle}");
    }

    // Owners: the last matching rule wins.
    let rules = owners(&mut view).unwrap();
    assert_eq!(
        exo_history::owners::owners_of(&rules, "src/net.rs"),
        ["@bob", "@ada"]
    );
    assert_eq!(
        exo_history::owners::owners_of(&rules, "src/price.rs"),
        ["@ada"]
    );
    assert!(exo_history::owners::owners_of(&rules, "lib.py").is_empty());
}

/// The repository this crate lives in, read only: its head is indexed, the bytes read
/// back, and the chain, the changed paths and a path's log agree with git.
#[test]
fn the_repository_this_crate_lives_in() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../..");
    if !root.join(".git").is_dir() || !have_git() {
        // A scratch copy of the crate, outside its repository, or no git to ask.
        return;
    }
    let mut repo = match Repo::open(&root) {
        Ok(repo) => repo,
        Err(_) => return,
    };
    let head = match Oid::from_hex(git_at(&root, &["rev-parse", "HEAD"], None).trim()) {
        Some(head) => head,
        None => return,
    };
    let (index, lookup) = built(&mut repo, &head);
    let mut chain = hexes(&git_at(
        &root,
        &["rev-list", "--first-parent", "HEAD"],
        None,
    ));
    chain.reverse();
    let mine: Vec<Oid> = index
        .chain
        .iter()
        .map(|s| index.commits[*s as usize].oid)
        .collect();
    assert_eq!(mine, chain);
    let all = hexes(&git_at(&root, &["rev-list", "HEAD"], None));
    assert_eq!(index.commits.len(), all.len());
    assert!(index.skipped.is_empty());
    // The paths every commit changed against its first parent.
    for seq in 0..index.commits.len() as u32 {
        let oid = index.commits[seq as usize].oid;
        let mine: Vec<(String, String)> = index
            .changes_of(seq)
            .iter()
            .map(|c| {
                (
                    index.strings.get(c.path).to_string(),
                    c.status.letter().to_string(),
                )
            })
            .collect();
        let expected: Vec<(String, String)> =
            git_changes_names(&root, index.parents_of(seq).first(), &oid);
        assert_eq!(mine, expected, "{oid}");
    }
    let bytes = encode(&index).unwrap();
    let decoded = decode(&bytes).unwrap();
    assert!(decoded == index);
    assert!(encode(&decoded).unwrap() == bytes);
    // Growing it from the commit before the head gives the same bytes.
    let mut source = RepoSource::new(&mut repo);
    if chain.len() > 1 {
        let before = chain[chain.len() - 2];
        let (older, _) = build(
            &mut source,
            &mut SyntaxExtractor,
            &before,
            DEFAULT_MAX_TEXT_BYTES,
        )
        .unwrap();
        let (grown, stats) = extend(older, &mut source, &mut SyntaxExtractor, &head).unwrap();
        assert!(!stats.rewritten);
        assert!(encode(&grown).unwrap() == bytes);
    }
    let mut view = View {
        index: &index,
        lookup: &lookup,
        source: &mut source,
        repo_id: "this",
        ref_name: "refs/heads/this",
    };
    let mut q = HistoryQuery {
        limit: 100_000,
        first_parent: true,
        ..HistoryQuery::default()
    };
    q.path = Some(String::from("README.md"));
    let expected = hexes(&git_at(
        &root,
        &["log", "--first-parent", "--format=%H", "--", "README.md"],
        None,
    ));
    let found: Vec<Oid> = log(&mut view, &q, None)
        .unwrap()
        .iter()
        .map(|c| c.oid)
        .collect();
    assert_eq!(found, expected);
}

fn git_changes_names(dir: &Path, parent: Option<&Oid>, commit: &Oid) -> Vec<(String, String)> {
    const EMPTY_TREE: &str = "4b825dc642cb6eb9a060e54bf8d69288fbee4904";
    let old = parent
        .map(|p| p.to_hex())
        .unwrap_or_else(|| EMPTY_TREE.to_string());
    let status = git_at(
        dir,
        &[
            "-c",
            "core.quotePath=false",
            "diff",
            "--no-renames",
            "--ignore-submodules=all",
            "--name-status",
            &old,
            &commit.to_hex(),
        ],
        None,
    );
    let mut out = Vec::new();
    for line in status.lines() {
        if let Some((letter, path)) = line.split_once('\t') {
            out.push((path.to_string(), letter.to_string()));
        }
    }
    out.sort();
    out
}
