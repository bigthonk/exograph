//! `read`: verbatim text: a span of a file at any commit, a symbol, a note, or a
//! commit's diff. The reference's `src/mcp/tools/read.rs`.
//!
//! | Target | `loc` | `text` |
//! |---|---|---|
//! | `anchor` to a file, a symbol or a line span | a code location at the pinned commit | that span of the file |
//! | `anchor` to a whole commit | a commit location | the commit's diff |
//! | `repo` with `path` (and `symbol`, `ref`, `as_of`) | a code location at the commit read | the file, or the symbol's span |
//! | `repo` with `commit` (and `path`) | a commit location | the unified diff against the first parent |
//! | `note` | a note location with the file's checksum | the note |
//!
//! The text of a file comes from git, never from the index, so any commit a tracked
//! ref reaches can be read. `lines` narrows every target and `max_lines` cuts it; a
//! cut sets `truncated` and `next`. `loc` says what was served, because the read set
//! is recorded from it: the symbol when a whole symbol was returned, the file when a
//! whole file was, else the line span returned.
//!
//! `drift`: a derived note lists every `code://` anchor in the span read whose drift
//! is not `none`, and the `anchors` of a detailed line give each anchor of the line
//! with its drift. `exo_notes` gives the anchors as written; `crate::drift` compares
//! them with the repository.

mod diff;

use exo_git::Oid;
use exo_history::query::{View, WhenBound};
use exo_history::when::format_rfc3339;
use exo_json::{Map, ObjectBuilder, Value};
use exo_mcp::ToolError;
use exo_notes::gate::{Gate, NoteLoc};
use exo_vault::model::Fragment;

use crate::Ctx;
use crate::call::Call;
use crate::drift::{DriftEngine, drift_json};
use crate::err::{self, Result, ambiguous, internal, invalid, not_found, not_indexed};
use crate::noteline::{note_locs, obs_line_json};
use crate::out;
use crate::store::RepoView;
use crate::support::{
    Resolved, ResolvedSet, WHEN_AS_OF, WHEN_COMMIT, WHEN_REF, history_resolve_when, resolved_ref,
    resolved_rev, tracked_ref_reaching, untracked,
};

/// `max_lines` when the call gives none (tools-v2.json).
const DEFAULT_MAX_LINES: u32 = 400;

/// The largest file `read` loads to serve a span of it.
pub const MAX_FILE_BYTES: u64 = 64 * 1024 * 1024;

pub fn run(ctx: &mut Ctx<'_>, call: &Call<'_>) -> Result<Value> {
    let asked = call.lines("lines");
    let max_lines = match call.u32("max_lines") {
        Some(n) => {
            if n == 0 {
                1
            } else {
                n
            }
        }
        None => DEFAULT_MAX_LINES,
    };
    let detailed = call.detailed();

    if let Some(note) = call.str("note") {
        let vault = match call.str("vault") {
            Some(text) => match exo_access::VaultId::parse(text) {
                Ok(id) => Some(id.to_string()),
                Err(e) => return Err(err::access(&e)),
            },
            None => None,
        };
        return read_note(ctx, vault.as_deref(), note, asked, max_lines, detailed);
    }

    let mut resolved = ResolvedSet::new();
    let (repo, mut answer, citing) = match call.str("anchor") {
        Some(text) => {
            let target = anchor_target(ctx, text)?;
            let view = ctx.repo(&target.repo)?;
            let commit = match view.git.repo.resolve_rev(&target.commit) {
                Ok(commit) => commit,
                Err(
                    exo_git::Error::NotFound(_)
                    | exo_git::Error::Ambiguous(_)
                    | exo_git::Error::Unsupported(_),
                ) => {
                    return Err(not_found(&format!(
                        "commit {} of the anchor is not in the mirror of {}",
                        target.commit, target.repo
                    )));
                }
                Err(e) => return Err(err::git(&e)),
            };
            // An anchor names its commit by id; only one a tracked ref reaches is
            // served, as for `commit` and `as_of`.
            if tracked_ref_reaching(view, 0, &commit)?.is_none() {
                return Err(untracked(&target.commit, &target.repo));
            }
            let (answer, citing) = match &target.want {
                None => (
                    read_diff(view, commit, None, asked, max_lines, detailed)?,
                    None,
                ),
                Some(want) => {
                    read_code(view, &target.path, commit, want, asked, max_lines, detailed)?
                }
            };
            (target.repo, answer, citing)
        }
        None => {
            let repo = match call.str("repo") {
                Some(repo) => repo,
                None => {
                    return Err(invalid(
                        "anchor|repo|note",
                        "give exactly one target: anchor; repo with path; repo with commit; or note",
                    ));
                }
            };
            let view = ctx.repo(repo)?;
            let (answer, citing) = match call.str("commit") {
                Some(rev) => {
                    let at = resolve_point(view, 0, rev, false)?;
                    let commit = at.commit;
                    resolved.add(WHEN_COMMIT, at);
                    (
                        read_diff(view, commit, call.str("path"), asked, max_lines, detailed)?,
                        None,
                    )
                }
                None => {
                    let path = match call.str("path") {
                        Some(path) => path,
                        None => {
                            return Err(invalid(
                                "path|commit",
                                "with repo, give path to read a file or commit to read a diff",
                            ));
                        }
                    };
                    let head = view.head(call.str("ref"))?;
                    if let Some(name) = call.str("ref") {
                        resolved.add(WHEN_REF, resolved_ref(view, head, name)?);
                    }
                    let commit = match call.str("as_of") {
                        Some(when) => {
                            let at = resolve_point(view, head, when, true)?;
                            let commit = at.commit;
                            resolved.add(WHEN_AS_OF, at);
                            commit
                        }
                        None => match view.heads.get(head) {
                            Some(h) => h.commit,
                            None => return Err(internal("no such head")),
                        },
                    };
                    let want = match call.str("symbol") {
                        Some(name) => Want::NamedSymbol(name.to_string()),
                        None => Want::File,
                    };
                    read_code(view, path, commit, &want, asked, max_lines, detailed)?
                }
            };
            (repo.to_string(), answer, citing)
        }
    };

    if let Some(citing) = citing {
        let vaults = ctx.readable_vaults();
        ctx.notes.refresh(ctx.root_dir, ctx.config)?;
        let documents = ctx.notes.documents();
        let repo_ids = ctx.repo_ids();
        let snapshot = ctx.notes.snapshot(&documents, &repo_ids)?;
        let reach = ctx.reach();
        let gate = Gate::new(&snapshot, &reach);
        let cited = cited_by(&gate, &repo, &citing);
        let mut list = Vec::with_capacity(cited.len());
        for loc in &cited {
            list.push(out::note_loc(loc));
        }
        answer.insert("cited_by", Value::Array(list));
        answer.insert("vaults", out::strings(&vaults));
    }
    if !resolved.is_empty() {
        answer.insert("resolved", resolved.into_json());
    }
    Ok(Value::Object(answer))
}

