# Checklist: before the first session, and at it

Four parts: the hosted server, consent, the limits the team is told, and recovery.

Boxes are ticked at two moments, each with a name and a date.

- A box with no mark is ticked **before anyone is given a credential**. Where it needs a
  write or a client, the host does it on a *scratch root*: a second root on the same
  machine and build, with invented names and the host's own credential, deleted before
  kick-off. Nothing is written to the team's root before the team is there.
- A box marked **K** needs the member and is ticked **at kick-off**, for each member as
  they are given their credential, and again for anyone who joins later. The member who
  is kept back for card M4 of the protocol gets theirs then, a few minutes after the
  others.

A box that cannot be ticked stops the pilot, or for a **K** box keeps that member out
until it can be. It is not skipped.

The last column says whether the [rehearsal](rehearsal/README.md) carried the step out.
"Yes" means a script did it on one machine with invented people. It does not mean it will
work on the team's machine: do each step there.

In the commands, `ROOT` is the root's folder on the host, and `4750` stands for the port.
`ROOT`, `BACKUP` and `DEST` are absolute paths. They are written for Linux.

## 1. Hosted readiness

Hosted mode is a preview, and this pilot would be its first use by a team. The server's
rules are in [contract 7.4 and 7.7](../../CONTRACT.md#74-credentials-and-transports).

### The build and the machine

| | Check | How | Rehearsed |
|---|---|---|---|
| ☐ | One build, named | `exograph --version` and `sha256sum "$(command -v exograph)"`, both written in the series sheet | The hash, yes |
| ☐ | The machine belongs to the team or its employer, and the employer allows the pilot on it | Ask, in writing | No |
| ☐ | The server has a user account of its own. Only the host can log in as it or become root | `id`, and the list of people with `sudo` | No |
| ☐ | The root is closed to other accounts | `umask 077; mkdir "$ROOT"`, then `stat -c %a "$ROOT"` says `700` | The modes of `credentials/`, yes |
| ☐ | The clock is right, and the host knows the machine's time zone | `date; date -u`. The date on a line is the server's local date; the write log, expiry and the weekly counts are in UTC | No |
| ☐ | There is room | `df -h "$ROOT"`. A vault grows by its notes and its git history | No |
| ☐ | The server comes back after a restart of the machine, and is stopped with SIGTERM | The service manager's unit. `kill -9` is for emergencies: see part 4 | SIGTERM and a kill, yes. A service manager, no |

### The config

```toml
# $ROOT/exograph.toml
schema       = 2
organisation = "<organisation>"

[people.<name>]                  # one table for each member who joined, and nobody else
teams = ["<team>"]

[agents.<name>-<client>]         # one for each client a member connects
owner = "person:<name>"

[hosted]
commit_seconds = 30
```

| | Check | How | Rehearsed |
|---|---|---|---|
| ☐ | Every person in the config signed a consent form, and nobody else is named | Compare with the forms | No |
| ☐ | Each client of each member is an agent of its own, owned by that person | The config. A line then says which client wrote it, and for whom | A personal agent, yes |
| ☐ | A team agent, if there is one, is owned by `team:<team>` and its members know that any of them can act through it | The config, and contract 7.1 | Yes |
| ☐ | Only repositories that every member may read are indexed, or none | `[[repo]]` tables. **Code, commits and diffs are served to every caller of a root**; the access rules cover notes only | No: the rehearsal's root has no repository |

### Credentials

```sh
exograph credential issue --root "$ROOT" --as agent:<name>-<client> --for person:<name> --expires 70d
exograph credential list  --root "$ROOT"
```

| | Check | How | Rehearsed |
|---|---|---|---|
| ☐ | The channel by which each token reaches its member is agreed: one only that member reads, never a chat, an issue or a note | Agree it with the team's administrator | No |
| K | One credential for each client of the member, issued on the host | The command above. It prints the token once; the root keeps only its SHA-256 | Yes |
| K | The token reached the member alone, over the agreed channel | The member says so | No |
| K | The credential expires after the pilot | `--expires 70d`; `credential list` shows `expires` | The flag, by hand |
| K | The member has been told not to share a token, and why | A line written with a colleague's token carries the colleague's name, and nothing on disk shows it | Yes |
| ☐ | `credentials/` is mode 700 and its files 600 | `stat -c '%a %n' "$ROOT/credentials" "$ROOT"/credentials/*`, on the scratch root and again after kick-off | Yes |

### The server and the network

```sh
exograph serve --root "$ROOT" --http 127.0.0.1:4750      # without --ui: the web UI is no part of the pilot
```

| | Check | How | Rehearsed |
|---|---|---|---|
| ☐ | The server listens on a loopback address | Its first line on standard error names the address | Yes |
| ☐ | Members reach it without the token crossing a network in the clear. Either each member forwards the port over SSH (`ssh -N -L 4750:127.0.0.1:4750 <host>`), or a proxy **on the server's own machine** terminates TLS, forwards to the loopback address, and the server is started with `--allowed-host <name>` | The server speaks no TLS. A proxy on another machine would send the token in the clear between the two: not in this pilot, so `--allow-remote` is never needed | No |
| ☐ | A proxy, if there is one, does not log the `Authorization` header | Its config, and one request read back from its log | No |
| ☐ | No token: refused | `curl -s -o /dev/null -w '%{http_code}\n' -X POST http://127.0.0.1:4750/mcp` prints `401` | Yes |
| ☐ | Another `Host`: refused | The same with `-H "Authorization: Bearer $TOKEN" -H 'Host: memory.example'` prints `403` | Yes |
| ☐ | Each kind and version of client the team uses has made one write and one read through a hosted server | The host, on the scratch root, with a credential of their own | No |
| ☐ | Vaults are committed | On the scratch root: soon after a first write, `git -C "$ROOT/vaults/<vault>" log -1` shows `exograph: 1 write` with an `Exograph-Write:` line, and `status` has no `vault.failed_commits`. The server commits every `commit_seconds`. (The contract gives the subject as `exograph: <n> writes`; both builds write `1 write` for one) | Yes: within 30 s at `commit_seconds = 1`. The interval itself was not timed |
| K | The member's client connects, and `status` names their own chain with `identity_trust: credential` | The member asks their assistant for Exograph's status, and reads the chain out | The answer, yes. A real client, no |

## 2. Consent

The template is [`CONSENT.md`](CONSENT.md). The owner fills in its blanks and has it
checked against the law where the team works.

| | Check |
|---|---|
| ☐ | The owner has approved every item of "The owner decides first" in [`README.md`](README.md) |
| ☐ | The employer agrees in writing to the pilot, to what may go in the memory, and to the host machine |
| ☐ | Each member got the form at least two working days before kick-off, from the supervisor and not from their lead, and returned it to the supervisor alone |
| ☐ | At least three members joined. Who declined is known to the supervisor only |
| ☐ | Each member has been told, in words and on the form, the five things people most often assume wrongly: the host can read private vaults; the host can read what an assistant searched for; what is shared with the team stays after you leave; nothing can be erased; your assistant sends what it reads to the company that runs it |
| ☐ | Each member knows how to leave, and that leaving needs no reason (part 4, "A member leaves") |
| ☐ | Recording, if any, was agreed by everyone in the session, on their own forms |
| ☐ | The sheets, the list that links names to codes, and any recordings each have a place, a list of people who can open it, and a date of deletion. The list of codes is held by the supervisor and the host, and nobody else |
| ☐ | No personal information about anyone, member or not, is to be written to the memory, and the team has been told so |

## 3. Limits the team is told

Every box here is a **K** box. Say these at kick-off, before the tokens are handed out.
They are how Exograph works today, not faults of the pilot.

| | The limit | Where it is written, or how it was seen |
|---|---|---|
| K | Hosted mode is a preview. This team is the first to use it | `README.md` of the repository |
| K | The host, and anyone who is root on the machine, can read every vault, private ones included. The access rules bind the server's answers, not the files | Contract 7.2 |
| K | A vault is the only boundary. There is no read-only member and no note that only some of the team can see: what only some may read goes in a narrower vault | Contract 7.3 |
| K | A write with no vault named goes to your own vault. Sharing is naming a wider one, on purpose: the team's, or the organisation's (`org`), which everyone in the config reads. In this pilot the config names only members and their assistants, so the same people read both; an assistant set up to act on its own, for nobody, reads `org` and not the team's vault unless it is in the team | Contract 7.3; rehearsed for the team's |
| K | What an agent writes on its own, with nobody it acts for, goes to that agent's vault. Its owner reads that: for a team's agent, every member of the team | Contract 7.3 |
| K | Nothing is erased. A line can be replaced by a newer one, and both stay readable, in the files and in git | Contract 7.7; [`forgetting-a-memory.md`](../../proposals/forgetting-a-memory.md) |
| K | What you share stays when you leave, under your name. Your private vault can be handed to you and removed from the host; copies in backups last until those are deleted | Rehearsed |
| K | Code of an indexed repository is shown to every caller | [`GUIDE.md`](../../GUIDE.md#teams-and-access-by-hand) |
| K | Editing a note's file by hand is not supported. A line typed in has no author, and is given to whoever created the note | `GUIDE.md`; rehearsed |
| K | Looking something up writes nothing to a vault: only writes are logged there, with the notes the session had been served before. The server does keep its recent tool calls in a file under `index/`: who called which tool, and the words of a search cut to 200 characters, never a note's text. It holds 5,000 at most and drops those older than a day each time it records a new one, so on a server that is stopped or idle the last ones stay until it is used again or the host deletes the file. The host can read it. The pilot does not use it, and the host deletes `index/` whenever it is set aside and when the pilot ends | Contract 5.2 and 7.8 row 100; that a search's words are there, rehearsed. The pruning, no |
| K | A session with no request for five minutes ends, and the client opens a new one. One credential, with those exchanged from it, may hold 32 sessions, and the server 128, fewer on a machine with few file descriptors; past that a new session is answered `429` or `503` | Contract 7.4 |
| K | After ten wrong tokens for one credential within a minute from one address, or a hundred from one address for any credentials, every wrong token from there is answered `429` until the minute is over. A right token still gets in. Behind a proxy every member has the proxy's address | Contract 7.4 |
| K | Adding or removing a person or an agent takes effect at the next request, without a restart. A change to `[hosted]` needs one | Contract 7.4; rehearsed for a person |
| K | Vaults are not pushed anywhere by the server. The backup is the host's copy | Contract 7.7 |
| K | Your assistant decides when to call Exograph. A right answer may come from its own memory instead | [First-use rehearsal](../first-use/REHEARSAL.md) |

## 4. Recovery

Each row is a way the pilot can go wrong, what the host does, and what is lost. The first
block is done once before kick-off, on the scratch root on the team's machine, and again
on the team's root as the week-4 drill.

### The record of removals

A backup is older than the root. Restoring one brings back whatever left the root since
it was made: the config table of a member who left, and their private vault. So the host
keeps a short record **outside the root, outside every backup, and off the server's
machine**, so that it outlives all three. It has a line for each removal: the time in
UTC, the `[people]` and `[agents]` tables taken out of the config, and the vaults taken
off the host. **The line is written first, and the removal done after**: a machine that
fails in between leaves a line that is done again, and never a removal that nobody
wrote down. A removal that is undone, as for someone removed by mistake, has its line
struck out the same day.

After any restore, and before a server is started on it, **every line of the record is
done again**, whatever the age of the backup. Nobody has to work out which removals are
newer: one that the backup already reflects changes nothing.

### A restore that worked, before anyone relies on it

1. Stop the server with SIGTERM and wait for it to exit. It commits what is pending.
2. Copy `exograph.toml`, `vaults/` and `mirrors/` to a **new** folder outside the root,
   whole: working trees, each vault's `.git` and `.exograph`, hidden and untracked files.
   Leave out `credentials/`, `index/` and `.lock`. Beside the backup, not in it, write a
   manifest: the SHA-256 of every file. It is what a restore is checked against when
   the root is gone.

   ```sh
   ( set -eu; umask 077; mkdir "$BACKUP"
     cp -a "$ROOT/exograph.toml" "$ROOT/vaults" "$BACKUP/"
     [ ! -d "$ROOT/mirrors" ] || cp -a "$ROOT/mirrors" "$BACKUP/"
     cd "$BACKUP" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > "$BACKUP.sha256" )
   ```

3. Restore into a **new** folder, on another machine if there is one, and check it.
   `mkdir` fails if the folder exists: never restore over anything. **A good restore
   prints nothing**, and no server is started on one that printed a line. The first
   check prints a file that is missing, changed or more than the manifest lists. The
   second prints whatever is at the top beside the config, `vaults` and `mirrors`:
   `credentials`, `index` or `.lock` there means the backup took in what it must leave
   out, manifest and all. The third prints what is neither a file nor a folder, such as
   a link, which the manifest cannot vouch for: nothing in a root is one.

   ```sh
   ( set -eu; umask 077; mkdir "$DEST"
     cp -a "$BACKUP/." "$DEST/"
     cd "$DEST"
     find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | diff - "$BACKUP.sha256"
     find . -maxdepth 1 ! -name . ! -name exograph.toml ! -name vaults ! -name mirrors
     find . ! -type f ! -type d )
   ```

4. Do every removal of the record again: take those tables out of
   `$DEST/exograph.toml` and delete those vaults under `$DEST/vaults`. Then index:
   `exograph sync --root "$DEST" --no-fetch`.
5. Compare with the root, while there is one. The vaults are the same files, which this
   shows without printing any of them, and for a note the host may read the same call
   on both roots gives the same answer, authors and write ids included. The call is
   made as a person the config names and who is there: a member who agreed to it, in
   the drill, or an invented name on the scratch root. A host who is the team's
   administrator and no member has no identity to call as. Both calls have to succeed
   and print the note's lines: two refusals that match show nothing.

   ```sh
   diff -rq "$ROOT/vaults" "$DEST/vaults"      # prints nothing
   exograph call --root "$ROOT" --as person:<member> read '{"vault":"team/<team>","note":"<note>","verbosity":"detailed"}'
   exograph call --root "$DEST" --as person:<member> read '{"vault":"team/<team>","note":"<note>","verbosity":"detailed"}'
   ```

6. Start a server on the restored root, on another port. An old token is refused there
   with `401`: the backup holds no credentials. Issue one new credential and read a note
   with it.
7. Write down the date, how long it took, and how old the backup was. That is the *last
   verified recovery*. A backup that was made and never restored is not one. Delete the
   restored copy, its `index/` included.

**When the root is gone** the steps above are not the procedure: there is nothing to
stop, to copy or to compare with, and the restored folder is not a copy to delete
afterwards. It is the root from then on.

1. Restore the newest backup into a new folder, as in step 3, with its manifest check,
   which must print nothing.
2. Do every removal of the record again and index, as in step 4.
3. Start the server on the restored root. Issue every credential again and give each
   member their new token: the old ones are dead.
4. Two members each find a line of their own and one of the team's, and say who wrote
   the team's. That, with the manifest check, stands in for the comparison of step 5.
5. Write down the date, how long it took from the loss, how old the backup was, and
   what was written since the backup and is lost. Tell the team. Keep the root.

| | Check | Rehearsed |
|---|---|---|
| ☐ | Steps 1 to 7 were done on the team's machine, and the date is written down | Yes, on one machine, after the original was deleted. The script compared every file with its mode, each vault's `.git` included, against what the root held before, and timed itself from the loss to a member's read on the restored server: about a second for a dozen notes, which says nothing of a team's root. The manifest commands, by hand |
| ☐ | The backup holds no token and no `credentials/` | Yes |
| ☐ | The backup is kept like the most private vault: it holds every member's private notes | No |
| ☐ | Backups are made on a schedule the team was told, and deleted on the date in the consent form | No |
| ☐ | The backup copies the folders. It is not a `git clone` or a push of each vault | Yes: a clone lost the last write |
| ☐ | The newest backup that was restored and checked, with its manifest, is also kept off the server's machine, as private there as on it. A backup that sits only beside the root is lost with it | No |
| ☐ | The record of removals exists, outside the root and the backups and off the machine, and the host knows that a line is written before its removal is done, and that step 4 comes before any server is started on a restore | A vault removed after the backup, yes: the restore had it again until the removal was repeated, and repeating it on a newer backup changed nothing. A config table, no. Keeping the record off the machine, no |

### When something goes wrong

| What happened | What the host does | What is lost | Rehearsed |
|---|---|---|---|
| The server was killed, or the machine lost power | Start it again. It commits what the kill left uncommitted, at its first tick | Nothing that was answered as written. The lines are in the files; only their commit was pending | Yes |
| The machine is gone | "When the root is gone", above: restore the newest backup, check it against its manifest, **do every removal of the record again**, then issue every credential again and give members their new tokens | Every write since that backup. Every token | Yes, without the manifest |
| A token leaked, or may have | `exograph credential revoke --root "$ROOT" <id>`, then issue a new one. Lines written with the old one keep their author. Each write-log entry names the reference of its credential (`ref` in `credential list`), so the host can count what was written with it, and the member says which of those were theirs | Nothing | The revoking, yes |
| **A member leaves**, or withdraws | **First write the line in the record of removals**: their tables and their vaults. Then remove their `[people.<name>]` table and their agents, **and** revoke every credential of theirs (`credential list` shows the chains). Both: see below. Run the count and give the supervisor that member's rows ([`MEASURES.md`](MEASURES.md#when-a-member-leaves)). Then, with the server stopped, give them a copy of `vaults/person/<name>` and of the vault of any agent only they owned if they want one, and **remove those vaults from the host whether they want a copy or not** | Their access, at their next request. Nothing they shared | Yes |
| Someone was removed by mistake | Put their table back and issue new credentials. Their vault was never touched | Nothing | Yes, as the name returning |
| A wrong line was shared | Its author, or anyone in the team, writes a line that replaces it by its line id. Both stay | The wrong line cannot be removed | The replacing, yes |
| A note was edited by hand | Leave the file as it is, tell the team, and write the correction through the server. The weekly census counts such lines | The typed line has no author | Yes |
| `status` shows `vault.failed_commits` | Read the server's standard error for git's message; check disk space and the vault's `.git`. The server tries again at each tick | Nothing while the files are intact | No |
| Answers look stale or wrong after a crash | Stop the server, move `index/` away, `exograph sync --root "$ROOT" --no-fetch`, start it. The index is rebuilt from the vaults. Delete the old `index/` the same day: it holds the record of recent calls | Nothing of the vaults: the index is derived. The record of recent calls goes with it | The rebuild, yes |
| A personal agent whose owner left is refused | An agent with no team is suspended until the config gives it an owner; one with a team passes to that team (contract 7.1). Give it an owner, or remove it | Nothing; a suspended agent's vault is sealed meanwhile | The refusal, yes |

**Removing a person is not enough.** `credential list` goes on showing the credentials of
someone who left as `live`. They are refused because the chain reaches nothing; if the
same name is ever put back in the config, for the same person or a new one, an unrevoked
token works again, and reads that name's private vault. Revoke at departure, and do not
give a departed member's name to anyone else.

**Stop the pilot and tell the owner** when a member read something outside their reach,
a write that was answered as written is missing, a restore cannot give the same answers,
a restore was served before its removals were done again, a token is found in a vault, a
log or a backup, or a line carries an author the server was not given. One case is
enough.

## Signed off

| Part | By | Date |
|---|---|---|
| 1. Hosted readiness, the boxes with no mark | | |
| 2. Consent | | |
| 4. Recovery: last verified recovery, and how long it took | | |
| The owner's approval to start | | |
| 1 and 3, the **K** boxes, for every member at kick-off | | |
