# Why was this approach rejected in review?

Theo proposed doubling the wait before a failed webhook is tried again. Mara turned it down
in review, then corrected the calculation and changed her recommended wait. Theo pushed
another commit over the first, rewrote the pull request's text, and Mara merged that.
Ines was not there. Can she find out what was rejected and why, from the exact comment as
it stood, and tell the proposals from what was decided? And how much of that could she
get from Git alone?

This evaluation asks the real server. No model, no network, no account, a few seconds.
The forge is three JSON files for two projects. The Git comparison uses one
`git fast-import` stream. The people, the company and the code are made up.

```sh
python3 eval/forge_sources/forge_test.py      # checks the evaluation itself, no binary needed
cargo build --example import --example import-apply
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
python3 eval/forge_sources/run.py             # or --binary target/debug/exograph, the original
```

It needs Python 3.9 and Git 2.32 or later. Git is run without the configuration and the
attributes of the person or the machine, and without what the environment would tell
it, so that what it prints depends on the fixture alone. A scored run ends with the line `PASS` or `FAIL`,
and anything but `PASS` exits 1. Both implementations pass.

There is no connector here and nothing reaches a forge. What a connector would be allowed
to read, and what it may keep, is proposed in
[`docs/decisions/2026-12-23-forge-sources.md`](../../docs/decisions/2026-12-23-forge-sources.md)
and has to be decided before one is built.

## What happens

The forge is read twice ([`fixture/first.json`](fixture/first.json),
[`fixture/second.json`](fixture/second.json)). Between the readings a comment is edited,
another is deleted, the pull request's head is replaced by a force push and its text
rewritten, and it is approved and merged. The second export is what most forge APIs give:
each text as it is now, with the time of its last edit. The earlier wording is not in it.

For each reading in turn, the mirror's main branch is first put where it was that day:
at the start for the first reading, at the merge for the second. The pull request's own
commits never reach it. Then:

