//! `note_append`: the only write. Appends validated observation and relation lines to a
//! derived note.
//!
//! The write itself is [`crate::vault::append`]: validation of every line, the lock, the
//! author record, the log line and the note. This file is what stands between a tool
//! call and that function: who is writing, what the session was served before, the
//! number of the write, and what happens to the index afterwards.
//!
//! # What `run` returns
//!
//! [`AppendResult`]: `note`, `checksum` (after the write), `write_id`, `author`
//! ([`Author`]) and `written` ([`WrittenLine`]: line number and line id of each new
//! line). Only at `detailed`: `text` (the lines exactly as written) and `served`
//! ([`ReadSet`], as logged).
//!
//! `written` and `text` are in the order of the call: the observations as given, then
//! the relations as given. That is the order `invalid_line` counts in and the order of
//! `lines` in the write log, so entry `i` of the answer is line `i` of the call
//! wherever the note's sections put it. The response has no `resolved`, no page and no
//! cursor: the tool takes no `When` argument and returns no list that can be cut.
//!
//! # Where each part of a write comes from
//!
//! | Part | Source |
//! |---|---|
//! | chain and owners | `ctx.caller`, fixed when the process started, and the owners `exograph.toml` gives its agents (contract 7.5). No argument names them: the schema refuses unknown keys, so `agent`, `author`, `session` or `harness` in a call is `invalid_argument` |
//! | harness | `ctx.client`, the MCP client's own name and version, unless `[agents.<name>]` pins one |
//! | model | `[agents.<name>]` when pinned (`configured`), else the `model` argument (`client-reported`), else absent (contract 5.1) |
//! | read-set | `ctx.read_set`, as it stands when the call arrives: everything [`crate::mcp::call_tool`] recorded from its own answers to this session. The call being run is counted only after it returns, so a write's log line does not count itself |
//! | write id | `<session>.<n>`, `n` being `ctx.writes + 1` |
//! | stamp date, log time | the server's clock ([`today_local`], [`now_unix`]) |
//!
//! A write's own answer adds nothing to the read-set but its count under
//! `tools.note_append`: the note it names was written, not served.
//!
//! # The index after a write
//!
//! - **This process holds the indexer lease.** One vault pass runs before the call
//!   returns ([`crate::vault::append_and_index`]), so the next `search`, `read` or
//!   `links` of this session sees the new lines, their write id and their evidence
//!   edges. A pass that fails does not fail the call: the lines are in the vault, and
//!   the server's indexer, which is woken after every successful write, tries again.
//! - **This process is a reader.** Only the lease holder writes the catalog, so nothing
//!   is indexed here. The lines are in the file at once: a `read` of the note returns
//!   them with the note's new checksum, and that checksum is the `expected_checksum`
//!   of the next append. `search`, `links` and the counts of `status` show them after
//!   the lease holder's next look at the vault, which its server does every few
//!   seconds. A reader that later takes the lease over indexes its own writes from
//!   then on.
//!
//! # The number of a write
//!
//! `ctx.writes` goes up by one for every write that landed. It also goes up when a call
//! failed after its log line was written (the note could not be put in place): that
//! entry is an abandoned write (contract 5.2), its number is spent, and the next write
//! must not carry the same id, because the index keeps only the first entry of an id.
//!
//! # Already checked before `run`
//!
//! By the schema: `note` ends in `.md`; `expected_checksum` is `sha256:` and 64 hex
//! digits; `title` and `type` are non-empty strings; `observations` and `relations` hold
//! at most 50 items each; an observation has `category` (lowercase, `[a-z][a-z0-9_-]*`),
//! `text` (1 to 2000 characters) and `provenance` (`stated`, `inferred` or `hunch`), and
//! may have `sources` (each with a non-empty `title` and an `at` of the form `m12`,
//! `YYYY-MM-DD` or `p.41`), `unsourced`, `date`, `effective_from` and `effective_to`
//! (`YYYY`, `YYYY-MM` or `YYYY-MM-DD` by shape); a relation has `type`
//! (`[a-z][a-z0-9_]*`) and a non-empty `target`; `model` has the form `provider/model`;
//! no unknown key anywhere.
//!
//! By the rules ([`crate::mcp::rules`]):
//! - at least one observation or relation is given;
//! - `title` and `type` are not given together with `expected_checksum`;
//! - an observation with `effective_to` has `effective_from`.
//!
//! # Errors of `vault::append`, passed on
//!
//! - `refused`: the session has no caller, its chain reaches nothing, or it may not
//!   write to the vault written (checked before anything else); the target is under `sources/`, under a directory whose
//!   name starts with a dot, has a name that starts with `-`, or is outside the vault
//!   (a vault directory that is a symbolic link counts as outside).
//! - `invalid_argument` on `title`: given for a note that exists, or missing for one
//!   that does not when the call has no `expected_checksum` either. On `type`: given
//!   for a note that exists.
//! - `invalid_line` with `index` and `reason`: text with a line break or a token the
//!   server writes itself, a line without evidence, a source that is not under
//!   `sources/`, a date that is no date.
//! - `stale_checksum` with the current checksum: `expected_checksum` does not match the
//!   file, or is missing for a note that exists.
//!
//! One answer is changed on the way out (`for_the_caller`): `expected_checksum` for a
//! note that does not exist is `not_found`, where `vault::append` asks for a title.

