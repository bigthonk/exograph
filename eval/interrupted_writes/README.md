# Did my write land?

A client disappears during `note_append`. How does the next one know whether the decision
landed? It reads the note. This evaluation stops writes at every point where they can stop
and checks that the note, and nothing else, decides. No model, no network, no key.

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked --release -p exograph
python3 eval/interrupted_writes/run.py --binary rattle/rust/target/release/exograph
cargo build --locked --release                      # the original, the default binary
python3 eval/interrupted_writes/run.py --out report.json
python3 eval/interrupted_writes/run_test.py         # checks the evaluation itself, no binary needed
```

The last line is `PASS` or `FAIL`, and a failure exits 1. A run takes from five seconds to
about a minute: the original looks at the vault every few seconds, and the evaluation waits for
that. Every root is a disposable copy of one small synthetic one. `--keep DIR` leaves
them for you to look at.

## What a client should do

This is for a call with one observation. A relation is a line that names no author, so for a
call that adds one, look at the text of the note yourself. Before the write, keep two things:
the call as you send it, and which lines the note has. A detailed `read` gives each line's
`write_id`. If a line has none, wait a few seconds and read again, and if it still has none,
keep its `line_id`.

An answer that never came says nothing. Read the note again, then:

| The note | What it means | What to do |
|---|---|---|
| has the checksum the call was sent with, or is still not there | the write is not in it | send **the same call** again |
| changed, and has one new line with your words and your author id | taken as your write; the line has its `write_id` | nothing |
| changed, and has several such lines, or one by your actor under another author id, or a new line that stays without a `write_id` | one may be yours, and no answer says so | ask a person |
| changed, and has none of these | your write is not in it now | send the call with the new checksum |
| is gone, though it was there | it was moved or deleted | ask a person |

- **"New" means a line that was not among those you kept.** The words alone prove nothing. The
  same line may be there from an earlier write, on purpose.
- **Your author id can change.** It covers the version of your client, so after an upgrade your
  own line has another id: do not write it again, and do not claim it. It also covers the `model`
  that a call names. `status` does not know that one, so work the id out with it (contract 7.5).
  An id that was made with a `salt` cannot be worked out, and goes to a person too.
- **One line is "taken as" yours.** Another session with your author id can have written the
  same words in between (see the first limit below). If your session had a write answered
  before, compare: its write ids all begin with the same `<session>`.
- **Sending the same call again is safe**, even if the first is still under way. Both carry
  one `expected_checksum`, so only one can land. If the first did, the second is told
  `stale_checksum`, or `invalid_argument` on `title` when it was to create the note.
- **Sending it on a fresh checksum without looking is not safe.** The server adds the line
  again, as it should: it cannot tell a repeat from a second line you meant.
- **A line can lack a `write_id`** for a few seconds, until the indexer has seen it. One that was
  typed or changed by hand never gets one. If it is new, it may be your write, corrected since.

`reconcile` in `run.py` is this rule. It takes only the plain form of line that this evaluation
writes, and refuses any other call. To look for your line, know how the server writes it: a
`superseded` observation is there as `[supersedes]`, for example.

## Did it land, and what holds now?

Use the receipt check **before considering a retry** if someone could have corrected the
decision. It runs as part of the same command. To isolate the test home and keep a JSON report
with the portable binary built above, run from the repository root.

```sh
home=$(mktemp -d)
env -i PATH="$PATH" HOME="$home" python3 -B eval/interrupted_writes/run.py \
  --binary rattle/rust/target/release/exograph --out report.json
