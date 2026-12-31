//! Scope `notes`: the lines and titles of the notes the caller may read, through the
//! gate of `exo_notes`.
//!
//! `exo_notes` searches every readable vault or one of them. A `vault` argument that
//! selects several and not all is searched vault by vault and the hits are merged
//! here: the same hits in the same places, with the full-text weight of a `words`
//! query taken over each vault instead of over the selection.

use std::cmp::Ordering;

use exo_json::{ObjectBuilder, Value};
use exo_notes::gate::Gate;
use exo_notes::lines::{AuthorFilter, LineFilter};
use exo_notes::out::Hit;
use exo_notes::search::{Literal, MAX_RANKED_HITS, Matcher, NoteQuery};
use exo_regex::Regex;
use exo_text::plan::SearchMode;
use exo_text::rank::total_cmp;

use super::Plan;
use crate::drift::DriftEngine;
use crate::err::{self, Result};
use crate::noteline::{note_locs, obs_line_json};
use crate::out::note_loc;

/// The vaults a call searches.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct Selection {
    /// In text order: the `vaults` member of the answer.
    pub names: Vec<String>,
    /// Every vault the caller may read is among them.
    pub all: bool,
}

/// One expression of the pattern, as `exo_notes` asks about it.
enum Expression {
    Literal(Literal),
    Regex(Regex),
}

impl Matcher for Expression {
    fn is_match(&self, text: &str) -> bool {
        match self {
            Expression::Literal(literal) => literal.is_match(text),
            Expression::Regex(regex) => regex.is_match(text),
        }
    }
}

fn expressions(plan: &Plan) -> Result<Vec<Expression>> {
    let mut out = Vec::new();
    if plan.note_pattern.mode == SearchMode::Regex {
        let config = exo_search::engine_config(plan.note_pattern.case_sensitive);
        match Regex::with_config(&plan.note_pattern.query, &config) {
            Ok(regex) => out.push(Expression::Regex(regex)),
            Err(e) => {
                return Err(err::invalid(
                    "query",
                    &format!("not a valid regular expression: {e}"),
                ));
            }
        }
        return Ok(out);
    }
    match exo_notes::search::matchers(&plan.note_pattern) {
        Ok(literals) => {
            for literal in literals {
                out.push(Expression::Literal(literal));
            }
            Ok(out)
        }
        Err(e) => Err(err::notes(&e)),
    }
}

fn query_of(plan: &Plan, vault: Option<String>) -> NoteQuery {
    let author = match &plan.author {
        Some(author) => Some(AuthorFilter {
            id: author.id.clone(),
            kind: match &author.kind {
                Some(kind) => exo_write::AuthorKind::parse(kind),
                None => None,
            },
            principal: author.principal.clone(),
            agent: author.agent.clone(),
            model: author.model.clone(),
            person: author.person.clone(),
        }),
        None => None,
    };
    NoteQuery {
        pattern: plan.note_pattern.clone(),
        vault,
        path: plan.path.clone(),
        filter: LineFilter {
            kinds: plan.kinds.clone(),
            provenance: Vec::new(),
            author,
            since: plan.note_since.day(),
            until: plan.note_until.day(),
            as_of: plan.note_as_of.day(),
        },
        // 0 means every hit.
        limit: 0,
        detailed: plan.detailed,
    }
}

/// The searches a selection takes: one over everything readable, or one per vault.
fn passes(selection: &Selection) -> Vec<Option<String>> {
    if selection.all {
        return vec![None];
    }
    let mut out = Vec::with_capacity(selection.names.len());
    for name in &selection.names {
        out.push(Some(name.clone()));
    }
    out
}

/// One hit of the merged ranking.
struct Slot {
    pass: usize,
    /// Its place in the ranking of that pass.
    at: usize,
    /// The share of the best score of the selection.
    score: f64,
}

/// The notes hits of a call in the order of the answer, compact: a hit is built when a
/// page shows it.
pub(crate) struct Ranking<'g> {
    passes: Vec<exo_notes::search::Ranking<'g>>,
    order: Vec<Slot>,
    stopped: bool,
}

impl<'g> Ranking<'g> {
    pub(crate) fn len(&self) -> usize {
        self.order.len()
    }

    /// The score of hit `i`: its share of the best.
    pub(crate) fn score(&self, i: usize) -> f64 {
        match self.order.get(i) {
            Some(slot) => slot.score,
            None => 0.0,
        }
    }

    /// True when a scan stopped at its budget ([`MAX_RANKED_HITS`]): the hits rank
    /// what it met till then.
    pub(crate) fn stopped(&self) -> bool {
        self.stopped
    }

    /// Hit `i` in full.
    pub(crate) fn build(&self, gate: &'g Gate<'g>, i: usize, detailed: bool) -> Result<Hit> {
        let slot = match self.order.get(i) {
            Some(slot) => slot,
            None => return Err(err::internal("a hit of the page was not built")),
        };
        let ranking = match self.passes.get(slot.pass) {
            Some(ranking) => ranking,
            None => return Err(err::internal("a hit of the page was not built")),
        };
        let (mut hits, _) = match ranking.page(gate, detailed, slot.at, 1) {
            Ok(page) => page,
            Err(e) => return Err(err::notes(&e)),
        };
        match hits.pop() {
            Some(hit) => Ok(hit),
            None => Err(err::internal("a hit of the page was not built")),
        }
    }
}

