//! exo_http: a small HTTP/1.1 server for the hosted MCP transport (contract 7.4), on
//! `std::net` and threads. Transport only: no JSON, no MCP, no TLS. See NOTES.md for the
//! behaviours it has to show, and rattle/CONVENTIONS.md for how it is written.
//!
//! - [`parse`]: the incremental request parser, pure.
//! - [`response`]: responses, server-sent events and their bytes, pure.
//! - [`policy`]: the bearer token, the `Host` and `Origin` rule, sources; pure.
//! - [`server`]: the accept loop, connection threads and timeouts.

pub mod parse;
pub mod policy;
pub mod response;
pub mod server;

pub use parse::{Framing, Head, Headers, Limits, One, ParseError, Parser, Phase, Request, Version};
pub use response::{Body, Event, EventStream, Next, NoStream, Response};
pub use server::{Admission, Config, Handler, Notice, Server, Stopper};

#[cfg(test)]
mod tests;
