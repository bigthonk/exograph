//! The Cargo binary against real Git transports, all local to the test.
#![cfg(unix)]

use exo_tools::{remote, store};
use std::fs;
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

struct Fixture(PathBuf);

impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

struct Server(Child);

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

impl Fixture {
    fn new(name: &str) -> Self {
        let dir = std::env::temp_dir().join(format!("exo-git-{name}-{}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        let f = Self(dir.canonicalize().unwrap());
        fs::create_dir(f.0.join("root")).unwrap();
        fs::create_dir(f.0.join("work")).unwrap();
        f.git(&["init", "-q", "--object-format=sha1", "-b", "main"]);
        f.commit("one");
        f
    }

    fn command(&self, program: &str) -> Command {
        let mut cmd = Command::new(program);
        cmd.current_dir(&self.0)
            .env_clear()
            .env("PATH", std::env::var_os("PATH").unwrap())
            .env("HOME", &self.0)
            .env("USER", "alex");
        cmd
    }

    fn git(&self, args: &[&str]) -> String {
        let output = self
            .command("git")
            .args([
                "-C",
                "work",
                "-c",
                "user.name=T",
                "-c",
                "user.email=t@example.test",
            ])
            .args(args)
            .output()
            .unwrap();
        assert!(output.status.success(), "{output:?}");
        String::from_utf8(output.stdout).unwrap().trim().to_string()
    }

    fn commit(&self, name: &str) -> String {
        fs::write(self.0.join("work/text"), name).unwrap();
        self.git(&["add", "text"]);
        self.git(&["commit", "-qm", name]);
        self.git(&["rev-parse", "HEAD"])
    }

    fn configure(&self, url: &str) {
        fs::write(self.0.join("root/exograph.toml"), format!(
            "schema = 2\norganisation = \"alex\"\n[people.alex]\n[fetch]\npoll_seconds = 1\n[[repo]]\nid = \"test/repo\"\nurl = \"{url}\"\nrefs = [\"HEAD\", \"refs/custom/keep\"]\n"
        )).unwrap();
    }

    fn exograph(&self, verb: &str) -> Command {
        let mut cmd = self.command(env!("CARGO_BIN_EXE_exograph"));
        cmd.args([verb, "--root", "root"])
            .env("GIT_DIR", self.0.join("not-a-repo"))
            .env("GIT_CONFIG_GLOBAL", "/dev/null")
            .env("GIT_SSH_COMMAND", "sh \"$HOME/ssh\"")
            .env("GIT_SSH_VARIANT", "ssh")
            .env("GIT_SSL_CAINFO", self.0.join("cert"))
            .env("EXOGRAPH_GIT_TIMEOUT_SECONDS", "10");
        cmd
    }

    fn sync(&self, ok: bool) -> String {
        let output = self.exograph("sync").output().unwrap();
        assert_eq!(
            output.status.code(),
            Some(if ok { 0 } else { 1 }),
            "{output:?}"
        );
        assert!(output.stderr.is_empty(), "{output:?}");
        String::from_utf8(output.stdout).unwrap()
    }

    fn mirror(&self) -> PathBuf {
        self.0.join("root/mirrors/test/repo.git")
    }

    fn no_stage(&self) {
        for entry in self.mirror().read_dir().unwrap() {
            assert!(
                !entry
                    .unwrap()
                    .file_name()
                    .to_string_lossy()
                    .starts_with("incoming-")
            );
        }
    }

    fn no_clone(&self) {
        assert_eq!(
            self.mirror().parent().unwrap().read_dir().unwrap().count(),
            0
        );
    }

    fn clone_and_fetch(&self) {
        let first = self.git(&["rev-parse", "HEAD"]);
        self.git(&["tag", "-a", "old", "-m", "old"]);
        self.git(&["notes", "add", "-m", "initial"]);
        let notes = format!(
            "{} refs/notes/commits",
            self.git(&["rev-parse", "refs/notes/commits"])
        );
        self.git(&["update-ref", "refs/custom/keep", "HEAD"]);
        self.git(&["update-ref", "refs/pull/1/head", "HEAD"]);
        let report = self.sync(true);
        assert!(
            report.contains("\"cloned\": true") && report.contains(&first),
            "{report}"
        );
        let reference = self.0.join("reference");
        let clone = self
            .command("git")
            .args(["clone", "-q", "--bare", "--no-local", "work"])
            .arg(&reference)
            .output()
            .unwrap();
        assert!(clone.status.success(), "{clone:?}");
        let refs = |dir: &Path| {
            let out = self
                .command("git")
                .arg("-C")
                .arg(dir)
                .args(["show-ref", "--dereference", "--heads", "--tags"])
                .output()
                .unwrap();
            assert!(out.status.success(), "{out:?}");
            out.stdout
        };
        assert_eq!(refs(&self.mirror()), refs(&reference));
        let packed = self.mirror().join("packed-refs");
        let text = fs::read_to_string(&packed).unwrap();
        assert!(text.contains(&notes));
        assert!(text.contains("refs/custom/keep") && !text.contains("refs/pull"));
        assert!(text.contains(&format!("refs/tags/old\n^{first}")));
        self.git(&["tag", "-d", "old"]);
        self.git(&["update-ref", "-d", "refs/custom/keep"]);
        self.git(&["branch", "-m", "trunk"]);
        let second = self.commit("two");
        let report = self.sync(true);
        assert!(report.contains("\"cloned\": false") && report.contains("\"fetched\": true"));
        assert!(
            report.contains("refs/heads/trunk") && report.contains(&second),
            "{report}"
        );
        let text = fs::read_to_string(packed).unwrap();
        assert!(text.contains(&notes));
        assert!(
            !text.contains("refs/heads/main")
                && !text.contains("refs/tags/old")
                && !text.contains("refs/custom/keep")
        );
        assert!(
            self.command("git")
                .arg("-C")
                .arg(self.mirror())
                .args(["fsck", "--strict", "--no-dangling"])
                .status()
                .unwrap()
                .success()
        );
    }

    fn poll(&self) {
        let root = self.0.join("root");
        let mut server = Server(
            self.exograph("serve")
                .stdin(Stdio::piped())
                .spawn()
                .unwrap(),
        );
        let wait = |oid: &str| {
            let start = Instant::now();
            loop {
                let state = remote::read(&root, "test/repo");
                let indexed = store::read_state(&root, "test/repo")
                    .and_then(|s| s.heads.first().map(|h| h.commit.to_hex()));
                if state
                    .find("refs/heads/main")
                    .is_some_and(|r| r.remote.to_hex() == oid)
                    && indexed.as_deref() == Some(oid)
                {
                    break;
                }
                assert!(start.elapsed() < Duration::from_secs(20), "{state:?}");
                std::thread::sleep(Duration::from_millis(40));
            }
        };
        wait(&self.git(&["rev-parse", "HEAD"]));
        wait(&self.commit("upstream"));
        drop(server.0.stdin.take());
        assert!(server.0.wait().unwrap().success());
    }
}

#[test]
fn local_paths_and_file_urls() {
    for name in ["local", "file"] {
        let f = Fixture::new(name);
        if name == "file" {
            f.configure(&format!("file://{}/work", f.0.display()));
        } else {
            f.configure("../work");
        }
        f.clone_and_fetch();
        f.configure("../shallow-credential-service");
        assert!(f.sync(false).contains("repository not found"));
        assert!(
            f.exograph("sync")
                .arg("--no-fetch")
                .stdout(Stdio::null())
                .status()
                .unwrap()
                .success()
        );
    }
    let f = Fixture::new("missing");
    f.configure("../shallow-credential-service");
    assert!(f.sync(false).contains("repository not found"));
    f.no_clone();
}

const SSH: &str = r#"
test "$GIT_TERMINAL_PROMPT" = 0 || exit 1
case "$*" in *git@example.test*git-upload-pack*work*) ;; *) exit 1 ;; esac
exec git upload-pack "$HOME/work"
"#;

