# `exograph repo add`, `remove` and `list`

- Date: 2026-12-23
- Decided by: the owner, in issue #329 ("Adding a repository to a running root takes a
  config edit and a restart of every server"); the choices below were made by the pull
  request that builds it and are open to review there
- Status: in effect from that merge; contract row 105

## Why

With running servers following `exograph.toml`
(`2026-12-23-running-servers-follow-repos.md`), adding a repository was still an edit by
hand, in which the URL, the refs and the id had to be right.

## Decision

1. **`exograph repo add`, `remove` and `list` are commands, not MCP tools.** What is
   indexed is served to every caller of the root, so adding is the owner's act. An
   assistant with a shell can run the command under the permissions its client gives it;
   one without a shell can not, and `docs/contract/tools-v2.json` stays as it is.
2. **A local path stands for its origin when that is a remote that answers now.** The id is
   then the same on every machine, and what is indexed is what others can see. Without an
   origin, with one on the same machine, or with one that does not answer (no credentials,
   say), the local repository itself is tracked. The command says which, and why.
   `file://<path>` always means the local repository. A checkout's own
   `url.<base>.insteadOf` is followed. The user's is not written out: git applies it for
   the indexer too, so the URL is kept as written, also when it leads to a directory of
   this machine. Only one that would be taken for a path without the rule (`acme/pay.git`)
   is written as git resolves it.
3. **Default refs:** `HEAD`, and the branch a checkout is on when its origin has it and it
   is not the default branch.
4. **No secrets.** A URL with a password, or an http(s) one with a query, is refused. The
   user name of an http(s) URL, which can be a token, is left out, and so are both of an
   http(s) origin: git's credential helper supplies them. What `repo` prints of an entry
   written by hand is without them too, its id included when it was derived from a URL with
   a query; `remove` takes the id as it is printed, and removes nothing when two entries
   are printed alike.
5. **A path inside the root is refused.** Reach (contract 7.3) covers notes only, so a
   vault served as code would show its notes to every caller.
6. **The file stays the owner's.** An entry is appended as text, or its lines are cut out;
   comments and layout stay, but for the comments inside a table that is removed. The
   result must parse to the old config with exactly that change, else the file is left
   alone and the command says to edit it by hand. The new file is renamed into place, under
   the root's write lock. It keeps the mode, the owner and the group of the old one, but
   not access control lists.
7. **A remote that does not answer now is added all the same,** with a warning: it can be
   away. `status` says so until it answers. A local path or `file://` URL must exist, and
   such a URL with `%` and two hex digits is refused: git would decode it, and look in
   another directory than the one that was checked.
8. **`exograph sync` beside a running server still refuses, and says what to do.** The
   server syncs by itself: a change of the file within seconds, or after the sync it is in,
   and the remotes at every poll. Having the command ask the server and wait for its report
   was drafted and left out: it needs requests and answers between processes, with every
   way either side can end in between, and saves only a wait. So a script that must know
   when a repository is indexed asks `status`.

## Where to change it

`src/store/edit.rs` changes the file. `tests/repo_command.rs` runs the scenario of the issue
with real processes.
