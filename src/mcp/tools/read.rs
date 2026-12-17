//! `read`: verbatim text: a span of a file at any commit, a symbol, a note, or a
//! commit's diff.
//!
//! # What `run` returns
//!
//! [`ReadResult`] (contract 3.2), for exactly one target:
//!
//! | Target | `loc` | `text` |
//! |---|---|---|
//! | `anchor` to a file, a symbol or a line span | [`CodeLoc`] at the pinned commit | that span of the file |
//! | `anchor` to a whole commit | [`CommitLoc`] | the commit's diff |
//! | `repo` with `path` (and `symbol`, `ref`, `as_of`) | [`CodeLoc`] at the commit read | the file, or the symbol's span |
//! | `repo` with `commit` (and `path`) | [`CommitLoc`] | the unified diff against the first parent |
//! | `note` | [`NoteLoc`] with the file's checksum, and the lines returned unless the whole note was | the note |
//!
//! The text of a file comes from git, never from the index, so any commit the mirror
//! holds can be read, indexed or not. `lines` narrows every target and `max_lines` cuts
//! it; a cut sets `truncated` and `next`, the span to pass as `lines` to go on.
//!
//! `loc` says what was served, because the read-set is recorded from it: the symbol
//! when a whole symbol was returned, the file when a whole file was, else the line span
//! actually returned. `loc.commit` is the commit the text was read at.
//!
//! `resolved` has one entry for each of `ref`, `as_of` and `commit` that was given.
//!
//! Only at `detailed`: `outline` (the symbols overlapping the span) and `cited_by` (the
//! observation lines whose anchors point into it) for code, `lines` for a note, and
//! `commit` for a diff. `drift` is present for a derived note at both levels.
//!
//! # Errors
//!
//! | Code | When |
//! |---|---|
//! | `invalid_argument` | `anchor` is not a well-formed anchor; `lines` starts past the end, or lies outside the symbol or span read |
//! | `not_found` | no such repository, ref, commit, file, symbol or note; a commit no tracked ref reaches; an anchor whose span starts past the end of the file |
//! | `ambiguous` | `symbol` names several symbols of the file; `note` is a title several notes have |
//! | `not_indexed` | the repository has no index yet; the file is binary, not UTF-8 or too large to serve; a diff longer than the diff limit is asked past it; `detailed` needs a catalog that is not built |
//!
//! The guesses made here are in `docs/ASSUMPTIONS.md`, under "The `read` tool".

use rusqlite::Connection;

use crate::access::VaultId;
use crate::error::{Error, Result};
use crate::history::{self, WhenBound};
use crate::mcp::support::{
    Call, ResolvedSet, WHEN_AS_OF, WHEN_COMMIT, WHEN_REF, resolved_ref, resolved_rev,
    tracked_ref_reaching, untracked,
};
use crate::mcp::types::{
    CodeLoc, CommitLoc, Lines, Loc, NoteLoc, ReadResult, Resolved, SymbolInfo,
};
use crate::mcp::{Ctx, anchor, readable_vaults};
use crate::store::{Head, RepoView, Root};
use crate::syntax;
use crate::util::{Oid, checksum_to_string};
use crate::vault::{self, Fragment, Vaults};

/// `max_lines` when the schema default did not reach the call.
const DEFAULT_MAX_LINES: u32 = 400;

/// The largest file content `read` loads. A larger one is `not_indexed`.
pub const MAX_FILE_BYTES: u64 = 64 * 1024 * 1024;

pub(crate) fn run(ctx: &mut Ctx, call: &Call<'_>) -> Result<ReadResult> {
    let asked = call.lines("lines");
    let max_lines = call.u32("max_lines").unwrap_or(DEFAULT_MAX_LINES).max(1);
    let detailed = call.detailed();

    if let Some(note) = call.str("note") {
        let vault = call.str("vault").map(VaultId::parse).transpose()?;
        return read_note(ctx, vault.as_ref(), note, asked, max_lines, detailed);
    }

    let mut resolved = ResolvedSet::new();
    let (repo, mut result, citing) = if let Some(text) = call.str("anchor") {
        let target = anchor_target(&ctx.root, text)?;
        let view = ctx.views.repo(&ctx.root, &target.repo)?;
        let commit = view
            .mirror
            .resolve_rev(&target.commit)
            .map_err(|e| match e {
                Error::NotFound(_) => Error::not_found(format!(
                    "commit {} of the anchor is not in the mirror of {}",
                    target.commit, target.repo
                )),
                other => other,
            })?;
        // An anchor names its commit by id; only one a tracked ref reaches is served
        // (GC-6), as for `commit` and `as_of`.
        if tracked_ref_reaching(view, view.default_head(), &commit)?.is_none() {
            return Err(untracked(&target.commit, &target.repo));
        }
        let (result, citing) = match &target.want {
            None => (
                read_diff(view, commit, None, asked, max_lines, detailed)?,
                None,
            ),
            Some(want) => read_code(view, &target.path, commit, want, asked, max_lines, detailed)?,
        };
        (target.repo, result, citing)
    } else {
        let repo = call.str("repo").ok_or_else(|| {
            Error::invalid(
                "anchor|repo|note",
                "give exactly one target: anchor; repo with path; repo with commit; or note",
            )
        })?;
        let view = ctx.views.repo(&ctx.root, repo)?;
        let (result, citing) = if let Some(rev) = call.str("commit") {
            let at = resolve_point(view, view.default_head(), rev, false)?;
            let commit = at.commit;
            resolved.add(WHEN_COMMIT, at);
            (
                read_diff(view, commit, call.str("path"), asked, max_lines, detailed)?,
                None,
            )
        } else {
            let path = call.str("path").ok_or_else(|| {
                Error::invalid(
                    "path|commit",
                    "with repo, give path to read a file or commit to read a diff",
                )
            })?;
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
                None => head.commit,
            };
            let want = match call.str("symbol") {
                Some(name) => Want::NamedSymbol(name.to_string()),
                None => Want::File,
            };
            read_code(view, path, commit, &want, asked, max_lines, detailed)?
        };
        (repo.to_string(), result, citing)
    };

    if let Some(citing) = citing {
        // The view is no longer borrowed: the catalog is the second file of the call.
        let catalog = ctx.views.catalog(&ctx.root).map_err(|e| match e {
            Error::NotIndexed(why) => Error::not_indexed(format!(
                "cited_by needs the vault index ({why}); verbosity concise reads the text without it"
            )),
            other => other,
        })?;
        let vaults = readable_vaults(&ctx.root, ctx.caller.as_ref());
        result.cited_by = Some(cited_by(catalog, &vaults, &repo, &citing)?);
        result.vaults = Some(vaults.iter().map(VaultId::to_string).collect());
    }
    result.resolved = resolved.into_vec();
    Ok(result)
}

