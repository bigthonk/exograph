//! `note_append`: the one way the server writes to a vault (`append_impl` of
//! `src/vault/append.rs`). This is the thin edge around [`crate::core::plan`]: who may
//! write and where, the lock, the files read, and the files written in the
//! reference's order (the vault, the author record, the log line, the read lines of
//! other vaults, the note).

use std::time::Duration;

use exo_access::{Caller, RandomSource, VaultId, default_write_vault, format_rfc3339, reach};
use exo_vault::NoteDate;

use crate::authors::{ensure_record, no_caller, session_author, settle_id};
use crate::core::{Stamp, log_line, plan};
use crate::error::{Error, Result};
use crate::fsio::{
    FsTitles, LOCK_WAIT, VaultInit, WriteLock, create_private_dir_all, create_vault, locate,
    read_note, same_dir_as_sources, write_atomically,
};
use crate::logline::{LoggedReadSet, ReadLine, left_out};
use crate::store::Root;
use crate::types::{AppendRequest, AppendResult, ReadSet, Writer};
use crate::validate::{check_note_path, check_request};
use crate::writelog::{MAX_ORDER, append_line, append_read_line, last_order};

/// The time and the date a write is stamped with. A server reads them once per call
/// and puts them in the [`Writer`]; a test fixes them.
pub trait Clock {
    /// Unix seconds.
    fn now_unix(&self) -> i64;
    /// The date a line is stamped with.
    fn today(&self) -> NoteDate;
}

/// A clock that stands still.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct FixedClock {
    pub now: i64,
    pub today: NoteDate,
}

impl Clock for FixedClock {
    fn now_unix(&self) -> i64 {
        self.now
    }

    fn today(&self) -> NoteDate {
        self.today
    }
}

/// The system's clock, with the date taken in UTC. (The reference stamps with the
/// server's local date; a time zone database is not something this crate reads, so a
/// server that wants the local date passes its own [`Clock`].)
#[derive(Clone, Copy, Debug, Default)]
pub struct UtcClock;

impl Clock for UtcClock {
    fn now_unix(&self) -> i64 {
        match std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH) {
            Ok(since) => i64::try_from(since.as_secs()).unwrap_or(i64::MAX),
            Err(_) => 0,
        }
    }

    fn today(&self) -> NoteDate {
        NoteDate::from_unix(self.now_unix())
    }
}

/// The vault a write goes to (contract 7.3): the one `vault` names, else the chain's
/// own private vault. `invalid_argument` on field `vault` for text that is no vault
/// id; `refused` when there is no caller to take a default from.
pub fn target_vault(caller: Option<&Caller>, vault: Option<&str>) -> Result<VaultId> {
    match vault {
        Some(text) => Ok(VaultId::parse(text)?),
        None => match caller {
            Some(caller) => Ok(default_write_vault(&caller.chain)),
            None => Err(no_caller()),
        },
    }
}

/// `Ok` when `caller` may write to `vault`; else `refused`, with the reason. The check
/// a write makes before it looks at anything else.
pub fn may_write(root: &Root<'_>, caller: Option<&Caller>, vault: &VaultId) -> Result<()> {
    let caller = match caller {
        Some(caller) => caller,
        None => return Err(no_caller()),
    };
    let reach = reach(&root.config.org, &caller.chain)?;
    if !reach.can_write(vault) {
        return Err(Error::refused(format!(
            "{} may not write to vault {vault}",
            caller.chain
        )));
    }
    Ok(())
}

/// Appends observations and relations to a note of a vault, or creates the note
/// (contract 4.5 and 5): the lines are validated, stamped with the author and the
/// date, logged, and then written; the note is replaced whole through a temporary
/// file, so a reader sees the old note or the new.
///
/// `git` makes a vault that does not exist yet a git working tree; `random` names
/// temporary files and salts an author id that is taken. Nothing else the write
/// depends on is read from the machine: the time and the date are in `writer`.
///
/// A hosted server commits the vault after a write that returned `Ok`; that is the
/// caller's step, as in the reference, and [`crate::fsio::temp_name_excludes`] gives
/// the pathspecs that keep temporary files out of the commit.
pub fn append<G: VaultInit, R: RandomSource>(
    root: &Root<'_>,
    writer: &Writer<'_>,
    request: &AppendRequest,
    read_set: &ReadSet,
    detailed: bool,
    git: &mut G,
    random: &mut R,
) -> Result<AppendResult> {
    append_within(
        root, writer, request, read_set, detailed, git, random, LOCK_WAIT,
    )
}

/// [`append`], waiting at most `lock_wait` for the root's write lock.
#[allow(clippy::too_many_arguments)]
pub fn append_within<G: VaultInit, R: RandomSource>(
    root: &Root<'_>,
    writer: &Writer<'_>,
    request: &AppendRequest,
    read_set: &ReadSet,
    detailed: bool,
    git: &mut G,
    random: &mut R,
    lock_wait: Duration,
) -> Result<AppendResult> {
    append_observed(
        root, writer, request, read_set, detailed, git, random, lock_wait, None,
    )
}

