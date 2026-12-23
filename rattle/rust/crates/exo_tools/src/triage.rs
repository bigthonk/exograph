//! The Inspector drafts a correction from a detailed read. Every triage
//! action appends a single stated observation as the person in this session.
//! The checksum always comes from the request, even after re-reading the note.

use std::collections::BTreeSet;

use exo_json::{Map, ObjectBuilder, Value};
use exo_mcp::{Catalog, ToolError, ToolResult};
use exo_notes::drift::{DriftState, Target};
use exo_regex::Regex;
use exo_vault::{Anchor, Observation, ParsedLine, Provenance, parse_line};

use crate::Ctx;
use crate::call::Call;
use crate::drift::DriftEngine;
use crate::err::{Result, internal, invalid, not_found, refused};
use crate::{note_append, read, review};

const DRAFT_FIELDS: [&str; 3] = ["vault", "note", "line_id"];
const WRITE_FIELDS: [&str; 7] = [
    "vault",
    "note",
    "line_id",
    "expected_checksum",
    "text",
    "sources",
    "unsourced",
];

fn malformed(why: &str) -> ToolError {
    invalid(
        "arguments",
        &format!("the body is not the request this route takes: {why}"),
    )
}

fn unknown(key: &str, allowed: &[&str]) -> ToolError {
    let expected = match allowed {
        ["title", "at"] => String::from("expected `title` or `at`"),
        _ => format!("expected one of `{}`", allowed.join("`, `")),
    };
    malformed(&format!("unknown field `{key}`, {expected}"))
}

// The reference converts a JSON value with sorted keys to a typed request.
// Present fields are checked in that order before reporting missing fields.
fn present(args: &Map, allowed: &[&str]) -> Result<Vec<Value>> {
    let mut keys: Vec<_> = args.keys().collect();
    keys.sort_unstable();
    let mut supplied = Vec::new();
    for key in keys {
        if !allowed.contains(&key) {
            return Err(unknown(key, allowed));
        }
        match key {
            "sources" => supplied = sources(args)?,
            "text" | "unsourced" => {
                optional(args, key)?;
            }
            _ => {
                required(args, key)?;
            }
        }
    }
    Ok(supplied)
}

/// Match the request deserializer's diagnostic for a value of the wrong type.
fn unexpected(value: &Value, expected: &str) -> ToolError {
    let got = match value {
        Value::Null => "null".to_string(),
        Value::Bool(b) => format!("boolean `{b}`"),
        Value::String(s) => format!("string {s:?}"),
        Value::Number(n) if n.is_f64() => format!("floating point `{n}`"),
        Value::Number(n) => format!("integer `{n}`"),
        Value::Array(_) => "sequence".to_string(),
        Value::Object(_) => "map".to_string(),
    };
    malformed(&format!("invalid type: {got}, expected {expected}"))
}

fn required<'a>(args: &'a Map, key: &str) -> Result<&'a str> {
    match args.get(key) {
        Some(Value::String(s)) => Ok(s),
        Some(other) => Err(unexpected(other, "a string")),
        None => Err(malformed(&format!("missing field `{key}`"))),
    }
}

fn optional<'a>(args: &'a Map, key: &str) -> Result<Option<&'a str>> {
    match args.get(key) {
        None | Some(Value::Null) => Ok(None),
        _ => Ok(Some(required(args, key)?)),
    }
}

fn sources(args: &Map) -> Result<Vec<Value>> {
    let mut out = Vec::new();
    let Some(value) = args.get("sources") else {
        return Ok(out);
    };
    let Some(list) = value.as_array() else {
        return Err(unexpected(value, "a sequence"));
    };
    for item in list {
        let Some(source) = item.as_object() else {
            return Err(unexpected(item, "struct SourceRequest"));
        };
        // API v1 ReviewSource is an object, including when the source has no location.
        let mut keys: Vec<_> = source.keys().collect();
        keys.sort_unstable();
        for key in keys {
            match key {
                "title" => {
                    required(source, key)?;
                }
                "at" => {
                    optional(source, key)?;
                }
                _ => return Err(unknown(key, &["title", "at"])),
            }
        }
        out.push(
            ObjectBuilder::new()
                .field("title", required(source, "title")?)
                .field_opt("at", optional(source, "at")?)
                .build(),
        );
    }
    Ok(out)
}

