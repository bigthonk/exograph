# Take context to a tool that cannot reach the memory

Your next tool has no Exograph server: a chat in a browser, an assistant on another
machine, a colleague's editor. This makes a small Markdown copy of one project note, or of
one decision in it, that you paste or attach there. You see the exact text first, with
what the next tool will and will not be able to see, and nothing is written until you say
so.

**This is a local prototype.** It writes one Markdown file by default, optionally a
revision manifest too, and sends nothing anywhere. Whether Exograph should offer exports
at all, and to whom, is not decided:
see [Before this is offered to anyone](#before-this-is-offered-to-anyone).

Try it on recorded responses. It needs Python 3.9 or later and nothing else:

```sh
python3 examples/context-export/context_export.py --replay Tern --on 2026-12-01
python3 examples/context-export/reader.py examples/context-export/sample/tern.md
```

The first shows the copy of an invented project, Tern, and writes nothing. The second
is the next tool: it reads [the copy](sample/tern.md) and nothing else, and answers
"what is the next action?" with the line, its number and id, who stated it and from when.

On your own memory:

```sh
python3 examples/context-export/context_export.py --root <root> --as person:<you> "<note title or path>" --out context.md
```

It prints the preview and asks. Type `export` to write `context.md`; anything else, or
Ctrl-C, writes nothing. `--vault` names the vault when several hold the note,
`--decision <line id>` copies one line with the lines of the note tied to it, `--on` asks
about another day, and `--budget` sets the most bytes the copy may be. The binary is
`exograph` on PATH, or `--binary`.

## What the next client will see

The Markdown file and, if you share it, the optional revision manifest described
below. The preview lists what is in the Markdown copy.

| In the copy | Not in the copy |
|---|---|
| The chosen lines, word for word, with the tags written on them: category, provenance, author stamp, source names, code anchors, dates | Lines that were replaced or have ended, that start later, that are stated facts or of another category without a code anchor, or that hold a line break; they are counted, and none of their words is copied. For a line with a line break the report names its kind. A copied line that points at another carries that line's id, which lets a holder test a guess at its words |
| For each line its number and id, who wrote it and whether a person or an AI, from when it holds, and what it replaces or objects to | The note's other text and its relation lines |
| The names of sources and notes those lines mention | The text of any source or linked note |
| Code locations as repository, path and commit | Code |
| The vault, the note's path and checksum, the day asked about, the day of the copy and who made it | Every other note and vault, session logs, the author records |

A name is in the copy only if a copied line says it. A source the caller cannot open is
still named by the line that cites it, so the preview marks it `not found by this caller`
for you to judge. The next client cannot look anything up: a citation can be checked only
by someone who can read that vault.

## A copy does not follow the memory

The preview says this before every write, and each copy says it in its second paragraph:

- **Exograph cannot change or take back a copy.** A correction made later is not in it.
- **A copy does not inherit access changes.** Whoever holds the file can read it, also
  after they lose access to the vault, leave the team or the organisation, or after the
  note is deleted. Removing someone from `exograph.toml` takes back nothing they copied.
- **Whoever receives it can pass it on.** Give it only to people and tools that may read
  those lines today. Pasting it into a hosted assistant gives it to that provider.

`access_change.py` plays this on a real server: Jonas copies the note, is taken out of
the team, and the action is corrected. The server then answers him as if the note did
not exist and gives Mira the new action; his file still says what it said.

## Recheck a copy when someone brings back an answer

Add `--manifest` when making the copy. Review both files, keep **Digest of the pair**
separately and type `export`. Give the recipient the Markdown and its
`.revisions.json` file. When they return, check those two files against the original
digest, using your own root, identity and note. For this example, set `ROOT` to a
disposable copy of the fixture directory. Export starts a server that can write
an index and event log there. Run the first command from the repository root,
then set `APPROVED` to the saved value including `sha256:` before the second.

```sh
python3 examples/context-export/context_export.py --root "$ROOT" --as person:mira \
  Tern --manifest --out context.md
python3 -B examples/context-export/compare.py --root "$ROOT" --as person:jonas \
  Tern --copy context.md --manifest context.md.revisions.json --approved "$APPROVED"
```

To try this offline, replace `--root "$ROOT" --as person:...` in both commands
with `--replay --on 2026-12-01`. The fixed recording gives seven unchanged lines.
For a live check, use a trusted portable Exograph binary on PATH or give `--binary`.
`--vault` disambiguates a title. `--on` defaults to today, even for an old copy.

The report gives the **original** line numbers in copy order. For each answer, check
the lines it relied on.

| Result | What the check established |
|---|---|
| `unchanged` | The same observation words still hold under the same export kind, even if they moved. A dispute or a guess stays one. |
| `replaced` | A stated correction in this note has taken effect. Reopen the note to review it. |
| `withdrawn` | The line reached its own end date, or a complete read of a different revision of the same note has no observation with these words. A hand edit can remove the observation too. |
| `unverifiable` | The check cannot tell. Examples include a missing or inaccessible note, a different vault, a partial read, duplicate matches, a changed kind or an unconfirmed replacement. |

An unconfirmed replacement stays unverifiable even if it was already there at
export. A month or year in an end date means its first day. When a correction
is in another note, the check cannot use that end date to infer when the
correction starts. Even a freshly copied line can then be unverifiable.

Exit status is 0 when all lines are unchanged, 1 for changes and 2 if anything is
unverifiable. A damaged or mismatched pair gives `Packet unverifiable` before any
lookup. Treat that as a reason to get a fresh copy. The digest checks the manifest,
which in turn checks the exact Markdown bytes. It is **not a signature**. Never take
the approval digest from the returned packet. For scripted export with `--manifest`,
pass the pair digest to `--approve`. A plain copy approval covers only the Markdown.

The manifest contains a version, hashes of the copy and vault/path pair, the note
checksum and each included item's original number, fixed kind label and full SHA-256
of the words. Keep it private too. Hashes let a holder test guesses. It has its own
0600 file outside the Markdown byte budget. Use a private output directory. A crash
between the two writes can leave the manifest alone.

Comparison uses only `exograph call ... read` on the note you select and its pages.
A read that times out after 30 seconds makes the items unverifiable.
It starts no server, sync or event log. It never opens a path or URL from either
file. Choose the original root yourself and bring it up to date first. Another root
can have the same vault and path, and checksums alone cannot tell which revision
is newer. The check covers copied observations only. It does not verify cited
documents, code, author records, new decisions elsewhere or the recipient's answer.
An unchanged report cannot establish that the answer is complete. The original
access and redistribution warnings still apply.

## Check what a recipient can use

Start with the same `--manifest` preview and approval above. Give the recipient
the approved pair only if they may see **everything already in it**, including
any source names in the Markdown. Give them the saved pair digest separately
through a trusted channel. The report cannot redact a copy they already have.

As the recipient, choose your own up-to-date root, identity and note. Run the
first command to preview the report. To ask about one item, set `ITEM` to its
ID and run the second. Repeat `--refresh` for more IDs.

```sh
python3 -B examples/context-export/compare.py --recipient --root "$ROOT" --as person:jonas \
  Tern --copy context.md --manifest context.md.revisions.json --approved "$APPROVED"
python3 -B examples/context-export/compare.py --recipient --root "$ROOT" --as person:jonas \
  Tern --copy context.md --manifest context.md.revisions.json --approved "$APPROVED" \
  --refresh "$ITEM" --out request.txt
```

Each row gives an opaque ID and a result in **copy order**. With the Tern
recording (`--replay --on 2026-12-01` in place of the root and caller), the
first and sixth references verify. The other five need confirmation.

| Result | What to do |
|---|---|
| `verified` | The original words and kind hold. Sources and pointers resolve and code has no reported drift. An explicit owner decision can stand on its own. Check the substance yourself. |
| `outdated` | Reopen the decision. It was replaced, expired or disappeared from a complete new revision, or the referenced code changed or went away. |
| `withheld` | The scoped read found no note, or a source did not resolve. This says nothing about whether it exists or why it was unavailable. |
| `missing_confirmation` | Ask for confirmation. This includes open questions, disputes, guesses, missing evidence, unresolved code, ambiguous matches, a different note or a failed or incomplete read. |

Only the approved items get IDs. The check uses the current note's detailed
reference metadata. It never follows a link, checks a source's text or verifies
the truth of a statement. A source can change while its name still resolves.
While an open question, dispute, guess or other unresolved kind still holds
as such, it stays `missing_confirmation` even if its sources or code change.
For an agent acting for a person, supply both `--as agent:...` and `--for person:...`.
Repeat `--for` for each intervening agent in chain order.
The local binary trusts the caller you supply. Replay only illustrates the
recorded scope.

Both commands preview only. Adding `--out` asks you to type `export` after
seeing the exact rows. This writes a new owner-only file and sends nothing.
A request contains only `refresh` and the selected IDs. The check runs again
and rejects verified, unknown or repeated IDs. Share just the request with
the sender. They can run the first command as themselves with the same pair
and match IDs by position to the original copy, even if their results differ.
An ID grants no access. Review any reply as a new export, including related
lines that `--decision` may bring in. Never send an expanded copy automatically.

Report exit codes are 0 if all verify, 1 for outdated items and 2 for any
withheld or missing confirmation. A request succeeds with 0. Cancellation
returns 1 and a bad packet, invalid selection or write failure returns 2.
An exported report can therefore exist with exit status 1 or 2.

## Return a request for one exchange

For a return the sender can check, start with the approved pair above. The
sender makes a **new invitation per recipient and packet** in a private
directory. Keep the original and give a copy to the intended recipient
through a confidential, authenticated channel. Keep the trusted pair digest
separately as before.

```sh
python3 -B examples/context-export/exchange.py --approved "$APPROVED" --out invite
```

As the recipient, run the `--recipient` report above. Pick an ID that needs
confirmation. The following command repeats the scoped check before showing
the return. Repeat `--refresh` to include several IDs in this one request.
Use `--retain` to keep a private receipt for the [repair check](#check-a-repair-as-the-original-recipient)
below. Omit both `--retain` and `--out` for a dry run. Type `export` to write,
keep the original request and give the sender **only a copy of request.txt**.
The request contains the selected IDs in copy order
and one opaque authentication tag. The sender can infer which items you
asked about. They get no results, reasons, paths, identities or new text.

```sh
python3 -B examples/context-export/compare.py --recipient --root "$ROOT" --as person:jonas \
  Tern --copy context.md --manifest context.md.revisions.json --approved "$APPROVED" \
  --exchange invite --refresh "$ITEM" --retain --out request.txt
```

Back in the issuing home, choose your own current root and caller. Use
**your retained invitation** for this recipient, never one from a return.

```sh
python3 -B examples/context-export/compare.py --root "$ROOT" --as person:mira \
  Tern --copy context.md --manifest context.md.revisions.json --approved "$APPROVED" \
  --exchange invite --resolve request.txt
```

The sender sees the original line number and comparison for each requested
ID, plus a **private local preview** per claim where possible. Each preview
contains the Markdown and manifest for just the current line or its single
direct stated correction. If the line disappeared, the match is ambiguous,
the default budget is too small or `--decision` would include another item,
review the note yourself. Exit 2 means at least one preview was unavailable
or the command failed. Exit 0 means all previews were made. Neither establishes
that evidence is available to the recipient. A missing read tells you nothing
about why it failed or whether the claim is false.

Nothing sends or writes a reply. A preview can include new words, names and
source locations. Check redistribution rights again. To make a new pair,
set `LINE` and `NEW` from **one** preview's `--decision` and digest, and use
the same caller and date. Another change or a different copy day will fail
approval. The exporter supports only one `--for`, so skip this step for
longer chains. Never shorten a chain to make a copy.

```sh
python3 -B examples/context-export/context_export.py --root "$ROOT" --as person:mira \
  Tern --decision "$LINE" --manifest --approve "$NEW" --out revised.md
```

Share separately only if permitted. The recipient must run `--recipient`
again on the revised pair with the new trusted digest and current access.
No check follows a source to compare its contents.

To try a correction offline, make the original Tern pair with
`--replay --on 2026-11-11 --decision af4ef2ae67c7 --manifest` and save
its digest. Make the invitation as above. In both recipient commands,
the sender's `--resolve` and the revised export, replace `--root "$ROOT"
--as person:...` with `--replay --on 2026-12-01`. The load test now shows
as outdated. Request its ID to preview the rehearsal that replaced it.

The invitation holds a random secret and the pair digest. HMAC-SHA256 binds
the exact request to both. Anyone with the invitation and packet can request
any original item. The tag cannot prove who ran the check or what they saw,
and grants no vault access. A plain `--refresh` list cannot be resolved this
way. The sender keeps one empty pending file per invitation under
`~/.context-export/`. A valid return consumes it before reading, even if the
read fails. A replay, different exchange, changed pair or forged entry fails
before lookup. Keep this directory private and local. On POSIX the tools
require it to belong to you with no group or other access. Restoring or cloning
pending state can enable reuse. Discard retired invitations. Clear the directory
only when all invitations have been retired and no receipts are needed.

## Check a repair as the original recipient

The sender needs to use the original exporting identity and caller chain.
For each separately approved pair they may share, have them include the
`Reply tag` from that same preview. Obtain the new digest separately through
the trusted channel. Review the new copy independently. Set `NEW` to its
trusted digest and `TAG` to the complete tag, including the ID and dot.

From the requesting home, use the same root and caller chain. Repeat the
exact note argument and vault selection, even if a title and path would
open the same note. Give `--copy`, `--manifest` and `--approved` the **original**
pair and digest. Put each revised pair, its digest and its tag after `--reply`.
Use your own retained request. Supply at least one `--reply`. Repeat it for
more requested items. Any other requested IDs stay unknown.
The live command checks today by default. For the offline Tern example
replace `--root "$ROOT" --as person:jonas` with `--replay --on 2026-12-01`.

```sh
python3 -B examples/context-export/compare.py --recipient --root "$ROOT" --as person:jonas \
  Tern --copy context.md --manifest context.md.revisions.json --approved "$APPROVED" \
  --recheck request.txt --reply revised.md revised.md.revisions.json "$NEW" "$TAG"
```

This writes and sends nothing. The command checks the pairs twice, each time
reading your chosen note in full under your original scope. Each pass checks
the note revision across pages and verifies its checksum against the text.
If the revision changes between pages on the first pass, the command discards
that read and starts it over once. A failed restart or incomplete final pass
leaves every checked ID unknown.

Each pass keeps an in-memory result and up to two evidence digests per
relevant position, for the original and reply. It compares the exact approved
claims, source and pointer metadata, code anchors and compared heads when
available, and visible replacements. Both passes must confirm the same support.
An unrelated edit between complete passes can change the note checksum
without invalidating a claim.

For a multi-page final pass the command also keeps each page's read arguments,
location and text digest in memory, up to the existing 2,000-page limit.
After reaching the end it reopens each page supporting a positive result once
under the same scope. A changed observation leaves the affected positions
unknown. An inaccessible page or a changed note revision at this stage
leaves all checked positions unknown, even for an unrelated edit.
The output uses the original IDs in copy order. It includes every requested ID
and any previously verified item that no longer verifies.

| Result | Meaning |
|---|---|
| `addressed` | The same claim or its unique direct stated correction verifies now. A correction must retain the original source targets and positions and code anchors. The original line's own pointers must still resolve. |
| `still_unknown` | Confirmation is missing. Examples include a missing reply, a local note without the correction, a dropped or substituted citation, ambiguous lineage, a change of supporting revision between checks, a failed read or loss of note access. |
| `newly_changed` | A reply line is present but already outdated, or a previously verified item has changed or lost confirmation, including a source that no longer resolves. This describes the check, without diagnosing access or asserting the claim is false. |

Exit 0 means all reported items are addressed. Exit 1 signals changes with
no unknowns. A rejected input or any unknown gives 2, even alongside changes.
A different exchange or sender, a damaged pair,
a duplicate reply or a reply for an unrelated claim in the same note gives
`Packet unverifiable`. No result grants acceptance.
Check different supporting material manually. The check cannot establish
what a source says, whether a rewrite means the same thing or which revision
is newer. In the offline example, the rehearsal verifies by itself but leaves
the load test's source out, so the repair stays `still_unknown`.

For example, a second stated correction replacing the reply during the first
pass can leave that ID `newly_changed` while a separate repair stays
`addressed`. Run the same command again once changes settle. It needs no
invitation and makes no new request. A new exchange requires a fresh invitation.
The reads are separate calls. A change after the final read of a reference
can still escape detection. The check never follows links. A source whose
contents change while its name still resolves has no visible content revision
in this note's metadata.

`--retain` creates a private `received-*` file under `~/.context-export/`.
It records which positions were requested or verified and a key derived
from the invitation and exact request for checking replies. The filename
binds the request, original digest and local scope. The reply tag binds the
requested ID and new digest to this exchange. Neither side needs the invitation
again. Keep receipts private and delete them when finished. Anyone with the
receipt, or with the invitation and the exact request, can generate reply
tags. The sender label comes from the approved Markdown and the local
binary trusts the supplied identity. Use an
authenticated channel even with matching tags. For old requests without a
receipt, use the standalone recipient check or start a new exchange.

## What is copied

One note, read whole at one revision with `read`, and nothing it links to. A line is
copied when it holds on the day and is one of these, in this order:

| Kind | A line that holds and |
|---|---|
| Next action | is a stated `next`, `todo` or `follow-up` |
| Corrected next action | is a stated `supersedes` of stated next actions of this note |
| Decision | is a stated `decision` |
| Corrected decision | is a stated `supersedes` of stated decisions of this note |
| Correction | is a stated `supersedes` of anything else: a question, a rejected alternative, a guess, lines of different kinds, or a line of another note |
| Open question | is a stated `question` |
| Disputed | is an objection (`contradiction`), or is on either side of one that is not settled: the line objected to, or a line that replaced it or the objection |
| Replacement unverified | was replaced only by a line nobody stated, or by a line of another note |
| Needs review | has no date, no provenance tag, or a pointer that does not resolve, or is a `supersedes` that points at nothing. A line that points at another and has no date of its own starts on the day it was written |
| Affected file | is stated, of another category, and has a code anchor |
| Rejected | is a stated `rejected` |
| Unconfirmed | is an inference or a hunch, of any category |

When several apply, `Disputed` comes first, then `Replacement unverified`, `Needs
review` and `Unconfirmed`, and only then the line's category. A corrected action is
kept apart from an action because nothing here reads the words: "do not load test at
all" replaces an action and is not one. The reader gives both kinds when asked for the
next action, each under its name. A guess is never an action or a decision, and a
correction of a guess is only a `Correction`. A guessed correction replaces nothing: the
stated line stays, marked `Replacement unverified`. One stated correction that replaces a line
and the objection to it settles the objection; it may replace either through stated
corrections that replaced them, not through a guess or a change still to come. Until
then both sides stay `Disputed`, and so does whatever replaces one side alone: a line
that replaces only the objection stands for it, since a sharper wording and a withdrawal
look the same here. An objection replaced along with other lines does not change what
the correction is called. A stated endorsement is shown on the line it endorses and
promotes nothing; a guessed one is not shown there, and is itself copied as `Unconfirmed`. Categories are matched as written, in lower case.

Each item is the line as the file has it, without the list marker. Its id is the first
12 hex digits of the SHA-256 of exactly those bytes ([contract](../../docs/CONTRACT.md)
4.4), so the reader can tell a line whose words were changed after the copy was made,
and it refuses a copy that was cut short. That is a check against accidents, not a
signature: a label or a citation edited by hand is taken as written. The note's checksum
names the revision. Time is in the copy three ways: the day asked about, each line's own
dates, and the day of the copy.

A line that holds a carriage return or another character that ends a line for some
reader cannot be quoted whole and inert, so it is left out and its kind is named in the
report. The reader then says that its answer for that kind is not complete.

## The byte budget

The whole file counts, in UTF-8 bytes: heading, warning, items and the report. The
default is 4096 and `--budget` takes 256 to 65536. Items go in by kind in the order
above; one that does not fit is skipped and a smaller one after it may still go in. The
last line of the copy counts what was left out and names the kinds left out for space,
so the next tool knows when "no next action here" only means "it did not fit". A
`Correction` and a disputed, unverified, unreviewed or guessed line can be about
anything. When one of those is left out the reader calls no answer complete, and when
one is in the copy the reader names its kind beside every answer. The
heading, warning and report take about 700 bytes; when no item fits beside them, nothing
is written and the message gives the sizes.

A budget never changes what a line is. A decision with an objection is `Disputed` also
when the objection itself did not fit.

## Confirming and cancelling

With `--manifest`, the preview shows both files and `--approve` takes the digest
of the pair. The table below describes the default Markdown export.

| You run | It does |
|---|---|
| no `--out` | Shows the preview and the digest of the copy. Writes nothing. |
| `--out FILE` | Shows the preview, then asks. Only the word `export` writes. |
| `--out FILE --approve sha256:...` | For scripts and agents: writes only if the copy made now has that digest, so only text someone previewed. After a correction, or on another day, it refuses: the copy names its day. |

The file is new and readable by its owner only (0600). An existing file is never
replaced, and a write that fails leaves no file. A process killed while it writes can
leave part of one; the reader refuses a copy that does not end with its report.

The preview, the error messages and the reader spell out, as `\u{1b}`, characters a
terminal would obey or draw as nothing: control and format characters such as escape
sequences and text-direction marks, private-use and unassigned code points, and every
space but the plain one. The preview also spells out the code points Unicode lists as
ignorable, such as variation selectors and Hangul fillers, and counts what it spelled.
This is a list, not a guarantee: a font can draw other characters blank, right-to-left
letters still reorder what stands next to them, look-alike letters are not caught, and
nothing here knows how the next tool renders text.

The question is a prompt, not a control: a pipe can answer it. It is there so that a
person does not write by accident.

## Before this is offered to anyone

This example exists to make the questions concrete, not to answer them. For the owner to
decide before any export leaves a prototype:

1. Which vault kinds may be exported at all, and by which callers? Here any caller may
   copy any note it can read, a private one included.
2. Should a copy be recorded, as a write is? Nothing logs it here, so the organisation
   cannot tell what left.
3. Should names of sources and people be copied? Here they are, when a copied line holds
   them, and the preview lists them.
4. May an agent approve a copy, or only a person? `--approve` is satisfied by whoever ran
   the preview, and the question by anything that types.

It follows two pieces of work that are still open. The kinds and the budget rule are
those proposed for the Resume action of a project note (#414). It is not the same
output. Among the differences: a line is copied whole, tags included, so that its id can
be checked; a correction of an action or a decision is named as one; an undated line
that points at another starts on its stamp's day; an objection follows the line that
replaces its target; and a line with a line break in it is left out. The preview, the
explicit confirmation and the statement of what cannot be recalled are what the sharing
preview asks for (#421). Neither is needed to run this.

## Limits

- One note. A correction or an objection written in another note is not looked for; a
  line replaced from another note is marked `Replacement unverified`.
- A note is read 2000 lines at a time, and in smaller parts when the server's answer
  would pass its size cap. One line too long for an answer of its own stops the copy,
  and so does a note that would take more than 2000 reads.
- Pointers are followed by line id. An objection or an endorsement aimed at an identical
  line of another note is taken as aimed at the line here.
- A correction holds from its own date, also when the line it replaces was not yet in
  force.
- A line edited by hand gets a new id, so an objection written against the old words no
  longer reaches it and the line reads as settled. The objection is still listed.
- The reader in this folder is a fixed rule, not a model. It shows that the answer is in
  the text and can be found without the memory, not that a given assistant will find it.
- A local server believes `--as`. What a caller may read is decided there, not here.
- `--on` and the day of the copy default to today on this machine.

## Fixture and checks

`fixture/` is an invented organisation with hand-dated notes. `responses.json` is what a
real server answered, and `sample/tern.md` the copy made from it.

```sh
python3 examples/context-export/test_context_export.py                                 # offline
python3 examples/context-export/record.py --binary target/release/exograph --check     # a real server
python3 examples/context-export/access_change.py --binary target/release/exograph      # access and corrections
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
EXOGRAPH=rattle/rust/target/debug/exograph python3 -B examples/context-export/test_compare.py
```

Without `EXOGRAPH` the comparison tests skip the live round trip. With it, two
temporary client homes exchange copies from two vaults. The test corrects an action,
removes a question and team access, and checks the output, file bytes and modification
times before and after each comparison. Offline cases also alter a reference and the
Markdown itself. The recipient test also changes a decision, removes a question
and a cited source, and compares the same IDs after access is revoked and the
note is deleted. It checks the entire report against the allowed output format.
The repair test takes access away between checks, removes a source, exchanges
one request, changes the decision and approves a new pair separately.
It checks the new pair before and after restoring access. The recipient also
rechecks a repair after restoring a source, adding a competing correction and
losing a separate reference, and rejects another sender. On a two-page note
the test removes a source during either walk, appends another correction or
unrelated prose, and revokes access during the final checks. Offline checks
replay source loss and a revision change between pages and change the code
head between passes while both report no drift. Offline tests also try
forgeries, a second invitation, a different packet and repeated returns.

The tests find what a copy must hold in the fixture's files, by counting lines and
hashing them, and read every copy back through `reader.py`, which shares no code with
the exporter. They cover the next action on four days, every way of not confirming, every
budget from 256 bytes up to the whole copy, and what is left out. Cases the fixture does
not hold, such as a guessed correction or a line with an escape sequence, are made by
changing a recorded answer the way the server would give it. The evaluation question
is [eval/context-export.md](../../eval/context-export.md). CI runs none of these.
