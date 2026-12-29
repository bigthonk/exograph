# Seven writers at once

Can seven factory workers, writing at the same moment, keep seven observations in one
note? This evaluation starts seven processes on one root and one checksum, lets them race,
and checks what is left on disk. No model, no network, no key; a few seconds.

```sh
cargo build --release
python3 eval/writers/run.py
python3 eval/writers/run.py --notes 10 --out report.json
python3 eval/writers/writers_test.py          # skips the live race unless EXOGRAPH is set
```

The last line is `PASS` or `FAIL`, and a failure exits 1. `--binary` takes any binary with
the same commands, such as the Rust rewrite (`cargo build --release -p exograph` in
`rattle/rust`). `--keep DIR` leaves the root for you to look at.

## What happens

1. **The race**, on `--notes` notes (3), each new. Every writer is an operating system
   process with an `exograph serve` and an identity of its own. All read the note, meet at
   a barrier, and send `note_append` with the same `expected_checksum`. Exactly one must
   land, and six must be told `stale_checksum`. They meet again, then the six reread and
   reapply, still racing each other, until each has landed.
2. **Two uncertain writes** in a race like that. One lands, but its writer never sees the
   answer. The other times out against a stopped server, and does not land. Neither writer
   can tell which happened to it. These seven writers report on the same machine guard.
   A new set of processes repeats the race on another note.
