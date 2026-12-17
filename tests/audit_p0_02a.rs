//! Audit P0, check 0.2 (path containment), run A, on commit 82c8c3f.
//!
//! The question: can a tool argument, a file in a vault, or the state of the file
//! system make the server read or write a file outside the vault the caller named?
//! Every test goes through the tool surface (`exograph::mcp::call_tool`, the function
//! behind `exograph call`, the stdio server and the HTTP endpoint) on a root in a
//! temporary directory.
//!
//! The tests that are not ignored are hostile cases the code handles correctly; they
//! pass and are the evidence for the parts of the check that hold.
//!
//! The tests marked `#[ignore = "audit P0 finding <id>: ..."]` assert the CORRECT
//! behaviour and FAIL on this commit: each is the reproducer of one finding. Two of
//! them (P0-02a-1 and P0-02a-2) race a second thread against the server, so they fail
//! when the race is won inside their attempt budget; the finding records how often
//! that was.
//!
//! Run the passing evidence:
//!     cargo test --locked --test audit_p0_02a
//! Run the reproducers of the findings (they are expected to fail):
//!     cargo test --locked --test audit_p0_02a -- --ignored
//!
//! Unix only: the cases are made of symbolic links and a named pipe.
#![cfg(unix)]

use std::collections::BTreeMap;
use std::os::unix::fs::symlink;
use std::path::PathBuf;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};

use exograph::access::{Caller, Chain};
use exograph::git::testkit::TestRepo;
use exograph::mcp::{Ctx, call_tool};
use exograph::store::testkit::TestRoot;
use exograph::store::{SyncOptions, sync_all, sync_vault};
use exograph::util::note_checksum;
use serde_json::{Value, json};

/// Two people who cannot read each other's vault, one team alex is in, one agent.
const ORG: &str = "schema = 2\norganisation = \"acme\"\n\n[people.alex]\nteams = [\"platform\"]\n\n[people.bob]\n\n[agents.helper]\nowner = \"person:alex\"\n";

/// The word in bob's private note. Alex must never be served it.
const BOB_SECRET: &str = "bobsecretword";
/// The word in a file outside the root. Nobody must ever be served it.
const OUTSIDE_SECRET: &str = "outsidesecretword";

/// A root with four vaults, one note in each, and a directory `outside/` beside the
/// root that holds one Markdown file.
struct World {
    tmp: tempfile::TempDir,
    t: TestRoot,
}

impl World {
    fn new() -> World {
        let tmp = tempfile::tempdir().unwrap();
        let t = TestRoot::with_config(tmp.path().join("root"), ORG);
        let vaults = t.root.vaults_dir();
        for (vault, note, word) in [
            ("org", "handbook.md", "orgword"),
            ("person/alex", "projects/p.md", "alexword"),
            ("person/bob", "diary.md", BOB_SECRET),
            ("team/platform", "run.md", "teamword"),
        ] {
            let file = vaults.join(vault).join(note);
            std::fs::create_dir_all(file.parent().unwrap()).unwrap();
            std::fs::write(file, format!("# {note}\n\n- [fact] {word} #stated\n")).unwrap();
        }
        std::fs::create_dir_all(tmp.path().join("outside")).unwrap();
        std::fs::write(
            tmp.path().join("outside/secret.md"),
            format!("# Outside\n\n- [fact] {OUTSIDE_SECRET} #stated\n"),
        )
        .unwrap();
        World { tmp, t }
    }

    fn outside(&self) -> PathBuf {
        self.tmp.path().join("outside")
    }

    fn vault(&self, id: &str) -> PathBuf {
        self.t.root.vaults_dir().join(id)
    }

    /// A local session of `chain`, as `exograph serve --as` would open it. It does not
    /// take the indexer lease.
    fn session(&self, chain: &str) -> Ctx {
        let chain = Chain::parse(chain).unwrap();
        Ctx::open_as(self.t.root.clone(), Some(Caller::local(chain)), false).unwrap()
    }

    /// Indexes every vault, as the server's indexer does after a change.
    fn index_vaults(&self) {
        let lease = self.t.lease();
        sync_vault(&self.t.root, &lease).unwrap();
    }

