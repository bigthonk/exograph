//! Tests: a clone and a fetch recorded against `git http-backend` (`gen/record.sh`)
//! replayed into a temporary mirror, the client's requests byte for byte; and which refs
//! a mirror takes, `packed-refs`, the layout checks and clone leftovers. The cargo-only
//! `tests/git.rs` runs the same against system git and checks the mirrors with it.

mod vectors;

use crate::*;
use exo_git::{Repo, parse_packed_refs};
use exo_smart::{RemoteRef, Url};
use std::io::{Read, Write};
use std::path::PathBuf;
use std::sync::atomic::{AtomicU32, Ordering};
use vectors::*;

static NEXT: AtomicU32 = AtomicU32::new(0);

/// A directory under the system's temporary directory, removed when dropped.
struct TempDir(PathBuf);

impl TempDir {
    fn new(tag: &str) -> TempDir {
        let n = NEXT.fetch_add(1, Ordering::SeqCst);
        let dir = std::env::temp_dir().join(format!("exo_fetch-{}-{tag}-{n}", std::process::id()));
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

fn unhex(s: &str) -> Vec<u8> {
    let b = s.as_bytes();
    let mut out = Vec::new();
    let mut i = 0;
    while i + 1 < b.len() {
        let hi = (b[i] as char).to_digit(16).unwrap();
        let lo = (b[i + 1] as char).to_digit(16).unwrap();
        out.push((hi * 16 + lo) as u8);
        i += 2;
    }
    out
}

/// One recorded connection: the request it must receive, and its response.
struct ReplayStream {
    expected: Vec<u8>,
    written: usize,
    response: Vec<u8>,
    at: usize,
}

impl Write for ReplayStream {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        assert!(
            self.written + buf.len() <= self.expected.len(),
            "request too long"
        );
        assert_eq!(
            String::from_utf8_lossy(buf),
            String::from_utf8_lossy(&self.expected[self.written..self.written + buf.len()])
        );
        self.written += buf.len();
        Ok(buf.len())
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

impl Read for ReplayStream {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        assert_eq!(
            self.written,
            self.expected.len(),
            "read before the whole request"
        );
        let n = std::cmp::min(buf.len(), self.response.len() - self.at);
        buf[..n].copy_from_slice(&self.response[self.at..self.at + n]);
        self.at += n;
        Ok(n)
    }
}

/// Serves recorded connections in order; with `cut`, the last one's response ends
/// that many bytes early.
struct Replay {
    exchanges: Vec<(Vec<u8>, Vec<u8>)>,
    next: usize,
}

impl Replay {
    fn new(recorded: &[(&str, &str)], cut: usize) -> Replay {
        let mut exchanges = Vec::new();
        for (sent, got) in recorded {
            exchanges.push((unhex(sent), unhex(got)));
        }
        if let Some(last) = exchanges.last_mut() {
            let keep = last.1.len() - cut;
            last.1.truncate(keep);
        }
        Replay { exchanges, next: 0 }
    }
}

impl Connector for Replay {
    type Stream = ReplayStream;
    fn connect(&mut self, _url: &Url) -> core::result::Result<ReplayStream, FetchError> {
        assert!(
            self.next < self.exchanges.len(),
            "a connection that was not recorded"
        );
        let (expected, response) = self.exchanges[self.next].clone();
        self.next += 1;
        Ok(ReplayStream {
            expected,
            written: 0,
            response,
            at: 0,
        })
    }
}

fn url() -> String {
    format!("http://127.0.0.1:{PORT}/repo.git")
}

/// The mirror's branches, tags and notes as `<id> <name>` lines, as exo_git reads them.
fn mirror_refs(path: &Path) -> String {
    let mut repo = Repo::open(path).unwrap();
    let mut lines: Vec<String> = Vec::new();
    for (name, oid) in repo.list_refs("refs/").unwrap() {
        lines.push(format!("{} {name}", oid.to_hex()));
    }
    lines.join("\n")
}

/// Each `packed-refs` entry has a `^` line exactly when its object is an annotated tag,
/// naming what the tag peels to; returns how many tags there were.
fn check_peeled(path: &Path) -> usize {
    let text = std::fs::read(path.join("packed-refs")).unwrap();
    let mut repo = Repo::open(path).unwrap();
    let mut tags = 0;
    for r in parse_packed_refs(&text).unwrap() {
        let (kind, _) = repo.read_object(&r.oid).unwrap();
        if kind == exo_git::Kind::Tag {
            tags += 1;
            let mut target = r.oid;
            while repo.read_object(&target).unwrap().0 == exo_git::Kind::Tag {
                target = repo.tag(&target).unwrap().target;
            }
            assert_eq!(r.peeled, Some(target), "{}", r.name);
        } else {
            assert_eq!(r.peeled, None, "{}", r.name);
        }
    }
    tags
}

/// Every object the refs reach can be read (and hashes to its name).
fn read_everything(path: &Path) {
    let mut repo = Repo::open(path).unwrap();
    let refs = repo.list_refs("refs/").unwrap();
    let mut stack: Vec<Oid> = Vec::new();
    for (_, oid) in refs {
        stack.push(oid);
    }
    let mut seen = std::collections::HashSet::new();
    while let Some(id) = stack.pop() {
        if !seen.insert(id) {
            continue;
        }
        let (kind, data) = repo.read_object_verified(&id).unwrap();
        match kind {
            exo_git::Kind::Commit => {
                let c = exo_git::parse_commit(&data).unwrap();
                stack.push(c.tree);
                stack.extend(c.parents);
            }
            exo_git::Kind::Tree => {
                for e in exo_git::parse_tree(&data, exo_git::HashKind::Sha1).unwrap() {
                    stack.push(e.oid);
                }
            }
            exo_git::Kind::Tag => stack.push(exo_git::parse_tag(&data).unwrap().target),
            exo_git::Kind::Blob => {}
        }
    }
    assert!(seen.len() > 10);
}

#[test]
fn a_recorded_clone_and_fetch_replay_into_a_mirror() {
    let tmp = TempDir::new("replay");
    let mirror = tmp.0.join("mirrors/repo");
    let cloned = ensure(
        &mirror,
        &url(),
        Replay::new(&CLONE, 0),
        &[],
        &Options::DEFAULT,
    )
    .unwrap();
    assert!(cloned);
    assert_eq!(mirror_refs(&mirror), CLONE_REFS);
    // HEAD follows the remote's HEAD, and refs/pull/* was not taken.
    assert_eq!(
        std::fs::read(mirror.join("HEAD")).unwrap(),
        b"ref: refs/heads/dev\n"
    );
    read_everything(&mirror);
    assert_eq!(check_peeled(&mirror), 1, "v1 is annotated");
    // The fetch sends the mirror's refs as haves (the recording checks the request), moves
    // main, drops dev and light, adds v2 and points HEAD at main.
    fetch(
        &mirror,
        &url(),
        Replay::new(&FETCH, 0),
        &[],
        &Options::DEFAULT,
    )
    .unwrap();
    assert_eq!(mirror_refs(&mirror), FETCH_REFS);
    assert_eq!(
        std::fs::read(mirror.join("HEAD")).unwrap(),
        b"ref: refs/heads/main\n"
    );
    read_everything(&mirror);
    assert!(check_peeled(&mirror) >= 1);
    // Two packs, each with its index, and no temporary file left.
    let mut names: Vec<String> = Vec::new();
    for entry in std::fs::read_dir(mirror.join("objects/pack")).unwrap() {
        names.push(entry.unwrap().file_name().into_string().unwrap());
    }
    names.sort();
    assert_eq!(names.len(), 4, "{names:?}");
    for name in &names {
        assert!(name.starts_with("pack-"), "{name}");
    }
}

#[test]
fn a_cut_pack_changes_nothing() {
    let tmp = TempDir::new("cut");
    let mirror = tmp.0.join("repo");
    // A clone whose pack is cut: nothing is left behind.
    for cut in [1, 20, 100] {
        assert!(
            ensure(
                &mirror,
                &url(),
                Replay::new(&CLONE, cut),
                &[],
                &Options::DEFAULT
            )
            .is_err()
        );
        assert!(!mirror.exists());
        assert_eq!(std::fs::read_dir(&tmp.0).unwrap().count(), 0);
    }
    ensure(
        &mirror,
        &url(),
        Replay::new(&CLONE, 0),
        &[],
        &Options::DEFAULT,
    )
    .unwrap();
    // A fetch whose pack is cut: the refs, HEAD and packs stay as they were.
    for cut in [1, 20, 100] {
        assert!(
            fetch(
                &mirror,
                &url(),
                Replay::new(&FETCH, cut),
                &[],
                &Options::DEFAULT
            )
            .is_err()
        );
        assert_eq!(mirror_refs(&mirror), CLONE_REFS);
        assert_eq!(
            std::fs::read(mirror.join("HEAD")).unwrap(),
            b"ref: refs/heads/dev\n"
        );
        assert_eq!(
            std::fs::read_dir(mirror.join("objects/pack"))
                .unwrap()
                .count(),
            2
        );
    }
}

fn listed(name: &str, oid: Option<&str>) -> RemoteRef {
    RemoteRef {
        name: name.to_string(),
        oid: oid.map(str::to_string),
        symref_target: None,
        peeled: None,
    }
}

#[test]
fn a_mirror_takes_branches_tags_notes_and_tracked_refs_only() {
    let a = "1".repeat(40);
    let b = "2".repeat(40);
    let mut head = listed("HEAD", Some(&a));
    head.symref_target = Some("refs/heads/main".to_string());
    let mut tag = listed("refs/tags/v1", Some(&b));
    tag.peeled = Some(a.clone());
    let all = vec![
        head,
        listed("refs/heads/main", Some(&a)),
        tag,
        listed("refs/notes/commits", Some(&b)),
        listed("refs/pull/1/head", Some(&a)),
        listed("refs/changes/1/1", Some(&a)),
        listed("refs/changes/1/10", Some(&a)),
        listed("refs/heads/unborn", None),
    ];
    let tracked = vec!["refs/changes/1/1".to_string(), "main".to_string()];
    let w = choose(&all, &tracked).unwrap();
    let names: Vec<&str> = w.refs.iter().map(|r| r.0.as_str()).collect();
    assert_eq!(
        names,
        [
            "refs/changes/1/1",
            "refs/heads/main",
            "refs/notes/commits",
            "refs/tags/v1"
        ]
    );
    assert_eq!(w.head.as_deref(), Some("refs/heads/main"));
    // What the server says a tag peels to is not taken: it is read from the objects.
    assert_eq!(w.refs[3].2, None);
    assert!(!w.head_unborn);
    // A name git refuses, which would be a path outside refs/, fails the fetch.
    for bad in [
        "refs/heads/../../config",
        "refs/heads/a..b",
        "refs/tags/x.lock",
        "refs/heads/a b",
    ] {
        assert!(
            matches!(
                choose(&[listed(bad, Some(&a))], &[]),
                Err(Error::Refused(_))
            ),
            "{bad}"
        );
    }
    // Listed twice; an id that is not one.
    let twice = vec![
        listed("refs/heads/m", Some(&a)),
        listed("refs/heads/m", Some(&b)),
    ];
    assert!(choose(&twice, &[]).is_err());
    // HEAD naming something other than a branch is not followed.
    let mut odd = listed("HEAD", Some(&a));
    odd.symref_target = Some("refs/tags/v1".to_string());
    assert_eq!(choose(&[odd], &[]).unwrap().head, None);
    // A detached HEAD names an object.
    let detached = listed("HEAD", Some(&b));
    let w = choose(&[detached], &[]).unwrap();
    assert_eq!(
        (w.head.as_deref(), w.head_detached),
        (None, Oid::from_hex(&b))
    );
    // An empty repository: HEAD names an unborn branch.
    let mut empty = listed("HEAD", None);
    empty.symref_target = Some("refs/heads/main".to_string());
    let w = choose(&[empty], &[]).unwrap();
    assert_eq!(
        (w.head.as_deref(), w.head_unborn, w.refs.len()),
        (Some("refs/heads/main"), true, 0)
    );
    assert!(needs_own_refspec("refs/changes/1/1"));
    assert!(
        !needs_own_refspec("refs/heads/x")
            && !needs_own_refspec("HEAD")
            && !needs_own_refspec("main")
    );
    assert_eq!(
        prefixes(&tracked),
        [
            "refs/heads/",
            "refs/tags/",
            "refs/notes/",
            "refs/changes/1/1"
        ]
    );
}

#[test]
fn packed_refs_are_written_as_git_writes_them() {
    let a = Oid::from_hex(&"a".repeat(40)).unwrap();
    let b = Oid::from_hex(&"b".repeat(40)).unwrap();
    let refs = vec![
        ("refs/heads/main".to_string(), a, None),
        ("refs/tags/v1".to_string(), b, Some(a)),
    ];
    let text = packed_refs_text(&refs);
    assert_eq!(
        text,
        format!(
            "# pack-refs with: peeled fully-peeled sorted \n{} refs/heads/main\n{} refs/tags/v1\n^{}\n",
            a.to_hex(),
            b.to_hex(),
            a.to_hex()
        )
    );
    let parsed = parse_packed_refs(text.as_bytes()).unwrap();
    assert_eq!(parsed.len(), 2);
    assert_eq!(parsed[1].peeled, Some(a));
    // Written into a new repository: loose refs go, lock files stay, and a lock on
    // packed-refs (another writer) stops it.
    let tmp = TempDir::new("refs");
    let repo = tmp.0.join("r.git");
    init_bare(&repo).unwrap();
    std::fs::write(repo.join("refs/heads/old"), format!("{}\n", b.to_hex())).unwrap();
    std::fs::write(repo.join("refs/heads/x.lock"), "").unwrap();
    write_refs(&repo, &refs, None).unwrap();
    assert!(!repo.join("refs/heads/old").exists());
    assert!(repo.join("refs/heads/x.lock").exists());
    assert_eq!(
        std::fs::read_to_string(repo.join("packed-refs")).unwrap(),
        text
    );
    write_head(&repo, "refs/heads/main").unwrap();
    let mut r = Repo::open(&repo).unwrap();
    assert_eq!(
        r.list_refs("refs/").unwrap(),
        vec![
            ("refs/heads/main".to_string(), a),
            ("refs/tags/v1".to_string(), b)
        ]
    );
    assert_eq!(
        std::fs::read(repo.join("HEAD")).unwrap(),
        b"ref: refs/heads/main\n"
    );
    std::fs::write(repo.join("packed-refs.lock"), "").unwrap();
    assert!(write_refs(&repo, &[], None).is_err());
    assert_eq!(
        std::fs::read_to_string(repo.join("packed-refs")).unwrap(),
        text
    );
}

/// A `packed-refs.lock` that a killed process left goes, however far that process came:
/// one that had only made the file, an exograph that had written the refs into it, a git
/// with its `packed-refs.new`. One that a git writes under is waited for.
#[test]
fn a_lock_goes_when_nothing_writes_under_it() {
    use std::time::{Duration, Instant};
    let tmp = TempDir::new("lock");
    let repo = tmp.0.join("m.git");
    init_bare(&repo).unwrap();
    let lock = repo.join("packed-refs.lock");
    let new = repo.join("packed-refs.new");
    let short = LockWait {
        quiet: Duration::from_millis(100),
        most: Duration::from_secs(60),
    };
    // Nothing there: no wait.
    let start = Instant::now();
    clear_refs_lock(&repo, &LockWait::DEFAULT, Some(&|| true)).unwrap();
    assert!(start.elapsed() < LockWait::DEFAULT.quiet);
    for (text, under) in [
        ("", None),
        ("# pack-refs with:", None),
        ("", Some("# pack")),
    ] {
        std::fs::write(&lock, text).unwrap();
        if let Some(under) = under {
            std::fs::write(&new, under).unwrap();
        }
        assert!(write_refs(&repo, &[], None).is_err());
        let start = Instant::now();
        clear_refs_lock(&repo, &short, None).unwrap();
        assert!(start.elapsed() >= short.quiet);
        assert!(!lock.exists() && !new.exists(), "{text:?} {under:?}");
        write_refs(&repo, &[], None).unwrap();
    }
    // A server that closes does not wait, and a wait has an end. Both leave the files.
    std::fs::write(&lock, "").unwrap();
    std::fs::write(&new, "x").unwrap();
    let start = Instant::now();
    let stopped = clear_refs_lock(&repo, &LockWait::DEFAULT, Some(&|| true)).unwrap_err();
    assert_eq!(stopped.to_string(), "server is stopping");
    assert!(start.elapsed() < LockWait::DEFAULT.quiet);
    let over = LockWait {
        quiet: Duration::from_secs(60),
        most: Duration::from_millis(100),
    };
    let busy = clear_refs_lock(&repo, &over, None).unwrap_err().to_string();
    assert!(busy.contains("another git has been writing"), "{busy}");
    assert!(busy.contains("packed-refs.lock"), "{busy}");
    assert!(lock.exists() && new.exists());
    // A git that takes twice the quiet time to write its file, a little at a time.
    let quiet = Duration::from_secs(2);
    let most = Duration::from_secs(60);
    let dir = repo.clone();
    let git = std::thread::spawn(move || {
        let start = Instant::now();
        let mut text = String::new();
        while start.elapsed() < Duration::from_secs(4) {
            text.push('x');
            std::fs::write(dir.join("packed-refs.new"), &text).unwrap();
            std::thread::sleep(Duration::from_millis(20));
        }
        let held = dir.join("packed-refs.lock").exists();
        std::fs::rename(dir.join("packed-refs.new"), dir.join("packed-refs")).unwrap();
        std::fs::remove_file(dir.join("packed-refs.lock")).unwrap();
        (held, text)
    });
    clear_refs_lock(&repo, &LockWait { quiet, most }, None).unwrap();
    let packed = std::fs::read_to_string(repo.join("packed-refs")).unwrap();
    let (held, text) = git.join().unwrap();
    assert!(held);
    assert_eq!(packed, text);
}

/// The temporary files of a killed sync go, and what git or a person put there stays.
#[test]
fn temporary_files_of_a_killed_sync_go() {
    let tmp = TempDir::new("temporary");
    let repo = tmp.0.join("m.git");
    init_bare(&repo).unwrap();
    let pack = format!("pack-{}", "a".repeat(40));
    let left = [
        "tmp_HEAD_12_0".to_string(),
        "tmp_config_9_100".to_string(),
        format!("objects/pack/tmp_{pack}.pack_12_0"),
        format!("objects/pack/tmp_{pack}.idx_12_3"),
    ];
    let stay = [
        "tmp_HEAD_12_".to_string(),
        "tmp_HEAD__0".to_string(),
        "tmp_HEAD_0".to_string(),
        "tmp_HEAD_a_0".to_string(),
        "tmp_HEAD_12_0x".to_string(),
        "tmp_packed-refs_12_0".to_string(),
        "xtmp_HEAD_12_0".to_string(),
        "HEAD_12_0".to_string(),
        "objects/pack/tmp_pack_12_0".to_string(),
        "objects/pack/tmp_pack_a1b2c3".to_string(),
        "objects/pack/tmp_idx_123456".to_string(),
        format!("objects/pack/tmp_{pack}.rev_12_0"),
        format!("objects/pack/{pack}.pack"),
        "refs/heads/tmp_HEAD_12_0".to_string(),
    ];
    for name in left.iter().chain(&stay) {
        std::fs::write(repo.join(name), "x").unwrap();
    }
    remove_write_leftovers(&repo);
    for name in &left {
        assert!(!repo.join(name).exists(), "{name}");
    }
    for name in &stay {
        assert!(repo.join(name).exists(), "{name}");
    }
    assert!(repo.join("HEAD").exists() && repo.join("config").exists());
}

#[test]
fn foreign_entries_and_clone_leftovers() {
    let tmp = TempDir::new("layout");
    let repo = tmp.0.join("m.git");
    init_bare(&repo).unwrap();
    assert!(layout::check(&repo).is_ok());
    for name in FOREIGN_ENTRIES {
        let p = repo.join(name);
        std::fs::write(&p, "x").unwrap();
        assert!(
            matches!(layout::check(&repo), Err(Error::Refused(_))),
            "{name}"
        );
        std::fs::remove_file(&p).unwrap();
    }
    // A file where a directory is written.
    std::fs::remove_dir_all(repo.join("objects/pack")).unwrap();
    std::fs::write(repo.join("objects/pack"), "x").unwrap();
    assert!(layout::check(&repo).is_err());
    // Leftovers of interrupted clones of `m` from any process go; other names stay.
    for name in [
        "m.cloning-1",
        "m.cloning-999",
        "m.cloning-x",
        "m.cloning-",
        "n.cloning-1",
    ] {
        std::fs::create_dir_all(tmp.0.join(name).join("objects")).unwrap();
    }
    remove_clone_leftovers(&tmp.0, "m").unwrap();
    let mut left: Vec<String> = Vec::new();
    for entry in std::fs::read_dir(&tmp.0).unwrap() {
        left.push(entry.unwrap().file_name().into_string().unwrap());
    }
    left.sort();
    assert_eq!(left, ["m.cloning-", "m.cloning-x", "m.git", "n.cloning-1"]);
}

#[test]
fn links_alternates_and_deep_refs_are_refused() {
    use std::os::unix::fs::symlink;
    let tmp = TempDir::new("links");
    let outside = tmp.0.join("outside");
    std::fs::create_dir_all(&outside).unwrap();
    std::fs::write(outside.join("f"), "x").unwrap();
    let fresh = |name: &str| {
        let repo = tmp.0.join(name);
        init_bare(&repo).unwrap();
        assert!(layout::check(&repo).is_ok());
        repo
    };
    // A link where git reads or writes, or where a fetch writes packs or refs.
    for (i, inside) in [
        "HEAD",
        "packed-refs",
        "config",
        "objects/info/alternates",
        "objects/ab",
        "objects/pack/pack-1.pack",
        "refs/tags/t",
        "refs/heads/deep/er",
    ]
    .iter()
    .enumerate()
    {
        let repo = fresh(&format!("l{i}.git"));
        let at = repo.join(inside);
        std::fs::create_dir_all(at.parent().unwrap()).unwrap();
        let _ = std::fs::remove_file(&at);
        symlink(outside.join("f"), &at).unwrap();
        match layout::check(&repo) {
            Err(Error::Refused(why)) => assert!(why.contains(inside), "{why}"),
            other => panic!("{inside}: {other:?}"),
        }
    }
    // An alternates file, which would lend the mirror another repository's objects.
    let repo = fresh("alt.git");
    std::fs::write(repo.join("objects/info/alternates"), "/elsewhere/objects\n").unwrap();
    assert!(matches!(layout::check(&repo), Err(Error::Refused(_))));
    // A HEAD git would not take: not a file, or holding something else.
    let repo = fresh("headdir.git");
    std::fs::remove_file(repo.join("HEAD")).unwrap();
    std::fs::create_dir(repo.join("HEAD")).unwrap();
    assert!(matches!(layout::check(&repo), Err(Error::Refused(_))));
    for bad in ["ref: main\n", "nothing\n", "", "abc\n"] {
        let repo = fresh("headtext.git");
        std::fs::write(repo.join("HEAD"), bad).unwrap();
        assert!(
            matches!(layout::check(&repo), Err(Error::Refused(_))),
            "{bad:?}"
        );
        std::fs::remove_dir_all(&repo).unwrap();
    }
    for good in [
        "ref: refs/heads/x\n",
        "ref:refs/heads/x",
        &format!("{}\n", "a".repeat(40)),
    ] {
        let repo = fresh("headok.git");
        std::fs::write(repo.join("HEAD"), good).unwrap();
        assert!(layout::check(&repo).is_ok(), "{good:?}");
        std::fs::remove_dir_all(&repo).unwrap();
    }
    let repo = fresh("norefs.git");
    std::fs::remove_dir_all(repo.join("refs")).unwrap();
    assert!(matches!(layout::check(&repo), Err(Error::Refused(_))));
    // Refs nested deeper than exo_git reads.
    let repo = fresh("deep.git");
    let mut dir = repo.join("refs/heads");
    for _ in 0..64 {
        dir = dir.join("d");
    }
    std::fs::create_dir_all(&dir).unwrap();
    assert!(matches!(layout::check(&repo), Err(Error::Refused(_))));
}
