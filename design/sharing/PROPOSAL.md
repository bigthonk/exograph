# Sharing one decision from private notes with a team

**Proposal for the owner · [#421](https://github.com/bigthonk/exograph/issues/421).
Nothing here is built into the product. Merging this file decides nothing: the
[decisions](#decisions-for-the-owner) below are open, and no production sharing is
written until they are made.**

Can I move a decision from my private notes into the team safely? Today the answer is
"only if you retype it carefully". The tools already keep a private vault private and
make a team write a deliberate act
([contract 7.3](../../docs/CONTRACT.md#73-who-reaches-what)). What is missing is the
step before the write: seeing the line as the team will read it, and knowing what goes
with it. This proposal defines that step, and [`preview.py`](preview.py) shows it
working offline on invented notes.

## What happens today, without a preview

Alice's assistant recorded a decision in her private note, citing a private call. She
asks for it to be put in the team note. [`run.py`](run.py) plays that by hand in her
working session, against a real server:

| A copy by hand | Today |
|---|---|
| The whole line, pasted as the words | Refused (`invalid_line`): the server writes the tag, the stamp and the date itself. Nothing is written |
| The words, citing her private source | Refused (`invalid_line`): a citation resolves inside the note's own vault ([7.8](../../docs/CONTRACT.md#78-what-version-2-decides) row 39), and the team vault has no such source. Nothing is written |
| Words that link to another private note, `[[Vendor renewal]]` | **Accepted.** The title of a private note is now in the team note and its write log, and a teammate finds it by search |
| Any accepted copy, written in the session that read her notes | The team vault's log records `"redacted": 1`: its writer was served one note that the vault's readers cannot all open. Her private vault's log gains a line that names that note ([5.2](../../docs/CONTRACT.md#52-write-log), row 89) |

The last row is the contract working as designed. It still means that a copy made in a
working session leaves a trace of private evidence in the team's log, and writes in the
private vault.

## The proposed share

1. **Select** one observation line of a derived note in your own vault.
2. **Preview.** Nothing is written. The preview shows the line as the team will read it,
   the note it goes into, who reads that vault now, what each link in it opens for them,
   what stays in your notes, what cannot be recalled, and what happens afterwards.
3. **Confirm or cancel.** Confirming sends one `note_append` with an explicit `vault`,
   by you, in a session of its own. Cancelling sends nothing.

```
What the team will see
  team/platform · projects/peregrine.md · 'Peregrine' (existing note)
  - [decision] Peregrine exports go through the blue queue #stated (by:alice@fe6f4814 2026-12-10) (unsourced - owner fiat, platform planning 2026-12-09) (2026-11-30)
  written by person:alice (human), acting directly

Stays in your private notes (not sent)
  - who wrote the line and when: (by:alice-assistant@5d7befe7 2026-12-01)
  - its provenance tag #inferred: the team line is stated by you
  - its source src:[[Planning call 2026-11-30]] @m4: the team cannot open it, so the team line does not cite it
  - the rest of the note (3 other observation lines), its path projects/peregrine.md and its title 'Peregrine'
```

The rules the preview keeps:

- **Built, not copied.** The team line is made from four things the preview displays
  (the category, the validity dates, the words and the observation date of the
  selected line) and from what you add. Nothing else of the private note is read into
  the request. Changing the private line's writer, tag, sources or neighbours changes
  nothing that is sent (`preview_test.py`).
- **A clear author.** The team line is written by a person, acting directly, and is
  `#stated` by them. Who wrote the private line, with what model, is not carried. The
  author is the record of [7.5](../../docs/CONTRACT.md#75-author-records): actor,
  chain, and for an agent its owner at the time of writing.
- **Evidence in your words.** The team line carries where it was decided, as you type
  it. It never carries the private line's source or its "where".
- **No hidden link.** Every `[[link]]` in the words must open for the team: a note, or
  a line, that the team vault holds. One that does not blocks the share until it is said
  in plain words or left out. A link that does open is shown with the team note it
  opens, which may not be the note it opens in your own vault.
- **Shown as written.** The preview shows the line's own characters, not a rendering
  of them, so Markdown that a viewer would hide is in plain sight. Invisible and
  text-direction characters block the share, as they do in the server.
- **The note you saw is the note you write.** The request names the note's checksum. If
  the note changed since the preview, the server refuses (`stale_checksum`) and nothing
  is written.
- **Nothing is written in your vault.** The request goes in a session that has been
  served nothing, so the team's log holds no count of private notes and your vault's
  log gains no line. Your notes are the same bytes before and after.
- **A vault you do not write reads as one that does not exist**, as in 7.3.

## What cannot be recalled once copied

The preview says this before the confirmation, not after.

| Where the line is | After the write |
|---|---|
| The team note | It stays. Exograph changes no existing byte of a note ([4.1](../../docs/CONTRACT.md#41-notes)) |
| The team vault's write log | Holds the line, its author and its time, and is never rewritten ([5.2](../../docs/CONTRACT.md#52-write-log)) |
| The vault's git history | The contract has a hosted server commit each write, at most `commit_seconds` later, and erases no line from history ([7.7](../../docs/CONTRACT.md#77-git-in-vaults), row 69). In local mode the line is there once someone commits the vault |
| The index | Derived. Deleting it and rebuilding brings the line back |
| Its readers | Whatever they were served is theirs: an answer, a transcript, a note of their own, a clone, a backup |

You can supersede the line. Readers then see both, and which one replaces which. You
cannot remove it, hide it from some members (there are no roles inside a vault, row
66), or take it back from someone who has read it.
[What "forget this" can promise](../../docs/proposals/forgetting-a-memory.md) covers
suppression and deletion, and this proposal adds nothing to it.

## Afterwards

`run.py` plays each of these after the share, deletes the index, rebuilds and compares.

| Event | What the team sees |
|---|---|
| You correct your private note | Nothing changes for the team. The team line is not marked, and no reader can tell there was a private original. Pointers resolve inside one vault (row 39) |
| You share the correction | Sharing your correcting line as it stands is blocked: it points at your private line. Pointing it at the team line instead, the team sees both lines, the first with `superseded_by` |
| A reader leaves the team | Their new sessions answer `not_found` for the team note, as for a vault that never existed, and search finds nothing there. A note of their own that repeats the decision is still theirs. A local server they left running reads on until it is closed. A hosted server checks the config on every request (row 52), which is not tested here |
| You leave the organisation | The line stays, with the same author record: `person:alice`, by id. Your server no longer starts. Nobody reaches your private note, which stays on disk. You can no longer correct the team line. Any member of the team can supersede it |
| Someone joins the team later | They read every line shared before they joined |

## Decisions for the owner

These are the sharing policy. The prototype takes the first option of each so that it
can run. None is decided.

| # | Question | The prototype assumes | The alternative, and what it costs |
|---|---|---|---|
| 1 | Who may confirm a share? | A person, acting directly, as the web UI's writes already require (row 101) | An agent acting for the person. The assistant that read the private notes then also decides what leaves them, and the author is the agent |
| 2 | What does the team line claim? | `#stated` by the sharer, with the sharer's own "where" as its evidence | Carry the private line's tag (`#inferred`, `#hunch`). The team then reads a claim whose evidence it cannot open |
| 3 | Which lines may be shared this way? | Any observation line of a derived note in the sharer's own vault. Not a note under `sources/`, not a whole note, not a line in an agent's vault that the sharer reads as its owner | Only `decision` and `rule`, which is what the unsourced marker was made for ([4.2](../../docs/CONTRACT.md#42-lines)). Or wider: other vaults, whole notes. Each widening needs its own preview |
| 4 | May the team line say where it came from? | No. It holds no pointer to the private line, and the private note gains no "shared" line | A private receipt, appended to the private note. It tells the sharer what to correct later, and it is a write in the private vault |
| 5 | Does a correction travel? | No, in either direction. The sharer corrects the team line with a second share | Tell the sharer when a shared original is superseded. That needs the receipt of decision 4 |
| 6 | Can a share be undone? | No. The preview says so before the write | Suppression from normal recall, which is the open question of the forgetting proposal |
| 7 | Where is the preview made? | Offline, by a second formatter that is given the client and the date | In the server, by the code that writes, so that the author id, the date and the note are exact, and a confirmation that would write another line is refused. A new route or argument changes the frozen contract and needs a decision note |
| 8 | Does a copy by hand stay possible? | Yes. `note_append` with a `vault` is unchanged | Warn in the tool's description, or refuse a write into a wider vault from a session that was served narrower notes. Both change the contract |

Decision 8 matters most for the word "safely". The preview protects the person who uses
it. It does not stop an assistant from writing private words into a team vault with one
ordinary call, as the first table shows.

## What building it would take

Not part of this proposal, and nothing is started.

- The write needs no new tool: it is `note_append` with `vault`, and for the web UI a
  write session (row 101), which already has a read-set of its own and writes once.
- The preview is new. Decision 7 says where it lives and whether the contract changes.
- New behaviour goes into the rewrite (`rattle/rust/`, `rattle/rt/`), not into `src/`
  ([the freeze](../../docs/decisions/2026-12-23-freeze-the-original.md)).
- The evaluation question exists and fails today for a copy by hand: "share this line
  with the team; does anything else of the private vault reach it?" `run.py` holds it.

## Limits

- **A local root has no private vaults between people.** Over stdio the caller can read
  every file, and identity is `local`: "enforced for answers but proves nothing"
  ([7.4](../../docs/CONTRACT.md#74-credentials-and-transports)). What is said here
  about who reads what holds for a hosted server, which is a preview in v0.1, and for
  assistants on a trusted machine.
- The prototype knows the line, not the whole note after the write. `run.py` checks
  that the note gained that line and nothing else.
- It reads `exograph.toml` and the vault files itself. Its reading of reach is the
  evaluation's ([`eval/compare/reach.py`](../../eval/compare/reach.py), used by the
  team handoff of #402), and of links its own; `run.py` checks both against the server
  for the cases of the fixture.
- An author id that another record of the vault already holds gets a salt
  ([7.5](../../docs/CONTRACT.md#75-author-records)), which no preview outside the
  server can know. The date on the line is the server's.