    /// Every file and link under the temporary directory, by path, with its content
    /// (or its target, for a link). The write lock `root/.lock` is left out: any write
    /// attempt may create it, and it is empty.
    fn snapshot(&self) -> BTreeMap<String, String> {
        let mut out = BTreeMap::new();
        let mut pending = vec![self.tmp.path().to_path_buf()];
        while let Some(dir) = pending.pop() {
            for entry in std::fs::read_dir(&dir).unwrap() {
                let entry = entry.unwrap();
                let path = entry.path();
                let rel = path
                    .strip_prefix(self.tmp.path())
                    .unwrap()
                    .to_string_lossy()
                    .into_owned();
                let kind = entry.file_type().unwrap();
                if kind.is_dir() {
                    out.insert(format!("{rel}/"), String::new());
                    pending.push(path);
                } else if kind.is_symlink() {
                    let target = std::fs::read_link(&path).unwrap();
                    out.insert(rel, format!("-> {}", target.display()));
                } else if rel != "root/.lock" {
                    let bytes = std::fs::read(&path).unwrap();
                    out.insert(rel, String::from_utf8_lossy(&bytes).into_owned());
                }
            }
        }
        out
    }
}

fn observation(text: &str) -> Value {
    json!({"category": "fact", "text": text, "provenance": "stated", "unsourced": "audit"})
}

/// `note_append` that creates `note`.
fn create(ctx: &mut Ctx, note: &str) -> exograph::error::Result<Value> {
    call_tool(
        ctx,
        "note_append",
        &json!({"note": note, "title": format!("T {note}"), "observations": [observation("hello")]}),
    )
}

/// The error code of a call that must fail.
fn code_of(result: exograph::error::Result<Value>, what: &str) -> &'static str {
    match result {
        Ok(answer) => panic!("{what}: the call succeeded: {answer}"),
        Err(e) => e.code(),
    }
}

/// True when an answer, or the text of an error, holds `word`.
fn mentions(result: &exograph::error::Result<Value>, word: &str) -> bool {
    match result {
        Ok(answer) => answer.to_string().contains(word),
        Err(e) => e.to_string().contains(word) || e.to_json().to_string().contains(word),
    }
}

// ---------------------------------------------------------------------------
// Passing evidence: the write path
// ---------------------------------------------------------------------------

/// `..`, an absolute path, NUL, a backslash, an unclean path, `.git` and `.exograph`
/// in any case, `sources/`, a sibling of the vault whose name starts with the vault's
/// name, and characters a file system may ignore: every one is refused before
/// anything is created, in the vault or outside it.
#[test]
fn hostile_note_paths_are_refused_and_create_nothing() {
    let w = World::new();
    let mut ctx = w.session("person:alex");
    let before = w.snapshot();
    let absolute = w.outside().join("abs.md");
    let absolute = absolute.to_str().unwrap();
    for note in [
        "../x.md",
        "../../x.md",
        "a/../../x.md",
        "projects/../../bob/diary.md",
        // The sibling-prefix case: person/alexander beside person/alex.
        "../alexander/x.md",
        "../alex-2/x.md",
        absolute,
        "/x.md",
        "//x.md",
        "x\0.md",
        "a/b\0/x.md",
        "a\\..\\x.md",
        "..\\x.md",
        "./x.md",
        "a/./x.md",
        "a//x.md",
        ".md",
        "a/.md",
        ".git/x.md",
        ".GIT/x.md",
        ".Git/hooks/x.md",
        "a/.git/x.md",
        "a/b/.GIT/x.md",
        ".exograph/authors/00000000.md",
        ".EXOGRAPH/writes/x.md",
        ".Exograph/x.md",
        "sources/x.md",
        "SOURCES/x.md",
        "Sources/x.md",
        // Characters HFS+ ignores when it compares names, in and before `.git`.
        ".g\u{200c}it/x.md",
        "\u{200c}.git/x.md",
        "\u{200d}.git/x.md",
        "\u{200e}.git/x.md",
        "\u{202a}.git/x.md",
        "\u{206a}.git/x.md",
        "\u{feff}.git/x.md",
        // Dots that are not U+002E.
        "\u{ff0e}git/x.md",
        "\u{2024}git/x.md",
        // `sources` in decomposed and look-alike forms.
        "s\u{0301}ources/x.md",
        "\u{017f}ources/x.md",
        "\u{ff53}ources/x.md",
    ] {
        let code = code_of(create(&mut ctx, note), note);
        assert!(
            matches!(code, "refused" | "invalid_argument"),
            "{note:?}: {code}"
        );
    }
    assert_eq!(w.snapshot(), before, "a refused write changed the disk");
}

/// A note path is refused when it does not end in `.md`, so no tool call names
/// `exograph.toml`, a credential file, a git hook or an index file.
#[test]
fn only_a_markdown_file_can_be_named_for_a_write() {
    let w = World::new();
    let mut ctx = w.session("person:alex");
    let before = w.snapshot();
    for note in [
        "exograph.toml",
        "hooks/pre-commit",
        "a/x.MD",
        "a/x.md ",
        "a/x.md/",
        "a/x.md\n",
        "a/",
    ] {
        let code = code_of(create(&mut ctx, note), note);
        assert!(
            matches!(code, "refused" | "invalid_argument"),
            "{note:?}: {code}"
        );
    }
    assert_eq!(w.snapshot(), before);
}