// ---------------------------------------------------------------------------
// Lines
// ---------------------------------------------------------------------------

/// Byte offset of the start of each line. A final newline ends the last line; it does
/// not start an empty one. No lines for an empty text.
fn line_starts(text: &str) -> Vec<usize> {
    let mut starts = Vec::new();
    if text.is_empty() {
        return starts;
    }
    starts.push(0);
    for (at, b) in text.bytes().enumerate() {
        if b == b'\n' && at + 1 < text.len() {
            starts.push(at + 1);
        }
    }
    starts
}

/// Lines `first..=last` of `text`, with their newlines.
fn slice_lines<'a>(text: &'a str, starts: &[usize], first: u32, last: u32) -> &'a str {
    let from = match starts.get((first as usize).saturating_sub(1)) {
        Some(at) => *at,
        None => text.len(),
    };
    let to = match starts.get(last as usize) {
        Some(at) => *at,
        None => text.len(),
    };
    let from = if from < to { from } else { to };
    text.get(from..to).unwrap_or("")
}

/// A span to return, and where to go on when `max_lines` cut it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct Span {
    first: u32,
    last: u32,
    truncated: bool,
    next: Option<[u32; 2]>,
}

/// Narrows `target` (inclusive lines of a text of `total` lines) by the caller's
/// `lines` and cuts it to `max_lines`.
fn cut(
    target: [u32; 2],
    total: u32,
    asked: Option<[u32; 2]>,
    max_lines: u32,
    what: &str,
) -> Result<Span> {
    let [target_first, target_last] = target;
    let (first, wanted_last) = match asked {
        None => (target_first, target_last),
        Some([first, last]) => {
            if first > total {
                return Err(invalid(
                    "lines",
                    &format!("{what} has {total} lines; line {first} is past its end"),
                ));
            }
            let from = if first > target_first {
                first
            } else {
                target_first
            };
            let to = if last < target_last {
                last
            } else {
                target_last
            };
            if from > to {
                return Err(invalid(
                    "lines",
                    &format!(
                        "lines {first} to {last} lie outside the span read, lines {target_first} to {target_last} of {what}"
                    ),
                ));
            }
            (from, to)
        }
    };
    let max_lines = if max_lines == 0 { 1 } else { max_lines };
    let cap = first.saturating_add(max_lines - 1);
    let last = if wanted_last < cap { wanted_last } else { cap };
    let truncated = last < wanted_last;
    Ok(Span {
        first,
        last,
        truncated,
        next: if truncated {
            Some([last.saturating_add(1), wanted_last])
        } else {
            None
        },
    })
}

fn overlaps(a: [u32; 2], b: [u32; 2]) -> bool {
    a[0] <= b[1] && a[1] >= b[0]
}

// ---------------------------------------------------------------------------
// Targets
// ---------------------------------------------------------------------------

/// What part of a file the call names.
#[derive(Clone, Debug, PartialEq, Eq)]
enum Want {
    File,
    /// A span written in an anchor.
    Lines(u32, u32),
    /// The qualified name written in an anchor: matched exactly.
    AnchoredSymbol(String),
    /// The `symbol` argument: a qualified or bare name.
    NamedSymbol(String),
}

#[derive(Clone, Debug, PartialEq, Eq)]
struct AnchorTarget {
    repo: String,
    path: String,
    /// The commit as written: 7 to 64 lowercase hex digits.
    commit: String,
    /// `None` for an anchor to a whole commit.
    want: Option<Want>,
}