#[test]
fn ssh_and_scp_use_the_operators_command() {
    for (name, url) in [
        ("ssh", "ssh://git@example.test/work"),
        ("scp", "git@example.test:work"),
    ] {
        let f = Fixture::new(name);
        f.configure(url);
        fs::write(
            f.0.join("ssh"),
            "echo 'Permission denied (publickey) PRIVATE' >&2; exit 1",
        )
        .unwrap();
        let error = f.sync(false);
        assert!(
            error.contains("permission denied") && !error.contains("PRIVATE"),
            "{error}"
        );
        f.no_clone();
        fs::write(f.0.join("ssh"), SSH).unwrap();
        f.clone_and_fetch();
    }
}

#[test]
fn indexer_follows_local_and_ssh() {
    for (name, url) in [
        ("poll-local", "../work"),
        ("poll-ssh", "git@example.test:work"),
    ] {
        let f = Fixture::new(name);
        f.configure(url);
        fs::write(f.0.join("ssh"), SSH).unwrap();
        f.poll();
    }
}

#[test]
fn https_uses_a_configured_helper() {
    if ["python3", "openssl"]
        .iter()
        .any(|p| Command::new(p).arg("--version").output().is_err())
    {
        eprintln!("skipped: HTTPS fixture requires python3 and openssl");
        return;
    }
    let f = Fixture::new("https");
    let generated = f
        .command("openssl")
        .args([
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=DNS:localhost",
            "-keyout",
            "key",
            "-out",
            "cert",
        ])
        .output()
        .unwrap();
    assert!(generated.status.success(), "{generated:?}");
    let dir = Path::new(env!("CARGO_MANIFEST_DIR"));
    let mut server = Server(
        f.command("python3")
            .arg(dir.join("tests/https.py"))
            .arg(dir.join("../exo_smart/gen"))
            .stdout(Stdio::piped())
            .spawn()
            .unwrap(),
    );
    let mut port = String::new();
    BufReader::new(server.0.stdout.take().unwrap())
        .read_line(&mut port)
        .unwrap();
    let port: u16 = port.trim().parse().unwrap();
    f.configure(&format!("https://localhost:{port}/work/.git"));
    // Reset inherited helpers before exercising the fixture. Git otherwise
    // also asks system helpers (including macOS Keychain) to store test logins.
    fs::write(
        f.0.join(".gitconfig"),
        "[credential]\n helper =\n helper = !missing-helper\n",
    )
    .unwrap();
    let error = f.sync(false);
    assert!(error.contains("authentication failed"), "{error}");
    f.no_clone();
    fs::write(
        f.0.join(".gitconfig"),
        "[credential]\n helper =\n helper = !sh $HOME/helper\n",
    )
    .unwrap();
    fs::write(
        f.0.join("helper"),
        "echo PRIVATE >&2; echo username=test; echo password=wrong",
    )
    .unwrap();
    let error = f.sync(false);
    assert!(
        error.contains("authentication failed") && !error.contains("PRIVATE"),
        "{error}"
    );
    f.no_clone();
    fs::write(
        f.0.join("helper"),
        "test \"$1\" = get || exit 0\necho username=test; echo password=fixture",
    )
    .unwrap();
    f.poll();
    let next = f.commit("three");
    assert!(f.sync(true).contains(&next));
    assert!(
        !fs::read_to_string(f.mirror().join("config"))
            .unwrap()
            .contains("fixture")
    );
}

