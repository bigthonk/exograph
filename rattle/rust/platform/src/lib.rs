//! exo_platform: the platform seams, filled in for the Cargo-built `exograph`.
//!
//! | Seam | Here | What Rattle builds use |
//! |---|---|---|
//! | [`exo_fetch::Git`]: list refs and fetch objects | [`SystemGit`] | In-process smart HTTP |
//! | [`Runner`]: start another program | [`Programs`] | `NoRunner` |
//! | [`Shutdown`]: what stops a server | [`StopSignals`] | `NoSignals` |
//! | `exo_tools`' `VaultGit`: git in a hosted vault | [`vault_git`] | none: no commits |
//!
//! This crate is built by Cargo only (`rattle/CONVENTIONS.md`, "The Cargo-only
//! platform crate"): `crates/exograph/cargo/main.rs` hands these to
//! `exo_cli::run_process_with`, and `crates/exograph/src/main.rs`, the program Rattle
//! builds, does not name them.

mod fetch;
mod git;

pub use fetch::SystemGit;
pub use git::vault_git;

use std::ffi::OsString;
use std::path::Path;
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

use exo_access::{Error, Result};
use exo_cli::{BrowserOpener, Log, RunOutput, Runner, Shutdown, StderrLog};
use signal_hook::consts::{SIGINT, SIGTERM};
use signal_hook::iterator::Signals;

/// Starts programs with `std::process::Command`, as the reference's `init` does: with
/// this process's environment and working directory, and nothing on standard input.
#[derive(Clone, Copy, Debug, Default)]
pub struct Programs;

impl Runner for Programs {
    fn run(&mut self, program: &Path, args: &[OsString]) -> std::result::Result<RunOutput, String> {
        match Command::new(program)
            .args(args)
            .stdin(Stdio::null())
            .output()
        {
            Ok(output) => Ok(RunOutput {
                success: output.status.success(),
                stdout: output.stdout,
                stderr: output.stderr,
            }),
            Err(e) => Err(e.to_string()),
        }
    }

    fn browser_opener(&self) -> Option<BrowserOpener> {
        Some(open_browser)
    }

    fn git(&mut self, dir: Option<&Path>, args: &[&str]) -> std::result::Result<Vec<u8>, String> {
        git::local_git(dir, args)
    }
}

fn open_browser(page: &Path) -> std::io::Result<()> {
    let opener = if cfg!(target_os = "macos") {
        "open"
    } else {
        "xdg-open"
    };
    let mut child = Command::new(opener)
        .arg(page)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()?;
    // Some openers stay alive as long as the browser. Start serving immediately.
    let started = Instant::now();
    let page = page.to_path_buf();
    std::thread::spawn(move || {
        if let Ok(status) = child.wait()
            && failed_at_start(status.code(), started.elapsed())
        {
            let _ = std::fs::remove_file(page);
            StderrLog.line("browser opener exited unsuccessfully; open the link above if needed");
        }
    });
    Ok(())
}

// A signal (including a terminal Ctrl-C) or a later browser exit tells us
// nothing about whether the page opened.
fn failed_at_start(code: Option<i32>, elapsed: Duration) -> bool {
    code.is_some_and(|code| code != 0) && elapsed < Duration::from_secs(5)
}

/// SIGTERM and SIGINT, as what stops a server.
///
/// Nothing changes until [`Shutdown::listen`], which only a server calls: any other
/// command is still ended by either signal on the spot. From then on both are caught for
/// the rest of the process, so a second signal does not cut the first one's stop short.
#[derive(Debug, Default)]
pub struct StopSignals {
    signals: Option<Signals>,
}

impl StopSignals {
    pub fn new() -> StopSignals {
        StopSignals::default()
    }
}

impl Shutdown for StopSignals {
    fn listen(&mut self) -> Result<()> {
        if self.signals.is_none() {
            match Signals::new([SIGTERM, SIGINT]) {
                Ok(signals) => self.signals = Some(signals),
                Err(e) => return Err(Error::io("listen for SIGTERM and SIGINT".to_string(), e)),
            }
        }
        Ok(())
    }

    fn wait(&mut self) -> Option<String> {
        let signals = self.signals.as_mut()?;
        loop {
            // SIGTERM is named when both have arrived, as the reference does.
            let mut arrived = None;
            for signal in signals.wait() {
                if signal == SIGTERM {
                    return Some("SIGTERM".to_string());
                }
                arrived = Some("SIGINT".to_string());
            }
            if arrived.is_some() {
                return arrived;
            }
        }
    }

    fn exit(&self) {
        std::process::exit(0);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_an_early_error_exit_suggests_the_printed_link() {
        assert!(failed_at_start(Some(1), Duration::ZERO));
        assert!(!failed_at_start(Some(0), Duration::ZERO));
        assert!(!failed_at_start(None, Duration::ZERO));
        assert!(!failed_at_start(Some(1), Duration::from_secs(5)));
    }

    fn sh(script: &str) -> std::result::Result<RunOutput, String> {
        Programs.run(Path::new("/bin/sh"), &["-c".into(), script.into()])
    }

    #[test]
    fn a_program_is_run_with_its_arguments_and_no_input() {
        let ran = Programs.run(
            Path::new("/bin/sh"),
            &[
                "-c",
                "cat; printf '%s|' \"$@\"; echo said >&2",
                "sh",
                "a b",
                "",
                "'c'",
            ]
            .map(OsString::from),
        );
        assert_eq!(
            ran,
            Ok(RunOutput {
                success: true,
                stdout: b"a b||'c'|".to_vec(),
                stderr: b"said\n".to_vec()
            })
        );
    }

    #[test]
    fn a_failure_and_a_program_that_cannot_start_are_told_apart() {
        assert_eq!(
            sh("echo no >&2; exit 3"),
            Ok(RunOutput {
                success: false,
                stdout: Vec::new(),
                stderr: b"no\n".to_vec()
            })
        );
        let missing = Programs.run(Path::new("/nonexistent/claude"), &[]);
        assert_eq!(
            missing,
            Err("No such file or directory (os error 2)".to_string())
        );
    }

    /// More than a pipe holds on both streams at once does not block the program.
    #[test]
    fn a_program_that_says_much_is_read_whole() {
        let ran = sh("i=0; while [ $i -lt 5000 ]; do echo 0123456789012345678901234567890123456789; echo e0123456789012345678901234567890123456789 >&2; i=$((i+1)); done").unwrap();
        assert_eq!((ran.stdout.len(), ran.stderr.len()), (5000 * 41, 5000 * 42));
    }

    #[test]
    fn signals_nobody_listens_for_stop_nothing() {
        assert_eq!(StopSignals::new().wait(), None);
    }

    /// Both signals, one after the other, name themselves. One test for both: signals go
    /// to the whole test process.
    #[test]
    fn each_signal_is_told_by_its_name() {
        let mut stop = StopSignals::new();
        stop.listen().unwrap();
        stop.listen().unwrap();
        for (signal, name) in [(SIGTERM, "SIGTERM"), (SIGINT, "SIGINT")] {
            signal_hook::low_level::raise(signal).unwrap();
            assert_eq!(stop.wait(), Some(name.to_string()));
        }
        for signal in [SIGINT, SIGTERM] {
            signal_hook::low_level::raise(signal).unwrap();
        }
        assert_eq!(stop.wait(), Some("SIGTERM".to_string()));
    }
}