fn anchor_target(ctx: &Ctx<'_>, text: &str) -> Result<AnchorTarget> {
    let repo_ids = ctx.repo_ids();
    let text = text.trim();
    let parsed = match exo_vault::anchor::parse(text, &repo_ids) {
        Some(parsed) => parsed,
        None => {
            return Err(invalid(
                "anchor",
                "not a code:// anchor: expected code://<repository>/<path>[#<symbol> or #L<first>-L<last>]@<commit> or code://<repository>@<commit>, with a commit of 7 to 64 hex digits",
            ));
        }
    };
    if parsed.raw != text {
        return Err(invalid(
            "anchor",
            &format!(
                "the anchor ends at its commit ({}); remove what follows it",
                parsed.raw
            ),
        ));
    }
    if !parsed.repo_known {
        return Err(not_found(&format!(
            "no such repository: {} (from the anchor)",
            parsed.repo
        )));
    }
    let want = if parsed.path.is_empty() {
        None
    } else {
        Some(match parsed.fragment {
            None => Want::File,
            Some(Fragment::Lines(first, last)) => Want::Lines(first, last),
            Some(Fragment::Symbol(name)) => Want::AnchoredSymbol(name),
        })
    };
    Ok(AnchorTarget {
        repo: parsed.repo,
        path: parsed.path,
        commit: parsed.commit,
        want,
    })
}

// ---------------------------------------------------------------------------
// `resolved`
// ---------------------------------------------------------------------------

/// Resolves `commit` (`dates` false) or `as_of` (`dates` true) against one head.
/// History resolves what the index holds, so that a date and a tracked ref read as
/// they do everywhere else; a commit that is fetched but not indexed yet falls back to
/// the mirror, since reading a file needs only the commit to be there.
fn resolve_point(view: &mut RepoView, head: usize, input: &str, dates: bool) -> Result<Resolved> {
    if dates {
        match history_resolve_when(view, head, input, WhenBound::Upper) {
            Ok(entry) => {
                return Ok(Resolved {
                    input: entry.input,
                    as_: entry.as_,
                    repo: view.repo_id.clone(),
                    ref_name: entry.ref_name,
                    commit: entry.commit,
                    commit_time: format_rfc3339(entry.commit_time),
                });
            }
            Err(exo_history::Error::NotIndexed(_)) => {}
            Err(e) => return Err(err::history(&e)),
        }
    }
    resolved_rev(view, head, input)
}

// ---------------------------------------------------------------------------
// Code
// ---------------------------------------------------------------------------

/// One symbol of a file, as `outline` gives it.
#[derive(Clone, Debug, PartialEq, Eq)]
struct SymbolInfo {
    qname: String,
    kind: String,
    name: String,
    lines: [u32; 2],
    signature: Option<String>,
    parent: Option<String>,
    refs: Option<u64>,
}

fn symbol_json(repo: &str, path: &str, commit: &Oid, symbol: &SymbolInfo) -> Value {
    let mut out = ObjectBuilder::new()
        .field(
            "loc",
            out::code_loc(repo, path, commit, Some(symbol.lines), Some(&symbol.qname)),
        )
        .field("kind", symbol.kind.as_str())
        .field("name", symbol.name.as_str());
    if let Some(signature) = &symbol.signature {
        out = out.field("signature", signature.as_str());
    }
    if let Some(parent) = &symbol.parent {
        out = out.field("parent", parent.as_str());
    }
    if let Some(refs) = symbol.refs {
        out = out.field("refs", refs);
    }
    out.build()
}

/// What `cited_by` is asked about: the file, the span served and the file's symbols.
#[derive(Clone, Debug)]
struct Citing {
    path: String,
    /// `None` when the whole file was served.
    span: Option<[u32; 2]>,
    symbols: Vec<SymbolInfo>,
}

fn check_size(size: u64, what: &str) -> Result<()> {
    if size > MAX_FILE_BYTES {
        return Err(not_indexed(&format!(
            "{what} is {size} bytes; read serves files up to {MAX_FILE_BYTES} bytes"
        )));
    }
    Ok(())
}

/// The file as text, or why it cannot be served as text.
fn as_text(bytes: Vec<u8>, what: &str) -> Result<String> {
    if exo_diff::is_binary(&bytes) {
        return Err(not_indexed(&format!(
            "{what} is a binary file ({} bytes); read serves text only",
            bytes.len()
        )));
    }
    match String::from_utf8(bytes) {
        Ok(text) => Ok(text),
        Err(e) => Err(not_indexed(&format!(
            "{what} is not UTF-8 (first bad byte at offset {}); read serves UTF-8 text only",
            e.utf8_error().valid_up_to()
        ))),
    }
}

/// The symbols of the file in the index of a head whose commit is `commit`; `None`
/// when no head is at that commit or the head's tree has no such path.
fn indexed_symbols(
    view: &mut RepoView,
    path: &str,
    commit: &Oid,
    detailed: bool,
) -> Result<Option<Vec<SymbolInfo>>> {
    let mut head = None;
    for (at, h) in view.heads.iter().enumerate() {
        if h.commit == *commit {
            head = Some(at);
            break;
        }
    }
    let head = match head {
        Some(head) => head,
        None => return Ok(None),
    };
    let (graph, _, _) = view.graph_parts(head)?;
    let file = match graph.file_by_path(path) {
        Some(file) => file,
        None => return Ok(None),
    };
    let mut out = Vec::new();
    for node in graph.outline(file, usize::MAX) {
        let sym = match graph.symbol(node) {
            Some(sym) => sym,
            None => continue,
        };
        let mut info = SymbolInfo {
            qname: graph.string(sym.qname).to_string(),
            kind: graph.string(sym.kind).to_string(),
            name: graph.string(sym.name).to_string(),
            lines: [sym.start_line, sym.end_line],
            signature: None,
            parent: None,
            refs: None,
        };
        if detailed {
            info.signature = match graph.string_opt(sym.signature) {
                Some(text) => Some(text.to_string()),
                None => None,
            };
            info.parent = match graph.symbol(sym.parent) {
                Some(parent) => Some(graph.string(parent.qname).to_string()),
                None => None,
            };
            info.refs = Some(graph.ref_count(node).0);
        }
        out.push(info);
    }
    Ok(Some(out))
}

