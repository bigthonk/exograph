//! `install.sh`, run with `sh` against a release laid out as GitHub serves one, from a
//! `file://` URL: it installs a good archive, refuses one that does not match
//! SHA256SUMS, and uses the version the release workflow writes into it.
#![cfg(unix)]

use std::path::{Path, PathBuf};
use std::process::{Command, Output};

use sha2::{Digest, Sha256};

const SCRIPT: &str = include_str!("../install.sh");
const TARGET: &str = "test-target";

/// A release directory, `<dir>/download/<tag>/`, with one archive and its SHA256SUMS,
/// and an empty home.
struct Release {
    dir: tempfile::TempDir,
}

impl Release {
    /// `tamper` changes the archive after its checksum is written.
    fn new(tag: &str, tamper: bool) -> Release {
        let dir = tempfile::tempdir().unwrap();
        let stem = format!("exograph-{tag}-{TARGET}");
        let build = dir.path().join("build").join(&stem);
        std::fs::create_dir_all(&build).unwrap();
        let bin = build.join("exograph");
        std::fs::write(&bin, format!("#!/bin/sh\necho \"exograph {tag} fake\"\n")).unwrap();
        std::fs::set_permissions(&bin, std::os::unix::fs::PermissionsExt::from_mode(0o644))
            .unwrap();
        let assets = dir.path().join("download").join(tag);
        std::fs::create_dir_all(&assets).unwrap();
        let archive = assets.join(format!("{stem}.tar.gz"));
        let status = Command::new("tar")
            .arg("-C")
            .arg(dir.path().join("build"))
            .arg("-czf")
            .arg(&archive)
            .arg(&stem)
            .env("COPYFILE_DISABLE", "1")
            .status()
            .unwrap();
        assert!(status.success());
        let digest: String = Sha256::digest(std::fs::read(&archive).unwrap())
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect();
        std::fs::write(
            assets.join("SHA256SUMS"),
            format!(
                "{digest}  {stem}.tar.gz\n{}  other.tar.gz\n",
                "0".repeat(64)
            ),
        )
        .unwrap();
        if tamper {
            let mut bytes = std::fs::read(&archive).unwrap();
            bytes.push(0);
            std::fs::write(&archive, bytes).unwrap();
        }
        std::fs::create_dir_all(dir.path().join("home")).unwrap();
        Release { dir }
    }

    fn home(&self) -> PathBuf {
        self.dir.path().join("home")
    }

    fn installed(&self) -> PathBuf {
        self.home().join(".local/bin/exograph")
    }

    /// Runs `script` with `sh`, with the given extra environment.
    fn run(&self, script: &str, env: &[(&str, &str)]) -> Output {
        let path = self.dir.path().join("install.sh");
        std::fs::write(&path, script).unwrap();
        let mut cmd = Command::new("sh");
        cmd.arg(&path)
            .env_clear()
            .env("HOME", self.home())
            .env("PATH", "/usr/bin:/bin")
            .env("SHELL", "/bin/zsh")
            .env(
                "EXOGRAPH_DOWNLOAD_URL",
                format!("file://{}", self.dir.path().display()),
            )
            .env("EXOGRAPH_TARGET", TARGET);
        for (k, v) in env {
            cmd.env(k, v);
        }
        cmd.output().unwrap()
    }
}

fn text(out: &Output) -> String {
    format!(
        "{}{}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    )
}

fn mode(path: &Path) -> u32 {
    use std::os::unix::fs::PermissionsExt;
    std::fs::metadata(path).unwrap().permissions().mode() & 0o777
}

#[test]
fn a_good_archive_is_installed_and_the_next_steps_are_printed() {
    let r = Release::new("v9.9.9", false);
    let out = r.run(SCRIPT, &[("EXOGRAPH_VERSION", "9.9.9")]);
    assert!(out.status.success(), "{}", text(&out));
    let said = text(&out);
    assert!(said.contains("Installed exograph v9.9.9 fake"), "{said}");
    // ~/.local/bin is not on this PATH, and the shell is zsh.
    assert!(said.contains(">> ~/.zshrc"), "{said}");
    assert!(said.contains("exograph init"), "{said}");
    assert_eq!(mode(&r.installed()), 0o755);
    let left: Vec<_> = std::fs::read_dir(r.installed().parent().unwrap())
        .unwrap()
        .map(|e| e.unwrap().file_name())
        .collect();
    assert_eq!(left, ["exograph"]);

    // Run again, into a directory on PATH: it replaces the binary and gives no hint.
    let bin = r.installed().parent().unwrap().display().to_string();
    let out = r.run(
        SCRIPT,
        &[
            ("EXOGRAPH_VERSION", "v9.9.9"),
            ("PATH", &format!("{bin}:/usr/bin:/bin")),
        ],
    );
    assert!(out.status.success(), "{}", text(&out));
    assert!(!text(&out).contains("not on your PATH"), "{}", text(&out));
}

#[test]
fn an_archive_that_does_not_match_its_checksum_is_not_installed() {
    let r = Release::new("v9.9.9", true);
    let out = r.run(SCRIPT, &[("EXOGRAPH_VERSION", "v9.9.9")]);
    assert!(!out.status.success());
    assert!(
        text(&out).contains("does not match SHA256SUMS"),
        "{}",
        text(&out)
    );
    assert!(!r.installed().exists());
}

#[test]
fn a_missing_release_fails_with_its_url() {
    let r = Release::new("v9.9.9", false);
    let out = r.run(SCRIPT, &[("EXOGRAPH_VERSION", "v1.0.0")]);
    assert!(!out.status.success());
    assert!(text(&out).contains("could not download"), "{}", text(&out));
    assert!(!r.installed().exists());
}

#[test]
fn the_copy_attached_to_a_release_installs_that_release() {
    let r = Release::new("v9.9.9", false);
    assert_eq!(SCRIPT.matches("__EXOGRAPH_VERSION__").count(), 1);
    // What .github/workflows/release.yml does to the copy it attaches.
    let attached = SCRIPT.replace("__EXOGRAPH_VERSION__", "v9.9.9");
    let out = r.run(&attached, &[]);
    assert!(out.status.success(), "{}", text(&out));
    assert!(text(&out).contains("Installing exograph v9.9.9 (test-target)"));
}