#[test]
fn init_with_a_checkout_can_sync() {
    let f = Fixture::new("init");
    let output = f
        .exograph("init")
        .args(["--no-clients", "--repo", "work"])
        .output()
        .unwrap();
    assert!(output.status.success(), "{output:?}");
    assert!(f.sync(true).contains(&f.git(&["rev-parse", "HEAD"])));
}

#[test]
fn failure_after_listing_never_publishes_a_clone_or_moves_refs() {
    let f = Fixture::new("interrupted");
    f.configure("git@example.test:work");
    let ssh = f.0.join("ssh");
    // The first connection lists refs. Fail the second, which would transfer the pack.
    let fail_second =
        format!("test ! -e \"$HOME/listed\" || exit 1\ntouch \"$HOME/listed\"\n{SSH}");
    fs::write(&ssh, &fail_second).unwrap();
    assert!(f.sync(false).contains("git fetch failed"));
    f.no_clone();

    fs::write(&ssh, SSH).unwrap();
    f.sync(true);
    let packed = f.mirror().join("packed-refs");
    let before = fs::read(&packed).unwrap();
    f.commit("two");
    fs::remove_file(f.0.join("listed")).unwrap();
    fs::write(&ssh, &fail_second).unwrap();
    assert!(f.sync(false).contains("git fetch failed"));
    assert_eq!(fs::read(packed).unwrap(), before);
}

