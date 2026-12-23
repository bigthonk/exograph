# Rehearsal, 2026-12-23

**This is not a pilot and not a result.** A script played every part: the host, four
invented people and their assistants, on one machine, in a temporary folder. No person
took part, no team was asked, and no real client was connected. Nothing here goes into
the sheets of [`field/`](../field/README.md) or into any count about people.

It answers one question: can the steps the kit asks of a host be carried out, and does
the server then do what the kit tells a team it does?

## What was run

[`run.py`](run.py) starts a hosted server on a loopback port and plays the four exercises
against it over HTTP, with a credential for each caller. Then it holds the counting
script, [`../measure.py`](../measure.py), against what it knows it wrote.

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
python3 docs/research/team/rehearsal/run.py --binary rattle/rust/target/debug/exograph
```

It needs Python 3.9 or later, git and an Exograph binary: no network beyond the loopback
address, no model, no key.
A run takes a few seconds, prints each thing it checked, and ends with `PASS`; the first
step that does not go as the kit says, a server that stops answering, or a report that
cannot be written, ends it with `FAIL` and status 1. `--report
<file>` writes the checks, the binary's SHA-256 and what the run timed as JSON, marked
`"kind": "rehearsal"`.

On 2026-12-23, on x86-64 Linux with Python 3.12.3 and git 2.43.0, all 25 checks passed
with both implementations built from commit `2d17168fd`: the rewrite (`rattle/rust`,
the command above) and the frozen original (`cargo build --locked`, then `--binary
target/debug/exograph`).

The people: Mina leads the team `harbour` and leaves. Tomas stays. Priya joins. Ivo is in
the organisation and not in the team. The root has no repository.

| Part | What the script did, and saw |
|---|---|
| Readiness | Issued credentials: `credentials/` is mode 700, its files 600, and neither the root nor `credential list`, which showed every credential issued, holds a token. Started the server on `127.0.0.1`. No token and a wrong token got `401`; another `Host` and an `Origin` got `403`. `status` named the caller from the credential, `identity_trust: credential` |
| Membership | Mina's assistant wrote the team's decision for her. With `commit_seconds = 1` it was in a commit within 30 s (in about a second), under the subject `exograph: 1 write`, and `status` had no `vault.failed_commits`. (Contract 7.7 writes the subject as `exograph: <n> writes`; both builds use the singular for one write, and the script expects it.) Tomas found the line with the whole author record, and could not read Mina's private note. Ivo found nothing and was told `not_found`; the words of a search he made were then in the server's record of recent calls (`index/events-v1*`) and in no vault, and the text of the note was not in that record. That the record names him as the caller was not checked: the two builds keep it in different formats. Priya, added to the config of the running server, joined with her first request and read who had written the decision before she came. Her write with no vault went to her own vault |
| Handoff | Mina wrote that Priya takes over. Priya's assistant, in a new session, read the decision and who stated it, and replaced the date by line id; the first line stayed, marked as replaced, with its author. Tomas exchanged his credential for the team's agent and wrote through it: the line names him and the team that owns the agent. Tomas then wrote one line with Priya's token |
| Departure | Mina's table was removed from the config. Without a restart, her open session, a new session, her assistant and her assistant acting alone were all refused with `401`. The team's notes and every file of every vault were unchanged, and her private vault was in nobody's reach. Her credentials were then revoked. A write after she left changed no earlier author |
| Recovery | SIGTERM: exit 0, every write named once in an `Exograph-Write:` trailer of its vault, every commit's subject counting its writes, nothing uncommitted. A backup was made. Then her private vault was moved out with the server stopped, and nobody's answers changed. A write, then SIGKILL: the line is in the file and in no commit. A copy of the config and vaults was restored into a new folder after the original was deleted: every file the same with its mode, each vault's `.git` included, and after `sync --no-fetch` the same answers for each caller, authors and write ids included. The host's record of removals was applied to that restore and changed nothing. On a server started there, the old tokens were refused, a new credential read the last write, and the first tick committed it; from the loss to that read took about a second. The earlier backup, restored, had her private vault again; with the record applied, none of it was left and the answers were those of the stopped root |
| Measures | The counts of use matched what the script wrote, days included, before the stop and on the restored root, and were all left out when the day was named a session day. With codes, the output named nobody and no pair, and with one member left out it held no number of hers. The census found the shared vaults clean, with every author record valid under its id. The sample, judged against who really wrote each line, had one error of eight; the stripped sheet held no name, path or text. A line typed into a note was counted by the census |

## What it changed in the kit

- **Removing a person is not the whole of a departure.** After Mina's table was gone,
  `credential list` still showed her credentials as `live`. They were refused, because
  the chain reached nothing. When the name `mina` was put back in the config, her old
  token worked again at once. So the checklist asks for both steps, removing and
  revoking, and says not to give a departed member's name to anyone else; the departure
  exercise has a `revoked` step.
- **A backup has to be a copy of the folders.** The server commits on a timer, and a
  kill between a write and the next tick leaves the line in the working tree only. A
  `git clone` of the vault did not have it; a copy of the folder did, and the restored
  server committed it. The checklist says to copy, and never to clone or push.
- **A borrowed token cannot be seen afterwards.** The line Tomas wrote with Priya's
  token has a well-formed record that says Priya. The census passed it, and the count of
  use gave it to her. Only the person named can say it is wrong, which is why the sample
  exists, why each client has a credential of its own, and why the consent form says not
  to pass a token on.
- **A line typed into a note takes a name.** The line appended to the team's note by hand
  was given to the note's first author, here the assistant of someone who had left. The
  limits told to the team say hands off the files, and the census runs every week.
- **"Was shown" is not "used".** Priya's private first-week note counted as written after
  a colleague's line, because the same session had read the team's decision. The measure
  is reported as what a session was shown, and never as use of it.
- **A private vault can be handed over and removed** with the server stopped, without
  changing anyone else's answers. The consent form promises that, and no more: copies in
  backups last until those are deleted.
- **An older backup undoes a removal.** Restored, the backup made before her vault left
  the host had the vault again. The checklist now has a record of removals, kept outside
  the root and the backups, written before each removal is done, and a step that does
  all of them again before any server is started on a restore, whatever the age of the
  backup.
- **Removing a vault removes its counts.** Counted on the restored root, Mina had two
  writes, not three: the third was in the private vault that had gone. A count is taken
  before a vault is removed, and a count already on the sheet stands.
- **A search is on the host's disk.** The first draft of the kit told the team
  that looking something up leaves no record. It leaves none in a vault; the server
  keeps its recent calls under `index/` (contract 7.8, row 100), and the words Ivo
  searched for were there. The limits and the consent form say so, and the pilot does
  not read that file.

These are what two builds did once, with one script. They say what the kit must cover,
not how a team will behave.

## Checking the rehearsal itself

```sh
python3 docs/research/team/measure_test.py          # 47 tests, no binary
python3 docs/research/team/rehearsal/run_test.py    # 27 tests; 15 need a binary
```

`measure_test.py` builds vaults by hand, with author records under the ids the contract
gives them, the notes' real checksums, writes on several days and weeks, abandoned,
repeated and competing entries, read lines in other vaults, every defect the census
names, and sheets with a name typed where a code belongs. `run_test.py` runs the whole
rehearsal with one step done wrongly each time, and the run must fail at that step: a
backup that takes `credentials/` along, a backup made of clones, a restore that drops
the write log, one that loses a vault's git history and keeps its notes, one that
changes a file's mode, a restore of the older backup with no removal repeated, a
removal written down only after it is done, with the host lost in between, a departure
that leaves the person in the config, a commit that does not come in time, a `credential
list` that shows a token, a count that sees a day too many, and a count that takes
private writes for shared ones. It uses the binary named by
`EXOGRAPH_BINARY`, else the rewrite's debug build, and skips those tests when there is
none. CI runs neither file.

## Not rehearsed

Anything that needs a person: whether anyone joins, shares, comes back or stays; whether
a member can tell a wrong name on their own line; what a team makes of a colleague's
departure.

Nor: a real client (Claude Code, Claude Desktop, Cursor, Codex) connected to a hosted
server; an assistant deciding for itself whether to call Exograph; SSH forwarding, a TLS
proxy, `--allow-remote` or `--allowed-host`; a second machine; a service manager; an
indexed repository; the web UI and its view of recent calls; that record's limits of a
day and 5,000 calls; an expiring credential running out; the `429` after repeated wrong
tokens; the limits on sessions; a failing commit and `vault.failed_commits`; how long a
commit takes at the `commit_seconds` a team would use (only that one came within 30 s at
1); a restore that has to take a member's table out of the config again; the manifest
of a backup (its commands were tried by hand); the record of removals kept on another
machine; a client on protocol `2026-07-28`, which keeps no session; more than one
day of writes against a real server (the counting of days and weeks is checked on
hand-built vaults only); more than a dozen writes, so the time the restore took, about a
second, says nothing; macOS.