struct Line<'a> {
    vault: &'a str,
    note: &'a str,
    id: &'a str,
}

pub fn answer(ctx: &mut Ctx<'_>, route: &str, args: &Map) -> ToolResult {
    let sources = match route {
        "review/draft" => present(args, &DRAFT_FIELDS)?,
        "review/correct" | "review/accept" | "review/dismiss" => present(args, &WRITE_FIELDS)?,
        _ => return Err(not_found("no such review route")),
    };
    let line = Line {
        vault: required(args, "vault")?,
        note: required(args, "note")?,
        id: required(args, "line_id")?,
    };
    if route == "review/draft" {
        let loaded = load(ctx, &Catalog::contract()?, &line)?;
        let mut result = draft(&line, loaded)?;
        result.sort_all_keys();
        return Ok(result);
    }
    let expected = required(args, "expected_checksum")?;
    let text = optional(args, "text")?;
    let unsourced = optional(args, "unsourced")?;
    if route == "review/correct" && text.unwrap_or("").is_empty() {
        return Err(invalid(
            "text",
            "a correction sends the draft the person confirmed",
        ));
    }
    let Some(caller) = ctx.caller else {
        return Err(refused(
            "this session has no caller; human curation writes as a person",
        ));
    };
    if caller.chain.len() != 1 || !caller.actor().is_person() {
        return Err(refused(&format!(
            "human curation writes only as a person chain of one, not {}",
            caller.chain
        )));
    }
    let catalog = Catalog::contract()?;
    let loaded = load(ctx, &catalog, &line)?;
    review::require_item(ctx, &loaded.vault, &loaded.path, line.id)?;
    let mut body = match text {
        Some(text) => text.to_string(),
        None => default_body(
            ctx,
            &loaded,
            if route == "review/dismiss" {
                "Dismissed"
            } else {
                "Accepted"
            },
        )?,
    };
    if route == "review/dismiss" && !body.starts_with("Dismissed") {
        body = format!("Dismissed {body}");
    }
    // As in curation's endorse/apply_correction, re-read immediately before
    // checking the review pointer and writing. Both reads belong to the session.
    let loaded = load(ctx, &catalog, &line)?;
    let category = if route == "review/correct" {
        "supersedes"
    } else {
        "endorsed"
    };
    validate_review(ctx, &loaded, category, &body)?;
    let obs = ObjectBuilder::new()
        .field("category", category)
        .field("text", body)
        .field("provenance", "stated")
        .field_if(!sources.is_empty(), "sources", sources)
        .field_opt("unsourced", unsourced)
        .build();
    let request = ObjectBuilder::new()
        .field("vault", line.vault)
        .field("note", loaded.path)
        .field("expected_checksum", expected)
        .field("observations", vec![obs])
        .field("verbosity", "detailed")
        .build();
    tool(ctx, &catalog, "note_append", request)
}

/// Run the normal tool schema, cross-field rules and size cut. Record just
/// what each tool served, never the separate scan of the review queue.
fn tool(ctx: &mut Ctx<'_>, catalog: &Catalog, name: &str, request: Value) -> ToolResult {
    let validated = catalog.validate_arguments(name, &request)?;
    let given = request
        .as_object()
        .ok_or_else(|| internal("expected an object"))?;
    let args = validated
        .as_object()
        .ok_or_else(|| internal("validated arguments are not an object"))?;
    exo_mcp::rules::check(name, given)?;
    let call = Call {
        tool: name,
        args,
        given,
    };
    let mut result = match name {
        "read" => read::run(ctx, &call)?,
        "note_append" => note_append::run(ctx, &call)?,
        _ => return Err(internal("unknown curation tool")),
    };
    result.sort_all_keys();
    if let Err(size) = exo_cli::fit::fit_or_size(&mut result) {
        return Err(invalid(
            "arguments",
            &format!(
                "the answer is {size} bytes of JSON even with its text and lists cut, more than the {} an answer holds; ask for less: a narrower range, a smaller limit, or verbosity concise",
                exo_cli::fit::ANSWER_MAX_BYTES
            ),
        ));
    }
    ctx.reads.record(name, &result);
    Ok(result)
}