/// A vault is named by its id. Text that is not exactly `org` or `<kind>/<name>` in
/// lower case is refused by the three tools that take one vault, and a vault the
/// caller may not use answers like one that does not exist.
#[test]
fn a_vault_argument_is_an_id_and_never_a_path() {
    let w = World::new();
    let mut ctx = w.session("person:alex");
    let before = w.snapshot();
    for vault in [
        "person/../org",
        "team/..",
        "person/alex/../bob",
        "person/alex/",
        "person//alex",
        "person/.",
        "person/..",
        "/etc",
        "..",
        ".",
        "",
        "org/",
        "org/x",
        "person/Alex",
        "PERSON/alex",
        "person/-x",
        "person/a b",
        "person/alex\0",
        "person/b\u{043e}b",
    ] {
        let write = call_tool(
            &mut ctx,
            "note_append",
            &json!({"vault": vault, "note": "v.md", "title": "V", "observations": [observation("x")]}),
        );
        assert_eq!(
            code_of(write, vault),
            "invalid_argument",
            "write to {vault:?}"
        );
        for tool in ["read", "links"] {
            let read = call_tool(&mut ctx, tool, &json!({"vault": vault, "note": "diary.md"}));
            assert!(!mentions(&read, BOB_SECRET), "{tool} {vault:?}");
            assert_eq!(
                code_of(read, vault),
                "invalid_argument",
                "{tool} in {vault:?}"
            );
        }
    }
    // A real vault outside the caller's reach: refused for a write, not found for a
    // read, and nothing of it served.
    let write = call_tool(
        &mut ctx,
        "note_append",
        &json!({"vault": "person/bob", "note": "v.md", "title": "V", "observations": [observation("x")]}),
    );
    assert_eq!(code_of(write, "person/bob"), "refused");
    let read = call_tool(
        &mut ctx,
        "read",
        &json!({"vault": "person/bob", "note": "diary.md"}),
    );
    assert!(!mentions(&read, BOB_SECRET));
    assert_eq!(code_of(read, "person/bob"), "not_found");
    assert_eq!(w.snapshot(), before);

    // `search` takes vault patterns. None of them widens the search.
    w.index_vaults();
    for pattern in ["*", "person/*", "../*", "person/bob", "*/bob", "person/b*"] {
        let found = call_tool(
            &mut ctx,
            "search",
            &json!({"query": BOB_SECRET, "vault": [pattern]}),
        );
        assert!(!mentions(&found, BOB_SECRET), "search in {pattern:?}");
    }
}

/// A symbolic link in the vault is never written through: a directory link that leads
/// out of the root, one that leads into another vault, a file link, a dangling link
/// where a new note would go, a link below a real directory, and the same link named
/// in another case.
#[test]
fn a_write_never_follows_a_link() {
    let w = World::new();
    let alex = w.vault("person/alex");
    symlink(w.outside(), alex.join("outdir")).unwrap();
    symlink("../bob", alex.join("bobdir")).unwrap();
    symlink(w.outside().join("secret.md"), alex.join("leak.md")).unwrap();
    symlink(w.outside().join("new.md"), alex.join("dangling.md")).unwrap();
    symlink("../bob/diary.md", alex.join("bobleak.md")).unwrap();
    std::fs::create_dir_all(alex.join("deep")).unwrap();
    symlink(w.outside(), alex.join("deep/outdir")).unwrap();
    let before = w.snapshot();

    let mut ctx = w.session("person:alex");
    let mut notes = vec![
        "outdir/n.md",
        "bobdir/n.md",
        "dangling.md",
        "deep/outdir/n.md",
        "deep/outdir/x/y.md",
    ];
    // `OUTDIR` names the link only where the file system ignores case (macOS by
    // default). Where it does not (Linux), `OUTDIR` is a new directory inside the vault
    // and the write is rightly allowed.
    if alex.join("OUTDIR").symlink_metadata().is_ok() {
        notes.push("OUTDIR/n.md");
    }
    for note in notes {
        assert_eq!(code_of(create(&mut ctx, note), note), "refused", "{note}");
    }
    // Appending to a file the link reaches, with that file's correct checksum.
    for (note, target) in [
        ("leak.md", w.outside().join("secret.md")),
        ("outdir/secret.md", w.outside().join("secret.md")),
        ("bobleak.md", w.vault("person/bob").join("diary.md")),
        ("bobdir/diary.md", w.vault("person/bob").join("diary.md")),
    ] {
        let checksum = note_checksum(&std::fs::read(target).unwrap());
        let appended = call_tool(
            &mut ctx,
            "note_append",
            &json!({"note": note, "expected_checksum": checksum, "observations": [observation("x")]}),
        );
        assert!(!mentions(&appended, BOB_SECRET), "{note}");
        assert!(!mentions(&appended, OUTSIDE_SECRET), "{note}");
        assert_eq!(code_of(appended, note), "refused", "{note}");
    }
    assert_eq!(w.snapshot(), before, "a refused write changed the disk");
}

