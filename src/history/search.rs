//! The `commits` and `diffs` scopes of the `search` tool.
//!
//! Commit messages: `commit_text` holds the words of every message and no text. It
//! gives candidates and, in `words` mode, their rank; every candidate is then checked
//! against the message read from git, which is what decides a hit. Diffs use the same
//! scan as pickaxe.

use regex::Regex;

use super::diff::scan_diffs;
use super::mailmap::load_mailmap;
use super::query::{
    CommitRow, Filter, ROW_COLUMNS, Range, author_filter_unsupported, chain_bounds, person_key,
    read_row, row_by_oid, to_commit, walk,
};
use super::{CommitQuery, Scan};
use crate::error::Result;
use crate::mcp::types::{CommitLoc, Hit, Loc, Scope};
use crate::store::{Head, RepoView};
use crate::text::{SearchMode, query_words};
use crate::util::Oid;

/// Commit messages one search may read from the mirror to check them.
pub const SCAN_MAX_MESSAGES: usize = 20_000;

/// A string as an FTS5 phrase.
fn phrase(text: &str) -> String {
    format!("\"{}\"", text.replace('"', "\"\""))
}

/// The `commit_text` query for `words` mode: every word, as a phrase, joined with AND.
/// A word with no ASCII letter or digit is left to the check against the message.
/// `None` when no word can narrow the candidates.
pub(crate) fn words_query(query: &str) -> Option<String> {
    let terms: Vec<String> = query_words(query)
        .filter(|word| word.chars().any(|c| c.is_ascii_alphanumeric()))
        .map(phrase)
        .collect();
    (!terms.is_empty()).then(|| terms.join(" AND "))
}

/// A `commit_text` query that every message containing `literal` satisfies, or `None`
/// when there is none.
///
/// The index holds whole words, and a substring may begin or end inside one. So only
/// the parts of the literal whose ends are pinned by an ASCII separator inside it are
/// used: a run with a separator on both sides is a whole word (or words), and a run
/// with one only before it is the start of a word.
pub(crate) fn literal_query(literal: &str) -> Option<String> {
    let is_word = |c: char| c.is_ascii_alphanumeric() || !c.is_ascii();
    let mut terms: Vec<String> = Vec::new();
    let mut start: Option<usize> = None;
    let flush = |from: usize, to: usize, terms: &mut Vec<String>| {
        let run = &literal[from..to];
        if from == 0 || !run.chars().any(|c| c.is_ascii_alphanumeric()) {
            return;
        }
        if to < literal.len() {
            terms.push(phrase(run));
        } else {
            terms.push(format!("{} *", phrase(run)));
        }
    };
    for (at, c) in literal.char_indices() {
        match (is_word(c), start) {
            (true, None) => start = Some(at),
            (false, Some(from)) => {
                flush(from, at, &mut terms);
                start = None;
            }
            _ => {}
        }
    }
    if let Some(from) = start {
        flush(from, literal.len(), &mut terms);
    }
    (!terms.is_empty()).then(|| terms.join(" AND "))
}

/// How a message satisfies a pattern.
#[derive(Debug, PartialEq)]
pub(crate) struct MessageMatch {
    /// Every matching line, verbatim.
    pub lines: Vec<String>,
    /// How many lines matched.
    pub count: u64,
    /// The subject line is among them.
    pub subject: bool,
}

/// Checks a message line by line: every expression must match some line, and a line
/// counts when any expression matches it.
pub(crate) fn match_message(message: &str, regexes: &[Regex]) -> Option<MessageMatch> {
    let mut satisfied = vec![false; regexes.len()];
    let mut found = MessageMatch {
        lines: Vec::new(),
        count: 0,
        subject: false,
    };
    for (index, line) in message.lines().enumerate() {
        let mut any = false;
        for (i, re) in regexes.iter().enumerate() {
            if re.is_match(line) {
                satisfied[i] = true;
                any = true;
            }
        }
        if any {
            found.count += 1;
            found.subject |= index == 0;
            found.lines.push(line.to_string());
        }
    }
    (found.count > 0 && satisfied.iter().all(|s| *s)).then_some(found)
}

fn hit(
    view: &RepoView,
    row: &CommitRow,
    scope: Scope,
    score: f64,
    lines: Vec<String>,
    detailed: bool,
) -> Result<Hit> {
    Ok(Hit {
        loc: Loc::Commit(CommitLoc {
            repo: view.repo_id.clone(),
            commit: row.oid,
        }),
        scope,
        score,
        refs: None,
        tier: None,
        by: None,
        text: detailed.then_some(lines),
        signature: None,
        line: None,
        commit: match detailed {
            true => Some(to_commit(view, row, true)?),
            false => None,
        },
        matched: None,
        cut: None,
        superseded_by: Vec::new(),
    })
}