struct Loaded {
    vault: String,
    path: String,
    title: String,
    checksum: String,
    raw: String,
    obs: Observation,
    parsed: ParsedLine,
}

fn load(ctx: &mut Ctx<'_>, catalog: &Catalog, line: &Line<'_>) -> Result<Loaded> {
    if line.id.len() != 12 || !exo_hash::is_lower_hex(line.id) {
        return Err(invalid("line_id", "a line id is 12 lowercase hex digits"));
    }
    let mut span = None;
    let page = loop {
        let request = ObjectBuilder::new()
            .field("vault", line.vault)
            .field("note", line.note)
            .field("verbosity", "detailed")
            .field("max_lines", 2000u32)
            .field_opt("lines", span)
            .build();
        let page = tool(ctx, catalog, "read", request)?;
        if page["truncated"].as_bool() != Some(true) || page.get("next").is_none() {
            break page;
        }
        span = page.get("next").cloned();
    };
    let loc = &page["loc"];
    let vault = loc["vault"]
        .as_str()
        .ok_or_else(|| internal("read returned no vault"))?;
    let path = loc["note"]
        .as_str()
        .ok_or_else(|| internal("read returned no note"))?;
    // Resolve through the same gate as read. Use its bound bytes for a
    // complete line even when the detailed JSON had to be shortened.
    let ids = ctx.repo_ids();
    let snapshot = ctx.notes.snapshot(&ctx.notes.documents(), &ids)?;
    let reach = ctx.reach();
    let gate = exo_notes::gate::Gate::new(&snapshot, &reach);
    let note = gate
        .vault(vault)
        .and_then(|v| v.note_at(path))
        .ok_or_else(|| not_found(&format!("note {path:?} cannot be read")))?;
    let bytes = note
        .bytes()
        .ok_or_else(|| not_found(&format!("note {path:?} cannot be read")))?;
    let Some(row) = note
        .obs()
        .iter()
        .find(|o| snapshot.index().str(o.line_id) == line.id)
    else {
        return Err(not_found(&format!("line {} is not in {path}", line.id)));
    };
    let text = String::from_utf8_lossy(bytes);
    let lines = exo_vault::text::split_lines(&text);
    let raw = lines
        .get(row.line.saturating_sub(1) as usize)
        .copied()
        .unwrap_or("");
    let mut parsed = parse_line(row.line, raw, &ids);
    let obs = parsed
        .observation
        .take()
        .ok_or_else(|| invalid_line("the line is not an observation"))?;
    Ok(Loaded {
        vault: vault.to_string(),
        path: path.to_string(),
        title: note.title().to_string(),
        checksum: note.checksum(),
        raw: raw.to_string(),
        obs,
        parsed,
    })
}

fn invalid_line(reason: &str) -> ToolError {
    note_append::write_error(&exo_write::Error::invalid_line(0, reason.to_string()))
}

fn target(anchor: &Anchor) -> Target {
    Target {
        repo: anchor.repo.clone(),
        repo_known: anchor.repo_known,
        path: anchor.path.clone(),
        fragment: anchor.fragment.as_ref().map(|f| f.as_text()),
        commit: anchor.commit.clone(),
    }
}

fn default_body(ctx: &mut Ctx<'_>, loaded: &Loaded, verb: &str) -> Result<String> {
    let mut body = format!("{verb} [[{}#^{}]]", loaded.title, loaded.obs.line_id);
    let mut engine = DriftEngine::new(ctx.root_dir, ctx.config, ctx.views, ctx.drift);
    for anchor in &loaded.parsed.anchors {
        if engine.check(&target(anchor)).state != DriftState::None {
            return Err(invalid(
                "text",
                "this line has a drifted anchor; confirm the current anchors in the text",
            ));
        }
        body.push(' ');
        body.push_str(&anchor.raw);
    }
    Ok(body)
}

