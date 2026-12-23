# Seven writers at once

Can seven factory workers, writing at the same moment, keep seven observations in one
note? This evaluation starts seven processes on one root and one checksum, lets them race,
and checks what is left on disk. No model, no network, no key; a few seconds.

```sh
cargo build --release
python3 eval/writers/run.py
python3 eval/writers/run.py --notes 10 --out report.json
python3 eval/writers/writers_test.py          # checks the evaluation itself, no binary needed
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
   can tell which happened to it.
3. **Seven notes, one writer each**, at once. All land on the first try.
4. **Restart and rebuild.** A new server reads every note above. Then `index/` is deleted
   and rebuilt, and another reads them again. Both must give the same answers.
5. **The control.** The writer whose answer was lost rereads for the new checksum, but
   sends again without looking whether its line is already there. The server accepts the
   line a second time, and the checks must report that and nothing else. (A repeat on the
   old checksum would only be told that it is stale.)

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
