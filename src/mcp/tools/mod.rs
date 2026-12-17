//! The eight tools, one file each.
//!
//! [`super::call_tool`] validates a call and hands it to `dispatch`, which runs the
//! tool's `run` function and serialises what it returns. A tool file needs nothing
//! outside itself: it reads its arguments from the [`Call`], opens index files through
//! `ctx.views`, calls the module that owns the data, and returns its response type from
//! [`super::types`]. Recording the read-set, catching a panic and shaping an error for
//! the client all happen after `run` returns, in [`super::call_tool`].
//!
//! All eight are implemented. Each file's header says what its `run` returns and what
//! is already checked before it runs; the guesses each one makes are recorded under its
//! own heading in `docs/ASSUMPTIONS.md`.

pub mod history;
pub mod links;
pub mod map;
pub mod note_append;
pub mod read;
pub mod search;
pub mod status;
pub mod symbol;

use serde_json::Value;

use super::support::{Call, to_value};
use super::{Ctx, ToolName};
use crate::error::Result;

/// Runs the tool a validated call names and returns its response as JSON.
pub(crate) fn dispatch(ctx: &mut Ctx, call: &Call<'_>) -> Result<Value> {
    match call.tool {
        ToolName::Search => to_value(&search::run(ctx, call)?),
        ToolName::Read => to_value(&read::run(ctx, call)?),
        ToolName::Symbol => to_value(&symbol::run(ctx, call)?),
        ToolName::Map => to_value(&map::run(ctx, call)?),
        ToolName::History => to_value(&history::run(ctx, call)?),
        ToolName::Links => to_value(&links::run(ctx, call)?),
        ToolName::NoteAppend => to_value(&note_append::run(ctx, call)?),
        ToolName::Status => to_value(&status::run(ctx, call)?),
    }
}