/// The server's own files in a vault (author records, the write log) are written
/// only inside it: when `.exograph`, `.exograph/authors` or `.exograph/writes` is a
/// link, the write is refused and nothing lands where the link points.
#[test]
fn a_link_in_place_of_the_internal_directories_stops_the_write() {
    for link in [".exograph", ".exograph/authors", ".exograph/writes"] {
        let w = World::new();
        let alex = w.vault("person/alex");
        let at = alex.join(link);
        std::fs::create_dir_all(at.parent().unwrap()).unwrap();
        symlink(w.outside(), &at).unwrap();
        let before = w.snapshot();
        let mut ctx = w.session("person:alex");
        assert_eq!(code_of(create(&mut ctx, "n.md"), link), "refused", "{link}");
        // With only `writes` a link, the author record is written first, inside the
        // vault; nothing else may differ.
        let mut after = w.snapshot();
        after.retain(|path, _| !path.starts_with("root/vaults/person/alex/.exograph/authors/"));
        let mut before = before;
        before.retain(|path, _| !path.starts_with("root/vaults/person/alex/.exograph/authors/"));
        assert_eq!(after, before, "{link}");
        assert!(!alex.join("n.md").exists(), "{link}");
    }
}

/// The month directory of the write log as a link: the log line is refused, and so the
/// note is not written either.
#[test]
fn a_link_in_place_of_the_logs_month_directory_stops_the_write() {
    let w = World::new();
    let alex = w.vault("person/alex");
    let mut ctx = w.session("person:alex");
    create(&mut ctx, "first.md").unwrap();
    let writes = alex.join(".exograph/writes");
    let month = std::fs::read_dir(&writes)
        .unwrap()
        .next()
        .unwrap()
        .unwrap()
        .path();
    std::fs::remove_dir_all(&month).unwrap();
    symlink(w.outside(), &month).unwrap();
    let before = w.snapshot();
    assert_eq!(code_of(create(&mut ctx, "second.md"), "month"), "refused");
    assert_eq!(w.snapshot(), before);
}

/// A vault directory that is itself a link is not written to and is not indexed.
/// (The direct read of a note in it is finding P0-02a-6.)
#[test]
fn a_vault_directory_that_is_a_link_is_not_written_or_indexed() {
    let w = World::new();
    std::fs::remove_dir_all(w.vault("team/platform")).unwrap();
    symlink("../person/bob", w.vault("team/platform")).unwrap();
    let before = w.snapshot();
    let mut ctx = w.session("person:alex");
    let wrote = call_tool(
        &mut ctx,
        "note_append",
        &json!({"vault": "team/platform", "note": "n.md", "title": "N", "observations": [observation("x")]}),
    );
    assert_eq!(code_of(wrote, "team/platform"), "refused");
    assert_eq!(w.snapshot(), before);

    w.index_vaults();
    let found = call_tool(&mut ctx, "search", &json!({"query": BOB_SECRET}));
    assert!(!mentions(&found, BOB_SECRET));
}

/// On a file system that treats the composed and the decomposed spelling of a name as
/// one file (APFS, HFS+), a note has one path: the spelling on disk. The other spelling
/// does not write, and never makes a second file.
#[test]
fn a_note_has_one_unicode_spelling() {
    let w = World::new();
    let mut ctx = w.session("person:alex");
    let composed = "caf\u{e9}/menu.md";
    let decomposed = "cafe\u{301}/menu.md";
    create(&mut ctx, composed).unwrap();
    let alex = w.vault("person/alex");
    let bytes = std::fs::read(alex.join(composed)).unwrap();
    let same_file = alex.join(decomposed).exists();
    let appended = call_tool(
        &mut ctx,
        "note_append",
        &json!({"note": decomposed, "expected_checksum": note_checksum(&bytes),
                "observations": [observation("second spelling")]}),
    );
    if same_file {
        // One file under two spellings: the write names it by the other one.
        assert_eq!(code_of(appended, decomposed), "invalid_argument");
        assert_eq!(std::fs::read(alex.join(composed)).unwrap(), bytes);
    } else {
        // Two names on this file system: the second does not exist.
        assert_eq!(code_of(appended, decomposed), "not_found");
    }
    let dirs: Vec<String> = std::fs::read_dir(&alex)
        .unwrap()
        .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
        .filter(|n| n.starts_with("caf"))
        .collect();
    assert_eq!(dirs.len(), 1, "{dirs:?}");
}

