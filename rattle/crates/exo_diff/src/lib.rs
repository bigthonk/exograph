//! exo_diff: the line diff and the blame of the Exograph memory server, without git.
//!
//! Replaces what the Rust reference takes from `gix` with the features `blob-diff` and
//! `blame` (`diff_lines`, `is_binary` and `blame` in `src/git/mirror.rs`):
//!
//! - lines as tokens ([`split_lines`], [`intern`]);
//! - the histogram diff with its fallback to the Myers diff, then git's slider and
//!   indent heuristics, giving the same hunks as `gix` ([`diff_lines`]);
//! - what the history index does with hunks ([`overlaps`], [`hunks_touch`],
//!   [`new_to_old`], [`old_to_new`], [`whole_file_hunks`], [`line_counts`]);
//! - blame over a history the caller supplies ([`blame`], [`History`]).
//!
//! Pure: no file or git access, no other crate. Nothing here panics on any input, and
//! every loop that depends on the input spends from an explicit work limit. See
//! `rattle/CONVENTIONS.md` and `NOTES.md`.

// The conventions prefer indices, plain `match` arms and nested `if`s to iterator
// chains, guards and `if let` chains.
#![allow(clippy::needless_range_loop)]
#![allow(clippy::collapsible_if)]
#![allow(clippy::single_match)]
#![allow(clippy::manual_find)]
#![allow(clippy::question_mark)]

mod blame;
mod budget;
mod histogram;
mod hunks;
mod lines;
mod myers;
mod ordmap;
mod post;

#[cfg(test)]
#[allow(clippy::type_complexity)]
mod expected;
#[cfg(test)]
#[allow(clippy::same_item_push)]
mod testgen;
#[cfg(test)]
mod tests;

pub use blame::{
    BLAME_MAX_COMMITS, BLAME_MAX_DIFF_LINES, BlameError, BlameHunk, BlameLimits, History, blame,
    blame_since,
};
pub use hunks::{
    Cut, Limits, LineDiff, LineHunk, LineMap, MAX_DIFF_WORK, MAX_DIFFED_LINES, count_lines,
    diff_lines, diff_lines_limited, diff_work, hunks_touch, is_binary, line_counts, new_to_old,
    old_to_new, overlaps, whole_file_hunks,
};
pub use lines::{Interned, intern, split_lines};
