//! What a write is asked and what it answers: the request (`src/vault/mod.rs`), the
//! author, the read-set and the result (`src/mcp/types.rs`). The same names and fields
//! as the reference, without serde.

use std::collections::BTreeMap;

use exo_access::{Caller, IdentityTrust};
use exo_vault::{NoteDate, Provenance};

/// Who wrote something. `Unknown` means no signal; it is never read as `Human`.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum AuthorKind {
    Human,
    Ai,
    Mixed,
    Unknown,
}

impl AuthorKind {
    pub fn as_str(&self) -> &'static str {
        match self {
            AuthorKind::Human => "human",
            AuthorKind::Ai => "ai",
            AuthorKind::Mixed => "mixed",
            AuthorKind::Unknown => "unknown",
        }
    }

    pub fn parse(s: &str) -> Option<AuthorKind> {
        match s {
            "human" => Some(AuthorKind::Human),
            "ai" => Some(AuthorKind::Ai),
            "mixed" => Some(AuthorKind::Mixed),
            "unknown" => Some(AuthorKind::Unknown),
            _ => None,
        }
    }
}

/// How the server knows a model or a harness.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum Trust {
    Configured,
    ClientReported,
}

impl Trust {
    pub fn as_str(&self) -> &'static str {
        match self {
            Trust::Configured => "configured",
            Trust::ClientReported => "client-reported",
        }
    }

    pub fn parse(s: &str) -> Option<Trust> {
        match s {
            "configured" => Some(Trust::Configured),
            "client-reported" => Some(Trust::ClientReported),
            _ => None,
        }
    }
}

/// `Record`: a file under `.exograph/authors/`. `Implicit`: a legacy name.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum AuthorOrigin {
    Record,
    Implicit,
}

impl AuthorOrigin {
    pub fn as_str(&self) -> &'static str {
        match self {
            AuthorOrigin::Record => "record",
            AuthorOrigin::Implicit => "implicit",
        }
    }
}

/// An author (contract 7.6): who wrote, for whom, and who answers for each agent.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct Author {
    /// 8 hex digits.
    pub id: String,
    pub kind: AuthorKind,
    /// The identity that wrote, as `person:<name>` or `agent:<name>`: the last of `chain`.
    pub actor: String,
    /// From the identity the work was for to the actor.
    pub chain: Vec<String>,
    /// The owner of each agent in the chain at the time of writing, by agent.
    pub owners: BTreeMap<String, String>,
    pub identity_trust: IdentityTrust,
    pub model: Option<String>,
    pub model_trust: Option<Trust>,
    pub harness: Option<String>,
    pub harness_trust: Option<Trust>,
    pub origin: AuthorOrigin,
}

/// The part of `identity` after its first `:`, or all of it.
fn name_of(identity: &str) -> &str {
    match identity.split_once(':') {
        Some((_, name)) => name,
        None => identity,
    }
}

impl Author {
    /// The actor's name without its kind: the name on a line's stamp.
    pub fn actor_name(&self) -> &str {
        name_of(&self.actor)
    }

    /// The chain's first name, the one the work was for.
    pub fn for_whom_name(&self) -> &str {
        match self.chain.first() {
            Some(first) => name_of(first),
            None => name_of(&self.actor),
        }
    }
}

/// A note the server served to a session.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct NoteRead {
    /// The vault of the note (contract 7.5). Empty in a version 1 log entry.
    pub vault: String,
    pub path: String,
    pub checksum: String,
}

/// What the server served to a session before a write (contract 5.2).
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct ReadSet {
    /// `code://` anchors at the granularity served.
    pub code: Vec<String>,
    /// Whole-commit anchors.
    pub commits: Vec<String>,
    pub notes: Vec<NoteRead>,
    /// Calls per tool. A sorted map, so the log line is stable.
    pub tools: BTreeMap<String, u64>,
}

/// One source citation of a new observation.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct NewSource {
    /// Title or path of a note under `sources/`.
    pub title: String,
    /// `m12`, a date, or `p.41`.
    pub at: Option<String>,
}