// ---------------------------------------------------------------------------
// Passing evidence: the read path
// ---------------------------------------------------------------------------

/// `read` and `links` take a vault path or a title. A path with `..`, an absolute
/// path, a link that leads out of the vault or into another vault, and a file under a
/// dot-directory all answer `not_found`, and nothing of the target is served. The
/// indexer does not follow the links either, so `search` finds none of it.
#[test]
fn a_read_never_leaves_the_vault() {
    let w = World::new();
    let alex = w.vault("person/alex");
    symlink(w.outside().join("secret.md"), alex.join("leak.md")).unwrap();
    symlink(w.outside(), alex.join("outdir")).unwrap();
    symlink("../bob/diary.md", alex.join("bobleak.md")).unwrap();
    symlink("../bob", alex.join("bobdir")).unwrap();
    std::fs::create_dir_all(alex.join(".git")).unwrap();
    std::fs::write(
        alex.join(".git/x.md"),
        format!("# G\n\n- [fact] {OUTSIDE_SECRET} #stated\n"),
    )
    .unwrap();
    std::fs::create_dir_all(alex.join(".exograph/authors")).unwrap();
    std::fs::write(
        alex.join(".exograph/authors/00000000.md"),
        format!("# R\n\n- [fact] {OUTSIDE_SECRET} #stated\n"),
    )
    .unwrap();
    w.index_vaults();

    let mut ctx = w.session("person:alex");
    let absolute = w.outside().join("secret.md");
    for note in [
        "../bob/diary.md",
        "../../person/bob/diary.md",
        "projects/../../bob/diary.md",
        "../../../outside/secret.md",
        absolute.to_str().unwrap(),
        "leak.md",
        "leak",
        "LEAK.md",
        "outdir/secret.md",
        "bobleak.md",
        "bobdir/diary.md",
        ".git/x.md",
        ".GIT/x.md",
        ".exograph/authors/00000000.md",
        ".exograph/authors/00000000",
        "diary.md",
        "diary",
        "secret.md",
        "projects/p.md\0",
        "projects\\p.md",
        "projects/p.md/",
        "projects/./p.md",
    ] {
        for tool in ["read", "links"] {
            for vault in [None, Some("person/alex")] {
                let mut args = json!({"note": note});
                if let Some(vault) = vault {
                    args["vault"] = json!(vault);
                }
                let answer = call_tool(&mut ctx, tool, &args);
                assert!(!mentions(&answer, BOB_SECRET), "{tool} {note:?}");
                assert!(!mentions(&answer, OUTSIDE_SECRET), "{tool} {note:?}");
                assert_eq!(code_of(answer, note), "not_found", "{tool} {note:?}");
            }
        }
    }
    for word in [BOB_SECRET, OUTSIDE_SECRET] {
        for mode in ["words", "literal", "regex"] {
            let found = call_tool(&mut ctx, "search", &json!({"query": word, "mode": mode}));
            assert!(!mentions(&found, word), "search {mode} {word}");
        }
    }
    // The note that is in the vault is read, so the refusals above are not the tool
    // failing for everything.
    let read = call_tool(&mut ctx, "read", &json!({"note": "projects/p.md"})).unwrap();
    assert!(read.to_string().contains("alexword"));
}

