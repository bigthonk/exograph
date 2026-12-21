//! Tests against repositories that the system `git` builds at test time.
//!
//! **cargo only.** These start processes (`std::process::Command`), which Rattle cannot
//! do. They are an integration test, outside `src/`, so Rattle never reads them (its
//! rules take only `src/**`); `src/tests_pure.rs` and `src/tests_hostile.rs` cover the
//! parsing layers on embedded bytes under both toolchains.

use exo_git::*;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU32, Ordering};

static NEXT: AtomicU32 = AtomicU32::new(0);

/// A directory under the system's temporary directory, removed when dropped.
pub(crate) struct TempDir(pub(crate) PathBuf);

impl TempDir {
    fn new(tag: &str) -> TempDir {
        let n = NEXT.fetch_add(1, Ordering::SeqCst);
        let dir = std::env::temp_dir().join(format!("exo_git-it-{}-{tag}-{n}", std::process::id()));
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
use std::collections::{BTreeMap, BTreeSet};
use std::io::Write;
use std::path::Path;
use std::process::{Command, Stdio};

fn git_command(dir: &Path) -> Command {
    let mut cmd = Command::new("git");
    cmd.current_dir(dir)
        .env_clear()
        .env("PATH", std::env::var_os("PATH").unwrap_or_default())
        .env("HOME", dir)
        .env("GIT_CONFIG_GLOBAL", "/dev/null")
        .env("GIT_CONFIG_SYSTEM", "/dev/null")
        .env("GIT_CONFIG_NOSYSTEM", "1")
        .env("GIT_OPTIONAL_LOCKS", "0")
        .env("GIT_AUTHOR_NAME", "Ada Author")
        .env("GIT_AUTHOR_EMAIL", "ada@example.com")
        .env("GIT_COMMITTER_NAME", "Carl Committer")
        .env("GIT_COMMITTER_EMAIL", "carl@example.com");
    cmd
}

/// Runs git in `dir` and returns its standard output. Panics when git fails.
pub(crate) fn git_in(dir: &Path, args: &[&str], input: Option<&[u8]>, date: u64) -> Vec<u8> {
    let mut cmd = git_command(dir);
    if date > 0 {
        cmd.env("GIT_AUTHOR_DATE", format!("{date} +0130"))
            .env("GIT_COMMITTER_DATE", format!("{} -0700", date + 5));
    }
    cmd.args(args)
        .stdin(if input.is_some() {
            Stdio::piped()
        } else {
            Stdio::null()
        })
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    let mut child = cmd.spawn().expect("git is installed");
    let writer = input.map(|bytes| {
        let mut stdin = child.stdin.take().unwrap();
        let bytes = bytes.to_vec();
        std::thread::spawn(move || {
            let _ = stdin.write_all(&bytes);
        })
    });
    let out = child.wait_with_output().unwrap();
    if let Some(w) = writer {
        w.join().unwrap();
    }
    assert!(
        out.status.success(),
        "git {args:?}: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    out.stdout
}

/// A working tree that git builds.
pub(crate) struct Work {
    pub(crate) tmp: TempDir,
    clock: u64,
}

impl Work {
    pub(crate) fn init(tag: &str) -> Work {
        let tmp = TempDir::new(tag);
        let w = Work {
            tmp,
            clock: 1_700_000_000,
        };
        w.git(&["init", "--quiet", "--initial-branch=main"]);
        w.git(&["config", "gc.auto", "0"]);
        w.git(&["config", "core.autocrlf", "false"]);
        w
    }

    pub(crate) fn dir(&self) -> &Path {
        &self.tmp.0
    }

    pub(crate) fn git(&self, args: &[&str]) -> String {
        String::from_utf8(git_in(self.dir(), args, None, self.clock)).unwrap()
    }

    fn git_bytes(&self, args: &[&str]) -> Vec<u8> {
        git_in(self.dir(), args, None, self.clock)
    }

    fn git_input(&self, args: &[&str], input: &[u8]) -> String {
        String::from_utf8(git_in(self.dir(), args, Some(input), self.clock)).unwrap()
    }

    fn write(&self, path: &str, content: &[u8]) {
        let full = self.dir().join(path);
        std::fs::create_dir_all(full.parent().unwrap()).unwrap();
        std::fs::write(full, content).unwrap();
    }

    pub(crate) fn commit(&mut self, message: &str) -> Oid {
        self.clock += 100;
        self.git(&["add", "-A"]);
        self.git(&["commit", "--quiet", "--allow-empty", "-m", message]);
        self.rev("HEAD")
    }

    pub(crate) fn rev(&self, rev: &str) -> Oid {
        Oid::from_hex(self.git(&["rev-parse", "--verify", rev]).trim()).unwrap()
    }

    pub(crate) fn repo(&self) -> Repo {
        Repo::open(self.dir()).unwrap()
    }
}

/// A text of `lines` numbered lines, with `marker` on every 7th: similar enough
/// between versions that git stores them as deltas.
fn prose(lines: usize, marker: &str) -> Vec<u8> {
    let mut s = String::new();
    for i in 0..lines {
        if i % 7 == 0 {
            s.push_str(&format!("line {i}: {marker}\n"));
        } else {
            s.push_str(&format!(
                "line {i}: the quick brown fox jumps over the lazy dog\n"
            ));
        }
    }
    s.into_bytes()
}

/// A history with what the reader has to cope with: nested directories, a symbolic
/// link, an executable, binary content, a file that becomes a directory, deletions,
/// a merge, tags of every kind, and a commit with `gpgsig` and `encoding` headers.
pub(crate) fn history(tag: &str) -> Work {
    let mut w = Work::init(tag);
    w.write("README.md", b"# fixture\n");
    w.write("src/lib.rs", &prose(200, "one"));
    w.write("src/deep/a/b/c/d/e/f/leaf.txt", b"leaf\n");
    w.write("bin/tool.sh", b"#!/bin/sh\necho hi\n");
    w.write("data/blob.bin", &[0u8, 159, 146, 150, 255, 254, 0, 1, 2, 3]);
    w.write("thing", b"a file that becomes a directory\n");
    w.write("empty", b"");
    w.commit("one");
    {
        use std::os::unix::fs::PermissionsExt;
        let tool = w.dir().join("bin/tool.sh");
        std::fs::set_permissions(tool, std::fs::Permissions::from_mode(0o755)).unwrap();
    }
    std::os::unix::fs::symlink("README.md", w.dir().join("link")).unwrap();
    w.commit("two: a link and an executable");
    w.git(&["tag", "light"]);
    w.git(&["tag", "-a", "-m", "an annotated tag", "v1"]);
    w.git(&["tag", "-a", "-m", "a tag of a tag", "nested", "v1"]);
    w.write("src/lib.rs", &prose(200, "two"));
    std::fs::remove_file(w.dir().join("thing")).unwrap();
    w.write("thing/inside.txt", b"now a directory\n");
    w.commit("three: file to directory");
    w.git(&["checkout", "--quiet", "-b", "side"]);
    w.write("src/side.rs", &prose(120, "side"));
    w.write("src/lib.rs", &prose(210, "two"));
    w.commit("four: on the side");
    w.git(&["checkout", "--quiet", "main"]);
    std::fs::remove_file(w.dir().join("data/blob.bin")).unwrap();
    std::fs::remove_file(w.dir().join("link")).unwrap();
    w.write("link", b"a link that became a file\n");
    w.write("src/deep/a/b/c/d/e/f/leaf.txt", b"leaf, changed\n");
    w.commit("five: deletions and a type change");
    w.clock += 100;
    w.git(&[
        "merge",
        "--quiet",
        "--no-ff",
        "-m",
        "six: merge side",
        "side",
    ]);
    w.git(&["tag", "merged"]);
    for i in 0..6 {
        w.write("src/lib.rs", &prose(200 + i, &format!("round {i}")));
        w.write(&format!("notes/n{i}.md"), format!("note {i}\n").as_bytes());
        w.commit(&format!("round {i}"));
    }
    // A commit with headers git itself does not write without a key: a signature that
    // spans lines, a mergetag-like header, and an encoding.
    let head = w.rev("HEAD");
    let tree = w.rev("HEAD^{tree}");
    // The name is Latin-1, as the `encoding` header says: 0xEB is e with a diaeresis.
    let mut raw: Vec<u8> = format!("tree {tree}\nparent {head}\n").into_bytes();
    w.clock += 100;
    raw.extend_from_slice(b"author Zo\xeb <zoe@example.com> ");
    raw.extend_from_slice(format!("{} +0530\n", w.clock).as_bytes());
    raw.extend_from_slice(b"committer Zo\xeb <zoe@example.com> ");
    raw.extend_from_slice(format!("{} -0800\n", w.clock + 5).as_bytes());
    raw.extend_from_slice(
        b"gpgsig -----BEGIN PGP SIGNATURE-----\n \n iQEzBAABCAAdFiEE\n =abcd\n -----END PGP SIGNATURE-----\n",
    );
    raw.extend_from_slice(b"encoding ISO-8859-1\n\nsigned: a message\n\nwith a body\n");
    let signed = w.git_input(&["hash-object", "-t", "commit", "-w", "--stdin"], &raw);
    w.git(&["update-ref", "refs/heads/main", signed.trim()]);
    w.git(&["reset", "--quiet", "--hard"]);
    w.git(&["branch", "feature/nested/name", "HEAD~3"]);
    w
}

/// Every object git knows in `dir`: id, then (type, content).
fn all_objects(w: &Work) -> BTreeMap<String, (String, Vec<u8>)> {
    let out = w.git_bytes(&["cat-file", "--batch-all-objects", "--batch"]);
    parse_batch(&out)
}

/// Parses `git cat-file --batch` output: `<id> <type> <size>\n<content>\n`, repeated.
pub(crate) fn parse_batch(out: &[u8]) -> BTreeMap<String, (String, Vec<u8>)> {
    let mut objects = BTreeMap::new();
    let mut pos = 0;
    while pos < out.len() {
        let nl = pos + out[pos..].iter().position(|b| *b == b'\n').unwrap();
        let header = std::str::from_utf8(&out[pos..nl]).unwrap();
        let parts: Vec<&str> = header.split(' ').collect();
        assert_eq!(parts.len(), 3, "{header}");
        let size: usize = parts[2].parse().unwrap();
        let body = out[nl + 1..nl + 1 + size].to_vec();
        objects.insert(parts[0].to_string(), (parts[1].to_string(), body));
        pos = nl + 1 + size + 1;
    }
    objects
}

fn commits_of(w: &Work) -> Vec<Oid> {
    w.git(&["rev-list", "--all"])
        .lines()
        .map(|l| Oid::from_hex(l).unwrap())
        .collect()
}

/// Compares everything the reader says about `w` with what git says.
fn check_against_git(w: &Work, state: &str) {
    let mut repo = w.repo();

    // Every object: type, size and content, and the id by hashing.
    let objects = all_objects(w);
    assert!(objects.len() > 60, "{state}: {} objects", objects.len());
    for (hex, (kind, body)) in &objects {
        let id = Oid::from_hex(hex).unwrap();
        let (k, size) = repo.object_header(&id).unwrap().unwrap();
        assert_eq!(k.name(), kind, "{state}: kind of {hex}");
        assert_eq!(size, body.len() as u64, "{state}: size of {hex}");
        let (k, data) = repo.read_object_verified(&id).unwrap();
        assert_eq!(k.name(), kind, "{state}: kind of {hex}");
        assert!(data == *body, "{state}: content of {hex}");
        // And again, now that the delta-base cache is warm.
        assert!(
            repo.read_object(&id).unwrap().1 == *body,
            "{state}: {hex} again"
        );
    }

    let commits = commits_of(w);
    for c in &commits {
        // Tree listings.
        let mut want: Vec<(Vec<u8>, u32, String)> = Vec::new();
        let hex = c.to_hex();
        for row in w
            .git_bytes(&["ls-tree", "-r", "-z", &hex])
            .split(|b| *b == 0)
        {
            if row.is_empty() {
                continue;
            }
            let tab = row.iter().position(|b| *b == b'\t').unwrap();
            let meta: Vec<&str> = std::str::from_utf8(&row[..tab])
                .unwrap()
                .split(' ')
                .collect();
            want.push((
                row[tab + 1..].to_vec(),
                u32::from_str_radix(meta[0], 8).unwrap(),
                meta[2].to_string(),
            ));
        }
        want.sort();
        let listing = repo.list_files(c).unwrap();
        assert_eq!(listing.skipped_malformed, 0);
        let got: Vec<(Vec<u8>, u32, String)> = listing
            .entries
            .iter()
            .map(|e| (e.path.clone(), e.mode, e.oid.to_hex()))
            .collect();
        assert_eq!(got, want, "{state}: files of {hex}");
        // Every listed path is found by lookup, with the same answer.
        for e in &listing.entries {
            let found = repo.entry_at(c, &e.path).unwrap().unwrap();
            assert_eq!((found.mode, found.oid), (e.mode, e.oid));
        }
        assert!(repo.entry_at(c, b"no/such/path").unwrap().is_none());

        // The commit itself, against git's own rendering of it.
        let parsed = repo.commit(c).unwrap();
        let shown = w.git(&[
            "show",
            "-s",
            "--format=%T%n%P%n%an%n%ae%n%at%n%cn%n%ce%n%ct",
            &hex,
        ]);
        let lines: Vec<&str> = shown.lines().collect();
        assert_eq!(parsed.tree.to_hex(), lines[0]);
        let parents: Vec<String> = parsed.parents.iter().map(Oid::to_hex).collect();
        assert_eq!(parents.join(" "), lines[1]);
        let (a, k) = (parsed.author().unwrap(), parsed.committer().unwrap());
        // git shows names in UTF-8 whatever the commit's encoding; this reader gives
        // the bytes as stored.
        if parsed.encoding.is_none() {
            assert_eq!(String::from_utf8_lossy(&a.name), lines[2]);
            assert_eq!(String::from_utf8_lossy(&k.name), lines[5]);
        }
        assert_eq!(String::from_utf8_lossy(&a.email), lines[3]);
        assert_eq!(a.time.to_string(), lines[4]);
        assert_eq!(String::from_utf8_lossy(&k.email), lines[6]);
        assert_eq!(k.time.to_string(), lines[7]);

        // Diffs against each parent, and against the empty tree for a root.
        let empty = "4b825dc642cb6eb9a060e54bf8d69288fbee4904".to_string();
        let mut bases: Vec<(Option<Oid>, String)> = parsed
            .parents
            .iter()
            .map(|p| (Some(*p), p.to_hex()))
            .collect();
        if bases.is_empty() {
            bases.push((None, empty));
        }
        for (base, base_hex) in &bases {
            let raw = w.git_bytes(&[
                "diff-tree",
                "-r",
                "--no-renames",
                "--raw",
                "-z",
                "--no-abbrev",
                base_hex,
                &hex,
            ]);
            let fields: Vec<&[u8]> = raw.split(|b| *b == 0).filter(|f| !f.is_empty()).collect();
            let mut want: Vec<(Vec<u8>, String)> = Vec::new();
            for pair in fields.chunks(2) {
                want.push((
                    pair[1].to_vec(),
                    String::from_utf8(pair[0].to_vec()).unwrap(),
                ));
            }
            want.sort();
            let zeros = "0".repeat(40);
            let got: Vec<(Vec<u8>, String)> = repo
                .diff_commits(base.as_ref(), c, false)
                .unwrap()
                .iter()
                .map(|ch| {
                    (
                        ch.path.clone(),
                        format!(
                            ":{:06o} {:06o} {} {} {}",
                            ch.old_mode.unwrap_or(0),
                            ch.new_mode.unwrap_or(0),
                            ch.old.map_or(zeros.clone(), |o| o.to_hex()),
                            ch.new.map_or(zeros.clone(), |o| o.to_hex()),
                            ch.status.letter()
                        ),
                    )
                })
                .collect();
            assert_eq!(got, want, "{state}: diff {base_hex}..{hex}");
        }
        if let Some((first, _)) = bases.first() {
            assert_eq!(
                repo.changes(c, false).unwrap(),
                repo.diff_commits(first.as_ref(), c, false).unwrap()
            );
        }
    }

    // Refs, and the walks from each.
    let mut want_refs: Vec<(String, Oid)> = Vec::new();
    for line in w
        .git(&["for-each-ref", "--format=%(refname) %(objectname)"])
        .lines()
    {
        let (name, id) = line.split_once(' ').unwrap();
        want_refs.push((name.to_string(), Oid::from_hex(id).unwrap()));
    }
    assert_eq!(repo.list_refs("refs/").unwrap(), want_refs, "{state}: refs");
    assert!(want_refs.len() >= 6);
    for (name, _) in &want_refs {
        let tip = w.rev(&format!("{name}^{{commit}}"));
        assert_eq!(
            repo.resolve_ref(name).unwrap(),
            (name.clone(), tip),
            "{state}: {name}"
        );
        let want: Vec<Oid> = w
            .git(&["rev-list", "--first-parent", name])
            .lines()
            .map(|l| Oid::from_hex(l).unwrap())
            .collect();
        let chain = repo.first_parent_chain(&tip, None, usize::MAX).unwrap();
        assert_eq!(chain.commits, want, "{state}: first parents of {name}");
        assert!(!chain.reached_stop && !chain.truncated);
        let short = repo.first_parent_chain(&tip, None, 2).unwrap();
        assert_eq!(short.commits, want[..2.min(want.len())]);
        assert_eq!(short.truncated, want.len() > 2);
        if let Some(stop) = want.get(3) {
            let chain = repo
                .first_parent_chain(&tip, Some(stop), usize::MAX)
                .unwrap();
            assert_eq!(chain.commits, want[..3]);
            assert!(chain.reached_stop);
        }

        let all: Vec<Oid> = w
            .git(&["rev-list", name])
            .lines()
            .map(|l| Oid::from_hex(l).unwrap())
            .collect();
        let walk = repo.ancestry(&[tip], &[], usize::MAX).unwrap();
        assert!(!walk.truncated);
        let got: BTreeSet<Oid> = walk.commits.iter().copied().collect();
        assert_eq!(got.len(), walk.commits.len(), "no commit twice");
        assert_eq!(
            got,
            all.iter().copied().collect::<BTreeSet<Oid>>(),
            "{state}: {name}"
        );
        let times: Vec<i64> = walk
            .commits
            .iter()
            .map(|c| repo.commit(c).unwrap().time())
            .collect();
        assert!(
            times.windows(2).all(|p| p[0] >= p[1]),
            "newest first: {times:?}"
        );
        let cut = repo.ancestry(&[tip], &[], 3).unwrap();
        assert_eq!(cut.commits, walk.commits[..3.min(walk.commits.len())]);
        assert_eq!(cut.truncated, walk.commits.len() > 3);
    }

    // Walks with hidden commits, and ancestry, for every pair of refs.
    for (a, a_id) in &want_refs {
        for (b, b_id) in &want_refs {
            let want: BTreeSet<Oid> = w
                .git(&["rev-list", a, &format!("^{b}")])
                .lines()
                .map(|l| Oid::from_hex(l).unwrap())
                .collect();
            let (ta, tb) = (
                repo.peel_to_commit(a_id).unwrap(),
                repo.peel_to_commit(b_id).unwrap(),
            );
            let got = repo.ancestry(&[ta], &[tb], usize::MAX).unwrap();
            let got: BTreeSet<Oid> = got.commits.into_iter().collect();
            assert_eq!(got, want, "{state}: {a} ^{b}");
            let is = git_command(w.dir())
                .args(["merge-base", "--is-ancestor", &tb.to_hex(), &ta.to_hex()])
                .status()
                .unwrap()
                .success();
            assert_eq!(
                repo.is_ancestor(&tb, &ta, usize::MAX).unwrap(),
                is,
                "{b} in {a}"
            );
        }
    }

    // Revisions.
    let head = w.rev("HEAD");
    let hex = head.to_hex();
    let tag_object = w.rev("refs/tags/v1").to_hex();
    let revs: Vec<String> = [
        "HEAD",
        "@",
        "main",
        "heads/main",
        "refs/heads/main",
        "side",
        "v1",
        "tags/v1",
        "light",
        "nested",
        "feature/nested/name",
        "HEAD~1",
        "HEAD~3",
        "HEAD^",
        "HEAD^^",
        "merged^2",
        "merged^1",
        "merged^0",
        "merged~2^",
        "v1^{}",
        "v1^{commit}",
        "v1^{tree}",
        "nested^{tag}",
        "nested^{}",
        "HEAD^{tree}",
        "v1~1",
        "HEAD^0",
        "HEAD~0",
        "v1^{object}",
    ]
    .iter()
    .map(|s| s.to_string())
    .chain([
        hex.clone(),
        hex.to_uppercase(),
        hex[..7].to_string(),
        hex[..4].to_string(),
        hex[..12].to_uppercase(),
        hex[..39].to_string(),
        format!("v1-3-g{}", &hex[..8]),
        format!("{}^", &hex[..10]),
        tag_object.clone(),
        format!("{}^{{commit}}", &tag_object[..9]),
    ])
    .collect();
    for rev in &revs {
        assert_eq!(
            repo.rev_parse(rev).unwrap(),
            w.rev(rev),
            "{state}: rev {rev}"
        );
    }
    for rev in [
        "nope",
        "HEAD^5",
        "HEAD~500",
        "zzzz",
        "refs/heads/",
        "HEAD^{tag}",
        "config",
    ] {
        assert!(
            matches!(repo.rev_parse(rev), Err(Error::NotFound(_))),
            "{state}: {rev}: {:?}",
            repo.rev_parse(rev)
        );
    }
    for rev in [
        "../config",
        "HEAD@{1}",
        "main..side",
        ":/fix",
        "HEAD:README.md",
        "HEAD^{/round}",
    ] {
        assert!(
            matches!(repo.rev_parse(rev), Err(Error::Unsupported(_))),
            "{rev}"
        );
    }

    // The reference's `resolve_rev` and `resolve_ref` cases.
    let c1 = w.rev("v1^{commit}");
    for name in ["light", "v1", "nested", "refs/tags/v1", "tags/light"] {
        let (full, commit) = repo.resolve_ref(name).unwrap();
        assert_eq!(commit, c1, "{name}");
        assert!(full.starts_with("refs/tags/"), "{name}");
        assert_eq!(repo.resolve_rev(name).unwrap(), c1, "{name}");
    }
    assert_eq!(
        repo.resolve_ref("HEAD").unwrap(),
        ("refs/heads/main".to_string(), head)
    );
    assert_eq!(repo.resolve_rev(&tag_object).unwrap(), c1);
    assert_eq!(repo.resolve_rev(&tag_object[..10]).unwrap(), c1);
    assert!(!repo.has_commit(&Oid::from_hex(&tag_object).unwrap()));
    assert!(repo.has_commit(&head));
    for len in [7, 8, 20, 39, 40] {
        assert_eq!(repo.resolve_rev(&hex[..len]).unwrap(), head, "{len}");
    }
    assert_eq!(
        repo.resolve_rev(&format!("  {}\n", &hex[..9])).unwrap(),
        head
    );
    let tree = repo.commit(&head).unwrap().tree.to_hex();
    let zeros = "0".repeat(40);
    for bad in [
        "",
        "nope",
        &hex[..1],
        &hex[..4],
        &hex[..6],
        "0000000",
        &zeros,
        "abcdef0",
        &tree,
        &tree[..12],
    ] {
        assert!(
            matches!(repo.resolve_rev(bad), Err(Error::NotFound(_))),
            "{state}: {bad:?}: {:?}",
            repo.resolve_rev(bad)
        );
    }
    let blob = repo.entry_at(&head, b"README.md").unwrap().unwrap().oid;
    assert_eq!(repo.blob(&blob).unwrap(), b"# fixture\n");
    assert_eq!(repo.blob_size(&blob).unwrap(), 10);
    assert!(matches!(repo.blob(&head), Err(Error::NotFound(_))));
    assert!(matches!(repo.commit(&blob), Err(Error::NotFound(_))));
    assert!(matches!(
        repo.blob(&Oid::from_hex(&zeros).unwrap()),
        Err(Error::NotFound(_))
    ));
}

/// How many entries of each kind the packs of `w` hold: (whole, ofs deltas, ref deltas).
fn pack_census(w: &Work) -> (usize, usize, usize) {
    let pack_dir = w.dir().join(".git/objects/pack");
    let mut census = (0, 0, 0);
    for entry in std::fs::read_dir(pack_dir).unwrap() {
        let path = entry.unwrap().path();
        if path.extension().and_then(|e| e.to_str()) != Some("idx") {
            continue;
        }
        let index = Index::parse(std::fs::read(&path).unwrap(), HashKind::Sha1).unwrap();
        let pack = std::fs::read(path.with_extension("pack")).unwrap();
        assert_eq!(u64::from(parse_pack_header(&pack).unwrap()), index.count());
        assert_eq!(index.pack_checksum().unwrap(), &pack[pack.len() - 20..]);
        let offsets = index.sorted_offsets(pack.len() as u64 - 20).unwrap();
        for i in 0..index.count() {
            let at = index.offset_at(i).unwrap() as usize;
            let next = offsets.iter().find(|o| **o > at as u64).copied();
            let end = next.unwrap_or(pack.len() as u64 - 20) as usize;
            assert_eq!(
                index.crc_at(i).unwrap(),
                exo_inflate::crc32(&pack[at..end]),
                "the index's CRC is of the packed entry"
            );
            match parse_entry_header(&pack[at..], HashKind::Sha1)
                .unwrap()
                .kind
            {
                EntryKind::Base(_) => census.0 += 1,
                EntryKind::OfsDelta { .. } => census.1 += 1,
                EntryKind::RefDelta { .. } => census.2 += 1,
            }
        }
    }
    census
}

#[test]
fn a_loose_only_repository_reads_as_git_reads_it() {
    let w = history("loose");
    assert_eq!(pack_census(&w), (0, 0, 0));
    assert_eq!(w.repo().odb().pack_count(), 0);
    check_against_git(&w, "loose");
}

#[test]
fn a_repository_after_gc_reads_as_git_reads_it() {
    let w = history("gc");
    w.git(&["gc", "--quiet", "--aggressive", "--prune=now"]);
    assert!(w.dir().join(".git/packed-refs").is_file());
    assert!(
        !w.dir().join(".git/refs/tags/v1").exists(),
        "the refs are packed"
    );
    let (whole, ofs, refd) = pack_census(&w);
    assert!(whole > 0 && ofs > 5 && refd == 0, "{whole} {ofs} {refd}");
    check_against_git(&w, "gc");
    // The packed tag carries its peeled commit.
    let packed = std::fs::read(w.dir().join(".git/packed-refs")).unwrap();
    let refs = parse_packed_refs(&packed).unwrap();
    let v1 = refs.iter().find(|r| r.name == "refs/tags/v1").unwrap();
    assert_eq!(v1.peeled, Some(w.rev("v1^{commit}")));
    assert_eq!(v1.oid, w.rev("refs/tags/v1"));
    assert!(
        refs.iter()
            .find(|r| r.name == "refs/heads/main")
            .unwrap()
            .peeled
            .is_none()
    );
}

#[test]
fn ref_deltas_read_as_git_reads_them() {
    let w = history("refdelta");
    w.git(&[
        "-c",
        "repack.useDeltaBaseOffset=false",
        "repack",
        "-a",
        "-d",
        "-f",
        "-q",
        "--depth=50",
        "--window=50",
    ]);
    let (whole, ofs, refd) = pack_census(&w);
    assert!(whole > 0 && ofs == 0 && refd > 5, "{whole} {ofs} {refd}");
    check_against_git(&w, "ref deltas");
}

#[test]
fn several_packs_loose_objects_and_a_loose_ref_over_a_packed_one() {
    let mut w = history("multi");
    w.git(&["repack", "-d", "-q"]);
    w.git(&["pack-refs", "--all"]);
    for i in 0..3 {
        w.write("src/lib.rs", &prose(220 + i, "later"));
        w.commit(&format!("later {i}"));
    }
    w.git(&["repack", "-q"]);
    // And some objects left loose, with a loose `main` newer than the packed one.
    w.write("src/lib.rs", &prose(230, "last"));
    w.write("loose.txt", b"loose\n");
    w.commit("last");
    let mut repo = w.repo();
    assert_eq!(repo.odb().pack_count(), 2);
    let (_, ofs, _) = pack_census(&w);
    assert!(ofs > 0);
    check_against_git(&w, "two packs and loose");
    // `repack` without `-d` leaves the packed objects loose as well: one object in two
    // places is still one object.
    let hex = w.rev("HEAD~1").to_hex();
    assert_eq!(repo.rev_parse(&hex[..8]).unwrap(), w.rev("HEAD~1"));
}

#[test]
fn a_reader_sees_packs_and_refs_written_after_it_opened() {
    let mut w = history("refresh");
    let mut repo = w.repo();
    let before = repo.resolve_ref("HEAD").unwrap().1;
    w.write("new.txt", b"new\n");
    let after = w.commit("after the reader opened");
    w.git(&["gc", "--quiet", "--prune=now"]);
    assert_ne!(before, after);
    assert_eq!(repo.resolve_ref("HEAD").unwrap().1, after);
    assert_eq!(repo.commit(&after).unwrap().parents, [before]);
    let new = repo.entry_at(&after, b"new.txt").unwrap().unwrap().oid;
    assert_eq!(repo.blob(&new).unwrap(), b"new\n");
    // A reader that has not opened the pack yet when a second gc replaces it.
    let mut lazy = w.repo();
    // A second gc after another commit replaces the pack the reader has open.
    w.write("new.txt", b"newer\n");
    let last = w.commit("again");
    w.git(&["gc", "--quiet", "--prune=now"]);
    assert_eq!(repo.resolve_rev("main").unwrap(), last);
    assert!(
        lazy.has_commit(&before),
        "the pack this reader knew is gone; it looks again"
    );
    assert_eq!(lazy.commit(&after).unwrap().parents, [before]);
    let mut lazy = Repo::open(w.dir()).unwrap();
    w.write("new.txt", b"newest\n");
    w.commit("once more");
    w.git(&["gc", "--quiet", "--prune=now"]);
    assert_eq!(lazy.commit(&after).unwrap().parents, [before]);
    let (now, then) = (
        repo.list_files(&last).unwrap(),
        repo.list_files(&after).unwrap(),
    );
    assert_eq!(now.entries.len(), then.entries.len());
}

#[test]
fn commit_headers_signatures_and_tags() {
    let w = history("headers");
    let mut repo = w.repo();
    let signed = repo.commit(&w.rev("HEAD")).unwrap();
    assert_eq!(signed.encoding.as_deref(), Some(&b"ISO-8859-1"[..]));
    assert_eq!(signed.message, b"signed: a message\n\nwith a body\n");
    assert_eq!(signed.extra.len(), 1);
    assert_eq!(signed.extra[0].0, b"gpgsig");
    assert_eq!(
        signed.extra[0].1,
        b"-----BEGIN PGP SIGNATURE-----\n\niQEzBAABCAAdFiEE\n=abcd\n-----END PGP SIGNATURE-----"
    );
    let author = signed.author().unwrap();
    assert_eq!(author.name, b"Zo\xeb");
    assert_eq!((author.time, author.tz_minutes), (1_700_001_300, 330));
    let committer = signed.committer().unwrap();
    assert_eq!(
        (committer.time, committer.tz_minutes),
        (1_700_001_305, -480)
    );
    assert_eq!(signed.time(), 1_700_001_305);

    let merge = repo.commit(&w.rev("main~7")).unwrap();
    assert_eq!(merge.parents, [w.rev("main~8"), w.rev("side")]);
    assert_eq!(merge.message, b"six: merge side\n");
    assert_eq!(merge.author().unwrap().tz_minutes, 90);
    assert_eq!(merge.committer().unwrap().tz_minutes, -420);
    let root = repo.commit(&w.rev("main~11")).unwrap();
    assert!(root.parents.is_empty());

    let v1 = repo.tag(&w.rev("refs/tags/v1")).unwrap();
    assert_eq!(
        (v1.target, v1.target_kind),
        (w.rev("v1^{commit}"), Kind::Commit)
    );
    assert_eq!(v1.name, b"v1");
    assert_eq!(v1.message, b"an annotated tag\n");
    assert_eq!(
        parse_signature(&v1.tagger.unwrap()).unwrap().name,
        b"Carl Committer"
    );
    let nested = repo.tag(&w.rev("refs/tags/nested")).unwrap();
    assert_eq!(
        (nested.target, nested.target_kind),
        (w.rev("refs/tags/v1"), Kind::Tag)
    );
    assert_eq!(
        repo.peel_tags(&w.rev("refs/tags/nested")).unwrap(),
        (v1.target, Kind::Commit)
    );
    assert_eq!(
        repo.peel_to_tree(&w.rev("refs/tags/nested")).unwrap(),
        w.rev("v1^{tree}")
    );

    // Trees: modes, and git's order (a directory sorts as if its name ended in `/`).
    let tree = repo.tree(&w.rev("v1^{tree}")).unwrap();
    let rows: Vec<(String, u32)> = tree
        .iter()
        .map(|e| (String::from_utf8(e.name.clone()).unwrap(), e.mode))
        .collect();
    assert_eq!(
        rows,
        [
            ("README.md".to_string(), 0o100644),
            ("bin".to_string(), 0o040000),
            ("data".to_string(), 0o040000),
            ("empty".to_string(), 0o100644),
            ("link".to_string(), 0o120000),
            ("src".to_string(), 0o040000),
            ("thing".to_string(), 0o100644),
        ]
    );
    let v1c = w.rev("v1^{commit}");
    let tool = repo.entry_at(&v1c, b"bin/tool.sh").unwrap().unwrap();
    assert_eq!(tool.mode, 0o100755);
    let link = repo.entry_at(&v1c, b"link").unwrap().unwrap();
    assert!(link.is_symlink());
    assert_eq!(repo.blob(&link.oid).unwrap(), b"README.md");
    let dir = repo.entry_at(&v1c, b"/src//deep/").unwrap().unwrap();
    assert!(dir.is_tree());
    assert!(
        repo.entry_at(&v1c, b"README.md/x").unwrap().is_none(),
        "a file is not a directory"
    );
    assert!(repo.entry_at(&v1c, b"").unwrap().is_none());
    let bin = repo.entry_at(&v1c, b"data/blob.bin").unwrap().unwrap();
    assert_eq!(
        repo.blob(&bin.oid).unwrap(),
        [0u8, 159, 146, 150, 255, 254, 0, 1, 2, 3]
    );

    // The type changes of the history, by status.
    let five = w.rev("main~8");
    let brief: Vec<(String, &str)> = repo
        .changes(&five, false)
        .unwrap()
        .iter()
        .map(|c| {
            (
                String::from_utf8(c.path.clone()).unwrap(),
                c.status.letter(),
            )
        })
        .collect();
    assert_eq!(
        brief,
        [
            ("data/blob.bin".to_string(), "D"),
            ("link".to_string(), "T"),
            ("src/deep/a/b/c/d/e/f/leaf.txt".to_string(), "M"),
        ]
    );
    let three = w.rev("main~9");
    let brief: Vec<(String, &str)> = repo
        .changes(&three, false)
        .unwrap()
        .iter()
        .map(|c| {
            (
                String::from_utf8(c.path.clone()).unwrap(),
                c.status.letter(),
            )
        })
        .collect();
    assert_eq!(
        brief,
        [
            ("src/lib.rs".to_string(), "M"),
            ("thing".to_string(), "D"),
            ("thing/inside.txt".to_string(), "A"),
        ]
    );
    // The executable bit alone is a modification with equal ids.
    let two = repo.changes(&v1c, false).unwrap();
    let tool = two.iter().find(|c| c.path == b"bin/tool.sh").unwrap();
    assert_eq!(tool.status, ChangeStatus::Modified);
    assert_eq!(tool.old, tool.new);
    assert_eq!(
        (tool.old_mode, tool.new_mode),
        (Some(0o100644), Some(0o100755))
    );
}

#[test]
fn abbreviations_that_two_objects_share_are_ambiguous() {
    let w = history("ambiguous");
    // Two blobs whose ids share their first four digits, found by hashing here.
    let mut seen: BTreeMap<String, (usize, Oid)> = BTreeMap::new();
    let mut pair = None;
    for i in 0..100_000usize {
        let id = hash_object(Kind::Blob, format!("blob {i}\n").as_bytes());
        let key = id.to_hex()[..4].to_string();
        if let Some((j, other)) = seen.get(&key) {
            pair = Some(((*j, *other), (i, id)));
            break;
        }
        seen.insert(key, (i, id));
    }
    let ((i, a), (j, b)) = pair.unwrap();
    for (n, id) in [(i, a), (j, b)] {
        let written = w.git_input(
            &["hash-object", "-w", "--stdin"],
            format!("blob {n}\n").as_bytes(),
        );
        assert_eq!(written.trim(), id.to_hex(), "hash_object agrees with git");
    }
    let (ha, hb) = (a.to_hex(), b.to_hex());
    let shared = ha
        .bytes()
        .zip(hb.bytes())
        .take_while(|(x, y)| x == y)
        .count();
    assert!((4..40).contains(&shared));
    for packed in [false, true] {
        if packed {
            // One of the two in a pack, the other loose; then both packed.
            w.git(&[
                "update-ref",
                "refs/keep/a",
                &w.git(&["rev-parse", "HEAD"]).trim().to_string(),
            ]);
            let tree = w.git_input(
                &["mktree"],
                format!("100644 blob {ha}\ta\n100644 blob {hb}\tb\n").as_bytes(),
            );
            let commit = w.git_input(&["commit-tree", tree.trim(), "-m", "keep"], b"");
            w.git(&["update-ref", "refs/keep/both", commit.trim()]);
            w.git(&["gc", "--quiet", "--prune=now"]);
        }
        let mut repo = w.repo();
        for len in 4..=shared {
            let p = Prefix::from_hex(&ha[..len]).unwrap();
            assert!(
                matches!(repo.find_prefix(&p), Err(Error::Ambiguous(_))),
                "{len} packed={packed}"
            );
            assert!(matches!(
                repo.rev_parse(&ha[..len]),
                Err(Error::Ambiguous(_))
            ));
            assert_eq!(repo.odb().find_prefix(&p).unwrap(), {
                let mut both = vec![a, b];
                both.sort();
                both
            });
        }
        for len in shared + 1..=40 {
            assert_eq!(
                repo.find_prefix(&Prefix::from_hex(&ha[..len]).unwrap())
                    .unwrap(),
                a
            );
            assert_eq!(
                repo.find_prefix(&Prefix::from_hex(&hb[..len].to_uppercase()).unwrap())
                    .unwrap(),
                b
            );
        }
        assert!(matches!(
            repo.find_prefix(&Prefix::from_hex("0000000").unwrap()),
            Err(Error::NotFound(_))
        ));
        // A blob is an object but not a commit.
        assert!(matches!(repo.resolve_rev(&ha), Err(Error::NotFound(_))));
        assert_eq!(repo.rev_parse(&ha).unwrap(), a);
    }
    assert!(
        Prefix::from_hex("abc").is_none(),
        "three digits are too few"
    );
    assert!(Prefix::from_hex("abcg").is_none());
}

#[test]
fn head_symbolic_detached_and_unborn() {
    let mut w = Work::init("head");
    let mut repo = w.repo();
    assert!(!repo.is_bare());
    assert_eq!(
        repo.head().unwrap(),
        Head::Branch {
            name: "refs/heads/main".to_string(),
            target: None
        }
    );
    assert!(matches!(repo.resolve_ref("HEAD"), Err(Error::NotFound(_))));
    assert!(matches!(repo.rev_parse("HEAD"), Err(Error::NotFound(_))));
    assert!(repo.list_refs("refs/").unwrap().is_empty());
    w.write("a.txt", b"a\n");
    let c1 = w.commit("one");
    w.write("a.txt", b"b\n");
    let c2 = w.commit("two");
    assert_eq!(
        repo.head().unwrap(),
        Head::Branch {
            name: "refs/heads/main".to_string(),
            target: Some(c2)
        }
    );
    w.git(&["checkout", "--quiet", "--detach", &c1.to_hex()]);
    assert_eq!(repo.head().unwrap(), Head::Detached(c1));
    assert_eq!(repo.rev_parse("HEAD").unwrap(), c1);
    assert_eq!(repo.rev_parse("@").unwrap(), c1);
    assert!(
        matches!(repo.resolve_ref("HEAD"), Err(Error::NotFound(_))),
        "the reference's HEAD is the branch HEAD names"
    );
    // A symbolic ref to a symbolic ref, and one that names itself.
    w.git(&["symbolic-ref", "refs/heads/alias", "refs/heads/main"]);
    w.git(&[
        "symbolic-ref",
        "refs/remotes/origin/HEAD",
        "refs/heads/alias",
    ]);
    assert_eq!(
        repo.find_ref("alias").unwrap(),
        Some(("refs/heads/alias".to_string(), c2))
    );
    assert_eq!(
        repo.find_ref("origin").unwrap(),
        Some(("refs/remotes/origin/HEAD".to_string(), c2))
    );
    std::fs::write(
        w.dir().join(".git/refs/heads/loop"),
        "ref: refs/heads/loop\n",
    )
    .unwrap();
    assert!(matches!(
        repo.ref_target("refs/heads/loop"),
        Err(Error::Limit(_))
    ));
    std::fs::write(w.dir().join(".git/refs/heads/junk"), "not a ref\n").unwrap();
    assert!(matches!(
        repo.ref_target("refs/heads/junk"),
        Err(Error::Corrupt(_))
    ));
    // Broken refs are left out of a listing.
    let names: Vec<String> = repo
        .list_refs("refs/heads/")
        .unwrap()
        .into_iter()
        .map(|r| r.0)
        .collect();
    assert_eq!(names, ["refs/heads/alias", "refs/heads/main"]);
}

#[test]
fn bare_repositories_alternates_and_what_is_refused() {
    let w = history("bare");
    let tmp = TempDir::new("bare-clones");
    let bare = tmp.0.join("m.git");
    git_in(
        &tmp.0,
        &[
            "clone",
            "--quiet",
            "--mirror",
            w.dir().to_str().unwrap(),
            "m.git",
        ],
        None,
        0,
    );
    let mut repo = Repo::open(&bare).unwrap();
    assert!(repo.is_bare());
    assert_eq!(repo.git_dir(), bare);
    assert_eq!(repo.hash_kind(), HashKind::Sha1);
    assert_eq!(
        repo.resolve_ref("HEAD").unwrap(),
        ("refs/heads/main".to_string(), w.rev("HEAD"))
    );
    // The git directory of a working tree, named directly.
    assert!(Repo::open(&w.dir().join(".git")).unwrap().is_bare());

    // A clone that borrows its objects through `objects/info/alternates`.
    git_in(
        &tmp.0,
        &[
            "clone",
            "--quiet",
            "--bare",
            "--shared",
            "m.git",
            "borrower.git",
        ],
        None,
        0,
    );
    let borrower = tmp.0.join("borrower.git");
    assert!(borrower.join("objects/info/alternates").is_file());
    let mut shared = Repo::open(&borrower).unwrap();
    let head = shared.resolve_rev("HEAD").unwrap();
    assert_eq!(head, w.rev("HEAD"));
    assert_eq!(
        shared.list_files(&head).unwrap(),
        repo.list_files(&head).unwrap()
    );
    // A relative alternate is relative to the objects directory that names it.
    std::fs::write(
        borrower.join("objects/info/alternates"),
        "../../m.git/objects\n",
    )
    .unwrap();
    assert_eq!(
        Repo::open(&borrower).unwrap().resolve_rev("HEAD").unwrap(),
        head
    );
    // Without it the objects are gone.
    std::fs::write(borrower.join("objects/info/alternates"), "# nothing\n").unwrap();
    assert!(matches!(
        Repo::open(&borrower).unwrap().resolve_rev("HEAD"),
        Err(Error::NotFound(_))
    ));
    // Alternates that name one another end.
    std::fs::write(
        borrower.join("objects/info/alternates"),
        "../../m.git/objects\n",
    )
    .unwrap();
    std::fs::create_dir_all(bare.join("objects/info")).unwrap();
    std::fs::write(
        bare.join("objects/info/alternates"),
        "../../borrower.git/objects\n",
    )
    .unwrap();
    assert_eq!(
        Repo::open(&borrower).unwrap().resolve_rev("HEAD").unwrap(),
        head
    );

    // Not repositories, and repositories this reader refuses.
    assert!(matches!(Repo::open(&tmp.0), Err(Error::NotFound(_))));
    assert!(matches!(
        Repo::open(&tmp.0.join("absent")),
        Err(Error::NotFound(_))
    ));
    git_in(
        &tmp.0,
        &[
            "init",
            "--quiet",
            "--bare",
            "--object-format=sha256",
            "s.git",
        ],
        None,
        0,
    );
    match Repo::open(&tmp.0.join("s.git")) {
        Err(Error::Unsupported(m)) => assert!(m.contains("SHA-256"), "{m}"),
        _ => panic!("a SHA-256 repository was opened"),
    }
    git_in(
        w.dir(),
        &[
            "worktree",
            "add",
            "--quiet",
            "--detach",
            tmp.0.join("linked").to_str().unwrap(),
        ],
        None,
        0,
    );
    match Repo::open(&tmp.0.join("linked")) {
        Err(Error::Unsupported(m)) => assert!(m.contains("worktree"), "{m}"),
        _ => panic!("a linked worktree was opened"),
    }
    let linked_dir = std::fs::read_dir(w.dir().join(".git/worktrees"))
        .unwrap()
        .next()
        .unwrap()
        .unwrap()
        .path();
    assert!(
        !matches!(Repo::open(&linked_dir), Ok(_)),
        "a worktree's git directory is not a repository"
    );
}

#[test]
fn limits_bound_listings_diffs_and_walks() {
    let w = history("limits");
    let head = w.rev("HEAD");
    let mut limits = Limits::DEFAULT;
    limits.max_tree_depth = 3;
    let mut repo = Repo::open_with(w.dir(), limits).unwrap();
    assert!(matches!(repo.list_files(&head), Err(Error::Limit(_))));
    assert!(matches!(
        repo.diff_commits(None, &head, false),
        Err(Error::Limit(_))
    ));
    limits = Limits::DEFAULT;
    limits.max_tree_entries = 10;
    let mut repo = Repo::open_with(w.dir(), limits).unwrap();
    assert!(matches!(repo.list_files(&head), Err(Error::TooLarge(_))));
    assert!(matches!(
        repo.diff_commits(None, &head, false),
        Err(Error::TooLarge(_))
    ));
    limits = Limits::DEFAULT;
    limits.max_tree_path_bytes = 40;
    let mut repo = Repo::open_with(w.dir(), limits).unwrap();
    assert!(matches!(repo.list_files(&head), Err(Error::TooLarge(_))));
    limits = Limits::DEFAULT;
    limits.max_object_bytes = 1000;
    let mut repo = Repo::open_with(w.dir(), limits).unwrap();
    let big = repo.entry_at(&head, b"src/lib.rs").unwrap().unwrap().oid;
    assert!(matches!(repo.blob(&big), Err(Error::TooLarge(_))));
    w.git(&["gc", "--quiet", "--prune=now"]);
    let mut repo = Repo::open_with(w.dir(), limits).unwrap();
    assert!(matches!(repo.blob(&big), Err(Error::TooLarge(_))));
    limits = Limits::DEFAULT;
    limits.max_rev_steps = 3;
    let mut repo = Repo::open_with(w.dir(), limits).unwrap();
    assert!(matches!(repo.rev_parse("HEAD~2~2"), Err(Error::Limit(_))));
    assert!(matches!(
        repo.is_ancestor(&w.rev("main~10"), &head, 2),
        Err(Error::Limit(_))
    ));
    assert!(repo.is_ancestor(&w.rev("main~10"), &head, 100).unwrap());
    // A delta chain cut by the depth limit, and the same objects with no cache.
    limits = Limits::DEFAULT;
    limits.max_delta_depth = 1;
    limits.cache_entries = 0;
    w.git(&[
        "repack",
        "-a",
        "-d",
        "-f",
        "-q",
        "--depth=50",
        "--window=50",
    ]);
    let mut repo = Repo::open_with(w.dir(), limits).unwrap();
    let mut refused = 0;
    for hex in all_objects(&w).keys() {
        match repo.read_object(&Oid::from_hex(hex).unwrap()) {
            Ok(_) => {}
            Err(Error::Limit(_)) => refused += 1,
            Err(e) => panic!("{e}"),
        }
    }
    assert!(refused > 0, "some chain is deeper than one delta");
}

#[test]
fn submodule_entries_are_listed_or_skipped_as_asked() {
    let mut w = Work::init("gitlink");
    w.write("a.txt", b"a\n");
    let c1 = w.commit("one");
    let hex = c1.to_hex();
    w.git(&[
        "update-index",
        "--add",
        "--cacheinfo",
        &format!("160000,{hex},sub"),
    ]);
    w.clock += 100;
    w.git(&["commit", "--quiet", "-m", "a submodule"]);
    let c2 = w.rev("HEAD");
    let mut repo = w.repo();
    let files = repo.list_files(&c2).unwrap();
    assert_eq!(files.entries.len(), 2);
    assert_eq!(
        (files.entries[1].path.as_slice(), files.entries[1].mode),
        (&b"sub"[..], MODE_GITLINK)
    );
    let with = repo.changes(&c2, false).unwrap();
    assert_eq!(with.len(), 1);
    assert_eq!(
        (with[0].status, with[0].new, with[0].new_mode),
        (ChangeStatus::Added, Some(c1), Some(MODE_GITLINK))
    );
    assert!(repo.changes(&c2, true).unwrap().is_empty());
    assert!(repo.entry_at(&c2, b"sub").unwrap().unwrap().is_gitlink());
}

/// The real repository this crate lives in, read only: every object reachable from
/// `HEAD` against `git cat-file --batch`, and the listings and chains against git.
#[test]
fn the_repository_this_crate_lives_in() {
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../..");
    if !root.join(".git").is_dir() {
        // A scratch copy of the crate, outside its repository.
        return;
    }
    let git = |args: &[&str], input: Option<&[u8]>| git_in(&root, args, input, 0);
    let listed = String::from_utf8(git(&["rev-list", "--objects", "HEAD"], None)).unwrap();
    let mut ids = String::new();
    for line in listed.lines() {
        ids.push_str(&line[..40]);
        ids.push('\n');
    }
    let objects = parse_batch(&git(&["cat-file", "--batch"], Some(ids.as_bytes())));
    assert!(objects.len() > 500, "{}", objects.len());
    let mut repo = Repo::open(&root).unwrap();
    let mut bytes = 0usize;
    for (hex, (kind, body)) in &objects {
        let id = Oid::from_hex(hex).unwrap();
        assert_eq!(
            repo.object_header(&id).unwrap(),
            Some((Kind::from_name(kind.as_bytes()).unwrap(), body.len() as u64))
        );
        let (k, data) = repo.read_object_verified(&id).unwrap();
        assert_eq!(k.name(), kind, "{hex}");
        assert!(data == *body, "{hex}");
        bytes += data.len();
    }
    println!(
        "real repository: {} objects, {bytes} bytes, {} packs",
        objects.len(),
        repo.odb().pack_count()
    );
    let head_hex = String::from_utf8(git(&["rev-parse", "HEAD"], None)).unwrap();
    let head = Oid::from_hex(head_hex.trim()).unwrap();
    assert_eq!(repo.rev_parse("HEAD").unwrap(), head);
    let first: Vec<Oid> = String::from_utf8(git(&["rev-list", "--first-parent", "HEAD"], None))
        .unwrap()
        .lines()
        .map(|l| Oid::from_hex(l).unwrap())
        .collect();
    assert_eq!(
        repo.first_parent_chain(&head, None, usize::MAX)
            .unwrap()
            .commits,
        first
    );
    let all: BTreeSet<Oid> = String::from_utf8(git(&["rev-list", "HEAD"], None))
        .unwrap()
        .lines()
        .map(|l| Oid::from_hex(l).unwrap())
        .collect();
    let walk = repo.ancestry(&[head], &[], usize::MAX).unwrap();
    assert_eq!(walk.commits.iter().copied().collect::<BTreeSet<Oid>>(), all);
    for c in &all {
        let hex = c.to_hex();
        let mut want: Vec<(Vec<u8>, u32, String)> = Vec::new();
        for row in git(&["ls-tree", "-r", "-z", &hex], None).split(|b| *b == 0) {
            if row.is_empty() {
                continue;
            }
            let tab = row.iter().position(|b| *b == b'\t').unwrap();
            let meta: Vec<&str> = std::str::from_utf8(&row[..tab])
                .unwrap()
                .split(' ')
                .collect();
            want.push((
                row[tab + 1..].to_vec(),
                u32::from_str_radix(meta[0], 8).unwrap(),
                meta[2].to_string(),
            ));
        }
        want.sort();
        let got: Vec<(Vec<u8>, u32, String)> = repo
            .list_files(c)
            .unwrap()
            .entries
            .iter()
            .map(|e| (e.path.clone(), e.mode, e.oid.to_hex()))
            .collect();
        assert_eq!(got, want, "files of {hex}");
        let parents = repo.commit(c).unwrap().parents;
        if let Some(p) = parents.first() {
            let raw = git(
                &[
                    "diff-tree",
                    "-r",
                    "--no-renames",
                    "--name-status",
                    "-z",
                    &p.to_hex(),
                    &hex,
                ],
                None,
            );
            let fields: Vec<&[u8]> = raw.split(|b| *b == 0).filter(|f| !f.is_empty()).collect();
            let mut want: Vec<(Vec<u8>, Vec<u8>)> = fields
                .chunks(2)
                .map(|p| (p[1].to_vec(), p[0].to_vec()))
                .collect();
            want.sort();
            let got: Vec<(Vec<u8>, Vec<u8>)> = repo
                .changes(c, false)
                .unwrap()
                .iter()
                .map(|ch| (ch.path.clone(), ch.status.letter().as_bytes().to_vec()))
                .collect();
            assert_eq!(got, want, "changes of {hex}");
        }
    }
}