/// The symbols of a file at a commit, in file order: from the index when `commit` is
/// an indexed head and it has rows for the file, else from parsing the text.
fn file_symbols(
    view: &mut RepoView,
    path: &str,
    commit: &Oid,
    text: &str,
    detailed: bool,
) -> Result<Vec<SymbolInfo>> {
    if let Some(symbols) = indexed_symbols(view, path, commit, detailed)? {
        if !symbols.is_empty() {
            return Ok(symbols);
        }
    }
    let lang = match exo_code::detect_lang(path, text.as_bytes()) {
        Some(lang) => lang,
        None => return Ok(Vec::new()),
    };
    let extracted = match exo_syntax::extract(lang.name(), text.as_bytes()) {
        Ok(extracted) => extracted,
        Err(_) => return Ok(Vec::new()),
    };
    let mut out = Vec::with_capacity(extracted.syms.len());
    for sym in &extracted.syms {
        let end = if sym.end_line > sym.start_line {
            sym.end_line
        } else {
            sym.start_line
        };
        let mut info = SymbolInfo {
            qname: sym.qname.clone(),
            kind: sym.kind.as_str().to_string(),
            name: sym.name.clone(),
            lines: [sym.start_line, end],
            signature: None,
            parent: None,
            refs: None,
        };
        if detailed {
            info.signature = sym.signature.clone();
            info.parent = match sym.parent {
                Some(parent) => match extracted.syms.get(parent as usize) {
                    Some(parent) => Some(parent.qname.clone()),
                    None => None,
                },
                None => None,
            };
        }
        out.push(info);
    }
    Ok(out)
}

/// The symbol a read names, among the symbols of its file.
fn find_symbol(
    symbols: &[SymbolInfo],
    want: &Want,
    what: &str,
    repo: &str,
    path: &str,
    commit: &Oid,
) -> Result<usize> {
    let why = if symbols.is_empty() {
        " (no symbols were found in the file: no parser for it, or it did not parse)"
    } else {
        ""
    };
    match want {
        Want::AnchoredSymbol(name) => {
            for (at, s) in symbols.iter().enumerate() {
                if s.qname == *name {
                    return Ok(at);
                }
            }
            Err(not_found(&format!("no symbol {name} in {what}{why}")))
        }
        Want::NamedSymbol(written) => {
            // A name as a caller may write it: `A::b` and `A.b` are both `A.b`.
            let name = written.trim().replace("::", ".").replace("->", ".");
            let mut found: Vec<usize> = Vec::new();
            for (at, s) in symbols.iter().enumerate() {
                if s.qname == name {
                    found.push(at);
                }
            }
            if found.is_empty() {
                let tail = format!(".{name}");
                for (at, s) in symbols.iter().enumerate() {
                    if s.name == name || s.qname.ends_with(&tail) {
                        found.push(at);
                    }
                }
            }
            match found.len() {
                0 => Err(not_found(&format!("no symbol {written} in {what}{why}"))),
                1 => match found.first() {
                    Some(at) => Ok(*at),
                    None => Err(internal("a found symbol left its list")),
                },
                many => {
                    let mut candidates = Vec::with_capacity(many);
                    for at in &found {
                        if let Some(s) = symbols.get(*at) {
                            candidates.push(out::code_loc(
                                repo,
                                path,
                                commit,
                                Some(s.lines),
                                Some(&s.qname),
                            ));
                        }
                    }
                    Err(ambiguous(
                        &format!(
                            "{many} symbols in {what} are named {written}; read one by its qualified name or its lines"
                        ),
                        candidates,
                    ))
                }
            }
        }
        Want::File | Want::Lines(..) => Err(internal("this read names no symbol")),
    }
}

/// The path as the tree spells it: without empty segments.
fn tree_path(path: &str) -> String {
    let mut out = String::with_capacity(path.len());
    for part in path.split('/') {
        if part.is_empty() {
            continue;
        }
        if !out.is_empty() {
            out.push('/');
        }
        out.push_str(part);
    }
    out
}

fn git_internal(e: &exo_git::Error) -> ToolError {
    err::git(e)
}

fn no_file(repo: &str, path: &str, commit: &Oid) -> ToolError {
    not_found(&format!("{repo} has no file {path} at commit {commit}"))
}