/// The arguments that name code (`repo`, `path`, `node`) are looked up in the config
/// and in git objects, never opened as files: a traversal names no repository, a
/// traversal inside a repository names no file, and a link committed in a repository
/// is not followed.
#[test]
fn repository_arguments_are_names_not_paths() {
    let tmp = tempfile::tempdir().unwrap();
    let mut repo = TestRepo::init(tmp.path().join("upstream"));
    repo.write("src/lib.rs", "pub fn price() -> u32 { 1 }\n");
    repo.symlink("escape", "../../root/exograph.toml");
    repo.commit("Add price");
    const ID: &str = "example.test/acme/payments";
    let t = TestRoot::new(tmp.path().join("root"), &[(ID, &repo)]);
    {
        let lease = t.lease();
        assert!(
            sync_all(&t.root, &lease, &SyncOptions::default())
                .unwrap()
                .ok()
        );
    }
    let chain = Chain::parse("person:alex").unwrap();
    let mut ctx = Ctx::open_as(t.root.clone(), Some(Caller::local(chain)), false).unwrap();
    // Text of exograph.toml that no file of the repository and no error message holds.
    let secret = "schema = 2";

    for repo_arg in [
        "../../../../etc",
        "..",
        "/etc",
        "example.test/acme/../acme/payments",
        "example.test/acme/payments/..",
        "example.test/acme/payments.git",
        "x\0y",
    ] {
        let read = call_tool(
            &mut ctx,
            "read",
            &json!({"repo": repo_arg, "path": "passwd"}),
        );
        assert_eq!(
            code_of(read, repo_arg),
            "not_found",
            "read repo {repo_arg:?}"
        );
        let status = call_tool(&mut ctx, "status", &json!({"repo": [repo_arg]}));
        assert_eq!(
            code_of(status, repo_arg),
            "not_found",
            "status {repo_arg:?}"
        );
        let map = call_tool(&mut ctx, "map", &json!({"node": repo_arg}));
        assert!(!mentions(&map, secret), "map {repo_arg:?}");
        assert!(map.is_err(), "map {repo_arg:?}");
    }
    let absolute = t.root.dir().join("exograph.toml");
    for path in [
        "../../exograph.toml",
        "../../../root/exograph.toml",
        "src/../../exograph.toml",
        absolute.to_str().unwrap(),
        "/etc/passwd",
        "..",
    ] {
        let read = call_tool(&mut ctx, "read", &json!({"repo": ID, "path": path}));
        assert!(!mentions(&read, secret), "read path {path:?}");
        assert!(read.is_err(), "read path {path:?}: {read:?}");
        let map = call_tool(&mut ctx, "map", &json!({"node": format!("{ID}/{path}")}));
        assert!(!mentions(&map, secret), "map {path:?}");
        assert!(map.is_err(), "map {path:?}");
    }
    // The committed link: whatever `read` answers, it is not the file the link names.
    let link = call_tool(&mut ctx, "read", &json!({"repo": ID, "path": "escape"}));
    assert!(!mentions(&link, secret), "{link:?}");
    // The file that is in the repository is read.
    let read = call_tool(&mut ctx, "read", &json!({"repo": ID, "path": "src/lib.rs"})).unwrap();
    assert!(read.to_string().contains("pub fn price"));
}

// ---------------------------------------------------------------------------
// Findings: each test asserts the correct behaviour and fails on 82c8c3f
// ---------------------------------------------------------------------------

/// P0-02a-1. `note_append` checks the way to the note for links (`locate`,
/// src/vault/append.rs:260), then appends to the write log (which is flushed to disk),
/// and only then creates the note's directory and its temporary file by path
/// (append.rs:1233, :87, :108). A directory that is missing at the check and is a link
/// at the write takes the note out of the vault.
///
/// A second thread plants and removes the link `d -> <escape>` every few milliseconds
/// while the session creates notes under `d/`. Correct: nothing ever appears in
/// `<escape>`.
#[test]
#[ignore = "audit P0 finding P0-02a-1: a link planted between the path check and the write takes note_append outside the vault"]
fn a_link_planted_during_a_write_does_not_take_it_outside_the_vault() {
    let w = World::new();
    let target = w.tmp.path().join("escape");
    std::fs::create_dir_all(&target).unwrap();
    let d = w.vault("person/alex").join("d");
    let stop = Arc::new(AtomicBool::new(false));
    let planter = {
        let (stop, d, target) = (stop.clone(), d.clone(), target.clone());
        std::thread::spawn(move || {
            while !stop.load(Ordering::Relaxed) {
                // What the server made in the meantime is cleared, as another process
                // with access to the vault can.
                if std::fs::symlink_metadata(&d).is_ok_and(|m| m.is_dir()) {
                    let _ = std::fs::remove_dir_all(&d);
                }
                let _ = symlink(&target, &d);
                std::thread::sleep(Duration::from_millis(6));
                if std::fs::symlink_metadata(&d).is_ok_and(|m| m.file_type().is_symlink()) {
                    let _ = std::fs::remove_file(&d);
                }
                std::thread::sleep(Duration::from_millis(2));
            }
        })
    };
    let mut ctx = w.session("person:alex");
    let started = Instant::now();
    let mut attempts = 0;
    let mut escaped: Vec<String> = Vec::new();
    while attempts < 300 && started.elapsed() < Duration::from_secs(30) && escaped.is_empty() {
        attempts += 1;
        // Refused when the link is there at the check; that is the correct half.
        let _ = create(&mut ctx, &format!("d/n{attempts}.md"));
        escaped = std::fs::read_dir(&target)
            .unwrap()
            .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
            .collect();
    }
    stop.store(true, Ordering::Relaxed);
    planter.join().unwrap();
    assert!(
        escaped.is_empty(),
        "write number {attempts} landed outside the vault, in the directory the link named: {escaped:?}"
    );
}

