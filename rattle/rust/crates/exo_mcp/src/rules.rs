//! The rules of a tool call that its JSON Schema cannot state, because no `oneOf`,
//! `anyOf` or `allOf` may reach a client: "exactly one of" rules and arguments that
//! belong to one `op` only (contract section 3; the wording is in the descriptions of
//! the contract file). A broken rule is `invalid_argument` naming the field. Ported
//! from `src/mcp/rules.rs` of the Rust reference.
//!
//! These checks run on the arguments as the caller gave them, after the schema passed
//! and before any default is applied, so "given" means written out by the caller. They
//! look at the arguments only.
//!
//! How the offending field is named:
//! - an argument that does not belong, or the second of two that exclude each other: its
//!   own name (`symbol`, `note`);
//! - one of several that must be given and none was: the names joined with `|`
//!   (`anchor|repo|note`), since no single one of them is the missing one.
//!
//! An argument that does not apply to the chosen `op` is accepted when it carries its
//! schema default (`depth: 1`, `mode: "literal"`): it asks for nothing.

use exo_json::{Map, Value};

use crate::error::ToolError;

/// The most segments of a `PathGlob` a tool takes.
pub const PATH_GLOB_MAX_SEGMENTS: usize = 64;

type Rule = Result<(), ToolError>;

/// Checks the rules of `tool` on arguments that already passed its schema. A tool this
/// module has no rule for passes.
pub fn check(tool: &str, given: &Map) -> Rule {
    match tool {
        "read" => read(given),
        "symbol" => {
            path_glob(given)?;
            symbol(given)
        }
        "history" => {
            path_glob(given)?;
            history(given)
        }
        "links" => links(given),
        "note_append" => note_append(given),
        "search" => path_glob(given),
        _ => Ok(()),
    }
}

/// The number of segments of a `PathGlob`: empty segments and `.` are not counted.
pub fn path_glob_segments(pattern: &str) -> usize {
    let mut count = 0usize;
    for segment in pattern.split('/') {
        if !segment.is_empty() && segment != "." {
            count = count.saturating_add(1);
        }
    }
    count
}

/// `path` as a `PathGlob` of at most [`PATH_GLOB_MAX_SEGMENTS`] segments.
fn path_glob(given: &Map) -> Rule {
    let Some(glob) = given.get("path").and_then(Value::as_str) else {
        return Ok(());
    };
    let segments = path_glob_segments(glob);
    if segments > PATH_GLOB_MAX_SEGMENTS {
        return Err(ToolError::invalid(
            "path",
            &format!(
                "a path glob has at most {PATH_GLOB_MAX_SEGMENTS} segments, and this one has {segments}"
            ),
        ));
    }
    Ok(())
}

fn op(given: &Map) -> &str {
    given.get("op").and_then(Value::as_str).unwrap_or("")
}

/// Fails when any of `keys` was given, naming the first one.
fn none_of(given: &Map, keys: &[&str], why: &str) -> Rule {
    for key in keys {
        if given.contains_key(key) {
            return Err(ToolError::invalid(key, why));
        }
    }
    Ok(())
}

/// Fails when `key` was given with anything but `default`.
fn only_default(given: &Map, key: &str, default: &Value, why: &str) -> Rule {
    match given.get(key) {
        Some(value) => {
            if value != default {
                return Err(ToolError::invalid(key, why));
            }
            Ok(())
        }
        None => Ok(()),
    }
}

/// `repo` as exactly one repository id with no `*`, for an `op` that reads one file.
fn one_repo(given: &Map, what: &str) -> Rule {
    let Some(repos) = given.get("repo").and_then(Value::as_array) else {
        return Err(ToolError::invalid(
            "repo",
            &format!("{what} needs one repository id"),
        ));
    };
    let one = match (repos.len(), repos.first().and_then(Value::as_str)) {
        (1, Some(id)) => !id.contains('*'),
        _ => false,
    };
    if !one {
        return Err(ToolError::invalid(
            "repo",
            &format!("{what} reads one file: give exactly one repository id, without '*'"),
        ));
    }
    Ok(())
}

/// A `Lines` value: the schema guarantees two integers of at least 1.
fn lines(given: &Map) -> Rule {
    let Some(span) = given.get("lines").and_then(Value::as_array) else {
        return Ok(());
    };
    let first = span.first().and_then(Value::as_f64).unwrap_or(0.0);
    let last = span.get(1).and_then(Value::as_f64).unwrap_or(0.0);
    if first > last {
        return Err(ToolError::invalid(
            "lines",
            "the first line must not be after the last",
        ));
    }
    if last > f64::from(u32::MAX) {
        return Err(ToolError::invalid("lines", "line numbers must fit 32 bits"));
    }
    Ok(())
}