#[test]
fn a_stalled_ssh_connection_times_out_without_a_mirror() {
    let f = Fixture::new("stall");
    f.configure("ssh://git@example.test/work");
    // Wait for Git to close the transport without advertising any refs.
    fs::write(f.0.join("ssh"), "cat >/dev/null").unwrap();
    let output = f
        .exograph("sync")
        .env("EXOGRAPH_GIT_TIMEOUT_SECONDS", "1")
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(1));
    assert!(
        String::from_utf8_lossy(&output.stdout).contains("timed out"),
        "{output:?}"
    );
    f.no_clone();
}

#[test]
fn an_incomplete_history_cannot_be_published_on_retry() {
    let f = Fixture::new("shallow");
    f.configure("../work");
    f.sync(true);
    let packed = f.mirror().join("packed-refs");
    let before = fs::read(&packed).unwrap();
    f.commit("missing parent");
    let tip = f.commit("shallow tip");
    assert!(
        f.command("git")
            .args(["clone", "-q", "--depth=1", "--no-local", "work", "shallow"])
            .status()
            .unwrap()
            .success()
    );
    f.configure("../shallow");
    for _ in 0..2 {
        let report = f.sync(false);
        assert!(
            report.contains("leaves out") || report.contains("shallow"),
            "{report}"
        );
        assert_eq!(fs::read(&packed).unwrap(), before);
        assert!(
            !f.command("git")
                .arg("-C")
                .arg(f.mirror())
                .args(["cat-file", "-e", &tip])
                .status()
                .unwrap()
                .success()
        );
    }
    f.configure("../work");
    assert!(f.sync(true).contains(&tip));

    fs::remove_dir_all(f.mirror()).unwrap();
    f.configure("../shallow");
    f.sync(false);
    f.no_clone();
}

#[test]
fn default_ssh_is_noninteractive_and_respects_core_ssh_command() {
    use std::os::unix::fs::PermissionsExt;
    let f = Fixture::new("batch");
    f.configure("git@example.test:work");
    let ssh = f.0.join("ssh");
    fs::write(
        &ssh,
        format!("#!/bin/sh\ncase \"$*\" in *BatchMode=yes*) ;; *) exit 1 ;; esac\n{SSH}"),
    )
    .unwrap();
    fs::set_permissions(&ssh, fs::Permissions::from_mode(0o700)).unwrap();
    let mut path = vec![f.0.clone()];
    path.extend(std::env::split_paths(&std::env::var_os("PATH").unwrap()));
    let path = std::env::join_paths(path).unwrap();
    let sync = || {
        let output = f
            .exograph("sync")
            .env_remove("GIT_SSH_COMMAND")
            .env("PATH", &path)
            .output()
            .unwrap();
        assert!(output.status.success(), "{output:?}");
    };
    sync();
    fs::write(&ssh, "#!/bin/sh\nexit 1\n").unwrap();
    fs::write(f.0.join("chosen"), SSH).unwrap();
    fs::write(
        f.0.join(".gitconfig"),
        "[core]\n sshCommand = sh $HOME/chosen\n",
    )
    .unwrap();
    f.commit("two");
    sync();
}