fn validate_review(ctx: &mut Ctx<'_>, loaded: &Loaded, category: &str, body: &str) -> Result<()> {
    let parsed = parse_line(1, &format!("- [{category}] {body}"), &ctx.repo_ids());
    let expected = if category == "endorsed" {
        "endorses"
    } else {
        "supersedes"
    };
    let wanted = format!("[[{}#^{}]]", loaded.title, loaded.obs.line_id);
    let mut found = false;
    for p in &parsed.pointers {
        let Some(id) = &p.to_line_id else { continue };
        if p.type_ != expected
            || (p.target != loaded.title && p.target != loaded.path)
            || *id != loaded.obs.line_id
        {
            return Err(invalid_line(&format!(
                "a {category} line may point only at {wanted}"
            )));
        }
        found = true;
    }
    if !found {
        return Err(invalid_line(&format!("the text must include {wanted}")));
    }
    if category == "endorsed" {
        let mut engine = DriftEngine::new(ctx.root_dir, ctx.config, ctx.views, ctx.drift);
        let mut current = BTreeSet::new();
        for anchor in &parsed.anchors {
            let t = target(anchor);
            if engine.check(&t).state == DriftState::None {
                current.insert(review::place(t));
            }
        }
        for anchor in &loaded.parsed.anchors {
            let t = target(anchor);
            if engine.check(&t).state != DriftState::None && !current.contains(&review::place(t)) {
                return Err(invalid(
                    "line",
                    "a drifted line is endorsed only when the text carries a current anchor for every drifted target; otherwise correct it",
                ));
            }
        }
    }
    Ok(())
}

fn draft(line: &Line<'_>, loaded: Loaded) -> ToolResult {
    let mut offered = Vec::new();
    for p in &loaded.parsed.pointers {
        if p.type_ == "src" {
            offered.push(
                ObjectBuilder::new()
                    .field("title", &p.target)
                    .field_opt("at", p.at.as_deref())
                    .build(),
            );
        }
    }
    let mut anchors = Vec::new();
    for anchor in &loaded.parsed.anchors {
        anchors.push(anchor.raw.clone());
    }
    let obs = loaded.obs;
    let label = match obs.provenance {
        Some(Provenance::Inferred | Provenance::Hunch) => "supersede",
        _ => "correct",
    };
    let text = replacement_text(&loaded.raw, &loaded.title, line.id, &loaded.parsed)?;
    Ok(ObjectBuilder::new()
        .field("vault", line.vault)
        .field("note", line.note)
        .field("line_id", line.id)
        .field("title", loaded.title)
        .field("expected_checksum", loaded.checksum)
        .field(
            "original_category",
            exo_vault::parse::canonical_category(&obs.category),
        )
        .field("original_text", loaded.raw)
        .field("provenance", obs.provenance.map(|p| p.as_str()))
        .field("label", label)
        .field("category", "supersedes")
        .field("text", text)
        .field("offered_sources", offered)
        .field("offered_unsourced", obs.unsourced)
        .field("anchors", anchors)
        .build())
}

/// Remove tokens the server stamps itself, and demote pointers to other
/// lines. In a supersedes observation every line pointer is a replacement.
fn replacement_text(raw: &str, title: &str, id: &str, parsed: &ParsedLine) -> Result<String> {
    let body = raw
        .trim_start()
        .strip_prefix("- [")
        .and_then(|s| s.split_once("] "))
        .map(|(_, body)| body)
        .ok_or_else(|| invalid_line("the line is not an observation"))?;
    let claim = strip_tokens(body, parsed)?;
    let keep = format!("{title}#^{id}");
    let mut text = String::new();
    let mut rest = claim.as_str();
    while let Some((before, after)) = rest.split_once("[[") {
        text.push_str(before);
        text.push_str("[[");
        let Some((inner, tail)) = after.split_once("]]") else {
            rest = after;
            break;
        };
        if inner == keep {
            text.push_str(inner);
        } else {
            text.push_str(
                inner
                    .split_once("#^")
                    .map(|(name, _)| name)
                    .unwrap_or(inner),
            );
        }
        text.push_str("]]");
        rest = tail;
    }
    text.push_str(rest);
    let pointer = format!("[[{keep}]]");
    if !text.contains(&pointer) {
        if !text.is_empty() {
            text.push_str(", replaces ");
        }
        text.push_str(&pointer);
    }
    if text.chars().count() > 2000 {
        return Err(invalid_line("the draft is longer than 2000 characters"));
    }
    Ok(text)
}