3. **Seven notes, one writer each**, at once. All land on the first try.
4. **Restart and rebuild.** Bob, another member of the floor team, reads every note above.
   Then `index/` is deleted and rebuilt, and he reads them again through a new server.
   Both the guard comparisons and the [recovery checks](#did-recovering-the-lost-reply-add-another-measurement)
   run each time. The notes and both sets of evidence must give the same answers.
5. **The control.** The writer whose answer was lost rereads for the new checksum, but
   sends again without looking whether its line is already there. The server accepts the
   line a second time, and the checks must report that and nothing else. (A repeat on the
   old checksum would only be told that it is stale.)

## How many executions do seven reports establish?

The usual run now grades this question separately from persistence. To try it with the
portable binary and keep the synthetic root, run these commands from the repository root.
Use a fresh directory for `--keep`. The evaluation uses a temporary home.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH=rattle/rust/target/debug/exograph
python3 eval/writers/writers_test.py  # includes a live race when EXOGRAPH is set
python3 eval/writers/run.py --binary "$EXOGRAPH" --notes 1 --out report.json --keep target/guard
```

| Writer | Report in [reports.md](reports.md) | Execution visible to Bob |
|---|---|---|
| cutting, drilling | bench and watch each cite job-17 | One pass |
| welding, painting | digest copies bench, relay copies digest | The same pass |
| packing | rerun cites job-18 | A separate failure |
| assembly | rumour gives no origin | Unknown |
| inspection | outside names a job without a visible receipt | Unknown |

Welding loses the reply for the copy. Packing times out before the conflicting report
lands. Each observation quotes a report and cites its message number in `Reports`
(`m1` is the first JSON record). After retries, `origins.py` checks each quote against
the cited source returned by `read`. Only landed reports enter the
[reproduction checker](../../examples/reproduction-check/). It follows explicit links
to [execution receipts](runs.md) within the claim. It gets no private receipt from the
fixture builder. The evaluation checks that Bob's request for Alice's source gets
`not_found` and never retries as Alice.

In the two `independence` entries under `parts` in `report.json`, compare `authors` (7)
and `known_authors` (5 with visible receipts) with `origins` (2). Both author counts
overstate the number of executions. The fixture ledger in `origins.py` checks the
attribution, copy links, results, original IDs and source locations independently.
Follow each report's `observation` back to the race note and `loc` to its message.
Under `comparisons`, `outcomes` cites both originals by vault, note, checksum and line.
The same test and inputs produced a pass and a failure, so the comparison stays
`disputed`. A missing receipt leaves `execution` null. It never supplies a failure.

To inspect the original source records from the same reader's account, use the existing
checker. It reads all supplied records, so it cannot by itself tell which writes landed.
Expect exit 1 for the two unresolved reports. The writers evaluation expects those two
unknowns and exits 0 when all checks pass.

```sh
python3 examples/reproduction-check/check.py --binary "$EXOGRAPH" --root target/guard/root \
  --as person:bob --runs team/floor sources/runs.md --reports team/floor sources/reports.md
```

These synthetic IDs stand for separate executions. The exercise trusts those IDs and
the recorded links. It cannot detect unreported copying, authenticate a runner or show
statistical independence. Both jobs share a fixture and an assumption.

## Did recovering the lost reply add another measurement?

Use the same portable run above. The two `recovery` entries in `report.json` answer a
different question from `independence`. How many welding lines survived each lost reply?
The guard jobs in the text stay the same. To repeat the **write experiment**, the runner
starts seven new processes, drops another successful reply and stalls another write on
`repeat-count.md`. Each race must independently pass the retry and write-log checks.

In [recovery.py](recovery.py), each fresh race note names one execution within this
temporary root. The writer at welding finds its line after losing the reply. Bob reads
the saved observations and counts welding's lines. He then recovers the first result
twice through fresh stdio servers, without writing. The evaluation represents the landed
author as the original reporter and the reading actor as the recovery reporter. These
reports are constructed in memory from detailed reads. Follow `again` → `recovered` →
`original` via `record.copy_of`. All three cite the same `write_id` and `loc`. The
`repeat` has its own write ID even when its result is also one line.

| Case | Independent runs | Evidence for the first race |
|---|---:|---|
| `normal` | 2 | One saved line, recovered twice |
| `missing` | 1 | Withhold the first receipt. Its three reports have null execution and reason `unknown execution`. |
| `conflict` | 1 | Add [reused.md](reused.md), which claims two lines for the same ID. Both claims remain under `receipts`. |

Compare `executions` and `comparisons` with the table before and after rebuilding.
Only the repeat contributes in either control. A missing or incomplete observation
cannot establish zero lines or a failed write. Bob uses only his team access. The
existing [checker](../../examples/reproduction-check/) resolves the links and excludes
conflicting receipts. Its standalone command above inspects the guard sources only.

This measures local writes on two fresh notes with shared inputs. Note names are unique
only within one evaluation. The exercise models a replacement reporter and trusts local
identities. It does not run a factory dispatcher, authenticate recovery or test changing
permissions between reads.

## The writer's rule

| Answer | What it means | What the writer does |
|---|---|---|
| success | the line is in the note | stops |
| `stale_checksum` | nothing was written | rereads, and writes on the new checksum |
| timeout, lost connection, `internal`, an answer without its fields | uncertain: it may have landed | ends its server, rereads, and writes again only if its line is not there |
| any other error | the request is wrong | stops; repeating it would not help |

A writer ends its own stdio server before it looks, so no write can still be under way. A
read changes nothing, so one without an answer is made again, up to three times in all.

Retries are bounded. A stale answer means that another writer landed since the last read,
and the six others land once each, so six retries are always enough. Each write that the
evaluation makes uncertain adds one.

## What is checked

`checks.py` calls no tool. It predicts each writer's line and author id from the contract
(4.2, 7.5) and reads the vault's files:

- The write log, played back from the common version, gives every version of the note and
  ends in the file on disk. So no write replaced another.
- Each observation is in the note once and in the log once, under its own author, whose
  record holds the right identity.
- Each write was made on a version that the server says it had shown that session. A writer
  that took the checksum from the stale answer without rereading would fail here.
- What the writers were told (checksums, write id, line, line id, author), and what `read`
  says later of every line, match those files.

## What is measured

For each round: how many writers had begun to send before the first answer came, retries,
uncertain writes, timeouts (of writes and reads), and the time from the first write to each
writer's last answer. `--out` has every try with its times.

How long a round takes is not judged, nor how many retries it needs within the bound. What
is judged: the first round of a race in step 1 is one success and six stale answers, so a
timeout there fails it; the two writers in step 2 meet the trouble meant for them and
recover; in step 3 everyone lands on the first try; and all seven writes overlapped in at
least one race of step 1.

Every call has a deadline. A part that breaks down is a problem of that part: the rest
still runs and is reported.

A real timeout, far past what a write takes, can end a server between its log line and its
note. The contract calls that log entry an abandoned write (5.2); the checks do not excuse
it, and report a write that is not in the note.

Timings depend on the machine and its disk; every write is flushed before it is answered.

## What it does not show

One machine, one file system and stdio servers. Clients of one HTTP server are not
exercised, nor is a server killed halfway through a write (#404), nor what a long-running
client sees of others' writes and when (#406). The writers follow a fixed rule; whether a
model would follow it is another question.