/// Optional service bookkeeping under the same root lock as the note. A prepared
/// write can still fail or be interrupted. Only the note rename commits it.
/// Neither callback can turn a successful append into a retryable error.
pub trait Observer {
    fn prepare(
        &mut self,
        root: &Root<'_>,
        request: &AppendRequest,
        plan: &crate::core::Plan,
        write: &str,
        order: u64,
    );
    fn committed(&mut self, root: &Root<'_>);
}

/// [`append_within`] with an observer of the serialized commit boundary.
#[allow(clippy::too_many_arguments)]
pub fn append_observed<G: VaultInit, R: RandomSource>(
    root: &Root<'_>,
    writer: &Writer<'_>,
    request: &AppendRequest,
    read_set: &ReadSet,
    detailed: bool,
    git: &mut G,
    random: &mut R,
    lock_wait: Duration,
    mut observer: Option<&mut dyn Observer>,
) -> Result<AppendResult> {
    // 1. Who may write, and where (contract 7.3). A vault outside the caller's write
    // reach is `refused` whether or not it exists, so the answer says nothing about
    // which vaults there are.
    let vault_id = target_vault(writer.caller, request.vault.as_deref())?;
    may_write(root, writer.caller, &vault_id)?;
    // A directory of the vault spelled otherwise on disk is another name's.
    root.checked_vault_dir(&vault_id)?;
    let narrowed = match root.for_vault(&vault_id) {
        Some(narrowed) => narrowed,
        None => {
            // The check above passed, so the directory changed between the two looks.
            return Err(Error::refused(format!(
                "the directory of vault {vault_id} changed on disk during the write, so nothing was written"
            )));
        }
    };
    let root = &narrowed;
    check_note_path(&request.note)?;

    // 2. The rules of the schema that need no file.
    let checked = check_request(request)?;
    let author = session_author(
        root.config,
        writer.caller,
        request.model.as_deref(),
        writer.client,
    )?;

    // From here on one writer at a time.
    let _lock = WriteLock::acquire_within(root, lock_wait)?;
    // A server that stopped waiting for its calls makes no write it might not finish
    // before it exits; one under way when it closes is waited for.
    let _turn = match root.writes().enter() {
        Some(turn) => turn,
        None => {
            return Err(Error::internal(
                "the server is closing, so the write was not made; nothing was written".to_string(),
            ));
        }
    };
    let (author, salt) = settle_id(root, author, random)?;
    let path = locate(root, &request.note)?;
    let existing = read_note(&path, &request.note)?;

    // 3 and 4. Every line, the checksum guard, and the note as it will be.
    let repo_ids = root.config.repo_id_refs();
    let mut titles = FsTitles::new(root.vault_dir());
    let planned = plan(
        request,
        &checked,
        existing.as_deref(),
        &author,
        writer.today,
        &repo_ids,
        &mut titles,
    )?;

    // 5. The vault, the first time anything is written to it; then the author record,
    // the first time this author writes to it.
    create_vault(root, git, random)?;
    ensure_record(root, &author, salt.as_deref(), writer.today, random)?;

    // 6. The log line first, then the note.
    let write_id = format!("{}.{}", writer.session, writer.seq);
    let time = format_rfc3339(writer.now);
    // The next number of the vault's write order: one more than the highest in its
    // log. Only the holder of the lock takes one, and it is in the log before the lock
    // is let go.
    let last = last_order(root)?;
    if last >= MAX_ORDER {
        return Err(Error::internal(
            "the write order of the vault is at its largest number".to_string(),
        ));
    }
    let order = last + 1;
    let written_vault = vault_id.to_string();
    let credential = match writer.caller {
        Some(caller) => caller.credential.as_deref(),
        None => None,
    };
    let stamp = Stamp {
        write_id: &write_id,
        order,
        time: &time,
        session: writer.session,
        credential,
        vault: &written_vault,
    };
    if let Some(observer) = &mut observer {
        observer.prepare(root, request, &planned, &write_id, order);
    }
    append_line(
        root,
        writer.session_started,
        &log_line(
            &planned,
            &stamp,
            &request.note,
            &author.id,
            LoggedReadSet::for_vault(root.config, &written_vault, read_set),
        ),
    )?;
    // The notes that log leaves out, each in the log of its own vault, which is open
    // to exactly those who may know it (contract 5.2, 7.5). After the entry, so that a
    // failure here leaves an abandoned write whose number is spent.
    for (of, notes) in left_out(root.config, &written_vault, read_set) {
        let other = match root.for_vault(&of) {
            Some(other) => other,
            None => continue,
        };
        if !other.vault_dir().is_dir() {
            continue;
        }
        append_read_line(
            &other,
            writer.session,
            writer.session_started,
            &ReadLine {
                v: 1,
                write: &write_id,
                time: &time,
                vault: &written_vault,
                notes,
            },
        )?;
    }
    if let Some(dir) = path.parent() {
        if let Err(e) = create_private_dir_all(dir) {
            return Err(Error::io(format!("create {}", dir.display()), e));
        }
        // The text checks know the folds and look-alikes of `sources` they list; the
        // file system may fold others. A first directory that turns out to be
        // `sources` on disk is refused, and the log line just written is an abandoned
        // write (contract 5.2).
        let vault = root.vault_dir();
        if let Some((first, _)) = request.note.split_once('/') {
            if same_dir_as_sources(&vault, first) {
                return Err(Error::refused(format!(
                    "note {:?}: notes under sources/ are immutable, and {first:?} is sources/ on this file system",
                    request.note
                )));
            }
        }
    }
    write_atomically(&path, &planned.content, writer.session, random)?;

    if let Some(observer) = observer {
        observer.committed(root);
    }

    Ok(AppendResult {
        vault: written_vault,
        note: request.note.clone(),
        checksum: planned.after,
        write_id,
        author,
        written: planned.written,
        text: if detailed { Some(planned.lines) } else { None },
        served: if detailed {
            Some(read_set.clone())
        } else {
            None
        },
    })
}