use crate::error::{Error, Result};
use crate::mcp::Ctx;
use crate::mcp::support::Call;
use crate::mcp::types::AppendResult;
#[expect(unused_imports, reason = "used only in the module comment's doc links")]
use crate::mcp::types::{Author, ReadSet, WrittenLine};
use crate::store::Root;
use crate::util::{NoteDate, now_unix, today_local};
use crate::vault::{self, AppendRequest};

pub(crate) fn run(ctx: &mut Ctx, call: &Call<'_>) -> Result<AppendResult> {
    run_at(ctx, call, now_unix(), today_local())
}

/// [`run`] with the clock passed in: `now` is the time of the log entry, `today` the
/// date of the stamp.
pub(crate) fn run_at(
    ctx: &mut Ctx,
    call: &Call<'_>,
    now: i64,
    today: NoteDate,
) -> Result<AppendResult> {
    // The schema has already accepted every key and value, so this cannot fail; if the
    // two ever disagree the caller is told, and nothing is written.
    let request: AppendRequest = serde_json::from_value(call.without(&["verbosity"]))
        .map_err(|e| Error::invalid("arguments", e.to_string()))?;
    let seq = ctx.writes + 1;
    let outcome = vault::append_and_index(
        &ctx.root,
        ctx.lease(),
        &ctx.writer(now, today),
        &request,
        &ctx.read_set,
        call.detailed(),
    );
    match outcome {
        Ok(result) => {
            ctx.writes = seq;
            Ok(result)
        }
        Err(error) => {
            // Every error with a contract code is raised before anything is written.
            // Any other may have come after the log line.
            if !error.is_contract_code() && !number_is_free(&ctx.root, &ctx.session, seq) {
                ctx.writes = seq;
            }
            Err(for_the_caller(error, &request))
        }
    }
}

/// The one error of `vault::append` that would send a caller in a circle.
///
/// A call with `expected_checksum` and no `title` says "this note exists". When it does
/// not, `vault::append` answers `invalid_argument` on `title` ("give a title to create
/// it"), and a caller who then adds one is told by the rules layer that `title` does
/// not go with `expected_checksum`. What is wrong is that there is no such note, and
/// contract 3.3 has a code for that.
fn for_the_caller(error: Error, request: &AppendRequest) -> Error {
    match error {
        Error::InvalidArgument { ref field, .. }
            if field == "title"
                && request.title.is_none()
                && request.expected_checksum.is_some() =>
        {
            Error::not_found(format!(
                "note {:?} does not exist; to create it, leave out expected_checksum and give a title",
                request.note
            ))
        }
        other => other,
    }
}

/// True when it is certain that the write log holds no entry `<session>.<seq>`, so the
/// number can be given to the next write.
///
/// A session's log is one file, in the directory of the month the session started in;
/// every month is looked at, so this does not repeat the rule that picks the month.
/// When the log cannot be read the answer is false: a skipped number is harmless, a
/// repeated id is not.
fn number_is_free(root: &Root, session: &str, seq: u32) -> bool {
    // A session may write to several vaults, each with a log of its own; the number
    // is the session's, so it must be free in all of them.
    root.vaults_on_disk().0.iter().all(|(id, _)| {
        root.for_vault(id)
            .is_some_and(|vault| number_is_free_in(&vault, session, seq))
    })
}

fn number_is_free_in(root: &Root, session: &str, seq: u32) -> bool {
    let months = match std::fs::read_dir(root.writes_dir()) {
        Ok(months) => months,
        Err(e) => return e.kind() == std::io::ErrorKind::NotFound,
    };
    let id = format!("{session}.{seq}");
    for month in months {
        let Ok(month) = month else {
            return false;
        };
        let text = match std::fs::read(month.path().join(format!("{session}.jsonl"))) {
            Ok(bytes) => bytes,
            // No file of this session in that month, or an entry that is not a
            // directory at all.
            Err(e)
                if matches!(
                    e.kind(),
                    std::io::ErrorKind::NotFound | std::io::ErrorKind::NotADirectory
                ) =>
            {
                continue;
            }
            Err(_) => return false,
        };
        let logged = String::from_utf8_lossy(&text).lines().any(|line| {
            serde_json::from_str::<serde_json::Value>(line)
                .is_ok_and(|entry| entry.get("id").and_then(|v| v.as_str()) == Some(id.as_str()))
        });
        if logged {
            return false;
        }
    }
    true
}

#[cfg(test)]
mod tests;
