//! The `exograph` program as Cargo builds it: `src/main.rs` with the platform seams of
//! `exo_cli` filled in from `exo_platform`, which Rattle cannot build. Rattle's rules
//! read only `src/`. See NOTES.md, "The two mains".

fn main() -> std::process::ExitCode {
    exo_cli::run_process_with(exo_cli::Platform {
        tools: exo_tools::Source::new().with_vault_git(exo_platform::vault_git),
        runner: exo_platform::Programs,
        shutdown: exo_platform::StopSignals::new(),
    })
}
