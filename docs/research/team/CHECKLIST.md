# Checklist: before the first session

Four parts: the hosted server, consent, the limits the team is told, and recovery. Every
box is ticked, with a name and a date, before anyone is given a credential. A box that
cannot be ticked stops the pilot; it is not skipped.

The last column says whether the [rehearsal](rehearsal/README.md) carried the step out.
"Yes" means a script did it on one machine with invented people. It does not mean it will
work on the team's machine: do each step there.

In the commands, `ROOT` is the root's folder on the host, and `4750` stands for the port.
They are written for Linux.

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
| ☐ | The clock is right, in UTC | `date -u`. Dates on lines, expiry and the weekly counts depend on it | No |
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
| ☐ | One credential for each client of each member, issued on the host | The command above. It prints the token once; the root keeps only its SHA-256 | Yes |
| ☐ | Each token reaches its member alone, over a channel only they read, and is never pasted into a chat, an issue or a note | Agree the channel first | No |
| ☐ | Every credential expires after the pilot | `--expires 70d`; `credential list` shows `expires` | The flag, by hand |
| ☐ | Nobody shares a token, and each member has been told why | A line written with a colleague's token carries the colleague's name, and nothing on disk shows it | Yes |
| ☐ | `credentials/` is mode 700 and its files 600 | `stat -c '%a %n' "$ROOT/credentials" "$ROOT"/credentials/*` | Yes |

### The server and the network

```sh
exograph serve --root "$ROOT" --http 127.0.0.1:4750
```

| | Check | How | Rehearsed |
|---|---|---|---|
| ☐ | The server listens on a loopback address | Its first line on standard error names the address | Yes |
| ☐ | Members reach it without the token crossing a network in the clear. Either each member forwards the port over SSH (`ssh -N -L 4750:127.0.0.1:4750 <host>`), or a proxy in front terminates TLS and the server is started with `--allowed-host <name>` | The server speaks no TLS. `--allow-remote` is needed only when the proxy is on another machine | No |
| ☐ | A proxy, if there is one, does not log the `Authorization` header | Its config, and one request read back from its log | No |
| ☐ | No token: refused | `curl -s -o /dev/null -w '%{http_code}\n' -X POST http://127.0.0.1:4750/mcp` prints `401` | Yes |
| ☐ | Another `Host`: refused | The same with `-H "Authorization: Bearer $TOKEN" -H 'Host: memory.example'` prints `403` | Yes |
| ☐ | Each member's client connects, and `status` names their own chain with `identity_trust: credential` | Each member asks their assistant for Exograph's status, and reads the chain out | The answer, yes. A real client, no |
| ☐ | Each client and version in use has made one write and one read through the server before kick-off | The host tries each kind of client the team uses | No |
| ☐ | Vaults are committed | Within `commit_seconds` of a first write, `git -C "$ROOT/vaults/team/<team>" log -1` shows `exograph: 1 write` with an `Exograph-Write:` line. `status` has no `vault.failed_commits` | Yes |

## 2. Consent

The template is [`CONSENT.md`](CONSENT.md). The owner fills in its blanks and has it
checked against the law where the team works.

| | Check |
|---|---|
| ☐ | The owner has approved every item of "The owner decides first" in [`README.md`](README.md) |
| ☐ | The employer agrees in writing to the pilot, to what may go in the memory, and to the host machine |
| ☐ | Each member got the form at least two working days before kick-off, from the supervisor and not from their lead, and returned it to the supervisor alone |
| ☐ | At least three members joined. Who declined is known to the supervisor only |
| ☐ | Each member has been told, in words and on the form, the four things people most often assume wrongly: the host can read private vaults; what is shared with the team stays after you leave; nothing can be erased; your assistant sends what it reads to the company that runs it |
| ☐ | Each member knows how to leave, and that leaving needs no reason (part 4, "A member leaves") |
| ☐ | Recording, if any, was agreed by everyone in the session, on their own forms |
| ☐ | The sheets, the list that links names to codes, and any recordings each have a place, a list of people who can open it, and a date of deletion |
| ☐ | No personal information about anyone, member or not, is to be written to the memory, and the team has been told so |

