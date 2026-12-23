# `status` says why a repository fails

- Date: 2026-12-23
- Decided by: issue #555 ("A repository that cannot be fetched shows as 'not checked yet',
  and status never says why"), filed by the integration checker; the choices below were
  made by the pull request that builds it and are open to review there
- Status: in effect from that merge; contract row 106

## Why

A repository that cannot be cloned, fetched or asked (a private one without credentials, a
mistyped address, a folder that was moved) was counted as behind, and that was all.
`status` gave `lag_seconds: null` for one that never answered, which the contract defines
as "before the first remote check", and a growing lag for one that had been indexed, as if
it were only late. The web UI's Status page said "not checked yet" however often the check
had failed. The reason was written to the server's standard error, which someone whose
assistant starts the server does not see, and the guide sends people to `status`.

The indexer already kept the reason: the time the first failure of a run of failures was
seen and the latest message, in the repository's record of its remote. `status` used the
time and dropped the message (`docs/ASSUMPTIONS.md`, "A repository that fails is recorded,
shown as behind, and tried less often", which says that the reason needs a field and a
decision note).

## Decision

1. **`RepoStatus` gains `sync_error`, an object with `message` and `since`.** It is on
   every entry of the repository, the entries of refs that are configured and not indexed
   included, because the failure is the repository's and each entry is read on its own.
   It is left out when the repository has no failure on record, as `server.config_error`
   is left out when the config is in force.
2. **At either verbosity.** A repository that fails is behind, so `concise` lists it, and
   the reason is what the reader of that list needs.
3. **`lag_seconds` keeps its values and its meaning.** An indexed ref of a failing
   repository has a lag of at least the time since the failure, as before. A ref that was
   never indexed has `null`, as before. The member is the repository's and says nothing
   of one ref: `null` beside it is still a ref whose freshness is not known, and `null`
   without it can be a ref of a remote that answered (one the remote does not have, or
   one indexed from a mirror nobody asked). The Status page reads the pair the same
   way: "sync failing" when the repository has a failure on record, and "not checked
   yet" for a ref with no lag and no failure.
4. **`message` is the record's line, cut for a reader.** At most 500 characters, as
   `server.config_error`; `<root>` where it named the root's directory, as a tool's error
   says; a space for a control character. The directory is taken out twice. The writers
   of the record (`record_sync`, `poll`) put `<root>` for it before they write, in the
   whole message and then in whatever the record already held, because the record
   outlives a move of the root; what they return and log is the message as it was.
   `status` takes out the texts the root is known by when it answers, for a record that
   something else wrote. What is left is a record that a build before this one wrote
   with a name of the root in it that no text of the root matches when `status` answers.
   Examples are the place of a root that was moved before a sync or a failed poll
   rewrote the record, a name the root was reached by then and is not reached by now (a
   link), and the first line of a directory name that held a line break. Nobody knows
   such a text for the root's, so `status` shows it until a later failure replaces the
   message or the failure ends.
   The directory is taken out by the helper every tool's error goes through
   (`without_root`: each text the root is known by in turn, the longest first). How
   that helper reads a message in which two names of one root overlap is the same here
   as there, and is not changed by this decision. Nothing else is done to the line, and
   nothing needs to be: the writers keep secrets out of it already, because
   `exograph sync` prints it and the server logs it. The program cargo builds gives a fixed reason for a
   failed git command and none of git's or a credential helper's own output; the built-in
   transport writes a URL without its user and password. A message of the built-in
   transport can quote what a remote answered (an HTTP status line, a protocol error).
   That is text from the remote, as every line of code is that `read` serves from it.
5. **`since` is when the first failure of the run was seen**, in RFC 3339 as `indexed_at`
   and `checked_at` are; the message is the latest. A change of the repository's URL does
   not end the run (`2026-12-23-running-servers-follow-repos.md`, 7).
6. **It goes when the failure does:** after a sync that fetched and ended without an
   error, a remote that answered a check, or a sync that indexed the mirror of a URL the
   build cannot fetch from. A sync that fetched and then failed to index is a failure,
   and keeps the time the run began. With no
   server running nothing tries again, and `status` goes on giving the last failure with
   its time, which is still what is known.
7. **Over HTTP too.** `config_error` never appears there, because a hosted server refuses
   requests while its config is bad. A failing repository does not stop a hosted server,
   and a repository carries no access rule: every caller is served its code, so every
   caller may know why that code is stale. `RepoStatus` of `docs/contract/api-v1.json`
   has the member, and the Status page shows it: "sync failing" in the warning colour in
   place of the lag, and under the repository's name the reason and since when. The words
   carry it, not the colour alone.
8. **The name is `sync_error`**, the name the original's catalog has for the same record
   (`sync_error:<repository>`), and not `error`, which in an answer is a tool's failure.
9. **The rewrite and its native twin have it; the original does not.** The original is
   frozen (`2026-12-23-freeze-the-original.md`). The compatibility fixtures record what
   it answers, and every `status` answer that lists the fixture's repository without a
   mirror is marked with the difference `exo_tools/13`.

10. **The cap of an answer applies as to any other** (contract 3.2). A message is up to
    500 characters, so up to 2000 bytes an entry, and the member is on every entry: a few
    hundred failing refs with long messages fill the 256 KiB an answer holds, where the
    same list without the member did not. The `repos` list then loses entries from its
    end and the answer says `cut`; the entries that stay keep the member whole, the
    totals still count every repository, and `repo` narrows the list. The member is not
    given once per repository instead, because each entry is read on its own (1), and
    the messages of real failures are a line of a hundred bytes or so.

The tool file `docs/contract/tools-v2.json`, which describes arguments, does not change.

## Where to change it

`remote::sync_error` and `remote::shown_message` in
`rattle/rust/crates/exo_tools/src/remote.rs` make the member, `remote::forget_place`
keeps the root's place out of the record, and `status.rs` beside it puts the member on
the entries; the native twin is `rattle/rt/crates/exo_tools/src/tools/status/remote.rt`,
`tools/status.rt` and, for the record, `indexing/remote.rt`. The page is
`ui/src/status/StatusPage.tsx`.