rm -r "$home"
```

The sender keeps the previous successful append answer and the next request on the same
serial session. The previous answer supplies the author, vault, note, checksum and write
number. Both binaries include `vault` even though the contract omits it
([known difference](../../docs/EVAL.md#found-and-not-fixed)). Without it the receipt
withholds both verdicts.
The next call uses that checksum. In the two correction cases the sender closes its pipes
without reading the reply. After the server exits, Bob appends a `supersedes` observation
pointing at the old decision. A fresh session then calls `receipt` with only scoped detailed
reads and the sender's two records. It never calls `note_append` or falls back to `reconcile`.
Only the evaluation reads the vault files to check the result.

| Part | Delivery | Action | Copies before correction, after recovery, after rebuild |
|---|---|---|---|
| Lost reply, same-note correction | delivered | use correction | 1, 1, 1 |
| Lost reply, cross-note correction | delivered | use correction | 1, 1, 1 |
| Request never forwarded | undelivered | withhold | 0, 0, 0 |
| Lost reply, reader lost access | unknown | withhold | 1, 1, 1 |

In `report.json`, each of these parts has `copies` and a `receipt` from the rebuilt index.
The evaluation checks each verdict and citation against the files before and after
rebuilding. Counts come from the fixture, even
when Bob has lost team access and receives neither citation.

- **Delivery.** Look at `original`. It names the next write ID in the same session
  ([contract §5.2](../../docs/CONTRACT.md#52-write-log)), with the exact author and
  rendered observation immediately after the verified pre-send note. A same-note correction
  changes the checksum in this citation. A missing note, incomplete read or lookalike write
  leaves delivery unknown. Only a complete, unchanged note proves non-delivery in this
  stopped-writer, append-only test.
- **Action.** Use only `current`. The original's `superseded_by` and the note's
  `superseded` must agree on one location. The reader checks the vault, note, checksum,
  line number and line ID against the detailed read, then checks the resolved pointer back
  to the original and the validity dates. Missing or conflicting evidence withholds action
  even when delivery is certain. Never replay a delivered decision.

This checks one immediate correction effective 2026-12-02, in Log or Night in the team vault.
It assumes a trusted handoff, no intervening call on the sending session, and a quiet root
during recovery. It does not resolve chains, future changes, manual edits, withdrawals or
competing corrections. A first write without a preceding acknowledgement lacks this proof.
Keep the result unknown and ask a person in doubtful cases.

## Which members of a recovered batch still hold?

After the [local capture and check workflow](../../rattle/rust/crates/exograph/cargo/reconcile.md),
keep the `matched` result with the approved request. This reader expects a batch
of 2 to 50 observations. For one observation, see the receipt check above.
**Do not resend any part of the batch.** A match establishes delivery.
Before reusing the observations, read
the original note again at detailed verbosity as the authorized reader. Compare
every line with that write ID to `written`, in order, by both line number and
line ID. An incomplete read or a mismatch leaves the members unavailable.
Neither `unchanged` nor `unresolved` proves the request failed.

Run this separate check with the portable binary built above, as a user who
cannot read a file with all permission bits cleared. It uses a disposable root
and takes no personal notes or credentials.

```sh
python3 -B eval/interrupted_writes/batch_test.py
home=$(mktemp -d)
env -i PATH="$PATH" HOME="$home" python3 -B eval/interrupted_writes/batch.py \
  --binary rattle/rust/target/release/exograph > batch.json
