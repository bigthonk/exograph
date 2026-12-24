//! What a write had been served before it wrote (its read-set), and the anchors notes
//! hold: two listings the reference serves only folded into `links` and `status`.

use crate::error::{Error, Result};
use crate::gate::{Gate, NoteLoc};
use crate::glob::PathGlob;
use crate::lines::anchor_at;
use crate::out::AnchorAt;
use crate::rows::ReadKind;

/// The read-set of one write, in the order the log gives it.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ReadSet {
    pub write_id: String,
    /// The author id the log entry names.
    pub author_id: String,
    pub session: String,
    /// Unix seconds.
    pub time: i64,
    /// The lines of the note the write wrote that are still there.
    pub lines: Vec<NoteLoc>,
    /// `code://` anchors served.
    pub code: Vec<String>,
    /// Commits served, as anchors.
    pub commits: Vec<String>,
    /// Notes served, each with the checksum it was served with. A note of a vault the
    /// caller cannot read is left out, and nothing says that one was.
    pub notes: Vec<NoteLoc>,
    /// Tool names with how often each was called.
    pub tools: Vec<(String, String)>,
}

/// The read-set of the write `write_id` of a vault. A vault the caller cannot read
/// holds no write: `not_found`, in the same words as for a write that does not exist.
pub fn read_set(gate: &Gate<'_>, vault: &str, write_id: &str) -> Result<ReadSet> {
    let missing = || Error::NotFound(format!("vault {vault} has no write with id {write_id}"));
    let v = match gate.vault(vault) {
        Some(v) => v,
        None => return Err(missing()),
    };
    let write = match v.write(write_id) {
        Some(write) => write,
        None => return Err(missing()),
    };
    let row = write.row();
    let mut out = ReadSet {
        write_id: write.id().to_string(),
        author_id: gate.str(row.author_id).to_string(),
        session: gate.str(row.session).to_string(),
        time: row.time,
        lines: Vec::new(),
        code: Vec::new(),
        commits: Vec::new(),
        notes: Vec::new(),
        tools: Vec::new(),
    };
    if let Some(note) = v.note_at(gate.str(row.note_path)) {
        for obs in note.obs() {
            match note.write(obs) {
                Some(w) => {
                    if w.id() == write.id() {
                        out.lines
                            .push(note.line_loc(obs.line, Some(gate.str(obs.line_id))));
                    }
                }
                None => continue,
            }
        }
    }
    for read in write.reads() {
        match ReadKind::from_code(read.kind) {
            Some(ReadKind::Code) => out.code.push(gate.str(read.target).to_string()),
            Some(ReadKind::Commit) => out.commits.push(gate.str(read.target).to_string()),
            Some(ReadKind::Note) => {
                if let Some(loc) = gate.served(read) {
                    out.notes.push(loc);
                }
            }
            Some(ReadKind::Tool) => out.tools.push((
                gate.str(read.target).to_string(),
                match gate.opt(read.pin) {
                    Some(pin) => pin.to_string(),
                    None => String::new(),
                },
            )),
            None => {}
        }
    }
    Ok(out)
}

/// Every `code://` anchor of the notes of `vault` (every vault the caller may read
/// when `None`) whose path matches `path`, with the line it is on, in (vault, path,
/// line, position) order. Whether an anchor drifted is for whoever has the repository.
pub fn anchors(
    gate: &Gate<'_>,
    vault: Option<&str>,
    path: Option<&str>,
) -> Vec<(NoteLoc, AnchorAt)> {
    let glob = match path {
        Some(p) => Some(PathGlob::new(p)),
        None => None,
    };
    let vaults = match vault {
        Some(name) => match gate.vault(name) {
            Some(v) => vec![v],
            None => Vec::new(),
        },
        None => gate.vaults(),
    };
    let mut out = Vec::new();
    for v in vaults {
        for note in v.notes() {
            if let Some(glob) = &glob {
                if !glob.matches(note.path()) {
                    continue;
                }
            }
            for link in note.links() {
                let loc = match note.obs_at(link.line) {
                    Some(obs) => note.line_loc(link.line, Some(gate.str(obs.line_id))),
                    None => note.line_loc(link.line, None),
                };
                out.push((loc, anchor_at(gate, link)));
            }
        }
    }
    out
}