/// `read`: exactly one target: `anchor`; `repo` with `path`; `repo` with `commit`; or
/// `note`.
fn read(given: &Map) -> Rule {
    let mut targets: Vec<&str> = Vec::new();
    for key in ["anchor", "repo", "note"] {
        if given.contains_key(key) {
            targets.push(key);
        }
    }
    let target = match (targets.first(), targets.get(1)) {
        (None, _) => {
            return Err(ToolError::invalid(
                "anchor|repo|note",
                "give exactly one target: anchor; repo with path; repo with commit; or note",
            ));
        }
        (Some(one), None) => *one,
        (Some(first), Some(second)) => {
            return Err(ToolError::invalid(
                second,
                &format!("{first} and {second} are two targets; give exactly one"),
            ));
        }
    };
    if target != "note" {
        none_of(given, &["vault"], "applies to a note target only")?;
    }
    match target {
        "anchor" => none_of(
            given,
            &["path", "symbol", "commit", "ref", "as_of"],
            "does not apply to an anchor, which names its own file, span and commit",
        )?,
        "note" => none_of(
            given,
            &["path", "symbol", "commit", "ref", "as_of"],
            "does not apply to a note",
        )?,
        _ => {
            if !given.contains_key("path") && !given.contains_key("commit") {
                return Err(ToolError::invalid(
                    "path|commit",
                    "with repo, give path to read a file or commit to read a diff",
                ));
            }
            if given.contains_key("commit") {
                none_of(
                    given,
                    &["symbol", "ref", "as_of"],
                    "does not apply to a commit's diff; with commit, only path narrows it",
                )?;
            }
        }
    }
    lines(given)
}

/// `symbol`: `name` unless `op` is `outline`; `outline` takes one repository and the
/// path of one file; `depth` belongs to `callers` and `callees`.
fn symbol(given: &Map) -> Rule {
    let op = op(given);
    if op == "outline" {
        one_repo(given, "op outline")?;
        if !given.contains_key("path") {
            return Err(ToolError::invalid(
                "path",
                "op outline needs the path of one file",
            ));
        }
        none_of(
            given,
            &["name"],
            "does not apply to op outline, which lists every symbol of the file",
        )?;
    } else if !given.contains_key("name") {
        return Err(ToolError::invalid(
            "name",
            "is required unless op is outline",
        ));
    }
    if op != "callers" && op != "callees" {
        only_default(
            given,
            "depth",
            &Value::from(1),
            "applies to op callers and op callees only",
        )?;
    }
    Ok(())
}

/// `history`: `symbol` with `log`, `lines` with `blame`, `query` and `mode` with
/// `pickaxe`, `group_by` with `activity`; `pickaxe` needs `query`, `activity` needs
/// `group_by`, `blame` needs one repository and one path.
fn history(given: &Map) -> Rule {
    let op = op(given);
    if op != "log" {
        none_of(given, &["symbol"], "applies to op log only")?;
    } else if given.contains_key("symbol") && !given.contains_key("path") {
        return Err(ToolError::invalid(
            "path",
            "symbol is a qualified name inside path: give the path too",
        ));
    }
    if op == "blame" {
        one_repo(given, "op blame")?;
        if !given.contains_key("path") {
            return Err(ToolError::invalid(
                "path",
                "op blame needs the path of one file",
            ));
        }
    } else {
        none_of(given, &["lines"], "applies to op blame only")?;
    }
    if op == "pickaxe" {
        if !given.contains_key("query") {
            return Err(ToolError::invalid("query", "is required for op pickaxe"));
        }
    } else {
        none_of(given, &["query"], "applies to op pickaxe only")?;
        only_default(
            given,
            "mode",
            &Value::from("literal"),
            "applies to op pickaxe only",
        )?;
    }
    if op == "activity" {
        if !given.contains_key("group_by") {
            return Err(ToolError::invalid(
                "group_by",
                "is required for op activity",
            ));
        }
    } else {
        none_of(given, &["group_by"], "applies to op activity only")?;
    }
    lines(given)
}

/// `links`: exactly one subject: `repo` (optionally with `path` and `symbol`), or `note`
/// (optionally with `line_id`).
fn links(given: &Map) -> Rule {
    match (given.contains_key("repo"), given.contains_key("note")) {
        (false, false) => Err(ToolError::invalid(
            "repo|note",
            "give exactly one subject: repo, or note",
        )),
        (true, true) => Err(ToolError::invalid(
            "note",
            "repo and note are two subjects; give exactly one",
        )),
        (true, false) => none_of(
            given,
            &["line_id", "vault"],
            "applies to a note subject only",
        ),
        (false, true) => none_of(given, &["path", "symbol"], "applies to a repo subject only"),
    }
}

fn count(given: &Map, key: &str) -> usize {
    match given.get(key).and_then(Value::as_array) {
        Some(items) => items.len(),
        None => 0,
    }
}

/// `note_append`: at least one observation or relation; `title` and `type` only when
/// creating a note, which is when `expected_checksum` is left out; `effective_to` needs
/// `effective_from`.
fn note_append(given: &Map) -> Rule {
    if count(given, "observations").saturating_add(count(given, "relations")) == 0 {
        return Err(ToolError::invalid(
            "observations|relations",
            "give at least one observation or relation",
        ));
    }
    if given.contains_key("expected_checksum") {
        none_of(
            given,
            &["title", "type"],
            "is for creating a note; expected_checksum says the note already exists",
        )?;
    }
    if let Some(observations) = given.get("observations").and_then(Value::as_array) {
        for (i, observation) in observations.iter().enumerate() {
            if observation.get("effective_to").is_some()
                && observation.get("effective_from").is_none()
            {
                return Err(ToolError::invalid(
                    &format!("observations[{i}].effective_to"),
                    "needs effective_from",
                ));
            }
        }
    }
    Ok(())
}