/// Candidates from `commit_text`, best rank first, within the chain positions
/// `bounds`. `None` when the query cannot be run.
///
/// The joins are written as `CROSS JOIN` so that SQLite starts from the words: left to
/// itself it may walk the whole chain and probe the text index once per commit.
fn candidates(
    view: &RepoView,
    head: &Head,
    fts: &str,
    bounds: (i64, i64),
) -> Option<Vec<(CommitRow, f64)>> {
    let run = || -> rusqlite::Result<Vec<(CommitRow, f64)>> {
        let mut stmt = view.conn.prepare(&format!(
            "SELECT {ROW_COLUMNS}, bm25(commit_text, 2.0, 1.0) AS score
             FROM commit_text
             CROSS JOIN commits c ON c.id = commit_text.rowid
             CROSS JOIN chain ch ON ch.ref_id = ?2 AND ch.commit_id = c.id
             WHERE commit_text MATCH ?1 AND ch.ord > ?3 AND ch.ord <= ?4
             ORDER BY score ASC, ch.ord DESC"
        ))?;
        stmt.query_map((fts, head.ref_id, bounds.0, bounds.1), |r| {
            Ok((read_row(r)?, r.get::<_, f64>(7)?))
        })?
        .collect()
    };
    run().ok()
}

/// See [`crate::history::search_scan`].
pub(crate) fn search_scan(view: &RepoView, head: &Head, query: &CommitQuery) -> Result<Scan<Hit>> {
    let mut scan = Scan {
        items: Vec::new(),
        truncated: false,
        resume: None,
    };
    let regexes = query.pattern.regexes()?;
    if query.limit == 0 || !(query.messages || query.diffs) {
        return Ok(scan);
    }
    // A filter on the author of a note line matches no commit.
    if query
        .author
        .as_ref()
        .and_then(author_filter_unsupported)
        .is_some()
    {
        return Ok(scan);
    }
    let filter = Filter::build(
        view,
        head,
        query.path.as_deref(),
        None,
        query.author.as_ref(),
        false,
    )?;
    let range = Range {
        since: query.since,
        until: query.until,
        first_parent: true,
        after: None,
        at: None,
        merges: false,
    };
    let conn = &view.conn;

    let mut message_hits: Vec<Hit> = Vec::new();
    if query.messages {
        let words = query.pattern.mode == SearchMode::Words;
        let fts = match query.pattern.mode {
            SearchMode::Words => words_query(&query.pattern.query),
            SearchMode::Literal => literal_query(&query.pattern.query),
            SearchMode::Regex => None,
        };
        let narrowed = match (fts, chain_bounds(view, head, &range)?) {
            (Some(fts), Some(bounds)) => candidates(view, head, &fts, bounds),
            _ => None,
        };
        let mut read = 0usize;
        // One candidate: read its message from git and decide.
        let mut check = |row: &CommitRow, rank: Option<f64>| -> Result<bool> {
            if !filter.accepts(conn, row)? {
                return Ok(true);
            }
            if read >= SCAN_MAX_MESSAGES {
                scan.truncated = true;
                return Ok(false);
            }
            read += 1;
            let message = view.mirror.commit(&row.oid)?.message;
            let Some(found) = match_message(&message, &regexes) else {
                return Ok(true);
            };
            let score = match rank {
                // bm25 is smaller for a better match.
                Some(rank) if words => -rank,
                _ => (found.count + u64::from(found.subject)) as f64,
            };
            message_hits.push(hit(
                view,
                row,
                Scope::Commits,
                score,
                found.lines,
                query.detailed,
            )?);
            // Candidates ranked by the index come best first, so enough is enough.
            Ok(!(words && rank.is_some() && message_hits.len() >= query.limit))
        };
        match narrowed {
            Some(rows) => {
                for (row, rank) in &rows {
                    if !check(row, Some(*rank))? {
                        break;
                    }
                }
            }
            None => walk(view, head, &range, &mut |row| check(row, None))?,
        }
    }

    let mut diff_hits: Vec<Hit> = Vec::new();
    if query.diffs {
        let found = scan_diffs(
            view,
            head,
            &range,
            &filter,
            &regexes,
            None,
            query.pattern.mode != SearchMode::Regex,
        )?;
        scan.truncated |= found.truncated;
        // Where a cut diff scan stopped: every commit after it was read in full.
        scan.resume = found.resume;
        for m in found.items {
            diff_hits.push(hit(
                view,
                &m.row,
                Scope::Diffs,
                m.count as f64,
                m.lines,
                query.detailed,
            )?);
        }
    }

    // Score descending; the sort is stable, so equal scores stay newest first.
    let best = |mut hits: Vec<Hit>| {
        hits.sort_by(|a, b| b.score.total_cmp(&a.score));
        hits.truncate(query.limit);
        hits
    };
    let mut all = best(message_hits);
    all.extend(best(diff_hits));
    scan.items = best(all);
    Ok(scan)
}