/// Ranks the hits of the call's pattern in the selected vaults. With `any`, the
/// partial matches of a `words` query: lines that hold at least half its words.
pub(crate) fn rank<'g>(
    gate: &'g Gate<'g>,
    plan: &Plan,
    selection: &Selection,
    any: bool,
) -> Result<Ranking<'g>> {
    let expressions = expressions(plan)?;
    let mut out = Ranking {
        passes: Vec::new(),
        order: Vec::new(),
        stopped: false,
    };
    let passes = passes(selection);
    let single = passes.len() == 1;
    // (score, vault, path, line) of every hit, when several rankings are merged.
    let mut places: Vec<(f64, String, String, u32, usize, usize)> = Vec::new();
    for (pass, vault) in passes.into_iter().enumerate() {
        let query = query_of(plan, vault);
        let mut ranking =
            match exo_notes::search::rank_with(gate, &query, &expressions, any, MAX_RANKED_HITS) {
                Ok(ranking) => ranking,
                Err(e) => return Err(err::notes(&e)),
            };
        if ranking.stopped() {
            out.stopped = true;
        }
        if single {
            ranking.sort_by_share();
            for (at, hit) in ranking.hits().iter().enumerate() {
                out.order.push(Slot {
                    pass,
                    at,
                    score: hit.score,
                });
            }
        } else {
            // A ranking does not say where its hits are, so they are built to learn it.
            ranking.sort();
            let n = ranking.len();
            let (hits, _) = match ranking.page(gate, false, 0, n) {
                Ok(page) => page,
                Err(e) => return Err(err::notes(&e)),
            };
            if hits.len() != n {
                return Err(err::internal("a ranked note could not be read"));
            }
            for (at, hit) in hits.iter().enumerate() {
                places.push((
                    hit.score,
                    hit.loc.vault().to_string(),
                    hit.loc.note().to_string(),
                    hit.loc.first_line(),
                    pass,
                    at,
                ));
            }
        }
        out.passes.push(ranking);
    }
    if !single {
        let mut best = 0.0_f64;
        for place in &places {
            if place.0.is_finite() && place.0 > best {
                best = place.0;
            }
        }
        for place in places.iter_mut() {
            place.0 = exo_search::score_share(place.0, best);
        }
        places.sort_by(|a, b| match total_cmp(b.0, a.0) {
            Ordering::Equal => {
                (a.1.as_str(), a.2.as_str(), a.3).cmp(&(b.1.as_str(), b.2.as_str(), b.3))
            }
            other => other,
        });
        for (score, _, _, _, pass, at) in places {
            out.order.push(Slot { pass, at, score });
        }
    }
    Ok(out)
}

/// The hits of the same search, counted per group: `"path"` (keyed `vault:path`),
/// `"kind"` or `"author"`.
pub(crate) fn groups<'g>(
    gate: &'g Gate<'g>,
    plan: &Plan,
    selection: &Selection,
    by: &str,
) -> Result<Vec<(String, u64)>> {
    let expressions = expressions(plan)?;
    let mut out = Vec::new();
    for vault in passes(selection) {
        let query = query_of(plan, vault);
        match exo_notes::search::search_groups_with(gate, &query, &expressions, by) {
            Ok(groups) => {
                for group in groups {
                    out.push((group.key, group.count));
                }
            }
            Err(e) => return Err(err::notes(&e)),
        }
    }
    Ok(out)
}

// ---------------------------------------------------------------------------
// The answer
// ---------------------------------------------------------------------------

/// One hit as the answer holds it, with `score` its place in the merged list.
pub(crate) fn hit_json(hit: &Hit, score: f64, engine: &mut DriftEngine<'_>) -> Value {
    let mut out = ObjectBuilder::new()
        .field("loc", note_loc(&hit.loc))
        .field("scope", "notes")
        .field("score", score);
    if let Some(by) = &hit.by {
        out = out.field(
            "by",
            ObjectBuilder::new()
                .field("actor", by.actor.as_str())
                .field("kind", by.kind.as_str())
                .build(),
        );
    }
    if let Some(text) = &hit.text {
        out = out.field("text", crate::out::strings(text));
    }
    if let Some(line) = &hit.line {
        out = out.field("line", obs_line_json(line, engine));
    }
    if let Some(matched) = hit.matched {
        out = out.field("matched", matched);
    }
    if !hit.superseded_by.is_empty() {
        out = out.field("superseded_by", note_locs(&hit.superseded_by));
    }
    out.build()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn everything_readable_is_one_search_and_a_part_is_one_per_vault() {
        let all = Selection {
            names: vec!["a/x".to_string(), "b/y".to_string()],
            all: true,
        };
        assert_eq!(passes(&all), vec![None]);
        let part = Selection {
            names: vec!["a/x".to_string(), "b/y".to_string()],
            all: false,
        };
        assert_eq!(
            passes(&part),
            vec![Some("a/x".to_string()), Some("b/y".to_string())]
        );
        let none = Selection {
            names: Vec::new(),
            all: false,
        };
        assert!(passes(&none).is_empty());
    }
}