#[test]
fn empty_then_detached_matches_a_bare_clone() {
    let f = Fixture::new("detached");
    f.configure("../work");
    let tip = f.git(&["rev-parse", "HEAD"]);
    f.git(&["update-ref", "-d", "refs/heads/main"]);
    assert!(f.sync(true).contains("\"cloned\": true"));
    fs::remove_dir_all(f.mirror()).unwrap();
    f.git(&["update-ref", "--no-deref", "HEAD", &tip]);
    assert!(
        f.command("git")
            .args(["clone", "-q", "--bare", "--no-local", "work", "reference"])
            .status()
            .unwrap()
            .success()
    );
    // A detached HEAD is not an indexed branch. Compare the mirror itself.
    f.sync(true);
    assert!(
        f.command("git")
            .arg("-C")
            .arg(f.mirror())
            .args(["cat-file", "-e", &tip])
            .status()
            .unwrap()
            .success()
    );
    assert_eq!(
        fs::read(f.mirror().join("HEAD")).unwrap(),
        fs::read(f.0.join("reference/HEAD")).unwrap()
    );
}

#[test]
fn a_git_failure_after_receiving_the_pack_discards_it() {
    use std::os::unix::fs::PermissionsExt;
    let f = Fixture::new("late-failure");
    f.configure("../work");
    f.sync(true);
    let tip = f.commit("two");
    fs::create_dir(f.mirror().join("incoming-123-0")).unwrap();
    std::os::unix::fs::symlink(f.0.join("work"), f.mirror().join("incoming-1")).unwrap();
    let wrapper = f.0.join("git");
    fs::write(
        &wrapper,
        r#"#!/bin/sh
PATH=${PATH#*:}
git "$@" || exit 1
case " $* " in *" fetch "*) echo 'No space left on device' >&2; exit 1 ;; esac
"#,
    )
    .unwrap();
    fs::set_permissions(&wrapper, fs::Permissions::from_mode(0o700)).unwrap();
    let mut path = vec![f.0.clone()];
    path.extend(std::env::split_paths(&std::env::var_os("PATH").unwrap()));
    let output = f
        .exograph("sync")
        .env("PATH", std::env::join_paths(path).unwrap())
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(1));
    assert!(
        String::from_utf8_lossy(&output.stdout).contains("disk space"),
        "{output:?}"
    );
    assert!(
        !f.command("git")
            .arg("-C")
            .arg(f.mirror())
            .args(["cat-file", "-e", &tip])
            .status()
            .unwrap()
            .success()
    );
    assert!(!f.mirror().join("incoming-123-0").exists());
    assert!(f.0.join("work/text").is_file());
    fs::remove_file(f.mirror().join("incoming-1")).unwrap();
    f.no_stage();
    assert!(f.sync(true).contains(&tip));
}

#[test]
fn stopping_the_indexer_cancels_a_stalled_clone() {
    let f = Fixture::new("stopping");
    f.configure("git@example.test:work");
    fs::write(f.0.join("ssh"), "touch \"$HOME/started\"\ncat >/dev/null").unwrap();
    let mut server = Server(f.exograph("serve").stdin(Stdio::piped()).spawn().unwrap());
    let start = Instant::now();
    while !f.0.join("started").exists() {
        assert!(start.elapsed() < Duration::from_secs(10));
        std::thread::sleep(Duration::from_millis(20));
    }
    drop(server.0.stdin.take());
    assert!(server.0.wait().unwrap().success());
    f.no_clone();
}