fn pattern(s: &str) -> Result<Regex> {
    Regex::new(s).map_err(|_| internal("invalid correction draft pattern"))
}

fn mask_kept(body: &str, parsed: &ParsedLine) -> Result<String> {
    let mut masked = body.as_bytes().to_vec();
    let mut start = 0usize;
    for anchor in &parsed.anchors {
        if let Some(delta) = body.get(start..).and_then(|s| s.find(&anchor.raw)) {
            let at = start.saturating_add(delta);
            start = at.saturating_add(anchor.raw.len());
            if let Some(span) = masked.get_mut(at..start) {
                span.fill(b' ');
            }
        }
    }
    let mut kept = BTreeSet::new();
    for p in &parsed.pointers {
        kept.insert(format!("[[{}]]", p.target));
        if let Some(id) = &p.to_line_id {
            kept.insert(format!("[[{}#^{id}]]", p.target));
        }
    }
    for link in pattern(r"\[\[[^\[\]]+\]\]")?.find_iter(body) {
        if kept.contains(link.as_str()) {
            if let Some(span) = masked.get_mut(link.range()) {
                span.fill(b' ');
            }
        }
    }
    Ok(String::from_utf8_lossy(&masked).into_owned())
}

fn mark(drop: &mut [bool], span: std::ops::Range<usize>) {
    if let Some(bytes) = drop.get_mut(span) {
        bytes.fill(true);
    }
}

