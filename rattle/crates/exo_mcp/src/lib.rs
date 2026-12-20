//! The MCP server layer of Exograph: JSON-RPC messages, the tool schemas and their
//! validator, the session state machine, and the stdio and streamable-HTTP transports.
//! The tools themselves sit behind [`Tools`]; another crate implements them.
//!
//! See NOTES.md for the protocol surface, the module split and what differs from the
//! Rust reference (which uses the `rmcp` crate for all of this).

pub mod contract;
pub mod error;
pub mod http;
pub mod http_checks;
pub mod jsonrpc;
pub mod limits;
pub mod rules;
pub mod schema;
pub mod serde_text;
pub mod session;
pub mod stdio;

pub use error::ToolError;
pub use jsonrpc::{Incoming, Outgoing, RequestId, RpcError};
pub use schema::{Catalog, TOOL_NAMES, ToolDef};
pub use session::{CallContext, ClientInfo, ServerInfo, Session, Step, ToolResult, Tools, handle};

#[cfg(test)]
mod tests;