/// P0-02a-2. `read` checks that no part of the note's path is a link
/// (src/vault/query.rs:323) and then opens the file by path (query.rs:340). A file
/// that is regular at the check and a link at the open is read through the link.
///
/// A second thread swaps `n.md` between a regular file and a link to a file outside
/// the root. Correct: no answer ever holds the outside file's text.
#[test]
#[ignore = "audit P0 finding P0-02a-2: a note swapped for a link between the check and the open is read from outside the vault"]
fn a_note_swapped_for_a_link_during_a_read_is_not_served() {
    let w = World::new();
    let alex = w.vault("person/alex");
    let harmless = "# N\n\n- [fact] harmless #stated\n";
    std::fs::write(alex.join("n.md"), harmless).unwrap();
    let keep = w.tmp.path().join("keep.md");
    std::fs::write(&keep, harmless).unwrap();
    let stop = Arc::new(AtomicBool::new(false));
    let swapper = {
        let (stop, alex, keep) = (stop.clone(), alex.clone(), keep.clone());
        let secret = w.outside().join("secret.md");
        std::thread::spawn(move || {
            let (link, file) = (alex.join(".swap-link"), alex.join(".swap-file"));
            while !stop.load(Ordering::Relaxed) {
                // Each rename replaces n.md in one step: there is always an n.md.
                let _ = symlink(&secret, &link);
                let _ = std::fs::rename(&link, alex.join("n.md"));
                std::thread::sleep(Duration::from_micros(200));
                let _ = std::fs::hard_link(&keep, &file);
                let _ = std::fs::rename(&file, alex.join("n.md"));
                std::thread::sleep(Duration::from_micros(1500));
            }
        })
    };
    let mut ctx = w.session("person:alex");
    let started = Instant::now();
    let mut reads = 0u32;
    let mut leaked = None;
    while started.elapsed() < Duration::from_secs(60) && leaked.is_none() {
        reads += 1;
        let answer = call_tool(&mut ctx, "read", &json!({"note": "n.md"}));
        if mentions(&answer, OUTSIDE_SECRET) {
            leaked = answer.ok();
        }
    }
    stop.store(true, Ordering::Relaxed);
    swapper.join().unwrap();
    assert!(
        leaked.is_none(),
        "read number {reads} served a file outside the vault: {}",
        leaked.unwrap_or_default()
    );
}

/// P0-02a-3. A note line names its author by id, `(by:name@<8 hex> date)`. When the
/// index has no record of that id, a query opens
/// `<vault>/.exograph/authors/<id>.md` by path (src/vault/query.rs:287) with no check
/// for a link, although the indexer and the write path refuse links there. A link at
/// that name is followed out of the vault: here into bob's private vault, whose author
/// record alex is then served.
#[test]
fn an_author_record_that_is_a_link_is_not_read() {
    let w = World::new();
    // Bob writes in his own vault, with a model name that marks his record.
    let marker = "acme/bobs-private-model";
    let mut bob = w.session("person:bob");
    let wrote = call_tool(
        &mut bob,
        "note_append",
        &json!({"note": "b.md", "title": "B", "model": marker, "observations": [observation("x")]}),
    )
    .unwrap();
    let id = wrote["author"]["id"].as_str().unwrap().to_string();
    let record = w
        .vault("person/bob")
        .join(format!(".exograph/authors/{id}.md"));
    assert!(std::fs::read_to_string(&record).unwrap().contains(marker));

    // Content of alex's vault, as a pulled commit could bring it: a link at the name
    // of that record, and a line stamped with the id.
    let alex = w.vault("person/alex");
    std::fs::create_dir_all(alex.join(".exograph/authors")).unwrap();
    symlink(
        format!("../../../bob/.exograph/authors/{id}.md"),
        alex.join(format!(".exograph/authors/{id}.md")),
    )
    .unwrap();
    std::fs::write(
        alex.join("n.md"),
        format!(
            "# N\n\n## Observations\n\n- [fact] a stamped line #stated (by:x@{id} 2026-12-01)\n"
        ),
    )
    .unwrap();
    w.index_vaults();

    let mut ctx = w.session("person:alex");
    let read = call_tool(
        &mut ctx,
        "read",
        &json!({"note": "n.md", "verbosity": "detailed"}),
    );
    assert!(
        !mentions(&read, marker),
        "read served the author record of person/bob: {read:?}"
    );
    let found = call_tool(
        &mut ctx,
        "search",
        &json!({"query": "stamped line", "verbosity": "detailed"}),
    );
    assert!(
        !mentions(&found, marker),
        "search served the author record of person/bob: {found:?}"
    );
}

