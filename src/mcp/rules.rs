//! The rules of a tool call that its JSON Schema cannot state, because no `oneOf`,
//! `anyOf` or `allOf` may reach a client: "exactly one of" rules and arguments that
//! belong to one `op` only (contract section 3; the wording is in the descriptions of
//! `docs/contract/tools-v2.json`). A broken rule is `invalid_argument` naming the field.
//!
//! These checks run on the arguments as the caller gave them, after the schema passed
//! and before any default is applied, so "given" means written out by the caller. They
//! look at the arguments only: nothing here reads the config, the index or the vault.
//!
//! How the offending field is named:
//! - an argument that does not belong, or the second of two that exclude each other: its
//!   own name (`symbol`, `note`);
//! - one of several that must be given and none was: the names joined with `|`
//!   (`anchor|repo|note`), since no single one of them is the missing one.
//!
//! An argument that does not apply to the chosen `op` is accepted when it carries its
//! schema default (`depth: 1`, `mode: "literal"`): it asks for nothing.

use serde_json::{Map, Value};

use super::ToolName;
use crate::error::{Error, Result};
use crate::util::{PATH_GLOB_MAX_SEGMENTS, path_glob_segments};

type Args = Map<String, Value>;

/// Checks the rules of `tool` on arguments that already passed its schema.
pub fn check(tool: ToolName, given: &Args) -> Result<()> {
    match tool {
        ToolName::Read => read(given),
        ToolName::Symbol => path_glob(given).and_then(|()| symbol(given)),
        ToolName::History => path_glob(given).and_then(|()| history(given)),
        ToolName::Links => links(given),
        ToolName::NoteAppend => note_append(given),
        ToolName::Search => path_glob(given),
        ToolName::Map | ToolName::Status => Ok(()),
    }
}

/// `path` as a `PathGlob` of at most [`PATH_GLOB_MAX_SEGMENTS`] segments (tools-v2.json
/// states it in words; the schema bounds the length). A glob is matched against every
/// path of a tree at a cost of its segments times the path's.
fn path_glob(given: &Args) -> Result<()> {
    let Some(glob) = given.get("path").and_then(Value::as_str) else {
        return Ok(());
    };
    let segments = path_glob_segments(glob);
    if segments > PATH_GLOB_MAX_SEGMENTS {
        return Err(Error::invalid(
            "path",
            format!(
                "a path glob has at most {PATH_GLOB_MAX_SEGMENTS} segments, and this one has {segments}"
            ),
        ));
    }
    Ok(())
}

fn op(given: &Args) -> &str {
    given.get("op").and_then(Value::as_str).unwrap_or_default()
}

/// The first of `keys` that was given.
fn first_given<'a>(given: &Args, keys: &[&'a str]) -> Option<&'a str> {
    keys.iter().copied().find(|key| given.contains_key(*key))
}

/// Fails when any of `keys` was given, naming the first one.
fn none_of(given: &Args, keys: &[&str], why: &str) -> Result<()> {
    match first_given(given, keys) {
        Some(key) => Err(Error::invalid(key, why)),
        None => Ok(()),
    }
}

/// Fails when `key` was given with anything but `default`.
fn only_default(given: &Args, key: &str, default: &Value, why: &str) -> Result<()> {
    match given.get(key) {
        Some(value) if value != default => Err(Error::invalid(key, why)),
        _ => Ok(()),
    }
}

/// `repo` as exactly one repository id with no `*`, for an `op` that reads one file.
fn one_repo(given: &Args, what: &str) -> Result<()> {
    let repos = given
        .get("repo")
        .and_then(Value::as_array)
        .ok_or_else(|| Error::invalid("repo", format!("{what} needs one repository id")))?;
    let one = repos.len() == 1 && repos[0].as_str().is_some_and(|id| !id.contains('*'));
    if !one {
        return Err(Error::invalid(
            "repo",
            format!("{what} reads one file: give exactly one repository id, without '*'"),
        ));
    }
    Ok(())
}

