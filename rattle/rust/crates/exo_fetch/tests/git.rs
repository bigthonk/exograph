//! Cargo only: clones and fetches through `git http-backend`, run as a CGI program for
//! each request (no socket), and checks the mirrors with system git: `git fsck --strict`
//! passes, and `git for-each-ref` lists what `git clone --bare` and `git fetch --prune`
//! would leave. Skipped when git is missing. Rattle has no `Command`, so this cannot be
//! a Rattle test.

use exo_fetch::{Options, ensure, fetch};
use exo_smart::{Connector, FetchError, Url};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicU32, Ordering};

static NEXT: AtomicU32 = AtomicU32::new(0);

fn temp_dir(tag: &str) -> PathBuf {
    let n = NEXT.fetch_add(1, Ordering::SeqCst);
    let dir = std::env::temp_dir().join(format!("exo_fetch-{}-{tag}-{n}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

fn has_git() -> bool {
    Command::new("git").arg("--version").output().is_ok()
}

/// Runs git in `dir` with a fixed identity and dates, and no user or system config.
fn git(dir: &Path, args: &[&str]) -> String {
    let out = Command::new("git")
        .args(args)
        .current_dir(dir)
        .env("GIT_CONFIG_GLOBAL", "/dev/null")
        .env("GIT_CONFIG_NOSYSTEM", "1")
        .env("GIT_AUTHOR_NAME", "T")
        .env("GIT_AUTHOR_EMAIL", "t@example.test")
        .env("GIT_COMMITTER_NAME", "T")
        .env("GIT_COMMITTER_EMAIL", "t@example.test")
        .env("GIT_AUTHOR_DATE", "2030-01-01T00:00:00Z")
        .env("GIT_COMMITTER_DATE", "2030-01-01T00:00:00Z")
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "git {args:?}: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8(out.stdout).unwrap()
}

/// A connection whose request goes to `git http-backend` once it is all written.
struct CgiStream {
    root: PathBuf,
    request: Vec<u8>,
    response: Option<Vec<u8>>,
    at: usize,
    /// Fail every read: a connection that breaks.
    broken: bool,
}

impl Write for CgiStream {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        self.request.extend_from_slice(buf);
        Ok(buf.len())
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

impl CgiStream {
    fn run(&self) -> Vec<u8> {
        let req = &self.request;
        let end = req.windows(4).position(|w| w == b"\r\n\r\n").unwrap();
        let head = String::from_utf8(req[..end].to_vec()).unwrap();
        let body = &req[end + 4..];
        let mut lines = head.split("\r\n");
        let mut first = lines.next().unwrap().split(' ');
        let method = first.next().unwrap().to_string();
        let target = first.next().unwrap().to_string();
        let mut content_type = String::new();
        let mut protocol = String::new();
        for line in lines {
            let (name, value) = line.split_once(':').unwrap();
            match name.to_ascii_lowercase().as_str() {
                "content-type" => content_type = value.trim().to_string(),
                "git-protocol" => protocol = value.trim().to_string(),
                _ => {}
            }
        }
        let (path, query) = target.split_once('?').unwrap_or((&target, ""));
        let mut child = Command::new("git")
            .arg("http-backend")
            .env_clear()
            .env("PATH", std::env::var("PATH").unwrap_or_default())
            .env("GIT_PROJECT_ROOT", &self.root)
            .env("GIT_HTTP_EXPORT_ALL", "1")
            .env("GIT_CONFIG_GLOBAL", "/dev/null")
            .env("GIT_CONFIG_NOSYSTEM", "1")
            .env("REQUEST_METHOD", &method)
            .env("PATH_INFO", path)
            .env("QUERY_STRING", query)
            .env("CONTENT_TYPE", &content_type)
            .env("CONTENT_LENGTH", body.len().to_string())
            .env("GIT_PROTOCOL", &protocol)
            .env("REMOTE_ADDR", "127.0.0.1")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .unwrap();
        child.stdin.take().unwrap().write_all(body).unwrap();
        let out = child.wait_with_output().unwrap().stdout;
        let split = out.windows(4).position(|w| w == b"\r\n\r\n").unwrap();
        let mut status = "200 OK".to_string();
        let mut headers = String::new();
        for line in String::from_utf8_lossy(&out[..split]).split("\r\n") {
            let (name, value) = line.split_once(':').unwrap();
            if name.eq_ignore_ascii_case("status") {
                status = value.trim().to_string();
            } else {
                headers.push_str(&format!("{name}: {}\r\n", value.trim()));
            }
        }
        let payload = &out[split + 4..];
        let mut response = format!(
            "HTTP/1.1 {status}\r\n{headers}Content-Length: {}\r\n\r\n",
            payload.len()
        )
        .into_bytes();
        response.extend_from_slice(payload);
        response
    }
}

impl Read for CgiStream {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        if self.broken {
            return Err(std::io::Error::other("the connection broke"));
        }
        if self.response.is_none() {
            self.response = Some(self.run());
        }
        let response = self.response.as_ref().unwrap();
        let n = std::cmp::min(buf.len(), response.len() - self.at);
        buf[..n].copy_from_slice(&response[self.at..self.at + n]);
        self.at += n;
        Ok(n)
    }
}

/// Serves repositories under `root`; the `break_after`-th connection and later ones
/// break (counting from 0), if set.
struct Cgi {
    root: PathBuf,
    connections: usize,
    break_after: Option<usize>,
}

impl Cgi {
    fn new(root: &Path) -> Cgi {
        Cgi {
            root: root.to_path_buf(),
            connections: 0,
            break_after: None,
        }
    }
}

impl Connector for Cgi {
    type Stream = CgiStream;
    fn connect(&mut self, _url: &Url) -> Result<CgiStream, FetchError> {
        let broken = self.break_after.is_some_and(|n| self.connections >= n);
        self.connections += 1;
        Ok(CgiStream {
            root: self.root.clone(),
            request: Vec::new(),
            response: None,
            at: 0,
            broken,
        })
    }
}

const URL: &str = "http://git.test/up.git";

/// An upstream bare repository `up.git` under `root`, with branches main (with a
/// history of changes to one file, for deltas) and dev, an annotated and a lightweight
/// tag, notes, a pull request ref and a change ref; HEAD names dev.
fn upstream(root: &Path) -> PathBuf {
    let work = root.join("work");
    std::fs::create_dir_all(&work).unwrap();
    git(&work, &["init", "-q", "-b", "main"]);
    for i in 0..12 {
        let mut text = String::new();
        for n in 0..200 {
            text.push_str(&format!("line {n} of a file\n"));
        }
        for k in 0..i {
            text.push_str(&format!("change {k}\n"));
        }
        std::fs::write(work.join("a.txt"), text).unwrap();
        std::fs::create_dir_all(work.join("dir/sub")).unwrap();
        std::fs::write(work.join(format!("dir/sub/f{i}.txt")), format!("{i}\n")).unwrap();
        git(&work, &["add", "-A"]);
        git(&work, &["commit", "-q", "-m", &format!("commit {i}")]);
    }
    git(&work, &["branch", "dev", "HEAD~3"]);
    git(&work, &["tag", "-a", "v1", "-m", "version one", "HEAD~5"]);
    git(&work, &["tag", "light", "HEAD~1"]);
    git(&work, &["notes", "add", "-m", "a note", "HEAD"]);
    git(&work, &["update-ref", "refs/pull/1/head", "HEAD~2"]);
    git(&work, &["update-ref", "refs/changes/1/1", "HEAD~4"]);
    let up = root.join("up.git");
    git(
        root,
        &["clone", "-q", "--bare", "--no-local", "work", "up.git"],
    );
    git(
        &up,
        &[
            "fetch",
            "-q",
            "../work",
            "refs/notes/*:refs/notes/*",
            "refs/pull/*:refs/pull/*",
            "refs/changes/*:refs/changes/*",
        ],
    );
    git(&up, &["symbolic-ref", "HEAD", "refs/heads/dev"]);
    up
}

/// The refs of a repository, as `<id> <name> <peeled id>` lines (the peeled id empty
/// but for annotated tags: git takes it from `packed-refs` when that file says it is
/// fully peeled).
fn refs(repo: &Path) -> String {
    git(
        repo,
        &[
            "for-each-ref",
            "--format=%(objectname) %(refname) %(*objectname)",
        ],
    )
}

/// What the upstream's refs a mirror holds look like: kept namespaces, and the tracked
/// change ref when asked.
fn expected(up: &Path, with_change: bool) -> String {
    let mut out = String::new();
    for line in refs(up).lines() {
        let name = line.split(' ').nth(1).unwrap();
        let kept = name.starts_with("refs/heads/")
            || name.starts_with("refs/tags/")
            || name.starts_with("refs/notes/")
            || (with_change && name == "refs/changes/1/1");
        if kept {
            out.push_str(line);
            out.push('\n');
        }
    }
    out
}

fn fsck(repo: &Path) {
    git(repo, &["fsck", "--strict", "--no-dangling"]);
}

#[test]
fn a_clone_holds_what_git_clone_takes_and_passes_fsck() {
    if !has_git() {
        return;
    }
    let root = temp_dir("clone");
    let up = upstream(&root);
    let mirror = root.join("mirrors/up");
    let tracked = vec!["refs/changes/1/1".to_string()];
    let cloned = ensure(&mirror, URL, Cgi::new(&root), &tracked, &Options::DEFAULT).unwrap();
    assert!(cloned);
    fsck(&mirror);
    assert_eq!(refs(&mirror), expected(&up, true));
    assert_eq!(git(&mirror, &["symbolic-ref", "HEAD"]), "refs/heads/dev\n");
    // The same refs as `git clone --bare --no-local` with the notes refspec, but the
    // tracked change ref.
    git(
        &root,
        &[
            "clone",
            "-q",
            "--bare",
            "--no-local",
            "-c",
            "remote.origin.fetch=+refs/notes/*:refs/notes/*",
            "up.git",
            "by-git.git",
        ],
    );
    assert_eq!(refs(&mirror), {
        let mut s = refs(&root.join("by-git.git"));
        let change = git(&up, &["rev-parse", "refs/changes/1/1"]);
        s.push_str(&format!("{} refs/changes/1/1 \n", change.trim()));
        let mut lines: Vec<&str> = s.lines().collect();
        lines.sort_by_key(|l| l.split(' ').nth(1).unwrap().to_string());
        lines.join("\n") + "\n"
    });
    // No temporary clone is left, and a second ensure only opens it.
    let names: Vec<String> = std::fs::read_dir(root.join("mirrors"))
        .unwrap()
        .map(|e| e.unwrap().file_name().into_string().unwrap())
        .collect();
    assert_eq!(names, vec!["up".to_string()]);
    assert!(!ensure(&mirror, URL, Cgi::new(&root), &tracked, &Options::DEFAULT).unwrap());
    // exo_git reads it.
    let mut repo = exo_git::Repo::open(&mirror).unwrap();
    let (name, _) = repo.resolve_ref("HEAD").unwrap();
    assert_eq!(name, "refs/heads/dev");
}

#[test]
fn a_fetch_follows_new_moved_and_deleted_refs() {
    if !has_git() {
        return;
    }
    let root = temp_dir("fetch");
    let up = upstream(&root);
    let mirror = root.join("mirror.git");
    let tracked = vec!["refs/changes/1/1".to_string()];
    ensure(&mirror, URL, Cgi::new(&root), &tracked, &Options::DEFAULT).unwrap();
    // Upstream: main moves on, dev is deleted and HEAD names main, light is deleted, v2
    // is new, the change ref is deleted, and a branch is rewritten.
    let work = root.join("work");
    std::fs::write(work.join("a.txt"), "new content\n").unwrap();
    git(&work, &["commit", "-q", "-am", "more"]);
    git(&work, &["push", "-q", "../up.git", "main"]);
    git(&up, &["symbolic-ref", "HEAD", "refs/heads/main"]);
    git(&up, &["branch", "-D", "dev"]);
    git(&up, &["tag", "-d", "light"]);
    git(&up, &["tag", "v2", "main"]);
    git(&up, &["update-ref", "-d", "refs/changes/1/1"]);
    git(&up, &["branch", "rewritten", "main~4"]);
    let packs_before = pack_count(&mirror);
    fetch(&mirror, URL, Cgi::new(&root), &tracked, &Options::DEFAULT).unwrap();
    fsck(&mirror);
    assert_eq!(refs(&mirror), expected(&up, false));
    assert_eq!(git(&mirror, &["symbolic-ref", "HEAD"]), "refs/heads/main\n");
    // One new pack, holding only what was new (the haves left the rest out).
    assert_eq!(pack_count(&mirror), packs_before + 1);
    let count = git(&mirror, &["count-objects", "-v"]);
    assert!(count.contains("packs: 2"), "{count}");
    // Nothing new: no pack, the same refs.
    fetch(&mirror, URL, Cgi::new(&root), &tracked, &Options::DEFAULT).unwrap();
    assert_eq!(pack_count(&mirror), packs_before + 1);
    assert_eq!(refs(&mirror), expected(&up, false));
    // No loose ref is left to hide packed-refs.
    assert_eq!(
        git(&mirror, &["for-each-ref", "--format=%(refname)", "refs/"])
            .lines()
            .count(),
        expected(&up, false).lines().count()
    );
}

fn pack_names(repo: &Path) -> Vec<String> {
    let mut names: Vec<String> = Vec::new();
    for e in std::fs::read_dir(repo.join("objects/pack")).unwrap() {
        let name = e.unwrap().file_name().into_string().unwrap();
        if name.ends_with(".pack") {
            names.push(name);
        }
    }
    names
}

fn pack_count(repo: &Path) -> usize {
    std::fs::read_dir(repo.join("objects/pack"))
        .unwrap()
        .filter(|e| {
            e.as_ref()
                .unwrap()
                .file_name()
                .to_string_lossy()
                .ends_with(".pack")
        })
        .count()
}

#[test]
fn a_mirror_git_cloned_is_fetched_into_and_loses_foreign_refs() {
    if !has_git() {
        return;
    }
    let root = temp_dir("git-cloned");
    let up = upstream(&root);
    // An old mirror that took every ref (refs/pull included), with loose refs.
    git(
        &root,
        &["clone", "-q", "--mirror", "--no-local", "up.git", "old.git"],
    );
    let mirror = root.join("old.git");
    git(&mirror, &["update-ref", "refs/heads/loose", "HEAD"]);
    assert!(refs(&mirror).contains("refs/pull/1/head"));
    fetch(&mirror, URL, Cgi::new(&root), &[], &Options::DEFAULT).unwrap();
    fsck(&mirror);
    assert_eq!(refs(&mirror), expected(&up, false));
}

#[test]
fn a_failed_fetch_leaves_the_refs_and_a_failed_clone_leaves_nothing() {
    if !has_git() {
        return;
    }
    let root = temp_dir("fail");
    let up = upstream(&root);
    let mirror = root.join("m/up");
    // The pack request (the third connection) breaks.
    let mut broken = Cgi::new(&root);
    broken.break_after = Some(2);
    assert!(ensure(&mirror, URL, broken, &[], &Options::DEFAULT).is_err());
    assert!(!mirror.exists());
    assert_eq!(std::fs::read_dir(root.join("m")).unwrap().count(), 0);
    // A leftover of an interrupted clone in another process is removed; another
    // entry with a similar name stays.
    std::fs::create_dir_all(root.join("m/up.cloning-12345/objects")).unwrap();
    std::fs::create_dir_all(root.join("m/up.cloning-x")).unwrap();
    ensure(&mirror, URL, Cgi::new(&root), &[], &Options::DEFAULT).unwrap();
    assert!(!root.join("m/up.cloning-12345").exists());
    assert!(root.join("m/up.cloning-x").exists());
    let before = refs(&mirror);
    let work = root.join("work");
    std::fs::write(work.join("a.txt"), "changed\n").unwrap();
    git(&work, &["commit", "-q", "-am", "x"]);
    git(&work, &["push", "-q", "../up.git", "main"]);
    let mut broken = Cgi::new(&root);
    broken.break_after = Some(2);
    assert!(fetch(&mirror, URL, broken, &[], &Options::DEFAULT).is_err());
    assert_eq!(refs(&mirror), before);
    fsck(&mirror);
    // A pack over the limit is refused, with the refs as they were.
    let small = Options {
        max_pack_bytes: 10,
        ..Options::DEFAULT
    };
    assert!(fetch(&mirror, URL, Cgi::new(&root), &[], &small).is_err());
    assert_eq!(refs(&mirror), before);
    let _ = up;
}

#[test]
fn a_mirror_with_a_foreign_entry_is_refused() {
    if !has_git() {
        return;
    }
    let root = temp_dir("foreign");
    upstream(&root);
    let mirror = root.join("mirror.git");
    ensure(&mirror, URL, Cgi::new(&root), &[], &Options::DEFAULT).unwrap();
    std::fs::write(mirror.join("commondir"), "../elsewhere\n").unwrap();
    assert!(matches!(
        fetch(&mirror, URL, Cgi::new(&root), &[], &Options::DEFAULT),
        Err(exo_fetch::Error::Refused(_))
    ));
}

#[test]
fn an_empty_repository_clones_with_its_unborn_default_branch() {
    if !has_git() {
        return;
    }
    let root = temp_dir("empty");
    git(&root, &["init", "-q", "--bare", "-b", "trunk", "up.git"]);
    let mirror = root.join("mirror.git");
    assert!(ensure(&mirror, URL, Cgi::new(&root), &[], &Options::DEFAULT).unwrap());
    git(
        &root,
        &[
            "clone",
            "-q",
            "--bare",
            "--no-local",
            "up.git",
            "by-git.git",
        ],
    );
    assert_eq!(
        git(&mirror, &["symbolic-ref", "HEAD"]),
        "refs/heads/trunk\n"
    );
    assert_eq!(
        git(&root.join("by-git.git"), &["symbolic-ref", "HEAD"]),
        "refs/heads/trunk\n"
    );
    assert_eq!(refs(&mirror), "");
    fsck(&mirror);
}

#[test]
fn packs_are_merged_once_there_are_enough_and_the_mirror_stays_whole() {
    if !has_git() {
        return;
    }
    let root = temp_dir("merge");
    let up = upstream(&root);
    let mirror = root.join("mirror.git");
    let options = Options {
        merge_packs_at: 4,
        ..Options::DEFAULT
    };
    ensure(&mirror, URL, Cgi::new(&root), &[], &options).unwrap();
    let clone_pack = pack_names(&mirror);
    // A pack git writes that repeats objects the mirror has, so that a merge meets the
    // same object twice.
    let listed = git(&mirror, &["rev-list", "--objects", "main~2"]);
    let out = Command::new("git")
        .args(["pack-objects", "-q", "objects/pack/pack"])
        .current_dir(&mirror)
        .env("GIT_CONFIG_GLOBAL", "/dev/null")
        .env("GIT_CONFIG_NOSYSTEM", "1")
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .spawn()
        .and_then(|mut child| {
            child.stdin.take().unwrap().write_all(listed.as_bytes())?;
            child.wait_with_output()
        })
        .unwrap();
    assert!(out.status.success());
    assert_eq!(pack_count(&mirror), 2);
    let mut git_pack = pack_names(&mirror);
    git_pack.retain(|p| !clone_pack.contains(p));
    assert_eq!(git_pack.len(), 1);
    let work = root.join("work");
    let mut merged_once = false;
    for i in 0..8 {
        std::fs::write(work.join("a.txt"), format!("round {i}\n")).unwrap();
        git(&work, &["commit", "-q", "-am", &format!("round {i}")]);
        git(&work, &["push", "-q", "../up.git", "main"]);
        let before = pack_count(&mirror);
        fetch(&mirror, URL, Cgi::new(&root), &[], &options).unwrap();
        let after = pack_count(&mirror);
        if after <= before {
            merged_once = true;
        }
        assert!(after <= 4, "{after} packs after round {i}");
        fsck(&mirror);
        assert_eq!(refs(&mirror), expected(&up, false));
    }
    assert!(merged_once);
    // The pack git wrote (with its reverse index) was merged into another, with its
    // derived files.
    let left = pack_names(&mirror);
    assert!(!left.contains(&git_pack[0]), "{left:?}");
    let stem = git_pack[0].strip_suffix(".pack").unwrap();
    for ext in ["idx", "rev"] {
        assert!(!mirror.join(format!("objects/pack/{stem}.{ext}")).exists());
    }
    // The merged pack kept both copies of the repeated objects, each in the index.
    let mut entries = 0;
    for e in std::fs::read_dir(mirror.join("objects/pack")).unwrap() {
        let name = e.unwrap().file_name().into_string().unwrap();
        if let Some(stem) = name.strip_suffix(".pack") {
            let shown = git(
                &mirror,
                &["verify-pack", "-v", &format!("objects/pack/{stem}.idx")],
            );
            entries += shown
                .lines()
                .filter(|l| l.len() > 40 && l.as_bytes()[40] == b' ')
                .count();
        }
    }
    let unique = git(&mirror, &["rev-list", "--objects", "--all"])
        .lines()
        .count();
    assert!(entries > unique, "{entries} entries, {unique} objects");
    // exo_git reads every object through the merged packs.
    let mut repo = exo_git::Repo::open(&mirror).unwrap();
    for line in git(&mirror, &["rev-list", "--objects", "--all"]).lines() {
        let id = exo_git::Oid::from_hex(line.split(' ').next().unwrap()).unwrap();
        repo.read_object_verified(&id).unwrap();
    }
}

#[test]
fn a_detached_remote_head_is_cloned_as_git_clones_it() {
    if !has_git() {
        return;
    }
    let root = temp_dir("detached");
    let up = upstream(&root);
    // HEAD names a commit no ref reaches.
    let tree = git(&up, &["rev-parse", "main^{tree}"]);
    let lone = git(&up, &["commit-tree", "-m", "lone", tree.trim()]);
    git(&up, &["update-ref", "--no-deref", "HEAD", lone.trim()]);
    let mirror = root.join("mirror.git");
    assert!(ensure(&mirror, URL, Cgi::new(&root), &[], &Options::DEFAULT).unwrap());
    git(
        &root,
        &[
            "clone",
            "-q",
            "--bare",
            "--no-local",
            "up.git",
            "by-git.git",
        ],
    );
    let by_git = root.join("by-git.git");
    assert_eq!(
        std::fs::read_to_string(mirror.join("HEAD")).unwrap(),
        format!("{}\n", lone.trim())
    );
    assert_eq!(
        git(&mirror, &["rev-parse", "HEAD"]),
        git(&by_git, &["rev-parse", "HEAD"])
    );
    assert_eq!(refs(&mirror), expected(&up, false));
    fsck(&mirror);
    // A fetch leaves HEAD as it is when the remote names no branch, as the reference
    // does.
    fetch(&mirror, URL, Cgi::new(&root), &[], &Options::DEFAULT).unwrap();
    assert_eq!(git(&mirror, &["rev-parse", "HEAD"]), lone);
}

/// Starts a `git update-ref -d` of a packed ref in `mirror`, with a hook that holds it
/// while it has `packed-refs.lock`, and returns once it has. The hook runs `hold`.
#[cfg(unix)]
fn git_with_the_lock(mirror: &Path, branch: &str, hold: &str) -> std::process::Child {
    use std::os::unix::fs::PermissionsExt;
    use std::os::unix::process::CommandExt;
    let hook = mirror.join("hooks/reference-transaction");
    std::fs::create_dir_all(hook.parent().unwrap()).unwrap();
    let script = format!("#!/bin/sh\n[ \"$1\" != prepared ] || {{ {hold}; }}\n");
    std::fs::write(&hook, script).unwrap();
    std::fs::set_permissions(&hook, std::fs::Permissions::from_mode(0o755)).unwrap();
    let child = Command::new("git")
        .args(["update-ref", "-d", branch])
        .current_dir(mirror)
        .env("GIT_CONFIG_GLOBAL", "/dev/null")
        .env("GIT_CONFIG_NOSYSTEM", "1")
        .process_group(0)
        .spawn()
        .unwrap();
    let start = std::time::Instant::now();
    while !mirror.join("packed-refs.lock").exists() {
        assert!(start.elapsed().as_secs() < 30, "git took no lock");
        std::thread::sleep(std::time::Duration::from_millis(1));
    }
    child
}

/// A fetch waits for a git that is writing the mirror's refs, and gets over the lock of
/// one that was killed there, as 0.1.0's was when its client was killed in a sync.
#[cfg(unix)]
#[test]
fn a_fetch_waits_for_a_git_and_gets_over_one_that_was_killed() {
    if !has_git() {
        return;
    }
    let root = temp_dir("locked");
    let up = upstream(&root);
    let mirror = root.join("mirror.git");
    let get = || fetch(&mirror, URL, Cgi::new(&root), &[], &Options::DEFAULT);
    ensure(&mirror, URL, Cgi::new(&root), &[], &Options::DEFAULT).unwrap();
    let want = expected(&up, false);
    assert_eq!(refs(&mirror), want);
    let lock = mirror.join("packed-refs.lock");

    let mut alive = git_with_the_lock(&mirror, "refs/heads/main", "sleep 2");
    get().unwrap();
    // git ended by itself, with its lock: it fails when that is gone.
    assert!(alive.wait().unwrap().success());
    assert!(!lock.exists());
    assert_eq!(refs(&mirror), want);

    let mut killed = git_with_the_lock(&mirror, "refs/heads/main", "sleep 60");
    let group = format!("-{}", killed.id());
    let kill = Command::new("kill").args(["-KILL", "--", &group]).status();
    assert!(kill.unwrap().success());
    assert!(!killed.wait().unwrap().success());
    assert!(lock.exists(), "a killed git leaves its lock");
    std::fs::remove_dir_all(mirror.join("hooks")).unwrap();
    get().unwrap();
    assert!(!lock.exists() && !mirror.join("packed-refs.new").exists());
    assert_eq!(refs(&mirror), want);
    fsck(&mirror);
    git(&mirror, &["pack-refs", "--all"]);
    std::fs::remove_dir_all(&root).unwrap();
}
