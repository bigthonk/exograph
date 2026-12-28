//! The `exograph` program as Cargo builds it: `src/main.rs` with the platform seams of
//! `exo_cli` and `exo_fetch` filled in from `exo_platform`. Rattle's rules read only
//! `src/`. See NOTES.md, "The two mains".

/// The commit this program was built from, where a check can read it from the file alone.
/// No command prints it: what they print is the reference's.
#[cfg(feature = "revision")]
const REVISION: &str = concat!("exograph-revision=", env!("EXOGRAPH_REVISION"), ";");
/// The C library it was built for: the header of a static program does not say.
#[cfg(feature = "revision")]
const LIBC: &str = if cfg!(target_env = "musl") {
    "exograph-libc=musl;"
} else if cfg!(target_env = "gnu") {
    "exograph-libc=gnu;"
} else {
    ""
};
#[cfg(feature = "revision")]
const _: () = {
    let id = env!("EXOGRAPH_REVISION").as_bytes();
    assert!(id.len() == 40, "EXOGRAPH_REVISION takes a full commit id");
    let mut at = 0;
    while at < id.len() {
        assert!(
            matches!(id[at], b'0'..=b'9' | b'a'..=b'f'),
            "EXOGRAPH_REVISION takes a full commit id"
        );
        at += 1;
    }
};

mod reconcile;
mod workflow;

fn main() -> std::process::ExitCode {
    // Used, so that the linker keeps it.
    #[cfg(feature = "revision")]
    std::hint::black_box((REVISION, LIBC));
    if std::env::args_os().nth(1).as_deref() == Some(std::ffi::OsStr::new("reconcile-append")) {
        return reconcile::run();
    }
    if std::env::args_os().nth(1).as_deref() == Some(std::ffi::OsStr::new("codex-workflow")) {
        return workflow::run();
    }
    exo_cli::run_process_with(exo_cli::Platform {
        tools: exo_tools::Source::new()
            .with_git(&exo_platform::SystemGit)
            .with_vault_git(exo_platform::vault_git),
        runner: exo_platform::Programs,
        shutdown: exo_platform::StopSignals::new(),
    })
}