## 3. Limits the team is told

Say these at kick-off, before anyone relies on the memory. They are how Exograph works
today, not faults of the pilot.

| | The limit | Where it is written, or how it was seen |
|---|---|---|
| ☐ | Hosted mode is a preview. This team is the first to use it | `README.md` of the repository |
| ☐ | The host, and anyone who is root on the machine, can read every vault, private ones included. The access rules bind the server's answers, not the files | Contract 7.2 |
| ☐ | A vault is the only boundary. There is no read-only member and no note that only some of the team can see: what only some may read goes in a narrower vault | Contract 7.3 |
| ☐ | A write with no vault named goes to your own vault. Sharing is naming the team's vault, on purpose | Contract 7.3; rehearsed |
| ☐ | Nothing is erased. A line can be replaced by a newer one, and both stay readable, in the files and in git | Contract 7.7; [`forgetting-a-memory.md`](../../proposals/forgetting-a-memory.md) |
| ☐ | What you share stays when you leave, under your name. Your private vault can be handed to you and removed from the host; copies in backups last until those are deleted | Rehearsed |
| ☐ | Code of an indexed repository is shown to every caller | [`GUIDE.md`](../../GUIDE.md#teams-and-access-by-hand) |
| ☐ | Editing a note's file by hand is not supported. A line typed in has no author, and is given to whoever created the note | `GUIDE.md`; rehearsed |
| ☐ | Looking something up leaves no record. Only writes are logged, with what the session had been shown before | Contract 5.2 |
| ☐ | A session with no request for five minutes ends, and the client has to open a new one. One credential, with those exchanged from it, may hold 32 sessions, and the server 128 | Contract 7.4 |
| ☐ | After ten wrong tokens for one credential within a minute from one address, every wrong token from that address is answered `429` until the minute is over. A right token still gets in | Contract 7.4 |
| ☐ | Adding or removing a person or an agent takes effect at the next request, without a restart. A change to `[hosted]` needs one | Contract 7.4; rehearsed for a person |
| ☐ | Vaults are not pushed anywhere by the server. The backup is the host's copy | Contract 7.7 |
| ☐ | Your assistant decides when to call Exograph. A right answer may come from its own memory instead | [First-use rehearsal](../first-use/REHEARSAL.md) |

## 4. Recovery

Each row is a way the pilot can go wrong, what the host does, and what is lost. The first
block is done once before kick-off, on the team's machine, and again as the week-4 drill.

### A restore that worked, before anyone relies on it

1. Stop the server with SIGTERM and wait for it to exit. It commits what is pending.
2. Copy `exograph.toml`, `vaults/` and `mirrors/` to a **new** folder outside the root,
   whole: working trees, each vault's `.git` and `.exograph`, hidden and untracked files.
   Leave out `credentials/`, `index/` and `.lock`.

   ```sh
   ( set -eu; umask 077; mkdir "$BACKUP"
     cp -a "$ROOT/exograph.toml" "$ROOT/vaults" "$BACKUP/"
     [ ! -d "$ROOT/mirrors" ] || cp -a "$ROOT/mirrors" "$BACKUP/" )
   ```

3. Restore into a **new** folder, on another machine if there is one, and index it.
   `mkdir` fails if the folder exists: never restore over anything.

   ```sh
   ( set -eu; umask 077; mkdir "$DEST"
     cp -a "$BACKUP/." "$DEST/"
     exograph sync --root "$DEST" --no-fetch )
   ```

4. Compare. The vaults are the same files, which this shows without printing any of
   them, and for a note the host may read the same call on both roots gives the same
   answer, authors and write ids included:

   ```sh
   diff -rq "$ROOT/vaults" "$DEST/vaults"      # prints nothing
   exograph call --root "$ROOT" --as person:<host> read '{"vault":"team/<team>","note":"<note>","verbosity":"detailed"}'
   exograph call --root "$DEST" --as person:<host> read '{"vault":"team/<team>","note":"<note>","verbosity":"detailed"}'
   ```

5. Start a server on the restored root, on another port. An old token is refused there
   with `401`: the backup holds no credentials. Issue one new credential and read a note
   with it.
6. Write down the date, how long it took, and how old the backup was. That is the *last
   verified recovery*. A backup that was made and never restored is not one.

| | Check | Rehearsed |
|---|---|---|
| ☐ | Steps 1 to 6 were done on the team's machine, and the date is written down | Yes, on one machine |
| ☐ | The backup holds no token and no `credentials/` | Yes |
| ☐ | The backup is kept like the most private vault: it holds every member's private notes | No |
| ☐ | Backups are made on a schedule the team was told, and deleted on the date in the consent form | No |
| ☐ | The backup copies the folders. It is not a `git clone` or a push of each vault | Yes: a clone lost the last write |

### When something goes wrong

| What happened | What the host does | What is lost | Rehearsed |
|---|---|---|---|
| The server was killed, or the machine lost power | Start it again. It commits what the kill left uncommitted, at its first tick | Nothing that was answered as written. The lines are in the files; only their commit was pending | Yes |
| The machine is gone | Restore the newest backup as above, issue every credential again, give members their new tokens | Every write since that backup. Every token | Yes |
| A token leaked, or may have | `exograph credential revoke --root "$ROOT" <id>`, then issue a new one. Lines written with the old one keep their author. Each write-log entry names the reference of its credential (`ref` in `credential list`), so the host can count what was written with it, and the member says which of those were theirs | Nothing | The revoking, yes |
| **A member leaves**, or withdraws | Remove their `[people.<name>]` table and their agents, **and** revoke every credential of theirs (`credential list` shows the chains). Both: see below. On request, with the server stopped, give them `vaults/person/<name>`, and the vault of any agent only they owned, and remove those from the host | Their access, at their next request. Nothing they shared | Yes |
| Someone was removed by mistake | Put their table back and issue new credentials. Their vault was never touched | Nothing | Yes, as the name returning |
| A wrong line was shared | Its author, or anyone in the team, writes a line that replaces it by its line id. Both stay | The wrong line cannot be removed | The replacing, yes |
| A note was edited by hand | Leave the file as it is, tell the team, and write the correction through the server. The weekly census counts such lines | The typed line has no author | Yes |
| `status` shows `vault.failed_commits` | Read the server's standard error for git's message; check disk space and the vault's `.git`. The server tries again at each tick | Nothing while the files are intact | No |
| Answers look stale or wrong after a crash | Stop the server, move `index/` away, `exograph sync --root "$ROOT" --no-fetch`, start it. The index is rebuilt from the vaults | Nothing: the index is derived | The rebuild, yes |
| A personal agent whose owner left is refused | An agent with no team is suspended until the config gives it an owner; one with a team passes to that team (contract 7.1). Give it an owner, or remove it | Nothing; a suspended agent's vault is sealed meanwhile | The refusal, yes |

**Removing a person is not enough.** `credential list` goes on showing the credentials of
someone who left as `live`. They are refused because the chain reaches nothing; if the
same name is ever put back in the config, for the same person or a new one, an unrevoked
token works again, and reads that name's private vault. Revoke at departure, and do not
give a departed member's name to anyone else.

**Stop the pilot and tell the owner** when a member read something outside their reach,
a write that was answered as written is missing, a restore cannot give the same answers,
a token is found in a vault, a log or a backup, or a line carries an author the server
was not given. One case is enough.

## Signed off

| Part | By | Date |
|---|---|---|
| 1. Hosted readiness | | |
| 2. Consent | | |
| 3. Limits told to the team | | |
| 4. Recovery: last verified recovery, and how long it took | | |
| The owner's approval to start | | |