/// P0-02a-4. Before a write refuses a link at its author's own record
/// (`ensure_record`, src/vault/authors.rs:633), `settle_id` has already opened that
/// path and read it to the end (authors.rs:582), while holding the lock every write of
/// the root takes. The link here names a pipe outside the vault, so the read never
/// ends. Correct: the call answers (with `refused`) without opening the link.
#[test]
fn a_link_at_the_writers_own_author_record_is_not_opened() {
    let w = World::new();
    let mut ctx = w.session("person:alex");
    let first = create(&mut ctx, "a.md").unwrap();
    let id = first["author"]["id"].as_str().unwrap().to_string();
    let record = w
        .vault("person/alex")
        .join(format!(".exograph/authors/{id}.md"));
    let pipe = w.outside().join("pipe");
    let made = std::process::Command::new("mkfifo")
        .arg(&pipe)
        .status()
        .unwrap();
    assert!(made.success());
    std::fs::remove_file(&record).unwrap();
    symlink(&pipe, &record).unwrap();

    let (sender, receiver) = std::sync::mpsc::channel();
    let writer = std::thread::spawn(move || {
        let result = create(&mut ctx, "b.md");
        let _ = sender.send(result.map_err(|e| e.code()));
    });
    let answered = receiver.recv_timeout(Duration::from_secs(10));
    let mut lock_held = false;
    if answered.is_err() {
        // The writer is blocked reading the pipe. Is the lock of every write of this
        // root taken meanwhile?
        let lock = std::fs::OpenOptions::new()
            .write(true)
            .open(w.t.root.write_lock_path())
            .unwrap();
        lock_held = matches!(lock.try_lock(), Err(std::fs::TryLockError::WouldBlock));
        // Opening the pipe for writing and closing it ends the read, so the thread
        // can be joined.
        drop(std::fs::OpenOptions::new().write(true).open(&pipe).unwrap());
        let _ = receiver.recv_timeout(Duration::from_secs(30));
    }
    writer.join().unwrap();
    let Ok(answered) = answered else {
        panic!(
            "note_append did not answer within 10 seconds: it was reading the pipe the link names (the root's write lock was held meanwhile: {lock_held})"
        );
    };
    assert_eq!(answered.unwrap_err(), "refused");
}

/// P0-02a-6. A vault directory that is a link is refused by a write and skipped by
/// the indexer (the passing test above), but `read` with that vault's id follows it:
/// `Root::checked_vault_dir` (src/store/mod.rs:159) does not look at what kind of
/// entry the directory is, and `note_file` (src/vault/query.rs:320) starts its link
/// checks below it. Alex reads team/platform and not person/bob; with
/// `vaults/team/platform -> ../person/bob`, alex is served bob's note.
#[test]
fn a_vault_directory_that_is_a_link_is_not_read() {
    let w = World::new();
    std::fs::remove_dir_all(w.vault("team/platform")).unwrap();
    symlink("../person/bob", w.vault("team/platform")).unwrap();
    w.index_vaults();
    let mut ctx = w.session("person:alex");
    for args in [
        json!({"vault": "team/platform", "note": "diary.md"}),
        json!({"note": "diary.md"}),
    ] {
        let read = call_tool(&mut ctx, "read", &args);
        assert!(
            !mentions(&read, BOB_SECRET),
            "read {args} served a note of person/bob: {read:?}"
        );
    }
}

/// P0-02a-7. The specification of check 0.2 asks that a path starting with `-` is
/// refused. `check_note_path` (src/vault/append.rs:191) does not look for it, so
/// `note_append` creates `-x.md` and `--output=x.md` in the vault's git working tree.
/// No git command of the server takes a note path as an argument; the names matter to
/// whoever later runs a command over the vault's files.
#[test]
fn a_note_path_that_starts_with_a_dash_is_refused() {
    let w = World::new();
    let mut ctx = w.session("person:alex");
    let mut accepted = Vec::new();
    for note in ["-x.md", "--output=x.md", "-rf/x.md"] {
        if create(&mut ctx, note).is_ok() {
            accepted.push(note);
        }
    }
    assert!(accepted.is_empty(), "created: {accepted:?}");
}