// ---------------------------------------------------------------------------
// Lines
// ---------------------------------------------------------------------------

/// The byte offset at which each line of `text` starts. A line ends with its `\n`; a
/// last line without one still counts, and empty text has no line. The length is the
/// number of lines, as [`crate::text::count_lines`] counts them.
fn line_starts(text: &str) -> Vec<usize> {
    let mut starts = Vec::new();
    if text.is_empty() {
        return starts;
    }
    starts.push(0);
    starts.extend(
        text.match_indices('\n')
            .map(|(at, _)| at + 1)
            .filter(|start| *start < text.len()),
    );
    starts
}

/// Lines `first..=last` of `text`, byte for byte, line ends included. `first` is at
/// least 1 and `last` at most the number of lines.
fn slice_lines<'a>(text: &'a str, starts: &[usize], first: u32, last: u32) -> &'a str {
    let from = starts
        .get((first as usize).saturating_sub(1))
        .copied()
        .unwrap_or(text.len());
    let to = starts.get(last as usize).copied().unwrap_or(text.len());
    &text[from.min(to)..to]
}

/// The part of a target that one call returns.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct Span {
    first: u32,
    last: u32,
    /// `max_lines` cut it short of what was wanted.
    truncated: bool,
    /// The rest of what was wanted, when `truncated`.
    next: Option<Lines>,
}

/// Cuts `target` (a non-empty span inside a text of `total` lines) to the `lines` the
/// caller asked for, and then to `max_lines`.
///
/// `lines` counts lines of the whole text, as `next` does, also when the target is a
/// symbol or an anchor's span: the call returns the part of the target inside `lines`.
/// A span that runs past the end of the target is cut to it without being flagged; one
/// that starts past the end of the text, or misses the target, is `invalid_argument`.
fn cut(
    target: Lines,
    total: u32,
    asked: Option<Lines>,
    max_lines: u32,
    what: &str,
) -> Result<Span> {
    let [target_first, target_last] = target;
    let (first, wanted_last) = match asked {
        None => (target_first, target_last),
        Some([first, last]) => {
            if first > total {
                return Err(Error::invalid(
                    "lines",
                    format!("{what} has {total} lines; line {first} is past its end"),
                ));
            }
            let (from, to) = (first.max(target_first), last.min(target_last));
            if from > to {
                return Err(Error::invalid(
                    "lines",
                    format!(
                        "lines {first} to {last} lie outside the span read, \
                         lines {target_first} to {target_last} of {what}"
                    ),
                ));
            }
            (from, to)
        }
    };
    let last = wanted_last.min(first.saturating_add(max_lines.max(1) - 1));
    let truncated = last < wanted_last;
    Ok(Span {
        first,
        last,
        truncated,
        next: truncated.then_some([last + 1, wanted_last]),
    })
}

fn overlaps(a: Lines, b: Lines) -> bool {
    a[0] <= b[1] && a[1] >= b[0]
}

// ---------------------------------------------------------------------------
// Targets
// ---------------------------------------------------------------------------

/// What a code read returns of its file.
#[derive(Clone, Debug, PartialEq, Eq)]
enum Want {
    /// The whole file.
    File,
    /// An anchor's line span.
    Lines(u32, u32),
    /// An anchor's symbol: a qualified name, the first in file order (contract 4.3).
    AnchoredSymbol(String),
    /// The `symbol` argument: a qualified name, or a name that only one symbol has.
    NamedSymbol(String),
}

/// A parsed `anchor` argument.
#[derive(Clone, Debug, PartialEq, Eq)]
struct AnchorTarget {
    repo: String,
    /// Empty for a whole-commit anchor.
    path: String,
    /// The pinned commit as written: 7 to 64 hex digits.
    commit: String,
    /// `None` for a whole-commit anchor, which reads the commit's diff.
    want: Option<Want>,
}