rm -r "$home"
```

The sender captures a baseline, sends three decisions once and closes the pipes
without reading the answer. `batch.py` passes the CLI check result to `Batch`.
Each report uses a fresh session. The judge compares citations with the durable
checksum chain and checks that recovery leaves every vault file unchanged.
The first and last lines have identical text and line IDs. Their different line
numbers keep them separate.

| Stage in `batch.json` | Delivery | First | Middle | Last |
| --- | --- | --- | --- | --- |
| lost reply | delivered | current | current | current |
| corrected | delivered | current | replaced | current |
| rebuilt | delivered | current | replaced | current |
| restricted | delivered | current | unavailable | current |
| challenged correction | delivered | current | contested | current |

Use only a member's `current` citation. For a replaced member this points to
the last verified correction. `original` identifies the delivered occurrence
when readable. Incoming `links` must agree with the detailed read, including
both supersession lists. The reader checks each replacement's exact location,
resolved pointer back and validity dates. Competing replacements or a
`contradicts` edge require review. A cycle, an incomplete page, missing data
or more than four hops withholds the answer.

The example covers dated decisions in Log and Night in the same team vault,
as of 2026-12-10, with a quiet, indexed root and append-only history. It treats
future changes and other pointer forms conservatively. Access is vault-wide,
so the fixture restricts just Night with file permissions. The tools may then
omit even the pointer from Log. Keep the same `Batch` across reads so a review
that disappears cannot revive the old line. A new reader cannot detect a
correction hidden from the outset. If access or history is uncertain, withhold
action and ask a person. Never widen access to look for a missing line.

## What happens

A write leaves four things, in this order: the author's record, the entry in the write log, a
read line in the log of any other vault whose notes the entry may not name, and the note.

1. **Every state in between.** A real write is made in a copy of the root and taken apart.
   Each of its ten states is laid under a server that is already running, with half-written
   lines and files not yet renamed among them. Once for an added line, once for a new note.
2. **Real kills.** A server is killed as soon as each of the four files is there. What it
   leaves must be one of those states. The report counts after which step each one died: a kill
   can come late, so a part may never hit its own step.
3. **Steps that fail** while the server lives: a folder that cannot be written. The client is
   told `internal` and reconciles in the same session. (Not run as root, who can write anywhere.)
4. **A client that left.** Its write is made to wait for its turn. The next client looks and
   finds nothing. Then the write lands after all.
5. **The same call twice**, the second while the first still waits. One lands, and the other is
   told that the note changed.
6. **The same line five times, on purpose.** One of the five answers is lost, and one write
   stops after its entry. There must be five lines and five writes.
7. **A client that comes back changed.** After an upgrade it has another author id: it must leave
   the line it finds alone and ask. If its call named a `model`, it must still know its line.

In 1 to 4, after the interruption and again after the client reconciled, three sessions are
asked: one opened before the write, a new one, and a new one of another person. Then `index/` is
deleted with the first still open, rebuilt, and all three are asked again. 5 to 7 ask them once,
at the end.

Each time a new note is laid first. Once a session finds that note its answers must be right,
with no second try. An index that nobody has updated yet would otherwise pass, since most
interrupted writes change no answer. While a write has not landed, its line may not be seen even
before that.

## What is checked

`durable.py` works out the right answers from the files alone. It starts from the note's
checksum and follows the log back, `after` to `before`; an entry that is not on that path did
not land. What `read`, `search`, `links` and `status` say must be exactly that: text,
checksum, every line with its `write_id` and author, the evidence this reader may see, and
the count of lines. So an entry whose write did not land shows up nowhere, and a line has one
write.

For a write that landed, the lost answer is also held against what `read` says now.

## What it found

- In the rewrites, deleting `index/` under a running server could leave an old index beside a
  current stamp. A session opened then said `not_found` for a decision that had landed. It took
  an unlucky moment: about 1,650 rebuilds aimed at it did not hit it, and it was shown by
  delaying two system calls. It is fixed, with a test in `exo_tools`; this evaluation alone
  would rarely catch it.
- **Known limit: the same words by the same author, from another session.** A write stops after
  its log entry, another session with the same author id writes the same line, and the client
  takes that line as its own. The log files tell the two apart; no tool does.
- **Known limit: a line that was deleted by hand.** The write landed, and someone took the line
  out before the client came back. No tool says so, and the client writes it again.
- **Known limit: a hand edit before the repeat.** A write stops after its log entry, someone
  edits the note by hand, and the client sends the write again. The line is there once, but
  `read` gives it the `write_id` of the write that did *not* land. The edit broke the chain of
  checksums, and the index then goes by the words ("Left open" in "Which write-log entries are
  writes", [ASSUMPTIONS](../../docs/ASSUMPTIONS.md)). Changing that is a change of the contract
  (5.2).

A part shows each limit. The one for the hand edit also fails once the server credits the line
to the other write.

## What it does not show

- **Midnight.** A line holds the day of its write, and the log the month. A run across midnight
  can fail.
- **Power loss.** Processes die here, not machines. What the disk keeps rests on the flushes
  the server makes, which are not tested.
- **HTTP.** All sessions are stdio.
- **Who tried.** A write that stopped is only in the log files. No tool reports it, so the next
  client learns what landed, not what was attempted.
- **Models.** The client follows a fixed rule. Whether an assistant would is another question.
- Seven writers racing for one note are in [`eval/writers/`](../writers/README.md).