/// A span of a file, or one symbol of it, at a commit. The second value is what
/// `cited_by` needs, at `detailed`.
fn read_code(
    view: &mut RepoView,
    path: &str,
    commit: Oid,
    want: &Want,
    asked: Option<[u32; 2]>,
    max_lines: u32,
    detailed: bool,
) -> Result<(Map, Option<Citing>)> {
    let repo = view.repo_id.clone();
    let entry = match view.git.repo.entry_at(&commit, path.as_bytes()) {
        Ok(Some(entry)) => entry,
        Ok(None) => return Err(no_file(&repo, path, &commit)),
        Err(exo_git::Error::NotFound(_)) => return Err(no_file(&repo, path, &commit)),
        Err(e) => return Err(git_internal(&e)),
    };
    // A directory or a submodule is not a file.
    if entry.is_tree() || entry.is_gitlink() {
        return Err(no_file(&repo, path, &commit));
    }
    let path = tree_path(path);
    let path = path.as_str();
    let what = format!("{path} of {repo} at {commit}");
    let size = match view.git.repo.blob_size(&entry.oid) {
        Ok(size) => size,
        Err(e) => return Err(git_internal(&e)),
    };
    check_size(size, &what)?;
    let bytes = match view.git.repo.blob(&entry.oid) {
        Ok(bytes) => bytes,
        Err(e) => return Err(git_internal(&e)),
    };
    let text = as_text(bytes, &what)?;
    let starts = line_starts(&text);
    let total = u32::try_from(starts.len()).unwrap_or(u32::MAX);

    let named = match want {
        Want::AnchoredSymbol(_) | Want::NamedSymbol(_) => true,
        Want::File | Want::Lines(..) => false,
    };
    let symbols = if named || detailed {
        file_symbols(view, path, &commit, &text, detailed)?
    } else {
        Vec::new()
    };

    // The span the target names, and the symbol when it is one.
    let mut symbol: Option<usize> = None;
    let target: Option<[u32; 2]> = match want {
        Want::File => {
            if total > 0 {
                Some([1, total])
            } else {
                None
            }
        }
        Want::Lines(first, last) => {
            if *first > total {
                return Err(not_found(&format!(
                    "{what} has {total} lines; the anchor's span starts at line {first}"
                )));
            }
            Some([*first, if *last < total { *last } else { total }])
        }
        Want::AnchoredSymbol(_) | Want::NamedSymbol(_) => {
            let at = find_symbol(&symbols, want, &what, &repo, path, &commit)?;
            let found = match symbols.get(at) {
                Some(found) => found,
                None => return Err(internal("a found symbol left its list")),
            };
            let [first, last] = found.lines;
            if first == 0 || first > total {
                return Err(internal(&format!(
                    "symbol {} of {what} starts at line {first} of {total}",
                    found.qname
                )));
            }
            symbol = Some(at);
            let last = if last < total { last } else { total };
            Some([first, if last > first { last } else { first }])
        }
    };

    let (span, body) = match target {
        Some(target) => {
            let span = cut(target, total, asked, max_lines, &what)?;
            (
                Some((target, span)),
                slice_lines(&text, &starts, span.first, span.last).to_string(),
            )
        }
        // An empty file has no line to return, and none to ask for.
        None => {
            if let Some([first, _]) = asked {
                return Err(invalid(
                    "lines",
                    &format!("{what} has 0 lines; line {first} is past its end"),
                ));
            }
            (None, String::new())
        }
    };

    // What was served: the symbol, the file, or the lines.
    let mut lines: Option<[u32; 2]> = None;
    let mut served_symbol: Option<String> = None;
    if let Some((target, span)) = span {
        let whole_symbol = match symbol {
            Some(at) => {
                if [span.first, span.last] == target {
                    match symbols.get(at) {
                        Some(found) => Some(found.qname.clone()),
                        None => None,
                    }
                } else {
                    None
                }
            }
            None => None,
        };
        match whole_symbol {
            Some(qname) => {
                lines = Some(target);
                served_symbol = Some(qname);
            }
            None => {
                let whole_file = *want == Want::File && asked.is_none() && !span.truncated;
                if !whole_file {
                    lines = Some([span.first, span.last]);
                }
            }
        }
    }

    let mut answer = Map::new();
    answer.insert(
        "loc",
        out::code_loc(&repo, path, &commit, lines, served_symbol.as_deref()),
    );
    answer.insert("text", body);
    answer.insert(
        "truncated",
        match span {
            Some((_, s)) => s.truncated,
            None => false,
        },
    );
    if let Some((_, s)) = span {
        if let Some(next) = s.next {
            answer.insert("next", out::lines(next));
        }
    }
    let mut citing = None;
    if detailed {
        let mut outline = Vec::new();
        if let Some((_, s)) = span {
            for sym in &symbols {
                if overlaps(sym.lines, [s.first, s.last]) {
                    outline.push(symbol_json(&repo, path, &commit, sym));
                }
            }
        }
        answer.insert("outline", Value::Array(outline));
        citing = Some(Citing {
            path: path.to_string(),
            span: lines,
            symbols,
        });
    }
    Ok((answer, citing))
}

/// Whether an anchor with `fragment` points into the span of a file that was served.
fn points_into(
    fragment: Option<&Fragment>,
    span: Option<[u32; 2]>,
    symbols: &[SymbolInfo],
) -> bool {
    let span = match span {
        Some(span) => span,
        // The whole file was served: every anchor to it points into it.
        None => return true,
    };
    match fragment {
        None => true,
        Some(Fragment::Lines(first, last)) => overlaps([*first, *last], span),
        Some(Fragment::Symbol(name)) => {
            for s in symbols {
                if s.qname == *name {
                    return overlaps(s.lines, span);
                }
            }
            // No symbols at all: the file did not parse, and nothing says where the
            // symbol is, so the anchor is kept.
            symbols.is_empty()
        }
    }
}