fn strip_tokens(body: &str, parsed: &ParsedLine) -> Result<String> {
    let masked = mask_kept(body, parsed)?;
    let mut drop = vec![false; body.len()];
    let effective = pattern(
        r"@effective(?::[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?\b|\[[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?,[ \t]*[0-9]{0,4}(?:-[0-9]{2}(?:-[0-9]{2})?)?\))",
    )?;
    if let Some(token) = effective.find(&masked) {
        mark(&mut drop, token.range());
    }
    for (pos, _) in masked.match_indices('#') {
        if pos > 0 && !masked.as_bytes()[pos - 1].is_ascii_whitespace() {
            continue;
        }
        let tail = masked.get(pos.saturating_add(1)..).unwrap_or("");
        for tag in ["stated", "inferred", "hunch"] {
            if let Some(after) = tail.strip_prefix(tag) {
                if !matches!(after.chars().next(), Some(c) if c.is_alphanumeric() || c == '_' || c == '-')
                {
                    mark(&mut drop, pos..masked.len().saturating_sub(after.len()));
                }
            }
        }
    }
    for expr in [
        r"\(by:[a-z0-9][A-Za-z0-9-]*(?:@[0-9a-f]{8})? [0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?\)",
        r"\(unsourced - owner fiat, [^)]*\)",
    ] {
        for token in pattern(expr)?.find_iter(&masked) {
            mark(&mut drop, token.range());
        }
    }
    let date = pattern(r"\([0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?\)$")?;
    if let Some(token) = date.find(masked.trim_end()) {
        mark(&mut drop, token.range());
    }
    let locator =
        pattern(r"^(?: @m[0-9]+\b| @[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?\b| p\.[0-9]+\b)")?;
    let mut from = 0;
    for (pos, _) in body.match_indices("src:[[") {
        if pos < from || masked.as_bytes().get(pos) == Some(&b' ') {
            continue;
        }
        let Some((_, tail)) = body.get(pos..).and_then(|s| s.split_once("]]")) else {
            break;
        };
        from = body.len().saturating_sub(tail.len());
        if let Some(at) = locator.find(tail) {
            from = from.saturating_add(at.end());
        }
        mark(&mut drop, pos..from);
    }

    let mut out = String::new();
    let mut space = false;
    for (i, ch) in body.char_indices() {
        if ch.is_whitespace() || drop.get(i) == Some(&true) {
            space = !out.is_empty();
        } else {
            if space {
                out.push(' ');
            }
            out.push(ch);
            space = false;
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::graph::test_ctx;
    use crate::testkit::{self, TINY};
    use std::fs;

    const VAULT: &str = "person/alex";

    fn request(note: &str, raw: &str) -> Map {
        ObjectBuilder::new()
            .field("vault", VAULT)
            .field("note", note)
            .field("line_id", exo_hash::line_id(raw))
            .into_map()
    }

    #[test]
    fn malformed_requests_fail_before_curation() {
        let mut partial = Map::new();
        partial.insert("sources", Value::Null);
        assert!(
            present(&partial, &WRITE_FIELDS)
                .unwrap_err()
                .message
                .ends_with("expected a sequence")
        );
        let mut args = request("Ledger", "- [fact] A gap");
        args.insert("line_id", 42);
        let error = required(&args, "line_id").unwrap_err();
        assert_eq!(error.field(), Some("arguments"));
        assert!(
            error
                .message
                .ends_with("invalid type: integer `42`, expected a string")
        );
        args.insert("sources", Value::Null);
        assert!(
            sources(&args)
                .unwrap_err()
                .message
                .ends_with("expected a sequence")
        );
        args.insert("sources", vec![Value::Bool(true)]);
        assert!(
            sources(&args)
                .unwrap_err()
                .message
                .ends_with("expected struct SourceRequest")
        );
    }

    #[test]
    fn drafts_keep_anchors_and_strip_stamps_dates_sources_and_other_line_ids() {
        let anchor = format!("code://{TINY}/src/lib.rs#add@0123456789abcdef");
        let line = format!(
            "- [fact] See {anchor} and [[Plan#^abcdefabcdef]] #inferred (by:alex@01234567 2026-11-30) src:[[Minutes]] @m4 (2026-11-28)"
        );
        let parsed = parse_line(1, &line, &[TINY]);
        let body = replacement_text(&line, "Ledger", "aaaaaaaaaaaa", &parsed).unwrap();
        assert_eq!(
            body,
            format!("See {anchor} and [[Plan]], replaces [[Ledger#^aaaaaaaaaaaa]]")
        );
        let line = "- [status] @effective[2026-06-10,2026-07-27)   Quotes were cached #stated (unsourced - owner fiat, chat) (2026-07-27)";
        let parsed = parse_line(1, line, &[]);
        let body = replacement_text(line, "Ledger", "aaaaaaaaaaaa", &parsed).unwrap();
        assert_eq!(
            body,
            "Quotes were cached, replaces [[Ledger#^aaaaaaaaaaaa]]"
        );
        let long = format!("- [status] {}", "é".repeat(2000));
        assert_eq!(
            replacement_text(&long, "Ledger", "aaaaaaaaaaaa", &parse_line(1, &long, &[]))
                .unwrap_err()
                .code,
            "invalid_line"
        );
    }

    #[test]
    fn writes_are_human_stated_appends_in_the_session_that_read_the_note() {
        for (route, marker) in [
            ("review/accept", "[endorsed] Accepted"),
            ("review/dismiss", "[endorsed] Dismissed"),
            ("review/correct", "[supersedes]"),
        ] {
            let root = testkit::root("triage-write");
            let config = exo_config::Config::load(&root.dir).unwrap();
            let caller = exo_access::caller_from_flags(&config.org, "person:alex", None).unwrap();
            let mut tools = crate::Tools::new();
            let mut ctx = test_ctx(&mut tools, &root, &config, &caller);
            let path = root.dir.join("vaults/person/alex/decisions/ledger.md");
            let line = testkit::NOTE.lines().last().unwrap();
            let mut args = request("Ledger", line);
            let draft = answer(&mut ctx, "review/draft", &args).unwrap();
            assert_eq!(draft["original_text"].as_str(), Some(line));
            assert_eq!(draft["label"].as_str(), Some("correct"));
            assert_eq!(fs::read_to_string(&path).unwrap(), testkit::NOTE);
            args.insert("expected_checksum", draft["expected_checksum"].clone());
            args.insert("unsourced", "review inbox");
            if route == "review/correct" {
                args.insert("text", draft["text"].clone());
            }
            let result = answer(&mut ctx, route, &args).unwrap();
            assert_eq!(result["author"]["kind"].as_str(), Some("human"));
            assert_eq!(result["author"]["actor"].as_str(), Some("person:alex"));
            let appended = result["text"][0].as_str().unwrap();
            assert!(
                appended.contains(marker) && appended.contains("#stated"),
                "{appended}"
            );
            let after = fs::read_to_string(&path).unwrap();
            assert!(after.contains(line) && after.contains(appended));
            assert_eq!(result["served"]["tools"]["read"].as_u64(), Some(3));
            let notes = result["served"]["notes"].as_array().unwrap();
            assert_eq!(notes.len(), 1);
            assert_eq!(notes[0]["path"].as_str(), Some("decisions/ledger.md"));
            assert_eq!(
                answer(&mut ctx, route, &args).unwrap_err().field(),
                Some("line")
            );
            assert_eq!(*ctx.writes, 1);
        }
    }

    /// The inbox can live in a different session from the writer and may
    /// still have a cached on-disk index. Refresh it immediately after a write.
    #[test]
    fn superseded_and_dismissed_inferences_leave_the_inbox_before_sync() {
        let root = testkit::root("triage-refresh");
        let config = exo_config::Config::load(&root.dir).unwrap();
        let caller = exo_access::caller_from_flags(&config.org, "person:alex", None).unwrap();
        let first = "- [idea] A guess #inferred src:[[Minutes]] @m4";
        let second = "- [fact] Another guess #inferred src:[[Minutes]]";
        let sources = root.dir.join("vaults/person/alex/sources");
        fs::create_dir_all(&sources).unwrap();
        fs::write(sources.join("minutes.md"), "# Minutes\n").unwrap();
        let file = root.dir.join("vaults/person/alex/guesses.md");
        fs::write(&file, format!("# Guesses\n\n{first}\n{second}\n")).unwrap();
        crate::sync::sync_vault(&root.dir, &config).unwrap();
        let mut tools = crate::Tools::new();
        let mut inbox = test_ctx(&mut tools, &root, &config, &caller);
        let query = ObjectBuilder::new().field("kind", "inference").into_map();
        assert_eq!(
            review::answer(&mut inbox, &query).unwrap()["total"].as_u64(),
            Some(2)
        );
        for (route, line, remaining) in [
            ("review/correct", first, 1u64),
            ("review/dismiss", second, 0u64),
        ] {
            let mut writer = crate::Tools::new();
            let mut ctx = test_ctx(&mut writer, &root, &config, &caller);
            let mut args = request("guesses.md", line);
            let draft = answer(&mut ctx, "review/draft", &args).unwrap();
            args.insert("expected_checksum", draft["expected_checksum"].clone());
            if route == "review/correct" {
                args.insert("text", draft["text"].clone());
                args.insert("sources", draft["offered_sources"].clone());
            } else {
                args.insert("unsourced", "review");
            }
            answer(&mut ctx, route, &args).unwrap();
            let listed = review::answer(&mut inbox, &query).unwrap();
            assert_eq!(listed["total"].as_u64(), Some(remaining));
            assert!(!exo_json::to_string(&listed).contains(&exo_hash::line_id(line)));
        }
    }

    #[test]
    fn hidden_vault_bad_bodies_agents_and_stale_writes_leave_the_note_alone() {
        let root = testkit::root("triage-invalid");
        let config = exo_config::Config::load(&root.dir).unwrap();
        let alex = exo_access::caller_from_flags(&config.org, "person:alex", None).unwrap();
        let blake = exo_access::caller_from_flags(&config.org, "person:blake", None).unwrap();
        let agent = exo_access::caller_from_flags(&config.org, "agent:claude-code", None).unwrap();
        let mut tools = crate::Tools::new();
        let mut ctx = test_ctx(&mut tools, &root, &config, &blake);
        let mut args = request("Ledger", testkit::NOTE.lines().last().unwrap());
        assert_eq!(
            answer(&mut ctx, "review/draft", &args).unwrap_err().code,
            "not_found"
        );
        ctx.caller = Some(&alex);
        args.insert("expected_checksum", format!("sha256:{}", "0".repeat(64)));
        assert_eq!(
            answer(&mut ctx, "review/draft", &args).unwrap_err().field(),
            Some("arguments")
        );
        assert_eq!(
            answer(&mut ctx, "review/correct", &args)
                .unwrap_err()
                .field(),
            Some("text")
        );
        args.insert(
            "sources",
            vec![
                ObjectBuilder::new()
                    .field("title", "Notes")
                    .field("extra", true)
                    .build(),
            ],
        );
        assert_eq!(
            answer(&mut ctx, "review/accept", &args)
                .unwrap_err()
                .field(),
            Some("arguments")
        );
        args.remove("sources");
        args.insert("unsourced", "review");
        ctx.caller = Some(&agent);
        assert_eq!(
            answer(&mut ctx, "review/accept", &args).unwrap_err().code,
            "refused"
        );
        ctx.caller = Some(&alex);
        assert_eq!(
            answer(&mut ctx, "review/accept", &args).unwrap_err().code,
            "stale_checksum"
        );
        args.insert("text", "See [[Other#^0123456789ab]]");
        assert_eq!(
            answer(&mut ctx, "review/correct", &args).unwrap_err().code,
            "invalid_line"
        );
        assert_eq!(*ctx.writes, 0);
        assert_eq!(
            fs::read_to_string(root.dir.join("vaults/person/alex/decisions/ledger.md")).unwrap(),
            testkit::NOTE
        );
    }

    #[test]
    fn endorsing_drift_requires_a_current_anchor_to_the_same_target() {
        let root = testkit::root("triage-drift");
        let config = exo_config::Config::load(&root.dir).unwrap();
        let caller = exo_access::caller_from_flags(&config.org, "person:alex", None).unwrap();
        let mut tools = crate::Tools::new();
        let mut ctx = test_ctx(&mut tools, &root, &config, &caller);
        let old = format!("code://{TINY}/src/lib.rs@{}", root.first.to_hex());
        let raw = format!("- [fact] See {old} #inferred src:[[Minutes]] @m4");
        fs::write(
            root.dir.join("vaults/person/alex/code.md"),
            format!("# Code\n\n{raw}\n"),
        )
        .unwrap();
        crate::sync::sync(&root.dir, &config, &crate::SyncOptions::default()).unwrap();
        let drift = ObjectBuilder::new().field("kind", "drift").into_map();
        let listed = review::answer(&mut ctx, &drift).unwrap();
        assert_eq!(listed["total"].as_u64(), Some(1));
        assert_eq!(
            listed["items"][0]["reason"],
            Value::from(format!("changed {old}"))
        );
        let mut args = request("code.md", &raw);
        let draft = answer(&mut ctx, "review/draft", &args).unwrap();
        assert_eq!(draft["anchors"][0].as_str(), Some(old.as_str()));
        assert_eq!(draft["label"].as_str(), Some("supersede"));
        assert_eq!(draft["offered_sources"][0]["at"].as_str(), Some("m4"));
        args.insert("expected_checksum", draft["expected_checksum"].clone());
        assert_eq!(
            answer(&mut ctx, "review/accept", &args)
                .unwrap_err()
                .field(),
            Some("text")
        );
        let pointer = format!("[[Code#^{}]]", exo_hash::line_id(&raw));
        args.insert("text", format!("Accepted {pointer} {old}"));
        assert_eq!(
            answer(&mut ctx, "review/accept", &args)
                .unwrap_err()
                .field(),
            Some("line")
        );
        args.insert(
            "text",
            format!(
                "Accepted {pointer} code://{TINY}/README.md@{}",
                root.main.to_hex()
            ),
        );
        assert_eq!(
            answer(&mut ctx, "review/accept", &args)
                .unwrap_err()
                .field(),
            Some("line")
        );
        args.insert(
            "text",
            format!(
                "Accepted {pointer} code://{TINY}/src/lib.rs@{}",
                root.main.to_hex()
            ),
        );
        answer(&mut ctx, "review/accept", &args).unwrap();
        assert_eq!(
            review::answer(&mut ctx, &drift).unwrap()["total"].as_u64(),
            Some(0)
        );
        crate::sync::sync_vault(&root.dir, &config).unwrap();
        assert_eq!(
            review::answer(&mut ctx, &drift).unwrap()["total"].as_u64(),
            Some(0)
        );
    }
}