/// See [`crate::history::author_keys`].
pub(crate) fn author_keys(view: &RepoView, head: &Head, commits: &[Oid]) -> Result<Vec<String>> {
    let mailmap = load_mailmap(&view.mirror, &head.commit)?;
    commits
        .iter()
        .map(|oid| {
            let (name, email) = match row_by_oid(&view.conn, oid)? {
                Some(row) => (row.author_name, row.author_email),
                None => {
                    let commit = view.mirror.commit(oid)?;
                    (commit.author.name, commit.author.email)
                }
            };
            let (name, email) = mailmap.resolve(&name, &email);
            Ok(person_key(&name, &email))
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::text::Pattern;

    #[test]
    fn author_keys_are_people_after_mailmap() {
        use crate::git::testkit::{AUTHOR_EMAIL, AUTHOR_NAME, TestRepo};
        use crate::store::testkit::TestRoot;
        use crate::store::{SyncOptions, sync_all};

        const ID: &str = "example.test/acme/payments";
        let tmp = tempfile::tempdir().unwrap();
        let mut repo = TestRepo::init(tmp.path().join("upstream"));
        repo.write("a.txt", "one\n");
        let first = repo.commit("Add a");
        repo.write("a.txt", "two\n");
        let second = repo.commit_as("Change a", "grace", "grace@old.example.test");
        repo.write(
            ".mailmap",
            "Grace Hopper <grace@example.test> <grace@old.example.test>\n",
        );
        let third = repo.commit("Add the mailmap");
        let t = TestRoot::new(tmp.path().join("root"), &[(ID, &repo)]);
        let lease = t.lease();
        assert!(
            sync_all(&t.root, &lease, &SyncOptions::default())
                .unwrap()
                .ok()
        );
        let view = RepoView::open(&t.root, ID).unwrap();
        let head = view.default_head().clone();
        let ada = format!("{AUTHOR_NAME} <{AUTHOR_EMAIL}>");
        // One key per commit, in the order asked; the mailmap is the one at the head.
        assert_eq!(
            author_keys(&view, &head, &[second, first, third, second]).unwrap(),
            [
                "Grace Hopper <grace@example.test>".to_string(),
                ada.clone(),
                ada,
                "Grace Hopper <grace@example.test>".to_string(),
            ]
        );
        assert!(author_keys(&view, &head, &[]).unwrap().is_empty());
        // A commit the mirror does not have is an error, not a made-up key.
        let missing = Oid::from_bytes(&[7; 20]).unwrap();
        assert!(author_keys(&view, &head, &[missing]).is_err());
    }

    #[test]
    fn words_become_an_and_of_phrases() {
        assert_eq!(
            words_query("round  price").as_deref(),
            Some("\"round\" AND \"price\"")
        );
        assert_eq!(
            words_query("say \"hi\" -> x.y").as_deref(),
            Some("\"say\" AND \"\"\"hi\"\"\" AND \"x.y\"")
        );
        assert_eq!(words_query("-> ::"), None);
        assert_eq!(words_query(""), None);
        // A control character separates words and never reaches a phrase (audit P1, C-4).
        assert_eq!(
            words_query("round\u{0}price\u{1}").as_deref(),
            Some("\"round\" AND \"price\"")
        );
        assert!(
            !literal_query("the a\u{0}b price")
                .unwrap()
                .contains('\u{0}')
        );
    }

    #[test]
    fn a_literal_narrows_only_by_words_it_pins() {
        // One run: it may be the middle of a word, so nothing is known.
        assert_eq!(literal_query("ric"), None);
        assert_eq!(literal_query(""), None);
        // The first run may be the end of a word; the last one its start.
        assert_eq!(literal_query("the price").as_deref(), Some("\"price\" *"));
        assert_eq!(
            literal_query("round the price").as_deref(),
            Some("\"the\" AND \"price\" *")
        );
        // A separator at either end pins the run beside it.
        assert_eq!(literal_query(" price ").as_deref(), Some("\"price\""));
        assert_eq!(literal_query("(price").as_deref(), Some("\"price\" *"));
        assert_eq!(literal_query("price)"), None);
        assert_eq!(
            literal_query("a \"b\" c").as_deref(),
            Some("\"b\" AND \"c\" *")
        );
        // A run with no ASCII letter or digit is not trusted to be a word.
        assert_eq!(literal_query("a \u{2014} b").as_deref(), Some("\"b\" *"));
    }

    #[test]
    fn messages_are_checked_line_by_line() {
        let p = |query: &str, mode| {
            Pattern {
                query: query.into(),
                mode,
                case_sensitive: false,
            }
            .regexes()
            .unwrap()
        };
        let message = "Round the price\n\nThe price was off by one.\nRounding is fixed.\n";
        let m = match_message(message, &p("price", SearchMode::Literal)).unwrap();
        assert_eq!(
            (m.count, m.subject, m.lines.len()),
            (2, true, 2),
            "the subject and one body line"
        );
        let m = match_message(message, &p("^rounding", SearchMode::Regex)).unwrap();
        assert_eq!((m.count, m.subject), (1, false));
        assert_eq!(m.lines, ["Rounding is fixed."]);
        // Every word has to be somewhere; any of them marks a line.
        let m = match_message(message, &p("fixed price", SearchMode::Words)).unwrap();
        assert_eq!(m.count, 3);
        assert_eq!(
            match_message(message, &p("fixed missing", SearchMode::Words)),
            None
        );
        // An expression cannot match across lines.
        assert_eq!(
            match_message(message, &p("price\\s+The", SearchMode::Regex)),
            None
        );
        assert_eq!(match_message("", &p("x", SearchMode::Literal)), None);
    }
}
