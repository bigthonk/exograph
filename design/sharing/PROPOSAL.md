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

The count is the mild case. Whether the team's log counts a private note or names it
depends on who reads the team vault by the configuration of the server that writes: a
note of another vault is named, by vault, path and checksum, "only when everyone who
reads the logged vault also reads that one"
([5.2](../../docs/CONTRACT.md#52-write-log)). The server asks that of each person and
agent of the config acting alone (`may_name_in_log`). In a team whose only such reader
is Alice, a copy by hand after reading her notes therefore puts the path of her private
note in the team's log, in so many words. The line stays when a second member joins. It
is also there for a caller whose reach is narrower than hers: an assistant of hers
whose ceiling keeps it to the team vault acts for her there without reading her private
vault, and is no reader the server asked about. For who is a member and who reads what,
a local server keeps the configuration it started with, so a server of hers that was
running before the second member joined still names the note. This case is read from
the contract and the server's code and own test of it, not played by `run.py`. The
previewed share is not exposed to it: its session has been served nothing.

## The proposed share

1. **Select** one observation line of a derived note in your own vault, and type what
   to share of it: the words (an excerpt of the line, or your own), a category, where
   it was decided, and the date if it is not today's.
2. **Preview.** Nothing is written. The preview shows the line as the team will read it,
   the note it goes into, who reads that vault now, what each link in it opens for them,
   what stays in your notes, what cannot be recalled, and what happens afterwards.
3. **Confirm or cancel.** Confirming sends one `note_append` with an explicit `vault`,
   by you, in a session of its own. Cancelling sends nothing.

```
What the team will see
  team/platform · projects/peregrine.md
  - [decision] Peregrine exports go through the blue queue #stated (by:alice@fe6f4814 2026-12-10) (unsourced - owner fiat, platform planning 2026-12-09) (2026-11-30)
  written by person:alice (human), acting directly, local identity, sent with share-preview 1
  line id 3f866298dc1e, author id fe6f4814
  The server sets both ids and the day. They are as shown only if share-preview 1 sends the request on 2026-12-10, over stdio.
  The server is the judge. A request it refuses for what it says writes nothing. A write that fails part-way can leave the line in the vault's write log, which is written first (contract 5.2).

Who can read it once written
  people                 alice, bob, cara
  agents, as themselves  build-bot, release-bot
  agents, for another    alice-assistant (for alice), build-bot (for alice, bob, cara, release-bot), release-bot (for alice, bob, cara, build-bot)
  and whoever is given access to this vault later.

Stays in your private notes (not sent)
  - the selected line: nothing of it is sent but what you typed, not who wrote it and when, its provenance tag, its sources or the place it names
  - the rest of the note (3 other observation lines), its title and its path projects/peregrine.md
  - what your sessions were served before: the request goes in a session of its own, which has been served nothing
```

The rules the preview keeps:

- **Typed, not copied.** The team line is made only of what you type and the preview
  shows: the words, the category, the date if you give one, and where it was decided.
  The private line supplies none of it. It is read to show it to you, to say whether
  your words are an excerpt of it or your own, and for the warning below. So the same
  typed fields make the same request whichever line is selected, and whatever its
  writer, tag, sources or neighbours are (`preview_test.py`). An earlier draft of the
  prototype took the category and the dates from a line "in the form `note_append`
  writes". No reading of a line's form can tell who wrote it, and review kept finding
  lines that passed, so the prototype stopped. A preview made in the server knows more
  (decision 7).
- **What was said about the line does not travel.** A later line that supersedes,
  endorses or contradicts the selected one changes how your own vault reads it, and
  is written on neither. The preview warns when any note of yours points at the
  selected line. It does not work out what the pointer means.
- **Not the same line twice.** A line the team vault already holds, or already points
  at by id, is blocked: identical lines share an id
  ([4.4](../../docs/CONTRACT.md#44-line-ids-and-pointers)), so the second copy would at once
  be superseded by whatever superseded the first. So is a line the vault's write log
  holds though no note does, one written once and then edited out by hand. The server
  matches a line of a note to a write of the log by the line and the note's checksums
  ([5.2](../../docs/CONTRACT.md#52-write-log)), and can give the new copy to the
  earlier write, with that write's id and whatever that session had been served.
  `run.py` plays one such case on a real server: a line written in a working session
  that had read a private note, edited out, and written again in a session of its own,
  is served to every reader of the team vault as the first write's. The private note
  is then evidence of the team line for those who read the sharer's vault; every other
  reader is served the earlier write's id, no evidence and nothing private, as
  [7.5](../../docs/CONTRACT.md#75-author-records) keeps evidence within reach. Which write the server picks depends on what else changed in between
  (an identical retry on identical bytes goes to the later one); the prototype does
  not work that out. It reads the log for more than the server does (every file, every
  line a JSON object names) and blocks on any match. It also blocks on a log it may
  not read as the server does, or after which the server may refuse to write: a link,
  a pipe or a file where a directory belongs, a directory it cannot enter, a name in
  another case, bytes that are not UTF-8, a line that is a JSON list, a write order
  with no number left, a line nested deeper than the prototype follows. A line that
  is not JSON to its end, or a JSON value that is neither an object nor a list, is
  passed over with everything in it, as the server takes none for a write. A line
  that is JSON and that the server rejects for what it holds is still looked into.
- **A decision, a rule, or a correction of one.** The line's only evidence is the
  sharer's word for where it was decided. The tool keeps that marker "for a rule or
  decision the owner states directly"
  ([tools-v2.json](../../docs/contract/tools-v2.json)), though the server writes it
  under any category. The prototype keeps to the description: the category is
  `decision`, `rule` or `supersedes`. A status, or a fact about somebody else, is not
  shared on the sharer's word alone (decision 2). The category is the sharer's
  declaration, shown in the preview. The prototype checks which category was chosen;
  nothing can check that the words are a decision.
- **A correction points at what it corrects.** A line of category `supersedes` must
  point at a line the team vault holds, and that line must itself be a decision, a
  rule or a correction: the sharer's word does not replace a status or a fact. The
  server writes a `supersedes` that points at nothing, and it then replaces nothing.
- **A clear author.** The team line is written by a person, acting directly, and is
  `#stated` by them. Who wrote the private line, with what model, is not carried. The
  author is the record of [7.5](../../docs/CONTRACT.md#75-author-records): actor,
  chain, and for an agent its owner at the time of writing. The first share by a
  client creates that record in the team vault. If a note there already names its id
  without a record, the share is blocked: the old line would change author with it.
- **Evidence in your words.** The team line carries where it was decided, as you type
  it. It never carries the private line's source or its "where". A code anchor in the
  words is evidence too, and blocks the share (decision 9), as does a date in brackets,
  which the server may read as the line's own date.
- **No hidden link.** Every `[[link]]` in the words must open for the team: a note, or
  a line, that the team vault holds. One that does not blocks the share until it is said
  in plain words or left out. A link that does open is shown with the team note it
  opens, which may not be the note it opens in your own vault. The prototype is sure of
  one spelling only, the note's path in the vault (`[[projects/peregrine]]`), and blocks
  the others: what a title or a file name opens depends on every other note of the
  vault, which the server knows and a second reader of the files should not guess.
- **Into a note the team already has.** A new note takes a title and a path, and so can
  change what links already in the vault open. The prototype does not create one. Nor
  does it share into a note without a line `## Observations`: the server would add
  that heading, and in a note with no title of its own the heading becomes one.
- **Only what the server reads.** A vault is the directory of exactly its name (row
  90). A symbolic link is not followed, a directory whose name starts with a dot is
  not entered, and a note over 8 MiB is no note, as in the server's index. A note with
  a fenced code block is refused, as the selection, as the destination or as the
  target of a pointer: the prototype does not write the server's rules for fences
  again.
- **The server is the judge.** The preview blocks what it knows the server would
  refuse: a line over 64 KiB, a note that would grow past 8 MiB, an author record of
  the sharer's id that is already in the vault and is not exactly hers. It does not
  know everything the server checks. A request the server refuses for what it says
  writes nothing. A write that fails part-way is another matter: the log line is
  written first, then the note
  ([5.2](../../docs/CONTRACT.md#52-write-log)), so a note that cannot be replaced on
  disk leaves the shared line in the team vault's log as an abandoned write. The
  preview says both.
- **Shown as written.** The preview shows the line's own characters, not a rendering
  of them, so Markdown that a viewer would hide is in plain sight. The server refuses
  controls, text-direction marks and three invisible characters, and writes the rest.
  The prototype blocks more that a reader may not see: every format character (the
  joiners and the tag characters among them), spaces other than the ordinary one,
  variation selectors, blank letters, and unassigned and private-use code points. No
  such list is complete, so a line with any character outside ASCII is also printed
  with each of them spelled out (`\xe9`, `\u2014`).
- **The note you saw is the note you write.** The request names the note's checksum. If
  the note changed since the preview, the server refuses (`stale_checksum`) and nothing
  is written.
- **Nothing is written in your vault.** The request goes in a session that has been
  served nothing, so the team's log holds no count of private notes and your vault's
  log gains no line. Your notes are the same bytes before and after.
- **A destination out of reach is refused as one that does not exist.** A write to a
  vault you cannot write is refused in the same words whether or not the vault exists
  (row 36), and the preview blocks it the same way.

## What cannot be recalled once copied

The preview says this before the confirmation, not after.

| Where the line is | After the write |
|---|---|
| The team note | It stays. Exograph changes no existing byte of a note ([4.1](../../docs/CONTRACT.md#41-notes)) |
| The team vault's write log | Holds the line, its author and its time, and is never rewritten ([5.2](../../docs/CONTRACT.md#52-write-log)). It is written before the note, so it holds the line even when the write of the note then fails |
| The vault's git history | Once a vault that is a git repository is committed, the line is in its history, and version 2 erases no line from history ([7.7](../../docs/CONTRACT.md#77-git-in-vaults), row 69). Who commits is another matter: a local server never does, so there it is a person; for a hosted server the contract's rule is a commit of each written vault every `commit_seconds`, a failed commit staying pending, and the contract's own status notes say what of hosted mode is built. A vault that is not a repository has no history |
| The index | Derived. Deleting it and rebuilding brings the line back |
| Its readers | Whatever they were served is theirs: an answer, a transcript, a note of their own, a clone, a backup |

You can supersede the line. Readers then see both, and which one replaces which. You
cannot remove it, hide it from some members (there are no roles inside a vault, row
66), or take it back from someone who has read it.
[What "forget this" can promise](../../docs/proposals/forgetting-a-memory.md) covers
suppression and deletion, and this proposal adds nothing to it.

## Afterwards

`run.py` plays each of these after the share. At the end it asks every caller of the
fixture again, with the index deleted and rebuilt, and compares the answers.

| Event | What the team sees |
|---|---|
| You correct your private note | Nothing changes for the team. The team line is not marked, and no reader can tell there was a private original. Pointers resolve inside one vault (row 39) |
| You share the correction | Sharing your correcting line as it stands is blocked: it points at your private line. Pointing it at the team line instead, the team sees both lines, the first with `superseded_by` |
| A reader leaves the team (for a share into the organisation's vault: the organisation) | Their new sessions answer `not_found` for the team note, as for a vault that never existed, and search finds nothing there. A note of their own that repeats the decision is still theirs. A local server they left running still reads the team note, and writes in the team vault, until it is closed. A hosted server checks the config on every request (row 52), which is not tested here |
| You leave the organisation | The line stays, with the same author record: `person:alice`, by id. A new server of yours no longer starts, nor does your assistant's, so a new session of yours cannot correct the line. A local server of yours that was already running still reads and writes until it is closed. No new session of anyone reaches your private note, which stays on disk; that running server of yours still reads it. Any member of the team can supersede the line |
| Someone joins the team later | They read every line shared before they joined |

## Decisions for the owner

These are the sharing policy. The prototype takes the first option of each so that it
can run. None is decided.

| # | Question | The prototype assumes | The alternative, and what it costs |
|---|---|---|---|
| 1 | Who may confirm a share? | A person, acting directly, as the web UI's writes already require (row 101) | An agent acting for the person. The assistant that read the private notes then also decides what leaves them, and the author is the agent |
| 2 | What does the team line claim? | `#stated` by the sharer, with the sharer's own "where" as its evidence, a date the sharer types, and one of three categories: `decision`, `rule`, or `supersedes` for a correction of one. That is what the tool's description allows the unsourced marker for | Wider: any category, which the server accepts today, so that a status or a fact about a colleague is shared on the sharer's word. Or carry the private line's tag (`#inferred`, `#hunch`), category and dates: the team then reads a claim whose evidence it cannot open, and the carrying needs the server (decision 7) |
| 3 | Which lines may be shared this way? | Any observation line of a derived note in the sharer's own vault. Not a note under `sources/`, not a whole note, not a line in an agent's vault that the sharer reads as its owner | Only `decision` and `rule`, which is what the unsourced marker was made for ([4.2](../../docs/CONTRACT.md#42-lines)). Or wider: other vaults, whole notes. Each widening needs its own preview |
| 4 | May the team line say where it came from? | No. It holds no pointer to the private line, and the private note gains no "shared" line | A private receipt, appended to the private note. It tells the sharer what to correct later, and it is a write in the private vault |
| 5 | Does a correction travel? | No, in either direction. The sharer corrects the team line with a second share | Tell the sharer when a shared original is superseded. That needs the receipt of decision 4 |
| 6 | Can a share be undone? | No. The preview says so before the write | Suppression from normal recall, which is the open question of the forgetting proposal |
| 7 | Where is the preview made? | Offline, by a second formatter that is given the client and the date, that takes nothing from the selected line, and that blocks what it cannot be sure of: a link by title, a new note, a note with fenced code | In the server, by the code that writes, so that the author id, the date and the note are exact, and a confirmation that would write another line is refused. The server also has the write log, which records the lines it wrote and what each session had been served. That is a start for carrying a line's category and dates, not proof of who wrote a line: a line edited out and typed back in can be given to an earlier write of the same words. A new route or argument changes the frozen contract and needs a decision note |
| 8 | Does a copy by hand stay possible? | Yes. `note_append` with a `vault` is unchanged | Warn in the tool's description, or refuse a write into a wider vault from a session that was served narrower notes. Both change the contract |
| 9 | May the words carry a code anchor? | No. An anchor is evidence: it names a repository, a path and a commit, and the server reads it as such. The share is blocked until the sharer says it in plain words | Show each anchor in the preview as evidence, with its repository and commit, and carry it when the sharer confirms it. The team may not read that repository, and the preview would have to say so |

Decision 8 matters most for the word "safely". The preview protects the person who uses
it. It does not stop an assistant from writing private words into a team vault with one
ordinary call, as the first table shows, nor, in a team of one, from leaving the path
of a private note in that team's log.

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

- **The prototype is narrower than the server, on purpose.** It blocks things the
  server accepts: a link by title, file name, heading or `./`; a code anchor; a date in
  brackets; a new note; a note path with other than plain ASCII names; a note with a
  fenced code block or without `## Observations`; a category other than the three of
  decision 2; a joiner or an unusual space in the words; a client whose name holds
  more than letters, digits, spaces and `. _ / -`; a vault whose `sources` is not one
  plain directory. What it lets through,
  the server wrote exactly as shown in every case `run.py` plays. That is evidence for
  those cases and no proof for all: the two are separate programs, and only a preview
  made in the server (decision 7) can promise that what is shown is what is written.
- **It trusts the config.** It reads `exograph.toml` as one the server starts on, and
  checks only that it says `schema = 2`.
- **Only the destination note is pinned.** The request names its checksum, so a note
  that changed is not written. Nothing pins the rest: between the preview and the
  confirmation a linked note can be changed or removed, and people can join or leave the
  team. The readers listed are those of the moment of the preview.
- **The readers listed are single callers and pairs.** A longer chain reads the vault
  only if its first identity does, and each further agent can only narrow it (7.3).
- **A local server reads the config when it starts.** A person who has left keeps a
  server that was already running, reads and writes, until it is closed (`run.py`).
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
- The author id is that of one client, by name and version, over stdio: another client
  gives another id. An id that another record of the vault already holds gets a salt
  ([7.5](../../docs/CONTRACT.md#75-author-records)), which no preview outside the
  server can know: the prototype blocks the share when the vault holds a record of that
  id that is not exactly the sharer's plain record, or a file whose name differs from
  the record's only in case. The date on the line is the server's. The preview says so.
  The server also salts an id that collides with an identity of the config, which the
  prototype does not model.