/// The observation lines of the notes the caller may read whose anchors point into
/// what was served, in vault, note path and line order, each line once.
fn cited_by(gate: &Gate<'_>, repo: &str, citing: &Citing) -> Vec<NoteLoc> {
    let mut out: Vec<NoteLoc> = Vec::new();
    for (loc, anchor) in exo_notes::readset::anchors(gate, None, None) {
        // Only observation lines carry a line id.
        if loc.line_id().is_none() || anchor.repo != repo || anchor.path != citing.path {
            continue;
        }
        let fragment = match &anchor.fragment {
            Some(text) => Some(Fragment::from_text(text)),
            None => None,
        };
        if !points_into(fragment.as_ref(), citing.span, &citing.symbols) {
            continue;
        }
        if out.last() != Some(&loc) {
            out.push(loc);
        }
    }
    out
}

// ---------------------------------------------------------------------------
// Diffs
// ---------------------------------------------------------------------------

/// Narrows the text of a diff by `lines` and cuts it to `max_lines`. `capped` says the
/// text stops at the diff limit, so what follows it cannot be served by any call.
fn cut_diff(
    text: &str,
    capped: bool,
    asked: Option<[u32; 2]>,
    max_lines: u32,
    what: &str,
) -> Result<(String, bool, Option<[u32; 2]>)> {
    let starts = line_starts(text);
    let total = u32::try_from(starts.len()).unwrap_or(u32::MAX);
    if total == 0 {
        return match asked {
            Some([first, _]) => Err(invalid(
                "lines",
                &format!("{what} has 0 lines; line {first} is past its end"),
            )),
            None => Ok((String::new(), false, None)),
        };
    }
    if capped {
        if let Some([first, _]) = asked {
            if first > total {
                return Err(not_indexed(&format!(
                    "{what} is longer than the {total} lines read serves of one diff; narrow it with path"
                )));
            }
        }
    }
    let span = cut([1, total], total, asked, max_lines, what)?;
    let body = slice_lines(text, &starts, span.first, span.last).to_string();
    // This call reached the limit, and lines follow it that cannot be served. That
    // also holds when the caller asked for a span ending exactly there.
    let asked_to_the_end = match asked {
        Some([_, last]) => last >= total,
        None => true,
    };
    if capped && span.last == total && asked_to_the_end {
        return Ok((body, true, None));
    }
    Ok((body, span.truncated, span.next))
}

fn commit_json(repo: &str, commit: &exo_history::query::Commit) -> Value {
    let mut out = ObjectBuilder::new()
        .field("loc", out::commit_loc(repo, &commit.oid))
        .field("time", format_rfc3339(commit.time))
        .field("subject", commit.subject.as_str());
    if let Some((name, email)) = &commit.author {
        out = out.field(
            "author",
            ObjectBuilder::new()
                .field("name", name.as_str())
                .field("email", email.as_str())
                .build(),
        );
    }
    if let Some(parents) = &commit.parents {
        let mut list = Vec::with_capacity(parents.len());
        for parent in parents {
            list.push(Value::from(parent.to_hex()));
        }
        out = out.field("parents", Value::Array(list));
    }
    if let Some(body) = &commit.body {
        out = out.field("body", body.as_str());
    }
    if let Some(files) = &commit.files {
        let mut list = Vec::with_capacity(files.len());
        for file in files {
            let mut item = ObjectBuilder::new()
                .field("path", file.path.as_str())
                .field("status", file.status.letter());
            if let Some(added) = file.added {
                item = item.field("added", added);
            }
            if let Some(deleted) = file.deleted {
                item = item.field("deleted", deleted);
            }
            list.push(item.build());
        }
        out = out.field("files", Value::Array(list));
    }
    if let Some(symbols) = &commit.symbols {
        let mut list = Vec::with_capacity(symbols.len());
        for touch in symbols {
            list.push(
                ObjectBuilder::new()
                    .field("path", touch.path.as_str())
                    .field("symbol", touch.symbol.as_str())
                    .field("touch", touch.touch.letter())
                    .build(),
            );
        }
        out = out.field("symbols", Value::Array(list));
    }
    if let Some(contribs) = &commit.contrib {
        let mut list = Vec::with_capacity(contribs.len());
        for c in contribs {
            let mut item = ObjectBuilder::new().field("kind", c.kind.as_str());
            if let Some(name) = &c.name {
                item = item.field("name", name.as_str());
            }
            if let Some(tool) = &c.tool {
                item = item.field("tool", tool.as_str());
            }
            if let Some(model) = &c.model {
                item = item.field("model", model.as_str());
            }
            list.push(
                item.field("signal", c.signal)
                    .field("tier", u64::from(c.tier))
                    .build(),
            );
        }
        out = out.field("contrib", Value::Array(list));
    }
    if commit.cut {
        out = out.field("cut", true);
    }
    out.build()
}