1. **Import.** [`render.py`](render.py) turns the export into a Markdown collection with
   one file per wording: `pull-14/review-comment-3001/20260303T101200Z-0cf3c6a7a8e9.md` is
   comment 3001 as edited at 10:12, and the 12 hex digits are a hash of the file itself.
   `examples/import/plan` and `examples/import/apply`
   (#377, #378) copy the collection into `sources/forge/` of the team's vault. The copy
   must add exactly the wordings that are new and change no file that was there.
2. **Again.** The same export is rendered and copied a second time. Nothing may change:
   no file, no time stamp, no new manifest.
3. **Link.** Mara's assistant ([`link.py`](link.py)) records the lines of
   [`case.json`](case.json) with `note_append`, each citing the files it rests on. Run a
   second time it must write nothing, and the note may only have grown at its end.
4. **Ask.** [`engineer.py`](engineer.py) is another process and another person. It gets
   who it is and four questions as text, and nothing else: no path, no id, no commit, no
   case. It answers by the rule of the [cold handoff](../handoff/README.md), whose reader
   it runs.
5. **Score.** Each answer must be exactly the citation [`expected.py`](expected.py) works
   out from the files, without asking the server anything.
6. **Probe.** One more process, which answers no question, asks the server for the lines
   of each category, for the files and commits that hold a phrase, and whether the mirror
   has a commit. These are the checks of the sections below.

After the last reading the run imports a second project and checks attribution across
both projects. It then deletes and rebuilds the index. All answers must stay the same.

## Which project did the reviewer mean?

Run the commands above. For the exact evidence, add `--out report.json` to `run.py`.
The `result.identity` section contains each reader's calls, visible revisions and answers.
The `result.number_only` section shows the deliberately wrong claims and why they failed.

[`dispatch.json`](fixture/dispatch.json) is an export of a fork. Like webhooks it has
issue 12 and pull request 14. Its reviewer copied Mara's comment before she corrected it.
Can a reader identify the source and the affected project separately?

| Probe | Where the statement was made | What it affects |
|---|---|---|
| Cross-repository link | Dispatch issue 12, comment 2101 | Webhooks issue 12. Dispatch issue 12 concerns labels. |
| Transfer | Dispatch issue 16, before the move | Webhooks issue 18. The transfer event and the links in both directions must agree. |
| Copied review | Webhooks PR 14, comment 3001 at 09:40 | Webhooks PR 14. Dispatch PR 14 quotes the earlier wording, even though the 10:12 correction is also visible. |

Sam can read both team vaults. Lee can read only dispatch. Each gets the same six
references and three dated questions from `case.json` in a fresh process.
[The reader](identity.py) uses only sources returned by that person's search and
read calls. It never opens a URL. The key
checks the complete set of visible files, including vault, forge, owner, repository,
thread kind and number, item, revision and checksum. It also checks the affected
thread's full URL. Joining on number alone keeps the exact citation but also matches
dispatch for both 12 and 14. The run must reject both extra claims.

Lee gets `unavailable` on all three rows, even with the quote in hand. Both readers
get the same result for missing issue 99. Missing evidence says nothing about whether a
claim is false. Both withhold attribution as `ambiguous` for a bare `#14` and a comment
that says only `Affects #12`. A failed or incomplete search fails the run.

This is a scripted check of explicit links in these exports. It recognises the fixture's
`Affects`, `Transferred to`, `Transferred from` and `Copied from` lines. A copy requires
one matching wording at the linked review comment. The check cannot authenticate a
forge, infer a transfer from prose, or decide whether the projects share a policy.
The combined report includes both readers' evidence. Use only these synthetic inputs.

## Which wait applies after the original reviewer changes her advice?

Use the same `run.py` command with `--out report.json`. Look under
`result.identity.sam.identity.answers` for the three questions below. Each starts at
Dispatch PR 14, comment 3101. The local quote stays at 45 seconds. Its citation and
that of the original Webhooks comment at 09:40 stay fixed across all three answers.

| Question | Cutoff (UTC) | Latest Webhooks recommendation | Recorded Dispatch decision |
|---|---|---|---|
| `quoted` | March 3 at 10:00 | 45 seconds | Unrecorded |
| `corrected` | March 3 at 10:12 | 30 seconds | Unrecorded |
| `overridden` | March 4 at noon | 30 seconds | 60 seconds, comment 2103 |

`quote`, `original`, `upstream` and an adopted `local` wait each carry their own vault,
path and checksum. A reader looking for Dispatch policy uses `local`. A copied
recommendation alone leaves that policy unknown. The fixture treats only the receiving
PR author's separate comment with the exact `Decision for <copy URL>` line and wait as
adoption. This convention tests an explicit choice. It cannot establish authority on
a real forge or tell whether the change shipped.

These are inclusive cutoffs on writing and edit times in the imported sources. The
reader sees the final inventory and filters it for each question. This does not
reconstruct what a particular account could read on that date. The two questions
about the correction set `require_edit` so that an old revision alone cannot answer
them. They need the matching original and a later edit of the same review comment.
Tied edit times, conflicting authors or an unrecognised latest recommendation withhold
advice. The reader recognises only the fixture's “Keep the wait at … seconds” wording.
An edit missing from all exports cannot be discovered this way.

Under `result.identity.lee.identity.answers`, Lee can cite the local quote but gets
`unavailable` for the chain, even after the local decision. Missing evidence says
nothing about whether a decision was made. The `result.quote_only` control takes the
wait from Lee's copy. It must agree with Sam's historical answer and fail on the
corrected wait itself, even before comparing citations.

## Did the Dispatch release ship the 60-second wait?

After the two builds above, run the release case from the repository root.

```sh
python3 eval/forge_sources/release_test.py  # no binaries needed
python3 eval/forge_sources/release.py > release-report.json
```

[`release.py`](release.py) runs the same forge evaluation, including the index
rebuild, in a temporary home. It accepts the same `--binary` and `--tools` paths
as `run.py`. A mismatch exits nonzero. On success the JSON groups answers by
reader and tag. For Sam, all seven answers trace the 45-second quote back to
Webhooks and cite the correction to 30 seconds.

| Dispatch tag | Review cutoff (UTC) | Dispatch decision then | Original commit in history | Backport in history | Wait in tagged source |
|---|---|---|---|---|---|
| `dispatch-v1` | March 3 at 10:12 | Unrecorded | Absent | No claim | 20 s |
| `dispatch-v2` | March 4 at noon | 60 s | Present | No claim | 60 s |
| `dispatch-legacy` | March 4 at noon | 60 s | Absent | No claim | 15 s |
| `dispatch-backport` | March 4 at noon | 60 s | Absent | Exact | 60 s |
| `dispatch-guarded` | March 4 at noon | 60 s | Absent | Uncertain | 60 s if attempt > 1, otherwise 20 s |
| `dispatch-reverted` | March 4 at noon | 60 s | Absent | Exact | 20 s |
| `dispatch-unverified` | March 4 at noon | 60 s | Unknown | Unknown | Unknown |

The cutoff selects an exact dated question about Dispatch PR 14, comment 3101.
The 11:00 adoption comment cannot answer the first one. Each `review` keeps the
original vault, revision path and checksum for each cited statement. Lee still
gets only the Dispatch quote and `unavailable` for the chain. The synthetic Git
repository and build records are public to both readers. The combined report
contains both views and is for this invented case only.

The build records in `BUILDS` supply a date and, when known, the full input
commit. The matching lightweight tag in [`dispatch.fi`](fixture/dispatch.fi)
must point to that commit. The script walks its history for the exact change
and separately reads `retry.py` at the build commit. See `change_in_history`
and the line pin in `code.anchor`. A missing build record, missing tag or
disagreement with the tag leaves provenance unknown. Even though
`dispatch-unverified` points at the same commit as v2, its build has no pin.
An incomplete history can leave ancestry unknown even with readable code.

To check a maintenance release, open `sam.dispatch-backport` in the same JSON.
`review.local` cites the adoption in comment 2103. `change` names the original
commit. The maintenance branch started at v1 and added its own release notes.
`git cherry-pick -x` applied that change there under a new ID, cited in
`backport_in_history.commit`. The test replays the pick on its parent and
compares the entire resulting tree with the tag.

The reader looks for a whole `(cherry picked from commit …)` line naming the
full original ID, even if a sign-off follows. A single claiming commit is
`exact` only when the complete Git change
from the parent matches, including paths, modes and both old and new blob IDs.
A wider change, a changed guard or multiple claiming commits leave the result
`uncertain`. In the last case, `backport_in_history.commits` lists all of them.
A complete walk with no such claim gives `not_declared`, even
for identical code. Missing history leaves the comparison `unknown`.
Neither a matching change nor a commit message grants review approval.

Check `code` at the build's own `commit` to see what survived. The guarded
pick has no single wait, so `seconds` is null and the citation spans both
branches. The revert still cites the earlier pick but its tagged function
returns 20. The reader does not interpret revert messages. If `code` is null,
the shipped wait remains unknown even with an exact pick in history.
The `review_only` control predicts 60 seconds for both v2 and the
unrelated legacy branch from identical review evidence. It must fail on legacy.

This check recognises only the fixture's constant and guarded functions.
It can miss equivalent rewrites and unmarked picks. Even a clean pick can
be uncertain if a maintenance-only comment elsewhere in `retry.py` changes
the blob IDs. The check trusts the invented
build records and dates, and cannot authenticate a commit message or a
binary, prove semantic equivalence or establish what ran in production.

## What an answer cites

After the second reading, "Why was doubling the wait rejected in review?" has one answer:

- **the line** that holds now, with its place, checksum and author: `agent:scribe`, acting
  for `person:mara`. The author of the line is who recorded it. Who said it on the forge
  is in the source;
- **the exact comment and its revision**: the file of review comment 3001 as edited at
  10:12, by path and checksum, returned whole. It says "seven and a half minutes", and
  its front matter says who wrote it, when, in which review and on which commit and line;
- **the line it replaced**, which cites the same comment as first written, "fifteen
  minutes", in another file. That citation names the later wording beside it;
- **the commit the review was about**, pinned as a `code://` anchor to line 7 of
  `retry.py`. Its drift is `unresolved` and the server cannot show the code: the commit
  was replaced by a force push and the mirror never had it. The lines under review are
  still in the comment's file, because a forge sends the diff hunk with a review comment.

The decision cites the approving review and the merge event. It is pinned to
`retry_delay` at the merged commit, with drift `none`, and the answer carries the code at
the pin: `return 30`.

A citation names the other wordings of its comment that the vault holds: the later ones,
and those with the same time. Two wordings have the same time when the forge changed what
it says without dating it. Then nothing says which came first, and the answer says so
instead of guessing.

## Proposals are not decisions

A proposal is a `[proposal]` line, a refusal a `[rejected]` line, and what was accepted a
`[decision]` line. The decision is a line of its own: it cites the approval and the merge,
not the pull request's text, and no proposal line is ever changed into it.

- After the first reading nothing is decided, and the mirror has only the start. "What is
  the decision for a failed webhook?" must be unknown, although two proposals hold most
  of its words.
- After the second, that question has one answer, and "Which proposal is there?" has
  three: the one that was rejected, the one that was accepted, and one nobody answered.
- `search` with `kind` must give the lines of each category and nothing else, and its
  counts by category must be these: 2 proposals and 1 rejection, then 3 proposals,
  1 rejection, 1 correction and 1 decision.
- The case itself is checked against the forge before anything runs: a decision must cite
  an approving review of the pull request's head and its merge, and be pinned to the
  merged commit, all of one pull request. A rejection must cite a comment of a review
  that requested changes, and be pinned to the commit, file and line that comment is on.

## A refresh adds no duplicates

| | Must hold |
|---|---|
| The same export again | No file added, changed or touched; the linker writes no line |
| The next webhooks export | Only the 9 new files are added, including issue 18. The 7 from before keep their bytes and time stamps |
| A phrase from one wording, and each phrase of the table below | `search` finds it in exactly the files that hold it, by path, however often its export was copied |
| The note | Holds no line twice, stamps apart |

"New" means that the file of an item would read differently than before. An edited text
is a new file with a later time. A review whose state changed, a text whose author's
login changed, and an edit the forge did not date are new files too, with the same time
as the old one. They are second files of one text, and `forge_test.py` pins that. What
leaves the file as it was is not new: an empty text that the forge now gives as nothing,
a last newline more or less.

`note_append` appends what it is given, so the last row depends on the linker reading the
note first. It starts a note only when the server says there is none, and stops when the
note cannot be read whole. The control shows it: a copy of the root whose linker does not look ends with
all six lines twice, and the same check reports them.

## Linked sources, and Git alone

After the second reading the mirror holds what a clone would, the main branch: the start
and the squashed merge. Each fact of the rationale is looked for in the engineer's answer,
and in every commit message and every diff of the mirror, by the server and by `git`
itself. This is judged at each reading, against the commits the mirror has then.

Where in the answer a fact is counts too: in the line that holds now, in a source that
line cites, in the code at its pin, in the line it replaced, or in that line's source.
The reviewer's corrected figure must be in the line that holds now and in its source. The
figure she corrected must be in the replaced line and its source and nowhere else. A
correction that cited the edited comment and repeated the old figure would fail, and the
case is refused before anything runs if its own lines say so.

Each line of the case also names the phrases it rests on, which must be in the line and
in the forge's own words of a source that line cites: for a proposal, in what somebody
wrote in the thread, not in a commit or an event. No line may be dated before a source
it cites. Two proposals with their sources exchanged, a first rejection with another
figure than its comment, and a proposal that cites the later merge are refused. A
decision rests on an approval and a merge instead.

The engineer takes no answer that says it is not whole: a search that names a scope it
skipped, an index it lacks or a scan it stopped, and any answer with something cut from
it, end the run. A hit counts only in the vault, the repository and the scope that were
asked for. Code at a pin must come from the pin's repository, file and commit, and from
the line or symbol it names; the lines it is on are part of the citation. A pin whose
drift is unresolved must be answered with `not_found`, and any other failure ends the
run. `not_found` does not say what is missing: that it is the commit is shown by asking
the server and `git` for each commit at each reading.

| Fact | Phrase | In the answer | In Git |
|---|---|---|---|
| What was accepted | every 30 seconds | the line | the message of the merge |
| The code that was merged | return 30 | the code at the pin | the diff of the merge |
| The alternative that was turned down | double the wait | the line and its source | nowhere |
| The code that was turned down | 30 * 2 ** (attempt - 1) | the source, and the source of what was replaced | nowhere |
| Why it was turned down | seven and a half minutes | the line and its source | nowhere |
| The deadline the reviewer held it to | a job waits only five | both lines and both sources | nowhere |
| What the reviewer said before correcting it | fifteen minutes | only the replaced line and its source | nowhere |
| A proposal nobody answered | once, after five minutes | the line and its source | nowhere |

Git gives the outcome, its code and the pull request's number. With the number Ines could open the
forge, if it is still there and she may read it. She would find the comment as it is now,
the description as rewritten, and no trace of the deleted comment.

This comparison covers only webhooks, and the table follows from how it was written. Its commit
messages say what was done and not why, which is common and not universal. A team that
writes the reasons into its commits has them in Git. The comparison shows what is lost
when they are only in the review, not how often that is.

## What stays after the forge dropped it

Four files from the first reading are not in the second: the first wording of the review
comment, the first text of the pull request, the commit that was pushed over, and Theo's
comment, which named a customer's contact and which he deleted. All four are still in the
vault, and a phrase from each must still be found in it by search. That is what "sources
never change" means, and for the deleted comment it is a problem. The run lists the four so that the cost is seen. The
[proposal](../../docs/decisions/2026-12-23-forge-sources.md) says what a connector should
do about it.

## Why the expected answers are independent

For Sam and Lee, `expected.identities` builds the list of visible revisions from the
exports and the two readers' expected access. It names the original items and the
affected threads independently of how the reader follows a link.

`expected.py` uses neither the renderer nor the linker, no search result, and no id that
`note_append` returned. It predicts each line's bytes from the case and the contract
(canonical order 4.2), hashes them into the line id (4.4), and computes the author id
(7.5). It looks for a cited file by what the export says of the item: the directory of its
id, a name made of the time of its last edit and a hash of the file, and a content that
is, byte for byte, the file the key writes out for the item itself. It shares no code with the
renderer, so the two have to agree on every file. `forge_test.py` checks that they do,
also for forms the fixture lacks, and that the key refuses a file with the wrong author
in its front matter or in its text, the wrong link, commit, line or wording, or both
wordings.

`forge_test.py` also checks that the fixture is consistent: the commit ids in the exports
are those of the history, the review comment's hunk is the real diff, and what the case
expects of Git is what `git` finds.

## What it does not show

- **The lines are a person's paraphrase.** The phrases above tie each line to its source
  where it matters here: the figure, the deadline, the proposal. A word of a line that no
  phrase covers is not checked against the comment, and no program could check that a
  paraphrase is fair.
- **No model reads the comments.** The lines are planned in `case.json`, as a person or an
  assistant would write them after reading the sources. Whether a model words them well,
  or notices that a comment was edited, is not measured.
- **The engineer matches words.** She finds a line only when it holds every word of the
  question, as in the cold handoff. A paraphrase is not found.
- **An edit made and undone between two readings is never seen.** The vault has the
  wordings it was shown.
- **The product has no importer and no linker.** `render.py` and `link.py` are part of this
  evaluation. The server does not know that two source files are wordings of one comment:
  the engineer finds the later one by the files' names. And it does not flag a line whose
  source was edited later, as it flags code that drifted.
- **Around midnight the control can come out one short.** A line's id holds the day it was
  recorded. If the day changes between the run and its control, the control's correction
  points at another id, and five lines are found twice instead of six. The run then fails
  and says so; run it again.
- **Two small projects.** Rate limits, paging, large threads, attachments and renamed
  repositories are not here.

Calls and response bytes are printed per question. They are measured, not judged: the
answers after rebuilding the index must say the same, whatever their size on the wire.