#[test]
fn stalled_transfers_can_be_retried_after_timeout_or_stop() {
    let f = Fixture::new("stalled-fetch");
    f.configure("../work");
    f.sync(true);
    let tip = f.commit("two");
    let packed = f.mirror().join("packed-refs");
    let before = fs::read(&packed).unwrap();
    f.configure("git@example.test:work");
    let stall = format!(
        r#"
if test -f "$HOME/listed"; then
    touch "$HOME/started"
    exec cat >/dev/null
fi
touch "$HOME/listed"
{SSH}"#
    );
    fs::write(f.0.join("ssh"), stall).unwrap();
    let output = f
        .exograph("sync")
        .env("EXOGRAPH_GIT_TIMEOUT_SECONDS", "5")
        .output()
        .unwrap();
    assert!(
        String::from_utf8_lossy(&output.stdout).contains("git fetch timed out"),
        "{output:?}"
    );
    f.no_stage();
    fs::remove_file(f.0.join("listed")).unwrap();
    fs::remove_file(f.0.join("started")).unwrap();

    let mut server = Server(f.exograph("serve").stdin(Stdio::piped()).spawn().unwrap());
    let start = Instant::now();
    while !f.0.join("started").exists() {
        assert!(start.elapsed() < Duration::from_secs(10));
        std::thread::sleep(Duration::from_millis(20));
    }
    drop(server.0.stdin.take());
    assert!(server.0.wait().unwrap().success());
    f.no_stage();
    assert_eq!(fs::read(packed).unwrap(), before);
    fs::write(f.0.join("ssh"), SSH).unwrap();
    assert!(f.sync(true).contains(&tip));
}

#[test]
fn transport_selection_honors_git_policy() {
    let f = Fixture::new("protocol");
    f.configure("../work");
    fs::write(
        f.0.join(".gitconfig"),
        "[protocol \"file\"]\n allow = never\n",
    )
    .unwrap();
    assert!(f.sync(false).contains("does not allow"));
    f.no_clone();
    f.configure("custom::work");
    assert!(f.sync(false).contains("unsupported Git transport"));
    f.no_clone();
}

#[test]
fn incremental_fetch_reads_a_thin_pack_completed_by_git() {
    let f = Fixture::new("thin");
    f.configure("../work");
    fs::write(f.0.join(".gitconfig"), "[transfer]\n unpackLimit = 100\n").unwrap();
    let commit = |text: &str| {
        fs::write(f.0.join("work/text"), text).unwrap();
        f.git(&["commit", "-qam", "edit"]);
        f.git(&["rev-parse", "HEAD:text"])
    };
    let text = (0..2048)
        .map(|i| format!("This is line number {i}.\n"))
        .collect::<String>();
    let base = commit(&text);
    f.sync(true);
    let edited = text.replace("number 512.", "number 512, edited.");
    let blob = commit(&edited);
    f.sync(true);

    // Git completes a thin pack by appending the missing base after its REF_DELTA.
    let mut found = false;
    for entry in f.mirror().join("objects/pack").read_dir().unwrap() {
        let path = entry.unwrap().path();
        if !path.extension().is_some_and(|ext| ext == "idx") {
            continue;
        }
        let verified = f
            .command("git")
            .args(["verify-pack", "-v"])
            .arg(&path)
            .output()
            .unwrap();
        assert!(verified.status.success(), "{verified:?}");
        for line in String::from_utf8(verified.stdout).unwrap().lines() {
            let fields: Vec<_> = line.split_whitespace().collect();
            if fields.first() == Some(&blob.as_str()) {
                assert_eq!(fields.get(6), Some(&base.as_str()), "{line}");
                let offset = fields[4].parse::<usize>().unwrap();
                let pack = fs::read(path.with_extension("pack")).unwrap();
                assert_eq!((pack[offset] >> 4) & 7, 7);
                found = true;
            }
        }
    }
    assert!(found);
    let show = f
        .command("git")
        .arg("-C")
        .arg(f.mirror())
        .args(["show", "HEAD:text"])
        .output()
        .unwrap();
    assert!(show.status.success(), "{show:?}");
    assert_eq!(show.stdout, edited.as_bytes());
}

