//! exo_cli: the `exograph` command line.
//!
//! A port of the Rust reference's `src/main.rs` and `src/mcp/clients.rs`, in Rattle's
//! Rust dialect (`rattle/CONVENTIONS.md`), with the duties `exo_mcp` leaves to the
//! binary. See this crate's `NOTES.md`.
//!
//! | Module | Holds | IO |
//! |---|---|---|
//! | `args` | the usage text, the parser | none |
//! | `clients` | the MCP clients, the launch line, the JSON config edit | config files, at the edge |
//! | `demo` | the offline handoff | a temporary root |
//! | `init` | `exograph init` | the root, the clients |
//! | `repo` | `exograph repo add`, `remove` and `list` | the root's config, git, a remote |
//! | `fit` | the 256 KiB cut of an answer | none |
//! | `follow` | the `[[repo]]` list a running server follows | `exograph.toml` |
//! | `status` | `status` for a root without an index | none |
//! | `tools` | the seam for the tools crate, the session's tools | none |
//! | `serve` | the stdio and HTTP servers | sockets, the clock |
//! | `run` | the commands, the exit codes | everything |
//!
//! The binary is `skeleton/src/main.rs`: it calls [`run_process`] with [`NoTools`].

// The dialect prefers loops with indices and a plain `match` to iterator chains and
// combinators (rattle/CONVENTIONS.md), which is the opposite of what these lints ask.
#![allow(clippy::needless_range_loop)]
#![allow(clippy::manual_find)]
#![allow(clippy::manual_map)]
#![allow(clippy::collapsible_if)]
#![allow(clippy::collapsible_else_if)]
#![allow(clippy::question_mark)]
#![allow(clippy::too_many_arguments)]
#![allow(clippy::never_loop)]
#![allow(clippy::manual_flatten)]

mod api;
pub mod args;
pub mod clients;
mod demo;
mod events;
pub mod fit;
pub mod follow;
pub mod init;
pub mod repo;
pub mod run;
pub mod serve;
pub mod status;
pub mod tools;

pub use args::{Command, USAGE, Who, parse_args, utf8_args};
pub use clients::{
    BrowserOpener, Client, Env, Launch, NoRunner, Outcome, RunOutput, Runner, add_server,
};
pub use fit::{ANSWER_MAX_BYTES, fit_answer};
pub use follow::{CONFIG_SETTLE, Follow, Looked, RepoChanges};
pub use init::{InitEnv, InitOptions, InitReport, OpenRoot, init, open_root};
pub use run::{
    EXIT_FAILED, EXIT_OK, EXIT_USAGE, Failure, Platform, run_main, run_process, run_process_with,
};
pub use serve::{
    HttpServer, HttpStopper, Log, NoSignals, Shutdown, StderrLog, serve_http, serve_stdio,
};
pub use status::VERSION;
pub use tools::{
    NoTools, RemoteRefs, SessionInfo, SessionTools, SyncDone, ToolSet, ToolSource, not_built,
};

#[cfg(test)]
mod repo_tests;
#[cfg(test)]
mod tests;
