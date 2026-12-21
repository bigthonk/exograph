//! Reading a span of a note: the reference's `read_impl` (`src/vault/query.rs`).

use exo_vault::Layer;
use exo_vault::text::split_lines;

use crate::error::{Error, Result};
use crate::gate::Gate;
use crate::lines::{anchor_at, obs_line, superseders};
use crate::names::named;
use crate::out::{ReadResult, Superseded};
use crate::rows::layer_of;

/// Reads a note, or `span` (`[first, last]`, 1-based, inclusive) of it, cut to
/// `max_lines` lines. `name` is a vault path or a title, looked for in `vault` when
/// given, else in every vault the caller may read. At `detailed`, a derived note also
/// gives every observation line of the span in full.
pub fn read(
    gate: &Gate<'_>,
    vault: Option<&str>,
    name: &str,
    span: Option<[u32; 2]>,
    max_lines: u32,
    detailed: bool,
) -> Result<ReadResult> {
    let note = named(gate, vault, name)?;
    let path = note.path();
    let bytes = match note.bytes() {
        Some(bytes) => bytes,
        None => return Err(Error::NotFound(format!("note {path:?} cannot be read"))),
    };
    let text = String::from_utf8_lossy(bytes);
    let total = split_lines(&text).len() as u32;
    let (first, wanted_last) = match span {
        Some([first, last]) => {
            if first == 0 || first > last {
                return Err(Error::invalid(
                    "lines",
                    "lines is [first, last], 1-based, with first no later than last".to_string(),
                ));
            }
            if first > total {
                return Err(Error::invalid(
                    "lines",
                    format!("note {path:?} has {total} lines; line {first} is past its end"),
                ));
            }
            (first, if last < total { last } else { total })
        }
        None => (1, total),
    };
    let max_lines = if max_lines == 0 { 1 } else { max_lines };
    let cap = first.saturating_add(max_lines - 1);
    let last = if wanted_last < cap { wanted_last } else { cap };
    let truncated = last < wanted_last;

    // The text of the span, byte for byte as the file has it.
    let mut offsets: Vec<usize> = vec![0];
    for (i, b) in text.as_bytes().iter().enumerate() {
        if *b == b'\n' {
            offsets.push(i + 1);
        }
    }
    let start = match offsets.get(first as usize - 1) {
        Some(at) => *at,
        None => text.len(),
    };
    let end = match offsets.get(last as usize) {
        Some(at) => *at,
        None => text.len(),
    };
    let start = if start < end { start } else { end };
    let span_text = if total == 0 {
        String::new()
    } else {
        match text.get(start..end) {
            Some(t) => t.to_string(),
            None => String::new(),
        }
    };

    let in_span = |line: u32| total > 0 && line >= first && line <= last;
    let derived = layer_of(note.row().layer) == Some(Layer::Derived);
    let mut superseded = Vec::new();
    let mut lines = None;
    let mut anchors = None;
    if derived {
        let sup = superseders(gate, &note);
        for obs in note.obs() {
            if !in_span(obs.line) {
                continue;
            }
            if let Some(by) = sup.get(gate.str(obs.line_id)) {
                superseded.push(Superseded {
                    line: obs.line,
                    by: by.clone(),
                });
            }
        }
        if detailed {
            let mut list = Vec::new();
            for obs in note.obs() {
                if in_span(obs.line) {
                    list.push(obs_line(gate, &note, obs, &sup)?);
                }
            }
            lines = Some(list);
        }
        let mut list = Vec::new();
        for link in note.links() {
            if in_span(link.line) {
                list.push(anchor_at(gate, link));
            }
        }
        anchors = Some(list);
    }
    Ok(ReadResult {
        loc: note.loc_with(if total > 0 { Some([first, last]) } else { None }, None),
        text: span_text,
        truncated,
        next: if truncated {
            Some([last + 1, wanted_last])
        } else {
            None
        },
        anchors,
        superseded,
        lines,
    })
}
