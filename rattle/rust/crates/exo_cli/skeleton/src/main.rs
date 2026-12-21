//! The `exograph` program. Everything is in the library; this file chooses what the
//! program is built with. Today that is no tools crate: `status` is answered for real
//! and the other seven tools are refused as not built (`exo_cli::tools`).

fn main() -> std::process::ExitCode {
    exo_cli::run_process(exo_cli::NoTools)
}