/// A `Lines` value: the schema guarantees two integers of at least 1.
fn lines(given: &Args) -> Result<()> {
    let Some(span) = given.get("lines").and_then(Value::as_array) else {
        return Ok(());
    };
    let bound = |i: usize| span.get(i).and_then(Value::as_f64).unwrap_or(0.0);
    let (first, last) = (bound(0), bound(1));
    if first > last {
        return Err(Error::invalid(
            "lines",
            "the first line must not be after the last",
        ));
    }
    if last > f64::from(u32::MAX) {
        return Err(Error::invalid("lines", "line numbers must fit 32 bits"));
    }
    Ok(())
}

/// `read`: exactly one target: `anchor`; `repo` with `path`; `repo` with `commit`; or
/// `note`.
fn read(given: &Args) -> Result<()> {
    let targets: Vec<&str> = ["anchor", "repo", "note"]
        .into_iter()
        .filter(|key| given.contains_key(*key))
        .collect();
    let target = match targets.as_slice() {
        [] => {
            return Err(Error::invalid(
                "anchor|repo|note",
                "give exactly one target: anchor; repo with path; repo with commit; or note",
            ));
        }
        [one] => *one,
        [first, second, ..] => {
            return Err(Error::invalid(
                *second,
                format!("{first} and {second} are two targets; give exactly one"),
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
                return Err(Error::invalid(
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
fn symbol(given: &Args) -> Result<()> {
    let op = op(given);
    if op == "outline" {
        one_repo(given, "op outline")?;
        if !given.contains_key("path") {
            return Err(Error::invalid(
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
        return Err(Error::invalid("name", "is required unless op is outline"));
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
fn history(given: &Args) -> Result<()> {
    let op = op(given);
    if op != "log" {
        none_of(given, &["symbol"], "applies to op log only")?;
    } else if given.contains_key("symbol") && !given.contains_key("path") {
        return Err(Error::invalid(
            "path",
            "symbol is a qualified name inside path: give the path too",
        ));
    }
    if op == "blame" {
        one_repo(given, "op blame")?;
        if !given.contains_key("path") {
            return Err(Error::invalid(
                "path",
                "op blame needs the path of one file",
            ));
        }
    } else {
        none_of(given, &["lines"], "applies to op blame only")?;
    }
    if op == "pickaxe" {
        if !given.contains_key("query") {
            return Err(Error::invalid("query", "is required for op pickaxe"));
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
            return Err(Error::invalid("group_by", "is required for op activity"));
        }
    } else {
        none_of(given, &["group_by"], "applies to op activity only")?;
    }
    lines(given)
}

/// `links`: exactly one subject: `repo` (optionally with `path` and `symbol`), or `note`
/// (optionally with `line_id`).
fn links(given: &Args) -> Result<()> {
    match (given.contains_key("repo"), given.contains_key("note")) {
        (false, false) => Err(Error::invalid(
            "repo|note",
            "give exactly one subject: repo, or note",
        )),
        (true, true) => Err(Error::invalid(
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

/// `note_append`: at least one observation or relation; `title` and `type` only when
/// creating a note, which is when `expected_checksum` is left out; `effective_to` needs
/// `effective_from`.
///
/// Whether the note exists is not looked up here. `vault::append` reports a `title` on a
/// note that exists, and a missing `title` on one that does not, after its `refused`
/// checks.
fn note_append(given: &Args) -> Result<()> {
    let count = |key: &str| given.get(key).and_then(Value::as_array).map_or(0, Vec::len);
    if count("observations") + count("relations") == 0 {
        return Err(Error::invalid(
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
                return Err(Error::invalid(
                    format!("observations[{i}].effective_to"),
                    "needs effective_from",
                ));
            }
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn ok(tool: ToolName, args: Value) {
        if let Err(e) = check(tool, args.as_object().unwrap()) {
            panic!("{tool} {args} was refused: {e}");
        }
    }

    fn field(tool: ToolName, args: Value) -> String {
        let e = match check(tool, args.as_object().unwrap()) {
            Ok(()) => panic!("{tool} {args} was accepted"),
            Err(e) => e,
        };
        assert_eq!(e.code(), "invalid_argument", "{e}");
        e.to_json()["error"]["field"].as_str().unwrap().to_string()
    }

    #[test]
    fn tools_without_extra_rules() {
        ok(ToolName::Search, json!({"query": "x", "group_by": "repo"}));
        ok(ToolName::Map, json!({}));
        ok(ToolName::Status, json!({"repo": ["a/*"]}));
    }

    #[test]
    fn a_path_glob_has_at_most_64_segments() {
        let glob = |n: usize| vec!["*"; n].join("/");
        for tool in [ToolName::Search, ToolName::Symbol, ToolName::History] {
            let mut args = match tool {
                ToolName::Search => json!({"query": "x"}),
                ToolName::Symbol => json!({"op": "definitions", "name": "x"}),
                _ => json!({"op": "log"}),
            };
            args["path"] = json!(glob(64));
            ok(tool, args.clone());
            // Empty parts and `.` are not segments.
            args["path"] = json!(format!("./{}//", glob(64)));
            ok(tool, args.clone());
            args["path"] = json!(glob(65));
            assert_eq!(field(tool, args), "path", "{tool}");
        }
    }

    #[test]
    fn read_takes_exactly_one_target() {
        use ToolName::Read;
        ok(Read, json!({"anchor": "code://h/o/r/a.rs@1234567"}));
        ok(
            Read,
            json!({"anchor": "code://h/o/r/a.rs@1234567", "lines": [1, 40], "max_lines": 10}),
        );
        ok(Read, json!({"repo": "h/o/r", "path": "a.rs"}));
        ok(
            Read,
            json!({"repo": "h/o/r", "path": "a.rs", "symbol": "A.b", "ref": "main", "as_of": "2026-09-30"}),
        );
        ok(Read, json!({"repo": "h/o/r", "commit": "main"}));
        ok(
            Read,
            json!({"repo": "h/o/r", "commit": "main", "path": "src", "lines": [1, 10]}),
        );
        ok(
            Read,
            json!({"note": "projects/pricing.md", "lines": [5, 5], "verbosity": "detailed"}),
        );

        assert_eq!(field(Read, json!({})), "anchor|repo|note");
        assert_eq!(field(Read, json!({"path": "a.rs"})), "anchor|repo|note");
        assert_eq!(
            field(Read, json!({"anchor": "code://x", "note": "n"})),
            "note"
        );
        assert_eq!(
            field(Read, json!({"repo": "r", "path": "p", "note": "n"})),
            "note"
        );
        assert_eq!(
            field(
                Read,
                json!({"anchor": "code://x", "repo": "r", "note": "n"})
            ),
            "repo"
        );
        assert_eq!(field(Read, json!({"repo": "h/o/r"})), "path|commit");
        assert_eq!(
            field(Read, json!({"repo": "h/o/r", "symbol": "A"})),
            "path|commit"
        );
        assert_eq!(
            field(Read, json!({"anchor": "code://x", "path": "a.rs"})),
            "path"
        );
        assert_eq!(
            field(Read, json!({"anchor": "code://x", "symbol": "A"})),
            "symbol"
        );
        assert_eq!(
            field(Read, json!({"anchor": "code://x", "as_of": "main"})),
            "as_of"
        );
        assert_eq!(field(Read, json!({"note": "n", "ref": "main"})), "ref");
        assert_eq!(
            field(Read, json!({"note": "n", "commit": "abc1234"})),
            "commit"
        );
        assert_eq!(
            field(Read, json!({"repo": "r", "commit": "c", "symbol": "A"})),
            "symbol"
        );
        assert_eq!(
            field(Read, json!({"repo": "r", "commit": "c", "as_of": "main"})),
            "as_of"
        );
        assert_eq!(
            field(Read, json!({"repo": "r", "commit": "c", "ref": "main"})),
            "ref"
        );
        assert_eq!(field(Read, json!({"note": "n", "lines": [9, 3]})), "lines");
        assert_eq!(
            field(Read, json!({"note": "n", "lines": [1, 4_294_967_296u64]})),
            "lines"
        );
        ok(Read, json!({"note": "n", "lines": [1, 4_294_967_295u64]}));
    }

    #[test]
    fn symbol_needs_a_name_unless_it_outlines_a_file() {
        use ToolName::Symbol;
        ok(
            Symbol,
            json!({"op": "definitions", "name": "PricingClient"}),
        );
        ok(
            Symbol,
            json!({"op": "references", "name": "price", "repo": ["a/*"], "kind": ["method"]}),
        );
        ok(
            Symbol,
            json!({"op": "callers", "name": "price", "depth": 3}),
        );
        ok(
            Symbol,
            json!({"op": "callees", "name": "price", "depth": 5}),
        );
        ok(
            Symbol,
            json!({"op": "outline", "repo": ["h/o/r"], "path": "src/lib.rs", "kind": ["function"]}),
        );
        // An inapplicable argument at its default asks for nothing.
        ok(
            Symbol,
            json!({"op": "definitions", "name": "x", "depth": 1}),
        );
        ok(
            Symbol,
            json!({"op": "outline", "repo": ["h/o/r"], "path": "a.rs", "depth": 1}),
        );

        for op in ["definitions", "references", "callers", "callees"] {
            assert_eq!(field(Symbol, json!({"op": op})), "name", "{op}");
        }
        assert_eq!(
            field(
                Symbol,
                json!({"op": "definitions", "name": "x", "depth": 2})
            ),
            "depth"
        );
        assert_eq!(
            field(Symbol, json!({"op": "references", "name": "x", "depth": 2})),
            "depth"
        );
        assert_eq!(
            field(Symbol, json!({"op": "outline", "path": "a.rs"})),
            "repo"
        );
        assert_eq!(
            field(
                Symbol,
                json!({"op": "outline", "repo": ["a", "b"], "path": "a.rs"})
            ),
            "repo"
        );
        assert_eq!(
            field(
                Symbol,
                json!({"op": "outline", "repo": ["h/o/*"], "path": "a.rs"})
            ),
            "repo"
        );
        assert_eq!(
            field(Symbol, json!({"op": "outline", "repo": ["h/o/r"]})),
            "path"
        );
        assert_eq!(
            field(
                Symbol,
                json!({"op": "outline", "repo": ["h/o/r"], "path": "a.rs", "name": "x"})
            ),
            "name"
        );
        assert_eq!(
            field(
                Symbol,
                json!({"op": "outline", "repo": ["h/o/r"], "path": "a.rs", "depth": 2})
            ),
            "depth"
        );
    }

    #[test]
    fn history_arguments_follow_the_op() {
        use ToolName::History;
        ok(History, json!({"op": "log"}));
        ok(
            History,
            json!({"op": "log", "repo": ["a/*"], "path": "src", "since": "2026-01-01", "author": {"kind": "ai"}}),
        );
        ok(
            History,
            json!({"op": "log", "path": "src/price.rs", "symbol": "PricingClient.price"}),
        );
        ok(History, json!({"op": "log", "mode": "literal"}));
        ok(
            History,
            json!({"op": "blame", "repo": ["h/o/r"], "path": "src/price.rs"}),
        );
        ok(
            History,
            json!({"op": "blame", "repo": ["h/o/r"], "path": "a.rs", "lines": [3, 9], "until": "v1"}),
        );
        ok(History, json!({"op": "pickaxe", "query": "fn price"}));
        ok(
            History,
            json!({"op": "pickaxe", "query": "fn\\s+price", "mode": "regex", "path": "src"}),
        );
        ok(History, json!({"op": "activity", "group_by": "month"}));
        ok(
            History,
            json!({"op": "activity", "group_by": "kind", "first_parent": false}),
        );

        assert_eq!(
            field(History, json!({"op": "log", "symbol": "A.b"})),
            "path"
        );
        assert_eq!(
            field(
                History,
                json!({"op": "blame", "repo": ["r"], "path": "p", "symbol": "A"})
            ),
            "symbol"
        );
        assert_eq!(
            field(
                History,
                json!({"op": "pickaxe", "query": "q", "symbol": "A"})
            ),
            "symbol"
        );
        assert_eq!(
            field(History, json!({"op": "log", "lines": [1, 2]})),
            "lines"
        );
        assert_eq!(
            field(
                History,
                json!({"op": "activity", "group_by": "repo", "lines": [1, 2]})
            ),
            "lines"
        );
        assert_eq!(field(History, json!({"op": "blame", "path": "p"})), "repo");
        assert_eq!(
            field(
                History,
                json!({"op": "blame", "repo": ["a", "b"], "path": "p"})
            ),
            "repo"
        );
        assert_eq!(
            field(
                History,
                json!({"op": "blame", "repo": ["a/*"], "path": "p"})
            ),
            "repo"
        );
        assert_eq!(
            field(History, json!({"op": "blame", "repo": ["r"]})),
            "path"
        );
        assert_eq!(
            field(
                History,
                json!({"op": "blame", "repo": ["r"], "path": "p", "lines": [4, 2]})
            ),
            "lines"
        );
        assert_eq!(field(History, json!({"op": "pickaxe"})), "query");
        assert_eq!(field(History, json!({"op": "log", "query": "q"})), "query");
        assert_eq!(
            field(History, json!({"op": "log", "mode": "regex"})),
            "mode"
        );
        assert_eq!(field(History, json!({"op": "activity"})), "group_by");
        assert_eq!(
            field(History, json!({"op": "log", "group_by": "month"})),
            "group_by"
        );
        assert_eq!(
            field(
                History,
                json!({"op": "blame", "repo": ["r"], "path": "p", "group_by": "month"})
            ),
            "group_by"
        );
    }

    #[test]
    fn links_take_exactly_one_subject() {
        use ToolName::Links;
        ok(Links, json!({"repo": "h/o/r"}));
        ok(
            Links,
            json!({"repo": "h/o/r", "path": "src/a.rs", "symbol": "A.b", "direction": "in"}),
        );
        ok(Links, json!({"repo": "h/o/r", "symbol": "A.b"}));
        ok(
            Links,
            json!({"note": "Pricing", "line_id": "7eb7bae91f7a", "kind": ["evidence"], "depth": 3}),
        );
        ok(
            Links,
            json!({"note": "projects/pricing.md", "group_by": "kind"}),
        );

        assert_eq!(field(Links, json!({})), "repo|note");
        assert_eq!(field(Links, json!({"path": "a.rs"})), "repo|note");
        assert_eq!(field(Links, json!({"repo": "r", "note": "n"})), "note");
        assert_eq!(
            field(Links, json!({"repo": "r", "line_id": "7eb7bae91f7a"})),
            "line_id"
        );
        assert_eq!(field(Links, json!({"note": "n", "path": "a.rs"})), "path");
        assert_eq!(field(Links, json!({"note": "n", "symbol": "A"})), "symbol");
    }

    #[test]
    fn note_append_needs_a_line_and_a_title_only_when_creating() {
        use ToolName::NoteAppend;
        let observation = json!({"category": "decision", "text": "t", "provenance": "stated", "unsourced": "review"});
        let relation = json!({"type": "depends_on", "target": "Claims Intake"});
        ok(
            NoteAppend,
            json!({"note": "a.md", "expected_checksum": "sha256:00", "observations": [observation]}),
        );
        ok(
            NoteAppend,
            json!({"note": "a.md", "expected_checksum": "sha256:00", "relations": [relation]}),
        );
        ok(
            NoteAppend,
            json!({"note": "a.md", "title": "A", "type": "project", "observations": [observation], "relations": [relation]}),
        );
        // No checksum and no title: the note may exist (stale_checksum) or not (the
        // vault asks for the title). Only the vault can tell, so this layer lets it by.
        ok(NoteAppend, json!({"note": "a.md", "relations": [relation]}));
        ok(
            NoteAppend,
            json!({"note": "a.md", "title": "A", "observations": [
                {"category": "status", "text": "t", "provenance": "stated",
                 "effective_from": "2026-06-10", "effective_to": "2026-07-27"}]}),
        );

        assert_eq!(
            field(NoteAppend, json!({"note": "a.md"})),
            "observations|relations"
        );
        assert_eq!(
            field(
                NoteAppend,
                json!({"note": "a.md", "observations": [], "relations": []})
            ),
            "observations|relations"
        );
        assert_eq!(
            field(
                NoteAppend,
                json!({"note": "a.md", "expected_checksum": "sha256:00", "title": "A", "relations": [relation]})
            ),
            "title"
        );
        assert_eq!(
            field(
                NoteAppend,
                json!({"note": "a.md", "expected_checksum": "sha256:00", "type": "project", "relations": [relation]})
            ),
            "type"
        );
        assert_eq!(
            field(
                NoteAppend,
                json!({"note": "a.md", "title": "A", "observations": [
                    observation,
                    {"category": "status", "text": "t", "provenance": "stated", "effective_to": "2026-07-27"}]})
            ),
            "observations[1].effective_to"
        );
    }
}
