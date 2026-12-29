# Several workers finish together

A few factory workers finish at the same moment, and each hands one finding to the same
hosted Exograph. What does the server keep, what is a worker told, and what must it do when
no answer comes? This evaluation runs real `exograph serve --http` processes, with a credential
and an MCP session for every worker. No model, no account, and no network but loopback.

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked --release -p exograph
python3 eval/hosted_writers/run.py                        # about a minute
python3 eval/hosted_writers/run.py --only "a new note"    # the parts with this in their name
python3 eval/hosted_writers/run.py --only disagreement --out disagreement.json
python3 eval/hosted_writers/run.py --only latency --rounds 10
python3 eval/hosted_writers/run.py --out report.json
python3 eval/hosted_writers/hosted_writers_test.py        # checks the evaluation itself, no binary needed
```

Linux or macOS, Python 3.9 or later and git, also for the offline tests. The last line is `PASS` or
`FAIL`, and a failure exits 1. Every root is temporary and synthetic; `--keep DIR` leaves them for
you to look at.

## In short

- **The server guarantees one thing: a write lands on the version it names, or not at all.** Of
  several writes with one `expected_checksum`, one lands.
- **It does not know attempts.** A marker in the text is only text. On a fresh checksum the
  server takes the same marker again, and it should: it cannot tell a repeat from a second line.
- **So "once" is the client's work:** look for the marker, and write on the checksum of that
  very look. The two together are safe, also when the first request arrives late.
- **No answer means nothing.** A timeout, a lost connection and a 504 look the same whether the line
  landed or not, and `internal` does not say. Only a read tells.
- **Sometimes nothing tells yet.** The client then ends with `unknown`, not with a guess.

## The rule for a client

`Delivery` in [`client.py`](client.py) is the rule the evaluation tests. Give each finding a
marker of its own (`attempt:` and 16 hex digits here), keep it over every retry and restart, and
put it at the end of the words.

1. Read the whole note (`read`, `verbosity: "detailed"`).
2. The marker ends the words of one line, with your words and your identity: it landed. It ends
   any other line, or several: stop, a person decides. Inside other words it is only a quote.
3. It is not there: `note_append`, with the checksum of **this** read. For a note that is not
   there, give a `title` and no checksum.
4. Told that the note changed: go to 1. No answer: wait a little, and go to 1.

An answer that the note changed is `stale_checksum`. For a note you wanted to create it is
`invalid_argument` on `title`: somebody else created it first. Do not take the new checksum from
the `stale_checksum` answer. That skips step 1, and the control shows it writing the line twice.

If the note is as it was, step 3 sends the same call again. Only one of the two can land. Once
the note has moved on without the marker, a request still on its way can never land.

### How it ends

| End | What is true |
|---|---|
| `written` | the server said so |
| `found` | a later read shows the line |
| `not written` | the line is not there, and nothing that was sent can still put it there |
| `unknown` | nothing rules out that the line is there, or that a write under way still lands; or the note went out of sight |
| `refused` | the call itself is wrong, such as a stamp in the words; the server will never take it |
| `conflict` | the note says something else about this attempt, or could not be read whole |

After `not written` and `unknown` it is safe to deliver again later, with the same marker. `refused`
and `conflict` go to a person.

A worker that may no longer look also ends with `unknown`, and needs its access back first. When its
credential is revoked, it is told so. When its owner has left the team, it is not: `read` says
`not_found`, as for a note that does not exist, and `note_append` says `refused`. So `refused` from
the server always ends as `unknown` here, also for a note under `sources/`, which it never takes.

`not written` counts earlier deliveries of the attempt too. One of them may have left a write under
way. It was sent on the version this delivery saw first or on an older one, so only a later version
without the line rules it out. **This holds for deliveries one after the other.** While two run at
once, neither can speak for the other: the line still lands at most once, but one may say
`not written` just before the other writes it. Let one worker at a time deliver an attempt, or take
only `written` and `found` as final.

### How long it waits

| | Default | Why |
|---|---|---|
| one answer | 40 s | a write waits up to 30 s for its turn, and then says `internal` |
| a whole delivery | 120 s | then it ends with `unknown` or `not written`; opening a connection can add one more wait |
| writes | 10 | at least the number of workers that can write to one note at once |
| pause after no answer | 0.1 s, doubling to 5 s, with jitter | none after `stale_checksum`: somebody else was served |

- **Keep the session after a timeout.** A session's calls run one at a time (contract 7.4), so a
  read in it is answered after a write that reached the server before it. A new session does not
  wait, and can miss a write that is still under way.
- **End the session when you stop.** A request that comes to the server after that is answered
  `404` and never lands. One that already waits there still does.
- **Reconcile with `read`, not with `search`.** The contract lets search lag behind a write.

## What happens

Each part has a new root. Afterwards the server is stopped, the files and the Git history are
judged, a new server reads every note back, and all is judged again.

- **Finishing together.** Seven workers on one checksum, seven creating one note, and seven with a
  note each. A relay has passed on every first write before any can land. Then seven that may write
  only twice, once all at a time and once one after the other, which lets all seven land. And one
  attempt delivered from two sessions at once.
- **Lost answers**, on a note and on a new one. A relay stands where a TLS proxy would. It drops the
  answer, cuts it, sits on it, or says 504 after the write landed. Or it drops the request, or says
  504 and never passes it on. Or it holds the request back until the client has written again, and
  the late request must then be told that the note changed.
- **The control.** A client that repeats with the same marker and does not look.
- **Slow turns.** A write waits longer than its client. A write's turn does not come in 30 s.
- **Silence.** The write and the next three reads get no answer.
- **A slow index.** 4,001 notes, and a client that waits a third of what a read took. If the server is
  quicker this time, the report says that no read was lost. Then a stopped process that holds the
  indexer lease.
- **Restarts.** Killed after relays passed on seven writes to it and before any landed. How far the
  server had come with each is not seen. Killed after five writes landed and before they were
  committed, with one answer still on its way and a `.git/index.lock` left behind. And each of the
  ten states of a half-made write from [`eval/interrupted_writes/`](../interrupted_writes/README.md),
  which a new server first commits as it is.
- **What a worker cannot settle.** Its credential is revoked before it can look, or its owner is taken
  out of the team while the server restarts. Calls the server never takes. The marker in a line that
  is not its own. A service that never answers. A write that comes after its client gave up. More
  sessions than one credential may have.

## When two workers disagree

Should inspection release the Kilncheck lot? Welding says release and packing says hold.
Both try to create the same note. In `disagreement: together` both requests reach the
server before the write lock opens. Two more runs put both requests in flight at the
relays and let one through first, once each way. The other worker must read again and
append. Run all three with `--only disagreement` above or as part of the full run.

| Stage | Fresh inspection session acting for Alice | Inspection acting alone |
|---|---|---|
| After the race | Two hits, two attributed lines, disputed | Zero hits, `not_found`, unknown |
| After assembly explicitly adopts release | Three hits, both originals still readable, hold replaced | Zero hits, `not_found`, unknown |
| After assembly withdraws that adoption | Four hits, disputed again | Zero hits, `not_found`, unknown |
| After a delayed duplicate of the adoption | Same four hits, still disputed | Zero hits, `not_found`, unknown |
| After assembly explicitly adopts hold | Five hits, both originals still readable, hold adopted | Zero hits, `not_found`, unknown |

At every stage each reader opens a new session, searches notes for `Kilncheck` and reads
the known handoff path in detail, even on a search miss. The check matches each hit
to its line, words, author chain, credential trust and provenance. The two original
reports have no outgoing pointers. Each decision and withdrawal must have a
[resolved supersession](../../docs/CONTRACT.md#44-line-ids-and-pointers) with reverse
references in both tools. In `[[Line 1#^…]]`, `Line 1` is the note title. The ID after
`#^` identifies the cited observation in either order. The observation date stays fixed
while the server stamps each write with its UTC day.

Only assembly acting for Alice can decide this lot under the fixture's rule. Its first
decision cites packing's hold. The withdrawal cites that decision and supplies no action.
Both original reports remain evidence. Inspection must ask for a decision again, even
though the index still shows the earlier supersession of hold. The later decision to
hold cites welding's release. The offline tests also try the same words from workers
without authority and a withdrawal while another adoption still applies. A withdrawal
only cancels its target. This policy belongs to the reader. The server records ordinary
`supersedes` lines and has no special withdrawal operation.

After withdrawal, the original adoption request on its old checksum must get
`stale_checksum`. Redelivering the same attempt through `Delivery` must find the
original write without writing again. Before adoption, after withdrawal and after
replay, picking the last of the two original reports must fail for `unsupported certainty`
in each run, even when it predicts the later decision. Missing hits and missing lines
have separate diagnostics. A partial or unavailable answer leaves the reader at
`unknown`. Only a complete record can establish that the lot is disputed.

Without Alice, inspection cannot see the team vault. Both replies must match the ones
from before the note existed. That reader has no basis to say whether anyone objected.

The JSON report keeps these parts' traces on failure too. Look in `parts[].facts` for
write outcomes, hit and line counts, verified synthetic actors and line IDs, the answer
and the last-writer control. Under `after.adoption`, compare the stamp (`written`) with
the observation date (`date`) and the note title with the hold line number.
Compare `withdrawn` with `replayed` and check both flags in `duplicate`. In each
phase with a decision or withdrawal, `supersedes` gives the two IDs to look up in
`citations`. In `replaced`, the new decision must point to the original release.
Raw replies, exception text and credential details stay out
of these traces. Keep any `--keep` directory private. It contains the server roots.

This checks fixed sentences, one note and immediate discovery on the portable build.
Search can lag by contract. The check reports a miss even if a later search would find
the line. It measures neither general language understanding nor a model's choices.
For conflicting facts in prewritten notes over stdio, see [disagreement](../disagreement/README.md).

## What is checked

`judge.py` asks no server. It works from the vaults' files and `git`:

- Each line is in its note as often as it should be, once but in the control, and no line is there
  that nobody sent. The write log accounts for every version of the note, and has no other entry
  but the one that `eval/interrupted_writes` cuts short.
- Each line has the right author id, author record (chain, owner, `credential`) and credential.
- The history names every write once, in the commit that adds it, by `exograph`. No commit holds a
  note in a state that no write left, takes a line or a log entry away again, lacks the author record
  of a write it holds, has a line that an earlier commit logged, or has a file that no write made.
  The last commit is what is on disk.
- What came from the owner's private vault is named in that vault's log only, and the shared entry
  just counts it.
- A killed server's files are there unchanged after the next one started; a note may have grown. The
  last restart changes no file, and `read` then gives the same text, lines, write ids and authors.
- No restart takes a commit away, also not one in the middle of a part: the last commit before it is
  still in the history.

`ledger.py` keeps every call of every session, and what the server answered, also when only the
relay got to see it. It holds them against the same files:

- Every entry of the log is of one call: its words, note, `expected_checksum`, author and credential.
- What the entry says its session had been served, and by how many calls, is what the answers before
  it showed. Only a call that nobody saw answered leaves that open.
- Every answer to a write has the write id, checksum, line and author that are in the files. A stale
  answer has a version that came after the one the call named. A detailed read has the text of one
  version, with the write and author of each line, and never an older one than the session knew or
  than a write that anybody had been told of when it asked.
- A note begins as the call that created it says, and each write added its line and nothing else.

## What it found

No write was lost, doubled or credited to the wrong worker, and the history was whole after each
restart. Things to know:

- **Racing workers come back together.** All that were too late read the same new version and race
  again, and about one lands in each round. Seven workers took 28 writes in nearly every run. With
  two writes each, five of the seven usually ended `not written`.
- **The history names writes that never landed.** The log entry is made before the note, and a
  commit names every entry it adds. In five of the ten states of a half-made write, a commit names
  one whose line is not in the note. An `Exograph-Write` line does not prove that a write landed.
- **In the portable build, search does not lag.** A session builds its index of notes anew on the first
  read or search after a write. That call is slow instead, and then a short deadline is what fails.

## Latency

One run of 2026-12-25 with the release build and `--rounds 10`, on a shared 64-core virtual machine that
was more than half busy with other work. All workers start a round at once. Times are in
milliseconds: for one call of `note_append`, and from a worker's first write until its line landed.

| Workers | Notes | Writes sent | One write: median, p95, max | Until landed: median, p95, max |
|---|---|---|---|---|
| 1 | one each | 10 | 17, 24, 24 | 17, 24, 24 |
| 2 | one each | 20 | 31, 41, 60 | 31, 41, 60 |
| 4 | one each | 40 | 45, 89, 155 | 45, 89, 155 |
| 8 | one each | 80 | 80, 192, 236 | 80, 192, 236 |
| 16 | one each | 160 | 174, 338, 435 | 174, 338, 435 |
| 1 | one | 10 | 18, 32, 32 | 18, 32, 32 |
| 2 | one | 30 | 17, 34, 34 | 36, 43, 57 |
| 4 | one | 100 | 17, 29, 110 | 61, 140, 206 |
| 8 | one | 359 | 23, 69, 110 | 162, 350, 391 |
| 16 | one | 1333 | 25, 61, 581 | 472, 1506, 1829 |

Writes run one at a time over the whole server (7.4), and each is flushed to disk, so the wait grows
with the number of workers. On one note the number of calls grows too, by about half the square of
the workers. In the vault of 4,001 notes, the first read after a write took about 0.8 s, and one with
nothing changed about 0.1 s. The numbers move with the load: on the same machine with twice as much
to do as it has cores, medians were up to twelve times as long.

These are measurements, not limits. Nothing is judged by its time, except that a delivery must end
when its policy says.

## For the Factory adapter

What an adapter that delivers approved handoffs has to deal with. All of it is tried here but the
last row and the write cut short behind `internal`, which are in
[`eval/interrupted_writes/`](../interrupted_writes/README.md).

| Case | What the server does | What the adapter should do |
|---|---|---|
| A note name without `.md`, such as `issues/7.jsonl` | `invalid_argument` on `note` | name notes `*.md` |
| Two adapters create the same note | the second gets `invalid_argument` on `title`, not `stale_checksum` | treat it as "changed", and read again |
| More workers on one note than writes allowed | `stale_checksum` each time | allow as many writes as workers, or use one note per worker |
| The answer is lost | nothing more | read in the same session; never write again unseen |
| The adapter gives up while its write waits | the write may land later | report `unknown`; deliver again with the same marker |
| The credential is revoked after a lost answer | `401` | report `unknown`; another reader of the vault can look |
| The owner leaves the team after a lost answer | `read`: `not_found`; `note_append`: `refused` | report `unknown`; do not conclude that the note is missing |
| The queue delivers one attempt to two adapters at once | the line lands once | trust only `written` and `found` |
| The same attempt under another worker's credential | takes it as another author's line | stop: `conflict` |
| The note has more than 2,000 lines | `read` says `truncated: true` | conclude nothing; keep notes short |
| The note is over 8 MiB | `read` says `not_found`, and only the message says why | do not take it for a missing note |
| A stamp, such as `(by:`, in the words | `invalid_line` | fix the text; a retry will not help |
| All workers share one credential | the 33rd session gets `429`, or an earlier one where the process may open few files | a credential for each worker; end sessions |
| The server restarts | the session is `404`, the credential still good | open a new session, then read |
| `internal` | nothing written, or a write cut short | read, as after no answer |
| Someone deletes the line by hand | nothing | it is written again; a journal of delivered attempts prevents that |

A local journal and a lock, as an adapter may keep, stop its own repeats. They do not stop another
machine, and they are not the server's guarantee.

## What it does not show

- One machine, one server process on a root, and one file system. Two servers on one root are not
  tried, nor is a proxy that sends requests twice by itself; the late request is the nearest case.
- Processes die here, not machines: what the disk keeps after a power loss is not tested.
- TLS, and proxies with rules of their own. [`examples/hosted-smoke/`](../../examples/hosted-smoke/README.md)
  checks a deployment.
- A run across midnight in UTC is judged for both days. A run across the end of a month is not tested.
- The workers follow a fixed rule. Whether a model would is another question.
- Seven stdio writers are in [`eval/writers/`](../writers/README.md).