#[test]
#[cfg(target_os = "linux")]
fn foreground_sync_and_its_transport_receive_ctrl_c_together() {
    use std::os::unix::process::{CommandExt, ExitStatusExt};
    let f = Fixture::new("ctrl-c");
    f.configure("git@example.test:work");
    fs::write(
        f.0.join("ssh"),
        r#"
trap 'touch "$HOME/interrupted"; exit 1' INT
touch "$HOME/started"
sleep 5
"#,
    )
    .unwrap();
    // Give only this test's sync and its descendants a private foreground group.
    let mut sync = Server(f.exograph("sync").process_group(0).spawn().unwrap());
    let wait_for = |name: &str| {
        let start = Instant::now();
        while !f.0.join(name).exists() {
            assert!(start.elapsed() < Duration::from_secs(10), "{name}");
            std::thread::sleep(Duration::from_millis(20));
        }
    };
    wait_for("started");
    assert!(
        Command::new("/bin/kill")
            .args(["-INT", "--", &format!("-{}", sync.0.id())])
            .status()
            .unwrap()
            .success()
    );
    assert_eq!(sync.0.wait().unwrap().signal(), Some(2));
    wait_for("interrupted");
}

#[test]
fn fetch_keeps_gits_mirror_ownership_check() {
    let f = Fixture::new("ownership");
    f.configure("git@example.test:work");
    // Only the mirror should see Git's simulated different owner.
    fs::write(
        f.0.join("ssh"),
        format!("unset GIT_TEST_ASSUME_DIFFERENT_OWNER\n{SSH}"),
    )
    .unwrap();
    fs::write(
        f.0.join(".gitconfig"),
        "[safe]\n directory =\n bareRepository = explicit\n",
    )
    .unwrap();
    f.sync(true);
    let packed = f.mirror().join("packed-refs");
    let before = fs::read(&packed).unwrap();
    let tip = f.commit("two");
    let output = f
        .exograph("sync")
        .env("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
        .output()
        .unwrap();
    let report = String::from_utf8(output.stdout).unwrap();
    assert_eq!(output.status.code(), Some(1), "{report}");
    assert!(
        report.contains("git fetch failed") && report.contains("refused the repository owner"),
        "{report}"
    );
    assert_eq!(fs::read(&packed).unwrap(), before);
    f.no_stage();
    assert!(f.sync(true).contains(&tip));
}

#[test]
fn detached_checkout_at_a_branch_tip_uses_the_same_branch_as_git() {
    for (name, extra, default) in [
        ("single", false, "other"),
        ("multiple", true, "other"),
        ("configured", true, "main"),
    ] {
        let f = Fixture::new(name);
        f.configure("../work");
        let tip = f.git(&["rev-parse", "HEAD"]);
        f.git(&["checkout", "--detach", "-q"]);
        if extra {
            f.git(&["branch", "alpha"]);
            f.git(&["branch", "master"]);
        }
        fs::write(
            f.0.join(".gitconfig"),
            format!("[safe]\n bareRepository = explicit\n[init]\n defaultBranch = {default}\n"),
        )
        .unwrap();
        let clone = f
            .command("git")
            .args(["clone", "-q", "--bare", "--no-local", "work", "reference"])
            .output()
            .unwrap();
        assert!(clone.status.success(), "{clone:?}");
        let head = fs::read_to_string(f.0.join("reference/HEAD")).unwrap();
        let branch = head.trim().strip_prefix("ref: refs/heads/").unwrap();
        let report = f.sync(true);
        assert!(report.contains(&tip), "{report}");
        assert_eq!(fs::read_to_string(f.mirror().join("HEAD")).unwrap(), head);
        // Subsequent fetches keep the selected branch even as it moves away from HEAD.
        let next = f.commit("new branch tip");
        f.git(&["update-ref", &format!("refs/heads/{branch}"), &next]);
        f.git(&["checkout", "--detach", "-q", &tip]);
        let report = f.sync(true);
        assert!(report.contains(&next), "{report}");
        assert_eq!(fs::read_to_string(f.mirror().join("HEAD")).unwrap(), head);
    }
}

#[test]
fn stopping_during_a_poll_preserves_the_last_good_status() {
    let f = Fixture::new("stop-poll");
    f.configure("../work");
    f.sync(true);
    f.configure("git@example.test:work");
    fs::write(
        f.0.join("ssh"),
        format!(
            r#"
if test -f "$HOME/listed"; then
    touch "$HOME/polling"
    exec cat >/dev/null
fi
touch "$HOME/listed"
{SSH}"#
        ),
    )
    .unwrap();
    let mut server = Server(f.exograph("serve").stdin(Stdio::piped()).spawn().unwrap());
    let start = Instant::now();
    while !f.0.join("polling").exists() {
        assert!(start.elapsed() < Duration::from_secs(10));
        std::thread::sleep(Duration::from_millis(20));
    }
    drop(server.0.stdin.take());
    assert!(server.0.wait().unwrap().success());
    let state = remote::read(&f.0.join("root"), "test/repo");
    assert!(state.error.is_none(), "{state:?}");
    assert!(state.find("refs/heads/main").is_some(), "{state:?}");
}

/// A server's first pass syncs every repository, so a session that is closed soon after
/// it was opened stops a listing or a fetch. The next session must not be told that the
/// repository failed.
#[test]
fn stopping_during_the_first_sync_preserves_the_last_good_status() {
    let f = Fixture::new("stop-sync");
    f.configure("git@example.test:work");
    fs::write(f.0.join("ssh"), SSH).unwrap();
    f.sync(true);
    let record = f.0.join("root/index/rattle-v1/repos/test/repo/remote");
    let before = fs::read_to_string(&record).unwrap();
    // A new commit, so that the fetch that follows the listing has work to do.
    let tip = f.commit("two");
    // How many connections are answered before one stalls: none, or the listing.
    for answered in ["", "touch \"$HOME/listed\""] {
        let _ = fs::remove_file(f.0.join("listed"));
        let _ = fs::remove_file(f.0.join("started"));
        let stall = format!(
            r#"
if test -z '{answered}' || test -f "$HOME/listed"; then
    touch "$HOME/started"
    exec cat >/dev/null
fi
{answered}
{SSH}"#
        );
        fs::write(f.0.join("ssh"), stall).unwrap();
        let mut server = Server(f.exograph("serve").stdin(Stdio::piped()).spawn().unwrap());
        let start = Instant::now();
        while !f.0.join("started").exists() {
            assert!(start.elapsed() < Duration::from_secs(10));
            std::thread::sleep(Duration::from_millis(20));
        }
        drop(server.0.stdin.take());
        assert!(server.0.wait().unwrap().success());
        assert_eq!(f.0.join("listed").exists(), !answered.is_empty());
        assert_eq!(
            fs::read_to_string(&record).unwrap(),
            before,
            "after {answered:?}"
        );
    }
    // The next pass still does the work.
    fs::write(f.0.join("ssh"), SSH).unwrap();
    assert!(f.sync(true).contains(&tip));
}

/// What a sync leaves when it is killed while it writes a mirror's refs: every later one
/// failed on it, in `exograph sync` and in each client's server (#822).
#[test]
fn a_sync_gets_over_the_lock_that_a_killed_one_left() {
    let f = Fixture::new("killed");
    f.configure("../work");
    f.sync(true);
    let lock = f.mirror().join("packed-refs.lock");
    let part = f.mirror().join("objects/pack/tmp_pack-0.pack_1_0");
    fs::write(&part, "half a pack").unwrap();
    fs::write(&lock, "").unwrap();
    let next = f.commit("two");
    let report = f.sync(true);
    assert!(report.contains(&next), "{report}");
    assert!(!lock.exists() && !part.exists());

    // A server that is closed while it looks at the lock does not stay for it, and does
    // not record a failure.
    fs::write(&lock, "# pack-refs with: peeled").unwrap();
    f.commit("three");
    let mut server = Server(f.exograph("serve").stdin(Stdio::piped()).spawn().unwrap());
    std::thread::sleep(Duration::from_secs(2));
    drop(server.0.stdin.take());
    assert!(server.0.wait().unwrap().success());
    let state = remote::read(&f.0.join("root"), "test/repo");
    assert!(state.error.is_none(), "{state:?}");
    assert!(lock.exists());

    f.poll();
    assert!(!lock.exists());
}