/// One observation of a `note_append` call (tools-v2.json).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct NewObservation {
    pub category: String,
    pub text: String,
    pub provenance: Provenance,
    pub sources: Vec<NewSource>,
    pub unsourced: Option<String>,
    pub date: Option<String>,
    pub effective_from: Option<String>,
    pub effective_to: Option<String>,
}

/// One relation of a `note_append` call.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct NewRelation {
    pub type_: String,
    pub target: String,
}

/// The arguments of `note_append`, without `verbosity`.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct AppendRequest {
    /// The vault to write to (contract 7.3); without it, the chain's own private vault.
    pub vault: Option<String>,
    /// Path relative to the vault, ending in `.md`.
    pub note: String,
    pub expected_checksum: Option<String>,
    pub title: Option<String>,
    pub type_: Option<String>,
    pub observations: Vec<NewObservation>,
    pub relations: Vec<NewRelation>,
    /// The caller's own model as `provider/model`.
    pub model: Option<String>,
}

/// Who is writing, and when. Everything a write depends on besides the request and the
/// files, passed in so that a test can fix all of it. `now` and `today` are the clock:
/// [`crate::Clock`] reads them for a server.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Writer<'a> {
    /// Who is calling. `None`, or a chain that may not write to the vault written,
    /// means every write is `refused`. `caller.credential` goes into the write log.
    pub caller: Option<&'a Caller>,
    /// Twelve hex digits chosen when the server started.
    pub session: &'a str,
    /// Unix time the session started; its month names the write-log directory.
    pub session_started: i64,
    /// This write's number within the session, from 1: the `n` of the write id.
    pub seq: u32,
    /// The MCP client's reported name and version, if any.
    pub client: Option<&'a str>,
    /// The time of the write, for the log.
    pub now: i64,
    /// The server's local date, for the stamp.
    pub today: NoteDate,
}

/// Where one written line landed.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct WrittenLine {
    /// Line number in the note after the write, 1-based.
    pub line: u32,
    pub line_id: String,
}

/// The answer of a write.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct AppendResult {
    /// The vault written (contract 7.3).
    pub vault: String,
    pub note: String,
    /// The note's checksum after the write.
    pub checksum: String,
    pub write_id: String,
    pub author: Author,
    pub written: Vec<WrittenLine>,
    /// The lines exactly as written; only when asked for (`detailed`).
    pub text: Option<Vec<String>>,
    /// The read-set, as given; only when asked for (`detailed`).
    pub served: Option<ReadSet>,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn words_round_trip() {
        for kind in [
            AuthorKind::Human,
            AuthorKind::Ai,
            AuthorKind::Mixed,
            AuthorKind::Unknown,
        ] {
            assert_eq!(AuthorKind::parse(kind.as_str()), Some(kind));
        }
        for trust in [Trust::Configured, Trust::ClientReported] {
            assert_eq!(Trust::parse(trust.as_str()), Some(trust));
        }
        assert_eq!(AuthorKind::parse("robot"), None);
        assert_eq!(Trust::parse("client_reported"), None);
        assert_eq!(AuthorOrigin::Record.as_str(), "record");
        assert_eq!(AuthorOrigin::Implicit.as_str(), "implicit");
    }

    #[test]
    fn names_of_an_author() {
        let author = Author {
            id: "00000000".into(),
            kind: AuthorKind::Ai,
            actor: "agent:review-bot".into(),
            chain: vec!["person:alice".into(), "agent:review-bot".into()],
            owners: BTreeMap::new(),
            identity_trust: IdentityTrust::Local,
            model: None,
            model_trust: None,
            harness: None,
            harness_trust: None,
            origin: AuthorOrigin::Record,
        };
        assert_eq!(author.actor_name(), "review-bot");
        assert_eq!(author.for_whom_name(), "alice");
        let odd = Author {
            actor: "nobody".into(),
            chain: Vec::new(),
            ..author
        };
        assert_eq!(
            (odd.actor_name(), odd.for_whom_name()),
            ("nobody", "nobody")
        );
    }
}