/// The unified diff of a commit against its first parent, or a span of it.
fn read_diff(
    view: &mut RepoView,
    commit: Oid,
    path: Option<&str>,
    asked: Option<[u32; 2]>,
    max_lines: u32,
    detailed: bool,
) -> Result<Map> {
    let repo = view.repo_id.clone();
    let max_text_bytes = view.max_text_bytes;
    // The history of the tracked ref that reaches the commit describes it.
    let head = tracked_ref_reaching(view, 0, &commit)?.unwrap_or_default();
    let parts = view.history_parts(head)?;
    let mut source = exo_history::RepoSource::new(parts.repo);
    let (text, capped) = match diff::diff_text_limited(
        &mut source,
        &commit,
        path,
        max_text_bytes,
        diff::DIFF_TEXT_MAX_LINES,
    ) {
        Ok(done) => done,
        Err(e) => return Err(err::history(&e)),
    };
    let what = match path {
        Some(path) => format!("the diff of {commit} in {repo} under {path}"),
        None => format!("the diff of {commit} in {repo}"),
    };
    let (text, truncated, next) = cut_diff(&text, capped, asked, max_lines, &what)?;
    let mut answer = Map::new();
    answer.insert("loc", out::commit_loc(&repo, &commit));
    answer.insert("text", text);
    answer.insert("truncated", truncated);
    if let Some(next) = next {
        answer.insert("next", out::lines(next));
    }
    if detailed {
        let mut hv = View {
            index: parts.index,
            lookup: parts.lookup,
            source: &mut source,
            repo_id: parts.repo_id,
            ref_name: parts.ref_name,
        };
        let mut described = match exo_history::query::commit(&mut hv, &commit, true) {
            Ok(described) => described,
            Err(e) => return Err(err::history(&e)),
        };
        exo_history::query::bound_detail(&mut described);
        answer.insert("commit", commit_json(&repo, &described));
    }
    Ok(answer)
}

// ---------------------------------------------------------------------------
// Notes
// ---------------------------------------------------------------------------

