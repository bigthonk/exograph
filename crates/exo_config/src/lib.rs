//! `exograph.toml`: a reader for the TOML it can be written in, the configuration it
//! holds, and the text `exograph init` writes. See NOTES.md.

pub mod config;
pub mod datetime;
pub mod document;
pub mod edit;
pub mod error;
pub mod events;
pub mod init;
pub mod lexer;
pub mod plain;
pub mod raw;
pub mod scalar;
pub mod strings;
pub mod value;

pub use config::{
    AgentConfig, Config, DEFAULT_COMMIT_SECONDS, DEFAULT_MAX_TEXT_BYTES, DEFAULT_POLL_SECONDS,
    FILE_NAME, PersonConfig, RepoConfig, SCHEMA_VERSION, is_agent_name, is_local_path,
    repo_id_from_url, validate_repo_id,
};
pub use document::parse as parse_toml;
pub use error::{Span, TomlError};
pub use init::{
    NewRoot, default_root, login_name, name_from_login, repo_url, toml_string, write_config,
};
pub use value::{Array, Entry, Integer, Item, Table, Value};

#[cfg(test)]
mod edit_tests;
#[cfg(test)]
mod tests;