/// Reads the `anchor` argument with the one anchor parser. The whole argument must be
/// the anchor: text after the commit is refused instead of being dropped.
fn anchor_target(root: &Root, text: &str) -> Result<AnchorTarget> {
    let repo_ids: Vec<&str> = root.config.repos.iter().map(|r| r.id.as_str()).collect();
    let text = text.trim();
    let Some(parsed) = anchor::parse(text, &repo_ids) else {
        return Err(Error::invalid(
            "anchor",
            "not a code:// anchor: expected code://<repository>/<path>[#<symbol> or #L<first>-L<last>]@<commit> \
             or code://<repository>@<commit>, with a commit of 7 to 64 hex digits",
        ));
    };
    if parsed.raw != text {
        return Err(Error::invalid(
            "anchor",
            format!(
                "the anchor ends at its commit ({}); remove what follows it",
                parsed.raw
            ),
        ));
    }
    if !parsed.repo_known {
        return Err(Error::not_found(format!(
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

/// Resolves `as_of` (`dates` true: a date, a ref or a commit) or `commit` (a ref or a
/// commit) to a commit of the mirror.
///
/// A date resolves on the first-parent chain of `head`, by [`history::resolve_when`].
/// A commit the index does not describe is `not_indexed` there; here it is read from
/// git ([`resolved_rev`]), because the text of a file needs no index row, provided a
/// tracked ref reaches it. One that none reaches is `not_found` (GC-6).
fn resolve_point(view: &RepoView, head: &Head, input: &str, dates: bool) -> Result<Resolved> {
    if dates {
        match history::resolve_when(view, head, input, WhenBound::Upper) {
            Err(Error::NotIndexed(_)) => {}
            other => return other,
        }
    }
    resolved_rev(view, head, input)
}

// ---------------------------------------------------------------------------
// Code
// ---------------------------------------------------------------------------

/// What `cited_by` is worked out from, once the repository view is given back.
#[derive(Clone, Debug)]
struct Citing {
    path: String,
    /// The lines served; `None` when the whole file was.
    span: Option<Lines>,
    /// Every symbol of the file as it was read.
    symbols: Vec<SymbolInfo>,
}

/// Refuses a content that cannot be served as verbatim text.
fn check_size(size: u64, what: &str) -> Result<()> {
    if size > MAX_FILE_BYTES {
        return Err(Error::not_indexed(format!(
            "{what} is {size} bytes; read serves files up to {MAX_FILE_BYTES} bytes"
        )));
    }
    Ok(())
}

/// The content as text, or the reason it is not served.
fn as_text(bytes: Vec<u8>, what: &str) -> Result<String> {
    if crate::git::is_binary(&bytes) {
        return Err(Error::not_indexed(format!(
            "{what} is a binary file ({} bytes); read serves text only",
            bytes.len()
        )));
    }
    String::from_utf8(bytes).map_err(|e| {
        Error::not_indexed(format!(
            "{what} is not UTF-8 (first bad byte at offset {}); read serves UTF-8 text only",
            e.utf8_error().valid_up_to()
        ))
    })
}

/// Every symbol of one file content, in file order.
///
/// At an indexed head they are the index's rows, which know how often each is
/// referenced. At any other commit, and for a content the index holds no symbols of
/// (one larger than `max_text_bytes` is not parsed when it is indexed), the content is
/// parsed on the spot, by the function the indexer uses, and `refs` is left out.
fn file_symbols(
    view: &RepoView,
    path: &str,
    commit: &Oid,
    text: &str,
    detailed: bool,
) -> Result<Vec<SymbolInfo>> {
    if let Some(head) = view.heads.iter().find(|h| h.commit == *commit) {
        match syntax::outline(view, head, path, detailed) {
            Ok(symbols) if !symbols.is_empty() => return Ok(symbols),
            // No rows for this content, or no tree row although git has the file:
            // parse it instead. A file that has no symbols parses to none again.
            Ok(_) | Err(Error::NotFound(_)) => {}
            Err(e) => return Err(e),
        }
    }
    let extracted = syntax::extract(path, text.as_bytes());
    Ok(extracted
        .syms
        .iter()
        .map(|sym| SymbolInfo {
            loc: CodeLoc {
                repo: view.repo_id.clone(),
                path: path.to_string(),
                commit: *commit,
                lines: Some([sym.start_line, sym.end_line.max(sym.start_line)]),
                symbol: Some(sym.qname.clone()),
            },
            kind: sym.kind.clone(),
            name: sym.name.clone(),
            signature: sym.signature.clone().filter(|_| detailed),
            parent: sym
                .parent
                .filter(|_| detailed)
                .and_then(|parent| extracted.syms.get(parent as usize))
                .map(|parent| parent.qname.clone()),
            refs: None,
        })
        .collect())
}

fn qname(symbol: &SymbolInfo) -> &str {
    symbol.loc.symbol.as_deref().unwrap_or(&symbol.name)
}

/// The symbol a read names, among those of its file.
///
/// An anchor's fragment is a qualified name and means the first such symbol in file
/// order (contract 4.3). The `symbol` argument is a qualified name, or failing that the
/// end of one (`price` for `PricingClient.price`; `::` and `->` are read as `.`), and
/// must name one symbol: several is `ambiguous`, with each candidate's lines.
fn find_symbol<'a>(symbols: &'a [SymbolInfo], want: &Want, what: &str) -> Result<&'a SymbolInfo> {
    let missing = |name: &str| {
        let why = if symbols.is_empty() {
            " (no symbols were found in the file: no parser for it, or it did not parse)"
        } else {
            ""
        };
        Error::not_found(format!("no symbol {name} in {what}{why}"))
    };
    match want {
        Want::AnchoredSymbol(name) => symbols
            .iter()
            .find(|s| qname(s) == name)
            .ok_or_else(|| missing(name)),
        Want::NamedSymbol(written) => {
            let name = written.trim().replace("::", ".").replace("->", ".");
            let exact: Vec<&SymbolInfo> = symbols.iter().filter(|s| qname(s) == name).collect();
            let found = if exact.is_empty() {
                let tail = format!(".{name}");
                symbols
                    .iter()
                    .filter(|s| s.name == name || qname(s).ends_with(&tail))
                    .collect()
            } else {
                exact
            };
            match found.as_slice() {
                [] => Err(missing(written)),
                [one] => Ok(one),
                many => Err(Error::Ambiguous {
                    message: format!(
                        "{} symbols in {what} are named {written}; read one by its qualified name or its lines",
                        many.len()
                    ),
                    candidates: many.iter().map(|s| Loc::Code(s.loc.clone())).collect(),
                }),
            }
        }
        Want::File | Want::Lines(..) => Err(Error::internal("this read names no symbol")),
    }
}

/// Reads a span of one file at one commit, from git.
fn read_code(
    view: &RepoView,
    path: &str,
    commit: Oid,
    want: &Want,
    asked: Option<Lines>,
    max_lines: u32,
    detailed: bool,
) -> Result<(ReadResult, Option<Citing>)> {
    let repo = &view.repo_id;
    let Some(entry) = view.mirror.entry_at(&commit, path)? else {
        return Err(Error::not_found(format!(
            "{repo} has no file {path} at commit {commit}"
        )));
    };
    // The tree's own spelling of the path, without empty segments.
    let path = entry.path.as_str();
    let what = format!("{path} of {repo} at {commit}");
    check_size(view.mirror.blob_size(&entry.oid)?, &what)?;
    let text = as_text(view.mirror.blob(&entry.oid)?, &what)?;
    let starts = line_starts(&text);
    let total = u32::try_from(starts.len()).unwrap_or(u32::MAX);

    let named = matches!(want, Want::AnchoredSymbol(_) | Want::NamedSymbol(_));
    let symbols = if named || detailed {
        file_symbols(view, path, &commit, &text, detailed)?
    } else {
        Vec::new()
    };

    // The span the target names, and the symbol when it is one.
    let mut symbol: Option<&SymbolInfo> = None;
    let target: Option<Lines> = match want {
        Want::File => (total > 0).then_some([1, total]),
        Want::Lines(first, last) => {
            if *first > total {
                return Err(Error::not_found(format!(
                    "{what} has {total} lines; the anchor's span starts at line {first}"
                )));
            }
            Some([*first, (*last).min(total)])
        }
        Want::AnchoredSymbol(_) | Want::NamedSymbol(_) => {
            let found = find_symbol(&symbols, want, &what)?;
            let [first, last] = found.loc.lines.unwrap_or([1, total]);
            if first == 0 || first > total {
                return Err(Error::internal(format!(
                    "symbol {} of {what} starts at line {first} of {total}",
                    qname(found)
                )));
            }
            symbol = Some(found);
            Some([first, last.min(total).max(first)])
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
                return Err(Error::invalid(
                    "lines",
                    format!("{what} has 0 lines; line {first} is past its end"),
                ));
            }
            (None, String::new())
        }
    };

    // What was served: the symbol, the file, or the lines.
    let (lines, served_symbol) = match (span, symbol) {
        (Some((target, span)), Some(found)) if [span.first, span.last] == target => {
            (Some(target), Some(qname(found).to_string()))
        }
        (Some((_, span)), _) => {
            let whole_file = *want == Want::File && asked.is_none() && !span.truncated;
            ((!whole_file).then_some([span.first, span.last]), None)
        }
        (None, _) => (None, None),
    };

    let outline = detailed.then(|| match span {
        Some((_, span)) => symbols
            .iter()
            .filter(|s| {
                s.loc
                    .lines
                    .is_some_and(|l| overlaps(l, [span.first, span.last]))
            })
            .cloned()
            .collect(),
        None => Vec::new(),
    });
    let citing = detailed.then(|| Citing {
        path: path.to_string(),
        span: lines,
        symbols,
    });
    let result = ReadResult {
        resolved: Vec::new(),
        loc: Loc::Code(CodeLoc {
            repo: repo.clone(),
            path: path.to_string(),
            commit,
            lines,
            symbol: served_symbol,
        }),
        text: body,
        truncated: span.is_some_and(|(_, s)| s.truncated),
        next: span.and_then(|(_, s)| s.next),
        drift: None,
        outline,
        cited_by: None,
        lines: None,
        commit: None,
        vaults: None,
        cut: None,
        superseded: Vec::new(),
    };
    Ok((result, citing))
}

/// True when an anchor with this fragment points into the lines served.
///
/// An anchor to the file points into every span of it. A line-span anchor is compared
/// by line number. A symbol anchor is looked up among the symbols of the file as it
/// was read; when the file has no symbols at all the question cannot be answered, and
/// the anchor counts, as one to the file does.
fn points_into(fragment: Option<&Fragment>, span: Option<Lines>, symbols: &[SymbolInfo]) -> bool {
    let Some(span) = span else {
        return true;
    };
    match fragment {
        None => true,
        Some(Fragment::Lines(first, last)) => overlaps([*first, *last], span),
        Some(Fragment::Symbol(name)) => match symbols.iter().find(|s| qname(s) == name) {
            Some(symbol) => symbol.loc.lines.is_none_or(|l| overlaps(l, span)),
            None => symbols.is_empty(),
        },
    }
}

/// The observation lines whose anchors point into what was served, in vault, note path
/// and line order, each once: of the notes in `vaults` only (contract 7.3).
fn cited_by(
    catalog: &Connection,
    vaults: &[VaultId],
    repo: &str,
    citing: &Citing,
) -> Result<Vec<NoteLoc>> {
    let vaults: Vec<String> = vaults.iter().map(VaultId::to_string).collect();
    let mut stmt = catalog.prepare_cached(
        "SELECT n.path, n.checksum, o.line, o.line_id, l.fragment, n.vault
         FROM link l
         JOIN note n ON n.id = l.note_id
         JOIN obs o ON o.note_id = l.note_id AND o.line = l.line
         WHERE l.repo = ?1 AND l.path = ?2
         ORDER BY n.vault, n.path, o.line, l.ord",
    )?;
    let mut rows = stmt.query((repo, citing.path.as_str()))?;
    let mut out: Vec<NoteLoc> = Vec::new();
    while let Some(row) = rows.next()? {
        let vault: String = row.get(5)?;
        if !vaults.contains(&vault) {
            continue;
        }
        let fragment: Option<String> = row.get(4)?;
        let fragment = fragment.as_deref().map(Fragment::from_text);
        if !points_into(fragment.as_ref(), citing.span, &citing.symbols) {
            continue;
        }
        let checksum: Vec<u8> = row.get(1)?;
        let line: u32 = row.get(2)?;
        let loc = NoteLoc {
            vault,
            note: row.get(0)?,
            checksum: checksum_to_string(&checksum),
            lines: Some([line, line]),
            line_id: Some(row.get(3)?),
        };
        if out.last() != Some(&loc) {
            out.push(loc);
        }
    }
    Ok(out)
}

// ---------------------------------------------------------------------------
// Diffs
// ---------------------------------------------------------------------------

/// Cuts a diff's text to `lines` and `max_lines`. `capped` says the text itself stops
/// at the diff limit with more behind it.
///
/// Returns the text, `truncated` and `next`. Where the cut is the diff limit there is
/// no `next`: the rest cannot be served, and `path` is how to narrow the diff.
fn cut_diff(
    text: &str,
    capped: bool,
    asked: Option<Lines>,
    max_lines: u32,
    what: &str,
) -> Result<(String, bool, Option<Lines>)> {
    let starts = line_starts(text);
    let total = u32::try_from(starts.len()).unwrap_or(u32::MAX);
    let beyond = || {
        Error::not_indexed(format!(
            "{what} is longer than the {total} lines read serves of one diff; narrow it with path"
        ))
    };
    if total == 0 {
        return match asked {
            Some([first, _]) => Err(Error::invalid(
                "lines",
                format!("{what} has 0 lines; line {first} is past its end"),
            )),
            None => Ok((String::new(), false, None)),
        };
    }
    if capped && asked.is_some_and(|[first, _]| first > total) {
        return Err(beyond());
    }
    let span = cut([1, total], total, asked, max_lines, what)?;
    let body = slice_lines(text, &starts, span.first, span.last).to_string();
    // This call reached the limit, and lines follow it that cannot be served. That
    // also holds when the caller asked for a span ending exactly there: it is the
    // `next` of the call before, and finishing it must not look like the end.
    let hit_cap = capped && span.last == total && asked.is_none_or(|[_, last]| last >= total);
    if hit_cap {
        return Ok((body, true, None));
    }
    Ok((body, span.truncated, span.next))
}

/// Reads the unified diff of one commit against its first parent.
fn read_diff(
    view: &RepoView,
    commit: Oid,
    path: Option<&str>,
    asked: Option<Lines>,
    max_lines: u32,
    detailed: bool,
) -> Result<ReadResult> {
    let (text, capped) =
        history::diff_text_limited(view, &commit, path, history::DIFF_TEXT_MAX_LINES)?;
    let what = match path {
        Some(path) => format!("the diff of {commit} in {} under {path}", view.repo_id),
        None => format!("the diff of {commit} in {}", view.repo_id),
    };
    let (text, truncated, next) = cut_diff(&text, capped, asked, max_lines, &what)?;
    Ok(ReadResult {
        resolved: Vec::new(),
        loc: Loc::Commit(CommitLoc {
            repo: view.repo_id.clone(),
            commit,
        }),
        text,
        truncated,
        next,
        drift: None,
        outline: None,
        cited_by: None,
        lines: None,
        vaults: None,
        commit: if detailed {
            let mut described = history::commit(view, &commit, true)?;
            history::bound_detail(&mut described);
            Some(described)
        } else {
            None
        },
        cut: None,
        superseded: Vec::new(),
    })
}

// ---------------------------------------------------------------------------
// Notes
// ---------------------------------------------------------------------------

/// Reads a span of a note: [`vault::read`], which takes text, line numbers and the
/// checksum from the file as it is now.
///
/// Before the first sync there is no catalog. The files are truth, so a note is still
/// read by its path at `concise`, against an empty catalog: its text, its checksum and
/// the drift of its anchors need none. What only the catalog knows is not guessed: a
/// title cannot be looked up, and `detailed` is `not_indexed`.
///
/// The note is looked for in the vaults the caller reads (contract 7.3): in `vault`
/// when it is given, else in each of them. A vault the caller does not read holds
/// nothing, so a note there is `not_found`, as one that does not exist is.
fn read_note(
    ctx: &mut Ctx,
    vault: Option<&VaultId>,
    note: &str,
    asked: Option<Lines>,
    max_lines: u32,
    detailed: bool,
) -> Result<ReadResult> {
    let readable = readable_vaults(&ctx.root, ctx.caller.as_ref());
    let listed: Vec<String> = match vault {
        Some(v) if readable.contains(v) => vec![v.to_string()],
        Some(_) => Vec::new(),
        None => readable.iter().map(VaultId::to_string).collect(),
    };
    let vaults = Vaults::Only(readable);
    // A whole note is named as a whole file is: without lines. The vault module always
    // says which lines it returned; a span is kept, a cut note keeps its first part.
    let whole = |mut result: ReadResult| {
        if asked.is_none()
            && !result.truncated
            && let Loc::Note(loc) = &mut result.loc
        {
            loc.lines = None;
        }
        result.vaults = Some(listed.clone());
        result
    };
    let why = match ctx.views.catalog(&ctx.root) {
        Ok(catalog) => {
            return vault::read_in(
                catalog, &ctx.root, &vaults, vault, note, asked, max_lines, detailed,
            )
            .map(whole);
        }
        Err(Error::NotIndexed(why)) => why,
        Err(e) => return Err(e),
    };
    if detailed {
        return Err(Error::not_indexed(format!(
            "the lines of a note need the vault index ({why}); verbosity concise reads the text without it"
        )));
    }
    let empty = Connection::open_in_memory()?;
    empty.execute_batch(crate::store::db::CATALOG_SQL)?;
    match vault::read_in(
        &empty, &ctx.root, &vaults, vault, note, asked, max_lines, false,
    ) {
        // A name that is not a path may be a title, which only the catalog can tell.
        Err(Error::NotFound(_)) if !note.trim().ends_with(".md") => Err(Error::not_indexed(
            format!("no note file is at {note:?}, and a title cannot be looked up yet: {why}"),
        )),
        other => other.map(whole),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn symbol(name: &str, qname: &str, lines: Lines) -> SymbolInfo {
        SymbolInfo {
            loc: CodeLoc {
                repo: "r".into(),
                path: "a.rs".into(),
                commit: Oid::from_bytes(&[7; 20]).unwrap(),
                lines: Some(lines),
                symbol: Some(qname.into()),
            },
            kind: "function".into(),
            name: name.into(),
            signature: None,
            parent: None,
            refs: None,
        }
    }

    #[test]
    fn lines_are_counted_as_the_index_counts_them() {
        for text in ["", "a", "a\n", "a\nb", "a\nb\n", "\n", "\n\n", "a\r\nb\r\n"] {
            assert_eq!(
                line_starts(text).len() as u64,
                crate::text::count_lines(text.as_bytes()),
                "{text:?}"
            );
        }
        let text = "one\ntwo\r\nthree";
        let starts = line_starts(text);
        assert_eq!(starts, [0, 4, 9]);
        assert_eq!(slice_lines(text, &starts, 1, 1), "one\n");
        assert_eq!(slice_lines(text, &starts, 2, 3), "two\r\nthree");
        assert_eq!(slice_lines(text, &starts, 1, 3), text);
        assert_eq!(slice_lines(text, &starts, 3, 3), "three");
    }

    #[test]
    fn a_span_is_cut_to_lines_and_then_to_max_lines() {
        let whole = |asked, max| cut([1, 10], 10, asked, max, "f").unwrap();
        assert_eq!(
            whole(None, 400),
            Span {
                first: 1,
                last: 10,
                truncated: false,
                next: None
            }
        );
        assert_eq!(
            whole(None, 4),
            Span {
                first: 1,
                last: 4,
                truncated: true,
                next: Some([5, 10])
            }
        );
        // The caller's own span is what was wanted: reaching its end is not a cut.
        assert_eq!(
            whole(Some([3, 5]), 400),
            Span {
                first: 3,
                last: 5,
                truncated: false,
                next: None
            }
        );
        assert_eq!(
            whole(Some([3, 9]), 2),
            Span {
                first: 3,
                last: 4,
                truncated: true,
                next: Some([5, 9])
            }
        );
        // Past the end is cut, without a flag.
        assert_eq!(
            whole(Some([9, 50]), 400),
            Span {
                first: 9,
                last: 10,
                truncated: false,
                next: None
            }
        );
        assert_eq!(whole(Some([10, 10]), 1).last, 10);
        // A huge max_lines does not overflow.
        assert_eq!(
            cut(
                [4_000_000_000, 4_000_000_010],
                u32::MAX,
                None,
                u32::MAX,
                "f"
            )
            .unwrap()
            .last,
            4_000_000_010
        );

        let err = cut([1, 10], 10, Some([11, 12]), 400, "f").unwrap_err();
        assert_eq!(err.code(), "invalid_argument");
        assert!(err.to_string().contains("past its end"), "{err}");

        // A symbol at lines 4 to 8: lines count from the top of the file.
        let inside = |asked, max| cut([4, 8], 10, asked, max, "f");
        assert_eq!(
            inside(None, 2).unwrap(),
            Span {
                first: 4,
                last: 5,
                truncated: true,
                next: Some([6, 8])
            }
        );
        assert_eq!(
            inside(Some([6, 8]), 400).unwrap(),
            Span {
                first: 6,
                last: 8,
                truncated: false,
                next: None
            }
        );
        assert_eq!(inside(Some([1, 5]), 400).unwrap().first, 4);
        let err = inside(Some([9, 10]), 400).unwrap_err();
        assert_eq!(err.to_json()["error"]["field"], "lines");
        assert!(err.to_string().contains("outside the span read"), "{err}");
        assert_eq!(
            inside(Some([1, 3]), 400).unwrap_err().code(),
            "invalid_argument"
        );
    }

    #[test]
    fn a_diff_past_the_limit_is_flagged_without_a_next() {
        let text = "a\nb\nc\nd\n";
        let ok = |capped, asked, max| cut_diff(text, capped, asked, max, "the diff").unwrap();
        assert_eq!(ok(false, None, 400), (text.to_string(), false, None));
        assert_eq!(ok(false, None, 3), ("a\nb\nc\n".into(), true, Some([4, 4])));
        assert_eq!(ok(false, Some([4, 9]), 400), ("d\n".into(), false, None));
        // The same text, known to go on behind its last line.
        assert_eq!(ok(true, None, 400), (text.to_string(), true, None));
        assert_eq!(ok(true, None, 3), ("a\nb\nc\n".into(), true, Some([4, 4])));
        assert_eq!(ok(true, Some([4, 9]), 400), ("d\n".into(), true, None));
        // Following `next` to the limit ends flagged, not as if the diff ended there.
        assert_eq!(ok(true, Some([4, 4]), 400), ("d\n".into(), true, None));
        assert_eq!(ok(true, Some([2, 3]), 400), ("b\nc\n".into(), false, None));
        let err = cut_diff(text, true, Some([5, 9]), 400, "the diff").unwrap_err();
        assert_eq!(err.code(), "not_indexed");
        assert!(err.to_string().contains("narrow it with path"), "{err}");
        // Without the limit, the same call is a span past the end.
        let err = cut_diff(text, false, Some([5, 9]), 400, "the diff").unwrap_err();
        assert_eq!(err.code(), "invalid_argument");

        assert_eq!(
            cut_diff("", false, None, 400, "the diff").unwrap(),
            (String::new(), false, None)
        );
        let err = cut_diff("", false, Some([1, 1]), 400, "the diff").unwrap_err();
        assert_eq!(err.to_json()["error"]["field"], "lines");
    }

    #[test]
    fn a_symbol_is_found_by_qualified_name_then_by_the_end_of_one() {
        let symbols = [
            symbol("Client", "Client", [1, 20]),
            symbol("price", "Client.price", [3, 8]),
            symbol("round", "Client.round", [10, 12]),
            symbol("round", "round", [22, 24]),
            symbol("new", "Client.new", [14, 15]),
            symbol("new", "Quote.new", [30, 31]),
            symbol("over", "Quote.over", [33, 34]),
            symbol("over", "Quote.over", [36, 37]),
        ];
        let named = |name: &str| find_symbol(&symbols, &Want::NamedSymbol(name.into()), "a.rs");
        assert_eq!(named("Client.price").unwrap().loc.lines, Some([3, 8]));
        assert_eq!(named("Client::price").unwrap().loc.lines, Some([3, 8]));
        assert_eq!(named("price").unwrap().loc.lines, Some([3, 8]));
        // A whole qualified name wins over the end of another.
        assert_eq!(named("round").unwrap().loc.lines, Some([22, 24]));
        let err = named("new").unwrap_err();
        assert_eq!(err.code(), "ambiguous");
        let candidates = err.to_json()["error"]["candidates"].clone();
        assert_eq!(candidates.as_array().unwrap().len(), 2);
        assert_eq!(candidates[0]["symbol"], "Client.new");
        assert_eq!(candidates[1]["lines"], serde_json::json!([30, 31]));
        // Two symbols with one qualified name: the argument must say which.
        assert_eq!(named("Quote.over").unwrap_err().code(), "ambiguous");
        assert_eq!(named("nope").unwrap_err().code(), "not_found");

        // An anchor means the first in file order, and only a qualified name.
        let anchored =
            |name: &str| find_symbol(&symbols, &Want::AnchoredSymbol(name.into()), "a.rs");
        assert_eq!(anchored("Quote.over").unwrap().loc.lines, Some([33, 34]));
        assert_eq!(anchored("price").unwrap_err().code(), "not_found");

        let err = find_symbol(&[], &Want::NamedSymbol("x".into()), "a.bin").unwrap_err();
        assert!(err.to_string().contains("no symbols were found"), "{err}");
        assert_eq!(
            find_symbol(&symbols, &Want::File, "a.rs")
                .unwrap_err()
                .code(),
            "internal"
        );
    }

    #[test]
    fn an_anchor_points_into_a_span_by_its_fragment() {
        let symbols = [symbol("a", "a", [1, 5]), symbol("b", "b", [10, 20])];
        let sym = |name: &str| Fragment::Symbol(name.into());
        // The whole file was served: everything anchored in it counts.
        assert!(points_into(Some(&sym("gone")), None, &symbols));
        assert!(points_into(Some(&Fragment::Lines(90, 99)), None, &symbols));
        let span = Some([8, 12]);
        assert!(points_into(None, span, &symbols), "a file anchor");
        assert!(points_into(Some(&Fragment::Lines(12, 30)), span, &symbols));
        assert!(!points_into(Some(&Fragment::Lines(1, 7)), span, &symbols));
        assert!(points_into(Some(&sym("b")), span, &symbols));
        assert!(!points_into(Some(&sym("a")), span, &symbols));
        assert!(!points_into(Some(&sym("gone")), span, &symbols));
        // No symbols at all: it cannot be told, so it is not left out.
        assert!(points_into(Some(&sym("a")), span, &[]));
    }

    #[test]
    fn contents_that_are_not_text_are_refused_with_the_reason() {
        assert_eq!(
            as_text(b"fn a() {}\n".to_vec(), "f").unwrap(),
            "fn a() {}\n"
        );
        assert_eq!(as_text(Vec::new(), "f").unwrap(), "");
        let binary = as_text(b"\x89PNG\r\n\x1a\n\0\0\0".to_vec(), "logo.png of r").unwrap_err();
        assert_eq!(binary.code(), "not_indexed");
        assert!(binary.to_string().contains("binary"), "{binary}");
        let latin1 = as_text(b"caf\xe9\n".to_vec(), "menu.txt of r").unwrap_err();
        assert_eq!(latin1.code(), "not_indexed");
        assert!(latin1.to_string().contains("not UTF-8"), "{latin1}");
        assert!(latin1.to_string().contains("offset 3"), "{latin1}");

        assert!(check_size(MAX_FILE_BYTES, "f").is_ok());
        let big = check_size(MAX_FILE_BYTES + 1, "big.csv of r").unwrap_err();
        assert_eq!(big.code(), "not_indexed");
        assert!(big.to_string().contains("big.csv"), "{big}");
    }

    #[test]
    fn an_anchor_argument_is_parsed_whole() {
        let tmp = tempfile::tempdir().unwrap();
        std::fs::write(
            tmp.path().join("exograph.toml"),
            "schema = 2\norganisation = \"alex\"\n[[repo]]\nurl = \"https://example.test/acme/payments.git\"\n",
        )
        .unwrap();
        let root = Root::open(tmp.path()).unwrap();
        let commit = "4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c";
        let parse = |text: &str| anchor_target(&root, text);

        let file = parse(&format!(
            "code://example.test/acme/payments/src/a.rs@{commit}"
        ))
        .unwrap();
        assert_eq!(file.repo, "example.test/acme/payments");
        assert_eq!(file.path, "src/a.rs");
        assert_eq!(file.commit, commit);
        assert_eq!(file.want, Some(Want::File));
        let span = parse("code://example.test/acme/payments/src/a.rs#L3-L9@4f2a9c0").unwrap();
        assert_eq!(span.want, Some(Want::Lines(3, 9)));
        assert_eq!(span.commit, "4f2a9c0");
        let sym = parse(&format!(
            " code://example.test/acme/payments/src/a.rs#Client.price@{commit} "
        ))
        .unwrap();
        assert_eq!(sym.want, Some(Want::AnchoredSymbol("Client.price".into())));
        let whole = parse(&format!("code://example.test/acme/payments@{commit}")).unwrap();
        assert_eq!((whole.path.as_str(), whole.want), ("", None));

        let field = |text: &str| {
            let err = parse(text).unwrap_err();
            assert_eq!(err.code(), "invalid_argument", "{text}: {err}");
            err.to_json()["error"]["field"]
                .as_str()
                .unwrap()
                .to_string()
        };
        assert_eq!(
            field("code://example.test/acme/payments/src/a.rs"),
            "anchor"
        );
        assert_eq!(
            field("code://example.test/acme/payments/a.rs#L9-L3@4f2a9c0"),
            "anchor"
        );
        // Text after the commit is not dropped.
        assert_eq!(
            field(&format!("code://example.test/acme/payments/a.rs@{commit})")),
            "anchor"
        );
        assert_eq!(
            field(&format!(
                "code://example.test/acme/payments/a.rs@{commit} and more"
            )),
            "anchor"
        );
        let unknown = parse(&format!("code://example.test/acme/other/a.rs@{commit}")).unwrap_err();
        assert_eq!(unknown.code(), "not_found");
        assert!(unknown.to_string().contains("example.test/acme/other"));
    }
}