/// A note, or a span of it, among the vaults the caller may read.
fn read_note(
    ctx: &mut Ctx<'_>,
    vault: Option<&str>,
    note: &str,
    asked: Option<[u32; 2]>,
    max_lines: u32,
    detailed: bool,
) -> Result<Value> {
    let readable = ctx.readable_vaults();
    let listed: Vec<String> = match vault {
        Some(v) => {
            if readable.iter().any(|r| r == v) {
                vec![v.to_string()]
            } else {
                Vec::new()
            }
        }
        None => readable,
    };
    ctx.notes.refresh(ctx.root_dir, ctx.config)?;
    let documents = ctx.notes.documents();
    let repo_ids = ctx.repo_ids();
    let snapshot = ctx.notes.snapshot(&documents, &repo_ids)?;
    let reach = ctx.reach();
    let gate = Gate::new(&snapshot, &reach);
    let result = match exo_notes::read::read(&gate, vault, note, asked, max_lines, detailed) {
        Ok(result) => result,
        Err(e) => return Err(err::notes(&e)),
    };
    // A whole note is named as a whole file is: without lines. A span is kept, and a
    // cut note keeps its first part.
    let loc = if asked.is_none() && !result.truncated {
        result.loc.clone().with_lines(None)
    } else {
        result.loc.clone()
    };
    let mut answer = ObjectBuilder::new()
        .field("loc", out::note_loc(&loc))
        .field("text", result.text.as_str())
        .field("truncated", result.truncated);
    if let Some(next) = result.next {
        answer = answer.field("next", out::lines(next));
    }
    // For a derived note: every anchor in the span whose drift is not `none`.
    let mut engine = DriftEngine::new(ctx.root_dir, ctx.config, &mut *ctx.views, &mut *ctx.drift);
    if let Some(anchors) = &result.anchors {
        let mut list = Vec::new();
        for anchor in anchors {
            let drift = engine.of(anchor);
            if drift.state != exo_notes::drift::DriftState::None {
                list.push(drift_json(anchor, &drift));
            }
        }
        answer = answer.field("drift", Value::Array(list));
    }
    if !result.superseded.is_empty() {
        let mut list = Vec::with_capacity(result.superseded.len());
        for s in &result.superseded {
            list.push(
                ObjectBuilder::new()
                    .field("line", s.line)
                    .field("by", note_locs(&s.by))
                    .build(),
            );
        }
        answer = answer.field("superseded", Value::Array(list));
    }
    if let Some(lines) = &result.lines {
        let mut list = Vec::with_capacity(lines.len());
        for line in lines {
            list.push(obs_line_json(line, &mut engine));
        }
        answer = answer.field("lines", Value::Array(list));
    }
    Ok(answer.field("vaults", out::strings(&listed)).build())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lines_are_counted_as_the_reference_counts_them() {
        assert!(line_starts("").is_empty());
        assert_eq!(line_starts("a"), [0]);
        assert_eq!(line_starts("a\n"), [0]);
        assert_eq!(line_starts("a\nb"), [0, 2]);
        assert_eq!(line_starts("a\n\n"), [0, 2]);
        let text = "one\ntwo\nthree\n";
        let starts = line_starts(text);
        assert_eq!(slice_lines(text, &starts, 1, 1), "one\n");
        assert_eq!(slice_lines(text, &starts, 2, 3), "two\nthree\n");
        assert_eq!(slice_lines(text, &starts, 3, 99), "three\n");
        assert_eq!(slice_lines(text, &starts, 9, 99), "");
        assert_eq!(slice_lines(text, &starts, 0, 1), "one\n");
    }

    #[test]
    fn a_span_is_narrowed_then_cut() {
        let whole = cut([1, 10], 10, None, 400, "f").unwrap();
        assert_eq!(
            whole,
            Span {
                first: 1,
                last: 10,
                truncated: false,
                next: None
            }
        );
        let capped = cut([1, 10], 10, None, 4, "f").unwrap();
        assert_eq!(
            capped,
            Span {
                first: 1,
                last: 4,
                truncated: true,
                next: Some([5, 10])
            }
        );
        let asked = cut([3, 8], 10, Some([1, 5]), 2, "f").unwrap();
        assert_eq!(
            asked,
            Span {
                first: 3,
                last: 4,
                truncated: true,
                next: Some([5, 5])
            }
        );
        let past = cut([1, 10], 10, Some([11, 12]), 5, "f").unwrap_err();
        assert_eq!(
            past.message,
            "lines: f has 10 lines; line 11 is past its end"
        );
        let outside = cut([3, 4], 10, Some([6, 7]), 5, "f").unwrap_err();
        assert_eq!(
            outside.message,
            "lines: lines 6 to 7 lie outside the span read, lines 3 to 4 of f"
        );
        // max_lines 0 is one line, and a huge one does not overflow.
        assert_eq!(cut([1, 10], 10, None, 0, "f").unwrap().last, 1);
        assert_eq!(
            cut([u32::MAX - 1, u32::MAX], u32::MAX, None, u32::MAX, "f")
                .unwrap()
                .last,
            u32::MAX
        );
    }

    #[test]
    fn a_capped_diff_says_truncated_at_its_end_and_refuses_what_is_past_it() {
        let text = "a\nb\nc\n";
        assert_eq!(
            cut_diff(text, false, None, 10, "d").unwrap(),
            ("a\nb\nc\n".to_string(), false, None)
        );
        assert_eq!(
            cut_diff(text, true, None, 10, "d").unwrap(),
            ("a\nb\nc\n".to_string(), true, None)
        );
        assert_eq!(
            cut_diff(text, true, Some([2, 3]), 10, "d").unwrap(),
            ("b\nc\n".to_string(), true, None)
        );
        assert_eq!(
            cut_diff(text, true, None, 2, "d").unwrap(),
            ("a\nb\n".to_string(), true, Some([3, 3]))
        );
        assert_eq!(
            cut_diff(text, true, Some([4, 9]), 10, "d")
                .unwrap_err()
                .code,
            "not_indexed"
        );
        assert_eq!(
            cut_diff(text, false, Some([4, 9]), 10, "d")
                .unwrap_err()
                .code,
            "invalid_argument"
        );
        assert_eq!(
            cut_diff("", false, None, 10, "d").unwrap(),
            (String::new(), false, None)
        );
        assert_eq!(
            cut_diff("", false, Some([1, 1]), 10, "d")
                .unwrap_err()
                .field(),
            Some("lines")
        );
    }

    fn sym(qname: &str, name: &str, lines: [u32; 2]) -> SymbolInfo {
        SymbolInfo {
            qname: qname.to_string(),
            kind: "function".to_string(),
            name: name.to_string(),
            lines,
            signature: None,
            parent: None,
            refs: None,
        }
    }

    #[test]
    fn a_symbol_is_found_by_qualified_name_then_by_bare_name() {
        let c = Oid::from_hex("a70eb0895e30dc63b738ec01d29e48dbf32fcd96").unwrap();
        let symbols = [
            sym("A", "A", [1, 9]),
            sym("A.run", "run", [2, 3]),
            sym("B.run", "run", [5, 6]),
            sym("go", "go", [8, 8]),
        ];
        let find = |want: &Want| find_symbol(&symbols, want, "f", "r", "p", &c);
        assert_eq!(find(&Want::NamedSymbol("A::run".to_string())).unwrap(), 1);
        assert_eq!(find(&Want::NamedSymbol(" go ".to_string())).unwrap(), 3);
        let many = find(&Want::NamedSymbol("run".to_string())).unwrap_err();
        assert_eq!(many.code, "ambiguous");
        assert_eq!(
            many.extra
                .get("candidates")
                .and_then(Value::as_array)
                .map(|c| c.len()),
            Some(2)
        );
        assert_eq!(find(&Want::AnchoredSymbol("B.run".to_string())).unwrap(), 2);
        assert_eq!(
            find(&Want::AnchoredSymbol("run".to_string()))
                .unwrap_err()
                .message,
            "no symbol run in f"
        );
        let none =
            find_symbol(&[], &Want::NamedSymbol("x".to_string()), "f", "r", "p", &c).unwrap_err();
        assert!(
            none.message.ends_with("or it did not parse)"),
            "{}",
            none.message
        );
    }

    #[test]
    fn an_anchor_points_into_a_span_by_its_fragment() {
        let symbols = [sym("A.run", "run", [2, 3])];
        assert!(points_into(None, Some([5, 6]), &symbols));
        assert!(points_into(Some(&Fragment::Lines(1, 2)), None, &symbols));
        assert!(points_into(
            Some(&Fragment::Lines(6, 9)),
            Some([5, 6]),
            &symbols
        ));
        assert!(!points_into(
            Some(&Fragment::Lines(7, 9)),
            Some([5, 6]),
            &symbols
        ));
        assert!(points_into(
            Some(&Fragment::Symbol("A.run".to_string())),
            Some([3, 4]),
            &symbols
        ));
        assert!(!points_into(
            Some(&Fragment::Symbol("A.run".to_string())),
            Some([4, 4]),
            &symbols
        ));
        assert!(!points_into(
            Some(&Fragment::Symbol("gone".to_string())),
            Some([1, 9]),
            &symbols
        ));
        assert!(points_into(
            Some(&Fragment::Symbol("gone".to_string())),
            Some([1, 9]),
            &[]
        ));
        assert_eq!(tree_path("/a//b/"), "a/b");
    }
}
