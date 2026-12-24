//! The JSON of an observation line, shared by `read` (detailed lines) and `search`
//! (note hits), so that the two serve one line the same way: the reference's
//! `ObsLine` and `Author` (`src/mcp/types.rs`), each anchor with its drift
//! (`crate::drift`), `none` included.

use exo_json::{Map, ObjectBuilder, Value};
use exo_notes::gate::NoteLoc;
use exo_notes::out::{AuthorOut, ObsLine};

use crate::drift::{DriftEngine, drift_json};
use crate::out;

pub fn author_json(author: &AuthorOut) -> Value {
    let mut owners = Map::new();
    for (agent, owner) in &author.owners {
        owners.insert(agent.clone(), Value::from(owner.as_str()));
    }
    let mut out = ObjectBuilder::new()
        .field("id", author.id.as_str())
        .field("kind", author.kind.as_str())
        .field("actor", author.actor.as_str())
        .field("chain", out::strings(&author.chain))
        .field("owners", Value::Object(owners))
        .field("identity_trust", author.identity_trust.as_str());
    if let Some(model) = &author.model {
        out = out.field("model", model.as_str());
    }
    if let Some(trust) = &author.model_trust {
        out = out.field("model_trust", trust.as_str());
    }
    if let Some(harness) = &author.harness {
        out = out.field("harness", harness.as_str());
    }
    if let Some(trust) = &author.harness_trust {
        out = out.field("harness_trust", trust.as_str());
    }
    out.field("origin", author.origin.as_str()).build()
}

pub fn note_locs(locs: &[NoteLoc]) -> Value {
    let mut list = Vec::with_capacity(locs.len());
    for loc in locs {
        list.push(out::note_loc(loc));
    }
    Value::Array(list)
}

/// One observation line in full. `anchors` gives every anchor of the line with its
/// drift, `none` included.
pub fn obs_line_json(line: &ObsLine, engine: &mut DriftEngine<'_>) -> Value {
    let mut out = ObjectBuilder::new()
        .field("loc", out::note_loc(&line.loc))
        .field("category", line.category.as_str())
        .field(
            "provenance",
            match &line.provenance {
                Some(p) => Value::from(p.as_str()),
                None => Value::Null,
            },
        )
        .field("author", author_json(&line.author));
    if let Some(written) = &line.written {
        out = out.field("written", written.as_str());
    }
    if let Some(date) = &line.date {
        out = out.field("date", date.as_str());
    }
    if let Some(valid) = &line.valid {
        let mut v = ObjectBuilder::new().field("from", valid.from.as_str());
        if let Some(to) = &valid.to {
            v = v.field("to", to.as_str());
        }
        out = out.field("valid", v.build());
    }
    let mut sources = Vec::with_capacity(line.sources.len());
    for source in &line.sources {
        let mut s = ObjectBuilder::new().field("target", source.target.as_str());
        if let Some(at) = &source.at {
            s = s.field("at", at.as_str());
        }
        sources.push(s.field("resolved", source.resolved).build());
    }
    out = out.field("sources", Value::Array(sources));
    if let Some(unsourced) = &line.unsourced {
        out = out.field("unsourced", unsourced.as_str());
    }
    let mut pointers = Vec::with_capacity(line.pointers.len());
    for pointer in &line.pointers {
        pointers.push(
            ObjectBuilder::new()
                .field("type", pointer.type_.as_str())
                .field("target", pointer.target.as_str())
                .field("line_id", pointer.line_id.as_str())
                .field("resolved", pointer.resolved)
                .build(),
        );
    }
    out = out.field("pointers", Value::Array(pointers));
    let mut anchors = Vec::with_capacity(line.anchors.len());
    for anchor in &line.anchors {
        let drift = engine.of(anchor);
        anchors.push(drift_json(anchor, &drift));
    }
    out = out.field("anchors", Value::Array(anchors));
    if let Some(write_id) = &line.write_id {
        out = out.field("write_id", write_id.as_str());
    }
    if !line.superseded_by.is_empty() {
        out = out.field("superseded_by", note_locs(&line.superseded_by));
    }
    out.build()
}
