# Rust audit, tier P1: findings (December 2026)

| | |
|---|---|
| Commit audited | `b0ae803` (`b0ae8038e429cfeb6cd69fb8a79e338d108e4bf5`), the tip of `main` after pull request 16 merged `p0-fixes`. |
| Branch the audit files are on | `audit-p1`, made from that commit. No product code, lint setting or dependency was changed. |
| Date | 2026-12-14 |
| Specification | [`rust-audit-spec.md`](rust-audit-spec.md), tier P1 (checks 1.1 to 1.13) |
| Tools | rustc and cargo 1.100.1, clippy 0.1.100, git 2.39.5, Python 3.9.6, cargo-mutants 27.1.0, cargo-nextest 0.9.152, cargo-fuzz 0.13.2, and a nightly rustc 1.102.0 (2026-12-13) for fuzzing only ([`versions.txt`](2026-12-p1-evidence/versions.txt)). The property tests use proptest 1.12.0 and proptest-state-machine 0.9.0, inside a separate harness package. |
| Agents | 43, all on Opus 5.5: 1 that prepared the tools and ran `run-p1.sh`, 21 auditors, and 21 refuters (one for each auditor, since every auditor raised a finding). This file was written afterwards from their structured results. |
| Raw counts | [`counts.tsv`](2026-12-p1-evidence/counts.tsv), written by [`run-p1.sh`](run-p1.sh) |
| Evidence | [`2026-12-p1-evidence/`](2026-12-p1-evidence/): one table per auditor with every hit classified, the mutation outcomes, the fuzz run logs and the stack samples |
| Reproducers | `tests/audit_p1_<tag>.rs` (21 files), [`reproducers/2026-12-p1/`](reproducers/2026-12-p1/) (12 scripts), and two harness packages: [`harness/2026-12-p1-fuzz`](harness/2026-12-p1-fuzz) and [`harness/2026-12-p1-props`](harness/2026-12-p1-props) |
| Platform | macOS on Apple silicon (Darwin 24.6.0 arm64, APFS). Several auditors also ran their tests in an Ubuntu 24.04 container. Nothing was run on Windows. |

## Terms used here

The audit is written for an owner who does not read Rust. These terms come up often:

- **Runtime thread.** Both servers use tokio, a library that runs many network tasks on
  few threads by switching between tasks whenever one has to wait. Exograph's servers
  give tokio exactly one thread (the `current_thread` flavour). Anything that blocks
  that thread, such as waiting for a lock or reading many files, makes every other
  request wait too.
- **spawn_blocking.** tokio's way to move blocking work onto a separate pool of threads,
  up to 512 by default, so that the runtime thread stays free. Every tool call runs this
  way.
- **Mutex, lock.** An object only one thread may hold at a time. The others wait.
- **Session.** One MCP conversation. Over stdio (standard input and output) there is one
  client and one session. Over hosted HTTP each client opens its own sessions with a
  bearer token.
- **Credential exchange.** `POST /credential/exchange` trades a token for a new,
  shorter-lived token for an agent that acts for the token's holder.
- **File descriptor.** The handle the operating system gives a process for each open
  file or connection. A process may hold only a limited number, often 256 or 1,024.
- **Quadratic.** Cost that grows with the square of the input: twice the input, four
  times the work.
- **Mutant, mutation testing.** cargo-mutants makes one small deliberate change to the
  code, such as `>` into `>=`, and runs the tests. If a test fails, the mutant is
  "caught": some test pins that behaviour. If every test passes, the mutant is "missed":
  nothing would notice that change if someone made it by mistake.
- **Fuzzing.** Feeding a function millions of generated inputs, steered towards inputs
  that reach new code, while looking for crashes, hangs and wrong answers. Here it is
  done with cargo-fuzz (libFuzzer).
- **Property test, state machine test.** proptest generates random sequences of
  operations, runs them against the real server and against a small model, and compares
  the two after every step. When they disagree, it shrinks the sequence to a short one
  that still fails.
- **Panic, catch_unwind.** A panic is Rust's way of stopping one thread on a bug.
  `catch_unwind` catches it so that only one call fails. That works only while panics
  unwind, which is the default; a build with `panic = "abort"` turns every panic into a
  crash of the whole process.
- **Signal, process group.** SIGTERM and SIGINT ask a process to stop; SIGKILL stops it at
  once. Ctrl-C in a terminal sends SIGINT to the whole foreground process group, which
  includes the git processes the server started.
- **Index, catalog, shard, vault pass.** The derived SQLite files under `index/`. The
  catalog holds the notes and the list of repositories; each repository has its own
  shard. A vault pass rebuilds the notes part of the catalog.
- **Write log.** The append-only record under `.exograph/writes/` of every `note_append`:
  its write id, its session and what the writer had read.
- **Reproducer, refuter.** A reproducer is a failing test, script or exact command that
  shows a finding through a real surface. A refuter is a fresh agent that saw only the
  claim and the reproducer and tried to show the claim wrong.

Finding ids in this file are P1's own. Ids from the P0 audit are written with "P0" in
front, for example P0 H-20.

## The result in plain language

**All thirteen checks fail.** The failures are about availability, unbounded work and
untested code. The properties that protect stored notes held under heavy attack:

- **No write was lost, torn or doubled under load.** Stress runs through all three ways
  in (in-process sessions, several stdio servers on one root, and hosted HTTP) landed
  1,693, 546 and 206 writes, beside 7,432 deliberately broken connections. Every write
  id was logged exactly once and, on the hosted server, committed exactly once. No
  caller ever hung (check 1.2).
- **Cancelling a write never cut it in half.** 730 writes were abandoned midway over
  HTTP and stdio (hang-ups at eight different moments, half frames, cancels, end of
  input), and 140 more were stopped by signals. Every
  note was either unchanged or whole, and every log formed one unbroken checksum chain
  (check 1.3).
- **Tool answers are deterministic.** 51 calls on a fixed root gave identical answers in
  40 of 40 runs on macOS and 40 of 40 on Linux, byte-identical between the two systems
  except one timestamp field in `status` that is a clock by design (check 1.11).
- **Fuzzing found no crash, hang or leak.** Five targets ran 10 clean minutes each,
  2,257,599 inputs in total. No answer ever contained text from a vault the caller could
  not read (check 1.10).
- **A model of the server agreed with the server** in 512 random cases of 15,356 steps:
  reads round-trip, refused writes change nothing, the index equals a scan of the files,
  and no write lands outside its vault (check 1.9).
- **The HTTP front door holds.** It binds to loopback unless told otherwise, every route
  and method needs a token, a token is never taken from a URL or written to a log, and
  forwarded-for headers do not fool the rate limiter (check 1.13).
- **The index follows large changes.** A git checkout of 500 changed notes, a deleted
  and recreated vault folder, and 2,500 quick edits all converged within about 2
  seconds (check 1.6).

No finding lets a caller read another vault or write outside one, and none corrupts the
text of a note. What fails falls into six groups:

1. **One client can freeze the hosted HTTP server (S-1).** When a client sends a second
   tool call in a session that already has one running, the server waits for the
   session's lock on its only runtime thread. Every other client, and even requests
   without a token, then wait as long as the first call runs: 111.9 seconds in one
   measurement. An ordinary MCP client that makes parallel tool calls triggers this by
   accident. **This is the most important finding of P1, and the fix is about 20 to 60
   lines.**
2. **The hosted server has no ceiling on sessions, credential exchanges or blocking
   threads (S-2 to S-5).** A token holder can open sessions until the server runs out of
   file descriptors and refuses every good token, or grow the credential store until
   each exchange stalls the server for seconds.
3. **Some work grows without a cap (U-1 to U-5).** A long path glob costs minutes of
   CPU, a common word in a note search can take gigabytes of memory, and a note with
   very many links on one line stalls indexing and writes for everyone. The first two
   need only an ordinary tool call.
4. **Stopping the server is not clean (checks 1.3 and 1.4).** There is no handler for
   SIGTERM or SIGINT. A stdio server exits 5 seconds after its client closes standard
   input even if a write is still running (C-1). A git lock left by an interrupted
   hosted commit stops all later commits of that vault (S-7).
5. **Some states leave the index stale for good (check 1.6),** and some answers are wrong
   in small ways: the 256 KiB answer cap can be passed (C-2), credit for identical
   writes in the same second can go to the wrong write (C-3), a NUL byte in a search is
   called a server fault (C-4).
6. **The tests and the release settings have gaps.** Mutation testing could run only 729
   of 2,589 mutants. Among them it found ten behaviours no test pins, the most important
   being the check that keeps a token from naming a file outside `credentials/` (T-1).
   Three timing tests fail on a loaded machine (T-2). The lock order, the panic setting,
   lint reasons and the toolchain are not written down (H-1 to H-5).

**Numbers.** 21 auditors classified 3,128 command hits and raised 52 findings. Each
finding then went to a fresh refuter. All 52 were reproduced, none was refuted and none
was left undetermined. The 52 collapse into **42 distinct findings**, because several
auditors found the same defect. "Reproduced" needs three qualifications, all recorded
in the entries below: one shipped reproducer passed in the refuter's run, and the defect
rests on the refuter's own profile instead (S-3); several refuters judged the reach or
the severity lower than the auditor did; and for three findings the refuter showed that
a recorded decision or the contract already covers the behaviour (C-3 in part, C-5,
C-10), so they question the decision or the contract rather than expose a hidden bug. 51
hypotheses remain unconfirmed and are listed separately.

**What I would do first** is under [Recommended order](#recommended-order), followed by
the decisions only the owner can make.

## Result per check

"Pass column" means the spec row's Pass column, taken literally.

| Check | Result | Why, in one line | Findings |
|---|---|---|---|
| 1.1 Blocking on the async runtime | **Fail** | Tool work runs off the runtime thread, but the session lock and the credential exchange's file work run on it, and nothing bounds the blocking pool. tokio-console was not run, so its clause is undetermined. | S-1, S-4, S-5 |
| 1.2 Locks and poisoning | **Fail** | No lock is held across an `.await`, the locks nest in one order without a cycle, and stress found no deadlock or lost write. The order and the poison policy are written nowhere, and S-1 is a lock taken in the wrong place. | S-1, H-1 |
| 1.3 Cancellation | **Fail** | HTTP hang-ups, MCP cancels and signals never tear a write. Stdio exit after end of input abandons a running write, a kill can misplace credit, and a stale git lock stops hosted commits. | C-1, C-3, S-7 |
| 1.4 Detached tasks, panics, shutdown | **Fail** | Panics never stop indexing for good, and end of input shuts stdio down cleanly. There is no signal handler, no final hosted commit, no pinned panic setting, and a slow reader can get half an answer with exit status 0. | U-6, C-9, C-10, H-2 |
| 1.5 Unbounded channels and fan-out | **Fail** | Channels, caches, connections and rate-limit maps are bounded. Hosted sessions and credential exchanges are not. | S-2, S-3, S-4 |
| 1.6 Change detection | **Fail** | There is no file watcher; a 1 to 5 second poll replaces it, and every case the spec names converges within about 2 s. Four reachable states never converge, and no periodic rescan exists. | S-6, C-6, C-7, C-8 |
| 1.7 Input and content limits | **Fail** | Unknown fields are refused everywhere and numbers, regexes and request bodies are bounded. Path globs, repeated sources, links per line, search hits and write-log lines are not, and the answer cap can be passed. | U-1, U-2, U-3, U-4, U-5, C-2, C-4, C-5 |
| 1.8 Tests that assert nothing | **Fail (partly run)** | 729 of 2,589 mutants were run in the time box. The path, glob, redaction and reach code is well pinned. Ten behaviours are not, and three timing tests make results unreliable under load. One shard of four is undetermined. | T-1 to T-10 |
| 1.9 Sequence-level property tests | **Fail** | The wide run passed all four properties. A narrow run shows that credit for identical writes from two sessions in one second can go to the wrong write. | C-3 |
| 1.10 Fuzzing | **Fail (narrow)** | Five targets, 10 clean minutes each, no crash, hang or leak, corpora saved. A NUL byte in a search gets a server-fault code, and a scaling probe found the quadratic link cost. | U-3, C-4 |
| 1.11 Nondeterministic output | **Fail (narrow)** | Tool answers are identical across 80 runs on two systems. One diagnostic list on stderr follows directory order, and the suite's own verdict changes under load. | C-14, T-2 |
| 1.12 Lint and CI configuration | **Fail** | No blanket allows; CI denies warnings, uses `--locked` and pins 1.100.1. No lint requires a reason on an allow, no file pins the toolchain locally, and three allows are stale. | H-3, H-4, H-5 |
| 1.13 HTTP transport | **Fail (narrow)** | Loopback by default, a token on every route, no token in URLs or logs, forwarded headers not trusted. Host checking is partial and Origin is never checked; both matter only as a second line of defence behind the token. | C-11, C-12, C-13 |

## Findings, grouped and ranked

The groups are: **S** for stalls and lost availability, **U** for unbounded resource
use, **C** for correctness, **T** for test quality and **H** for release hygiene. Within
a group, the findings the most people can trigger, with the largest effect, come first.

"Who can trigger" uses these levels, from widest to narrowest:

- **Any caller**: anyone who can make a tool call over any transport, including an agent
  that a prompt in its input has turned against its user.
- **Any HTTP client with a token**: anyone holding a valid credential for the hosted
  server. On loopback that is a local client; with `--allow-remote` it can be remote.
- **Vault content**: anyone who can put a file in a vault the server indexes, for
  example by pushing to a shared vault's repository.
- **Filesystem state or the operator**: the person who runs the server, a local process,
  or a cleanup job.
- **Load or timing**: only a heavily loaded test machine, or the clock.
- **A future change**: test gaps. The code is correct today; nothing would notice if a
  later change broke it.

Every finding's reproducers are listed in
[Appendix A](#appendix-a-raised-findings-and-their-reproducers). The refuters' notes on
severity are given wherever they changed the picture.

### Stalls and availability

**S-1. A second tool call in a busy session blocks the server's only runtime thread.**
Raised as P1-01a-1, P1-01b-1 and P1-02a-1; three auditors found it independently. Who
can trigger: over HTTP, any HTTP client with a token; over stdio, the one client, and
only to its own cost. When a tool call arrives while another call of the same session is
running, `call_tool` takes the session's mutex on the runtime thread (`note_client`,
`src/mcp/server.rs:158`, reached from line 194; a failed call does the same at line 225).
The running call holds that mutex inside `spawn_blocking` for its whole length, so the
runtime thread waits and serves nothing else. Measured on a loaded machine with a debug
build: another HTTP client's `status` call waited 111.9 s behind one client's long
search; a request with no token, which should get a 401 at once, waited 11 s; over stdio
a ping waited 64.8 s. A stack sample shows the runtime thread waiting on that mutex in
every sample. One refuter changed only that lock to a non-waiting `try_lock`, and the
stall disappeared. The behaviour contradicts `docs/CONTRACT.md` row 83 ("one slow call
holds up only its session") and `docs/ASSUMPTIONS.md` lines 1436 and 2949. The refuters
agree the HTTP case is serious and not overstated: a token holder can keep the whole
server frozen by repeating the pair. They differ on how easily a client makes the first
call slow. One notes that the test gets its slow call from a second writer holding
`<root>/.lock`, which a client cannot easily arrange. Another notes that a `diffs` search
for text that matches nothing ran 7 to 12 s, and that an ordinary client making parallel
calls hits the stall by accident. Over stdio the reach is overstated: only that client's
own pings and cancellations wait, and the indexer thread keeps running. **This is the
most important finding of P1.**

**S-2. Nothing limits the number of hosted MCP sessions.**
Raised as P1-05-1. Who can trigger: any HTTP client with a token. A session ends only on
DELETE or after 300 s without activity. Each session costs about 106 KiB of memory (debug
build), and once it has run a tool it keeps 2 file descriptors open for its catalog
connection. Under a limit of 256 descriptors, one credential opened 127 sessions (124 in
the refuter's run). After that the server could not open credential files, so every
client's good token got 401 until the sessions expired. Without tool calls, 2,000
sessions raised resident memory from about 21 MB to about 233 MB. The refuter agrees and
adds that the lockout depends on the descriptor limit: with 1,024, a common default, it
takes about 500 sessions that have each run a tool. "Exhausts memory" is slightly
overstated: memory is bounded by the rate of opening times 300 s times about 100 KiB,
which is still hundreds of megabytes at modest rates.

**S-3. Opening a session costs time that grows with the square of the live sessions, on
the runtime thread.**
Raised as P1-05-2. Who can trigger: any HTTP client with a token that keeps thousands of
sessions alive. For each new session, `src/mcp/http.rs:517-528` copies every live session
id into a list and then checks every entry of the session map against that list, under a
mutex on the runtime thread. The auditor measured a median open of 2 ms at 100 to 200
live sessions and 60 ms at 2,400 to 2,500. **The shipped reproducer test passed in the
refuter's run** (35.3 ms against 51.5 ms, inside the test's own threshold of four
times), so it does not reliably fail. The refuter confirmed the defect another way: in a
release-build benchmark one open took 1.1 ms at 1,000 sessions, 67 ms at 10,000 and
965 ms at 20,000, and a profile of the runtime thread put 98% of its samples in that
loop. The refuter rates it medium: it needs several thousand live sessions, opened
concurrently. It shares S-2's cause; a session cap, or a hash set instead of the list,
removes both.

**S-4. Credential exchanges fan out without a total limit, and each one scans every
credential file on the runtime thread.**
Raised as P1-01a-3 and P1-05-3. Who can trigger: an HTTP client with a token whose
identity the configuration lets at least one agent act for. `POST /credential/exchange`
runs on the runtime thread. Before it reads the request, it lists and parses every file
in `credentials/`, and then it writes and flushes a new one. The limit of 10 exchanges a
minute is counted per credential, and an exchanged credential may exchange again, so one
credential with three agents made 1,112 credential files in about two minutes. Those
files stay for about two hours. A burst of 100 refused exchanges then stalled another
session's ping for 11.1 s and 16.3 s (debug) and 42.5 s (release, machine at load about
90); in the refuter's release run the stall was 3.2 s. The median exchange grew from
10 to 25 ms at the start to between 108 and 148 ms. The refuters add that the fan-out stops at the
configured chain length (at most 8) and the agents allowed, and that the limit is per
60-second window, so each credential can exchange about 600 times in its hour: the reach
is if anything understated. The effect is a server that stalls for seconds per burst and
a growing directory, not a lockout.

**S-5. Waiting writes can take every blocking thread and starve other sessions' calls.**
Raised as P1-01a-2. Who can trigger: an HTTP client with a token allowed to write, but
only while some other write is slow, for example because a second process holds
`<root>/.lock` or a hosted commit takes long. Every tool call goes to `spawn_blocking`,
bounded only by tokio's 512 threads. Hosted writes run one at a time behind one global
lock, and a waiting write keeps its thread after its client hangs up. 560 such writes
raised the server's threads from 3 to 515, and another session's `status` call got no
answer within 10 s. Pings and 401 answers still came at once, because they do not need a
blocking thread. The refuter calls the claim somewhat overstated: without an outside slow
write, 560 writes in a row never queued (38 threads, reads prompt). The attacker has to
time the flood to an outside slow write.

**S-6. One unreadable note or folder in any vault stops indexing of every vault.**
Raised as P1-06-2. Who can trigger: filesystem state, meaning the operator, another
local user on a shared host, or a vault that is the root of its own ext4 volume (its
`lost+found` folder is unreadable). Not a tool call. One vault pass rebuilds all vaults
in one transaction. It fails on the unreadable entry and is rolled back, on every tick,
with a log line each time. Ten seconds after a mode-000 file appeared in one vault, a new
note in another vault was still not found. Repositories go on being indexed. Search,
note lists and status counts for every vault stay at the last good pass, and clients are
not told. The refuter confirms it and corrects a detail: the change summary skips only
unreadable folders silently, not unreadable files.

**S-7. A git lock left by an interrupted hosted commit stops every later hosted commit
of that vault.**
Raised as P1-03b-2. Who can trigger: the operator, by accident, when a stop reaches git
while it holds `.git/index.lock`: Ctrl-C, a service manager's SIGTERM to the group,
SIGKILL, the out-of-memory killer, a container stop. That window is about 50 ms of each
commit tick. No client can cause it. From then on the server logs "could not commit
vault ..., will retry" on every tick and never commits, while `note_append` goes on
answering "written" and no tool reports a problem. The writes stay on disk and in the
write log; only the vault's git history stops, which contradicts contract 7.7. The
refuter rates it moderate and notes that it is not fully silent: the server writes a
clear line naming `index.lock` to standard error on every tick. The auditor's final
300-round run did not happen to hit it; the dedicated script and the Rust test do. The
P0 spec row 0.6 also says such a lock must never be deleted blindly, so a fix needs a
staleness test, not plain deletion.

### Unbounded resource use

**U-1. A path glob of any length is accepted, and matching costs its length times the
number of files.**
Raised as P1-07a-1. Who can trigger: any caller. The `path` glob has no maximum length
in the contract or the code. `path_glob_match` (`src/util.rs:815`) splits the pattern
again for every file and fills a table of pattern segments against path segments. In a
release build over a 3,000-file repository, a 120,001-byte glob cost 9.87 s of CPU
against 0.26 s for `src/**/*.rs`. A 3.8 MB glob over stdio took 301.54 s on `search` and
1,289.62 s on `history log`. Each answer was empty. The refuter measured linear growth
with the file count (6.65 s of CPU at 1,000 files) and rates it as stated: CPU and a held
worker, no crash and no data exposure. Over HTTP it needs a token, and a call may be up
to 4 MiB.

**U-2. One note search keeps every matching line of every note in memory before it pages.**
Raised as P1-07b-2. Who can trigger: any caller who can read a vault, with ordinary vault
content. `search_found` (`src/vault/query.rs`) stores one record per matching line before
it sorts and cuts to `limit`. In a release build, 2,000 ordinary notes (23 MB of text)
peaked at 858 MB for a 4.8 KB answer, and `limit: 1` peaked at 895 MB. Ten notes of 4 MiB
took 3,310 MB and 52 s. The refuter measured about 3 to 4 KB per matching line and points
out the ceiling: about 30 to 40 times the note text the caller can read. It becomes
serious on large vaults (about 100 MB of notes and a common word give several GB), where
the operating system may kill the hosted server and every session with it.

**U-3. Wiki links on one note line cost the square of their number, in every vault pass,
every write of the indexing process, and every read of the note.**
Raised as P1-07b-1 and P1-10a-1. Who can trigger: vault content, for example a
teammate's push to a shared team vault, or a person's own tool. `note_append` alone
cannot write such a line (2,000 characters per line). `parse_line`
(`src/vault/parse.rs:304`, and the `code://` anchor loop at line 273) compares each new
link with every link before it on the line. Every vault pass parses every note of every
vault inside one catalog write transaction. In the process that holds the indexer lease,
each `note_append` waits for that pass before it answers, including writes to vaults the
planter cannot read, and each `read` of the note pays the cost again. In release builds,
200,000 links on one line made `sync` use 6.3 s of CPU against 0.26 s with one link per
line; 400,000 took 55 s against 1.65 s in one run and 174.6 s against 4.0 s in the
refuter's run on a loaded machine. A note at the 8 MiB limit did not finish a pass within
30 minutes; the refuters did not repeat that, and estimate 5 to 50 minutes from the
measured curve. Both refuters confirm the cause in a profile. Both scripts print "no
defect" or "not reproduced" at small sizes (100,000 and 50,000 links), because their
thresholds sit at the edge there; at their default sizes they reproduce.

**U-4. A write-log line is read into memory whole, on every vault pass.**
Raised as P1-07b-3; it confirms P0 hypothesis 8. Who can trigger: vault content, meaning
a file under a vault's `.exograph/writes/`, delivered by git into a shared vault in local
mode or placed by a local process. A sparse file costs the planter no disk space.
`read_log` (`src/vault/writelog.rs:394`) reads each line with no cap. A 1 GiB line made
`sync` peak at 1,544 MB, and `sync` still reported success. The refuter adds that a cap
per line is not enough: `read_log` keeps every entry, so the total size of the log is
unbounded too. Moderate to low: an insider or a local process.

**U-5. One observation may cite the same source any number of times.**
Raised as P1-07a-2. Who can trigger: any caller that may write the vault. `note_append`
has caps of 2,000 characters on text and 500 on each field, but no limit on the number of
sources and no duplicate check. A call citing one source 8,000 times wrote one 96,061-byte
line, and the write log stored it again. This is what makes C-2 reachable through tool
calls alone. The refuter adds that the count is unbounded with distinct sources too, if
that many source notes exist, so refusing duplicates alone would not bound a line.

**U-6. A signal during a first clone orphans git, which leaves a full repository copy in
`mirrors/` for good.**
Raised as P1-04-1. Who can trigger: whoever sends SIGTERM or SIGINT to the server's own
process id during a clone, such as `kill <pid>`, or a supervisor or MCP client that
signals only its child. The server has no signal handler, so its own shutdown, which
stops git and removes the clone folder, never runs. git finishes into
`mirrors/<id>.cloning-<pid>`, and a later server removes only a leftover named with its
own process id. Each interruption leaks one full copy. The refuter rates the reach as
overstated: Ctrl-C in a terminal, systemd's default stop and `docker stop` signal the
whole process group, so git dies too and cleans up; the refuter tested this and it did
not reproduce. The effect is disk space only. The same cleanup gap would also leave a
partial folder after SIGKILL or a power loss.

### Correctness

**C-1. When a stdio client closes standard input, the server exits with a write still
running.**
Raised as P1-03a-1. Who can trigger: any stdio client that closes standard input, which
is how MCP clients end a session, while a `note_append` is still running about 5 s later.
In practice that means another writer holds `<root>/.lock`. rmcp, the MCP library, waits
a fixed 5 s for running calls, then the server waits only for its indexer and exits with
status 0. Nothing waits for the tool call's thread. A timing sweep found every outcome:
the write never ran; it landed and was never answered; a log line exists without its
note; a temporary file was never renamed. The refuter rates it moderate and corrects the
auditor's comparison with P0: since the P0 fixes, hosted commits leave such temporary
files out, and the write-log checksum chain treats a log line without its note as a
failed write. What remains is a write lost, or landed without an answer, after a clean
exit with status 0. A second auditor found another trigger with no outside lock: a write
queued behind the server's own indexer, with an 8 MB note in a debug build, was dropped
in 10 of 10 rounds (a release build wrote all 10).

**C-2. `read` at `detailed` can return more than the 256 KiB answer cap while saying
`cut: true`.**
Raised as P1-07a-3. Who can trigger: a writer of a vault, through U-5 or by editing a
note by hand; every reader of that note at `detailed` then gets the oversized answer.
`fit_answer` (`src/mcp/support.rs:619`) shortens only strings under text, body,
signature and subject, then trims the longest list but always keeps one item. One line's
sources, unsourced marker and pointers are never shortened. Answers of 264,982 and
300,942 bytes were returned, against contract 3.2.

**C-3. Credit for identical writes in the same second can go to the wrong write.**
Raised as P1-03b-1, P1-09-1 and P1-09-2. Who can trigger: nobody chooses it; it takes
timing. The write log orders entries within one wall-clock second by their random
session id, not by the order they were written. Two cases follow.
(a) A write is abandoned between its log line and its rename (a kill, a crash, a failed
rename, or C-1). The client retries with the same lines from another session of the same
chain within the same second, and the retry lands. The index gives the line to whichever
entry sorts last, so about half the time it credits the abandoned write: 4 of 11 retries
on macOS, 23 of 55 on Linux, and 5 of 10 in the refuter's run, where the split matched
the session ids exactly. `links` then shows the line's author as having read what only
the abandoned attempt read.
(b) Two sessions of one chain append the same line to one note in the same second. The
write ids and read sets of the two copies are swapped, and each write's own answer
disagrees with the index.
In both cases the author and the text are right; only the write id, session and read set
shown for the line are wrong. The refuters rate it low. For (a) they note that
`docs/ASSUMPTIONS.md` line 1121 records this exact case as "Left open", and a code
comment at `src/vault/index.rs:888-890` accepts it. **So for (a) the finding is that
contract rule 73 and the retry clause of 5.2 promise more than the recorded decision
delivers; it is a contract question, not a hidden bug.** Case (b) is not recorded
anywhere. The reach is narrow: a real recovery after a crash often takes more than a
second, and then the credit is right.

**C-4. A NUL byte in a words-mode note search is answered as a server fault.**
Raised as P1-07a-4 and P1-10b-1; the fuzzer found it on its own. It was P0 hypotheses 51
and 54. Who can trigger: any caller, with `\u0000` in `search.query`. `fts_terms`
(`src/vault/query.rs:777`) puts each word inside a quoted phrase for SQLite's full-text
search (FTS5), whose query parser stops at the NUL and reports "unterminated string". The
call fails with code `internal`, which is meant for server faults, instead of an answer
or `invalid_argument`; a search over the default scope fails as a whole. Low. The refuter
corrects one consequence: no code hits are lost, because a code search in words mode
needs every word, but partial note matches are.

**C-5. A note over 8 MiB is answered as "not found", and no tool reports that it was
skipped.**
Raised as P1-07b-4. Who can trigger: vault content. `read` and `links` answer
`not_found`, which contract 3.3 defines as "no such note", while `note_append` to the
same path answers `refused` because the note is too large. The skip is counted only in the
catalog, where `status` and `sync` do not show it. The refuter shows that the
`not_found` answer is a recorded decision (`docs/ASSUMPTIONS.md`, "Reading a note", line
1200; also lines 1138 and 2692-2693). **So the finding is about the contract's wording,
the disagreement with `note_append`, and the missing count in `status`, not about a
hidden bug.** Low.

**C-6. A repository shard deleted under a running server is never rebuilt.**
Raised as P1-06-3. Who can trigger: the operator or a cleanup job that deletes one file
under `index/`, trusting that the index is derived. `docs/ARCHITECTURE.md` says the index
can be deleted and rebuilt, and deleting all of `index/` is handled. Deleting one shard
is not: code search, symbol, map and history for that repository answer `not_indexed`
until upstream moves or the server restarts, while `status` calls the repository behind
and nothing acts on it. Medium or low.

**C-7. In a root without repositories, a catalog deleted under the running server stays
empty.**
Raised as P1-06-4. Who can trigger: the operator, deleting the catalog file to force a
rebuild in a root with vaults only. The indexer compares the vault summary only with its
copy in memory, which has not changed. Every client sees an empty, healthy-looking
memory until some note changes or the server restarts. Low.

**C-8. A same-size edit that keeps the old modification time is never re-indexed.**
Raised as P1-06-1. Who can trigger: filesystem state, a tool that rewrites a note with
the same byte count and puts the old modification time back. The vault summary looks at
path, size and modification time only. Search then misses both the old and the new words
of that note until something else changes. The refuter rates it low or a nit: `rsync`,
named by the auditor, compares size and time itself and never produces this state; `cp
-p`, `tar` or a restore do only when the times match to the nanosecond.

**C-9. After end of input, a client that reads slowly gets half an answer, and the
server still exits with status 0.**
Raised as P1-04-3. Who can trigger: a batch or pipeline client that closes standard
input and does not read standard output for 5 s, with an answer larger than 64 KiB.
rmcp stops after its 5 s wait, cutting the frame, and the server reports success. Low:
interactive clients read continuously; the misleading exit status is the real problem.

**C-10. Stopping a hosted server with a signal leaves its last acknowledged writes
uncommitted.**
Raised as P1-04-2. Who can trigger: the operator or a service manager, on every deploy
or reboot. The commit thread is a detached loop and the HTTP server has no shutdown path,
so writes from the last `commit_seconds` are not committed. No text is lost from disk.
The refuter rejects the auditor's reading of the contract: contract 7.7 says commits
happen "at most every `commit_seconds`", which caps their frequency, and it says
explicitly that at start the server commits writes made before a restart (row 77
repeats this). **So this is behaviour the contract anticipates; the question is whether a
clean stop should commit anyway, and what happens if hosted mode never runs on that root
again.** Low.

**C-11. In loopback mode, `POST /credential/exchange` skips the Host check that `/mcp`
has.**
Raised as P1-13-1. Who can trigger: an HTTP client that already holds a valid token; a
DNS-rebinding page has no token and gets 401 first. Only rmcp checks the Host header, and
only for `/mcp`. A request with a foreign Host and a valid token got 403 on `/mcp` and a
new token from the exchange. Low: a second line of defence. The refuter notes that the
dispatch is at `src/mcp/http.rs:444-446`, not the lines the auditor cited.

**C-12. `--allow-remote` turns Host checking off on every route, with no way to name the
allowed host names.**
Raised as P1-13-2. Who can trigger: any HTTP client with a token that reaches a server
started with `--allow-remote`. The code calls rmcp's `disable_allowed_hosts()`
(`src/mcp/http.rs:822`), and no flag or setting lists the names a deployment uses. The
refuter calls this a deliberate design choice, stated in the code comment, and rates it
low or informational. A side effect: in loopback mode, a proxy on the same host that keeps
the public Host header gets 403, which pushes operators towards `--allow-remote`.

**C-13. A foreign Origin header is never refused, in either mode.**
Raised as P1-13-3. Who can trigger: a browser page whose requests carry a valid token;
today no page can attach one, because the token is not a cookie and the cross-origin
preflight gets a 401 without CORS headers. The server passes rmcp's default
configuration, which checks Origin only when given a list. The refuter notes that the MCP
Streamable HTTP specification says servers must validate Origin, and that the test stops
at its first failure, so its `--allow-remote` half was shown by reading the code. Low.

**C-14. `exograph credential list` reports unreadable credential files in directory
order.**
Raised as P1-11-1. Who can trigger: anyone who can put files in `credentials/`. The
"skipped" lines on standard error come in the order the filesystem lists them, which
differs between macOS and Linux. The credentials on standard output are sorted. Cosmetic.

### Test quality

**T-1. No test pins the check on a token's id, which is the only path check before a
credential file is read.**
Raised as P1-08d-1. Who can trigger: a future change. Four mutants survive the existing
tests: `is_id` replaced by `true` (`src/access/credential.rs:169`), and three `&&` turned
into `||`. With `is_id` gone, a token `exg_../vaults/ab_<64 hex>` makes `authenticate` read
`<root>/vaults/ab.json`; the refuter's probe showed such a planted file accepted as a
credential for a real person. So a regression here would let anyone who can place a JSON
file under the root, for example in a synced vault, forge a credential, and no test would
fail. The new tests in `tests/audit_p1_08d.rs` catch all four. The refuter notes that
"the whole suite" is loosely worded: the auditor ran 748 tests and the refuter 17 test
targets, and both missed all four. **The most important test gap to close.**

**T-2. Tests with wall-clock limits, and one that compares dates across midnight, fail
for reasons that have nothing to do with the code.**
Raised as P1-08a-3, P1-08c-3 and P1-11-2. Who can trigger: load or timing. Three unit
tests assert that work ends within 5 or 10 seconds: the blame limit test
(`src/git/mirror.rs:2601`), the pathological diff test (`src/history/diff.rs:729`) and the
trailer test (`src/history/trailers.rs:658`). `tests/audit_p0_04b.rs` compares two write
logs that carry the local date, so it fails when a run crosses midnight. The known P0
race (P0 H-20) and one unexplained `audit_p0_03b` failure added to the noise. The cost: in
the 08a shard, 11 of 383 unit-test verdicts and 8 of 13 whole-suite verdicts were mutants
counted as caught by such a failure. The blame test also broke an unmutated cargo-mutants
baseline. On macOS at load 35 to 85, the unchanged library suite failed in 10 of 14 runs.
The refuters confirm it and narrow the reach: it needs heavy oversubscription (load about
50 or more on 16 cores). At load 8 to 13, 5 of 5 runs passed; at the machine's ordinary
load both 5-second tests passed. Only the blame test failed in one refuter's runs, and the
diff test needed about 96 extra busy loops. Some lines the auditors listed are not
timing-sensitive at all. A test-infrastructure problem, not a product defect.

**T-3. No test pins how the server runs ssh for remote git commands.**
Raised as P1-08c-1. Who can trigger: a future change. All three mutants of
`ssh_command_is_free` (`src/git/mod.rs:497`) survive. Under one, a fetch runs plain ssh
without batch mode and time limits; under the others, the server's ssh command replaces
the operator's own. The new tests in `tests/audit_p1_08c.rs` catch all three. The refuter
says the runtime consequence is overstated: prompts are already suppressed, so a hang
needs a controlling terminal, and an unreachable host waits for the operating system's
connect timeout (1 to 2 minutes), not an hour.

**T-4. No test pins the 1,024-byte limit on a note path.**
Raised as P1-08b-1. Who can trigger: a future change. Three mutants of
`src/vault/append.rs:261` remove or shift the limit and survive. The refuter adds: under
them a longer path fails as `internal` on macOS, and on Linux it would be written. The
hostile-name tests that send long paths accept any outcome. The new tests in
`tests/audit_p1_08b.rs` catch all three.

**T-5. No test pins the version and parent checks of a credential file.**
Raised as P1-08d-2. Who can trigger: whoever can write `credentials/` (the operator), or
a future change. Under the two surviving mutants a file with `"v":2` or a parent of
`"../evil"` is listed as a credential. `authenticate` still refuses a bad parent. Low.

**T-6. No test pins that an unreadable credential store is an error, not an empty one.**
Raised as P1-08d-3. Who can trigger: filesystem state, or a future change. Under the two
surviving mutants, `credential list` hides unreadable files, `revoke` says `not_found` and
`prune` reports 0. Authentication is not affected. Low.

**T-7. The revocation state that `credential list` shows for exchanged credentials is
pinned only by chance.**
Raised as P1-08d-4. Who can trigger: a future change. The mutant `==` to `!=` in
`state()` (`src/access/credential.rs:455`) is caught or missed depending on the random
order of credential ids: with it applied by hand, the unit test failed 21 of 40 times
and the HTTP test 7 of 12. Serving is unaffected; an operator could read a wrong state.

**T-8. No test pins calendar dates outside 2000 to 2099.**
Raised as P1-08a-1. Who can trigger: a future change. Two mutants survive the whole
suite: the century term of `civil_from_days` and the "divisible by 400" leap-year rule
(`src/util.rs:210` and 220). Under them, commit times would print on the wrong day and
`2000-02-29` would be refused. The refuter narrows it: such a regression misprints about
two days a year (around 1 March) outside 2000 to 2099, not every date. Low.

**T-9. No test checks that a time with one wrong separator is refused.**
Raised as P1-08a-2. Who can trigger: a future change. With mutant `src/util.rs:255:22`,
`2026-01-01T10x00:00Z` is accepted. The refuter notes the reach is a little wider than
stated: the same parser reads credential expiry times and write-log times. Low.

**T-10. No test pins that `EXOGRAPH_GIT_TIMEOUT_SECONDS=0` means the default limit.**
Raised as P1-08c-2. Who can trigger: a future change, then an operator who sets the
variable to 0. Under the surviving mutant, 0 becomes a zero-second limit and no
repository is ever indexed. Low.

### Release hygiene

**H-1. The lock order and the poison policy are not written down.**
Raised as P1-02a-2 and P1-02b-1. Who can trigger: nobody at run time; a later change
could create a deadlock without knowing the order. The code follows one order (the
global write lock, then the session, then the vault set and the leaf caches) and
recovers poisoned locks. Spec row 1.2 asks for both to be documented. The refuters
agree, with two corrections: the session lock's doc comment
(`src/mcp/server.rs:76-77`) does explain its recovery, and the cache policy is not
uniform either (the regex cache recovers while two others skip). Low.

**H-2. No panic setting is chosen in any profile, and there is no panic hook.**
Raised as P1-04-4. Who can trigger: a packager who builds with `panic = "abort"`. The
three `catch_unwind` guards that keep one failing call from ending the server depend on
the default, and nothing pins it. The refuter calls it a hardening nit: the default build
is correct, and panics already reach standard error through the default hook and the
guards' own messages.

**H-3. No lint requires a reason on `#[allow]`, and none of the 12 allows gives one.**
Raised as P1-12-1. `Cargo.toml` has no `[lints.clippy]` table. This matters more once
the panic lints of P0 H-11 are turned on. Low.

**H-4. No `rust-toolchain.toml`: local builds use rustup's default while CI pins
1.100.1.**
Raised as P1-12-2. The refuter notes nothing differs yet, because 1.100.1 is still the
newest stable; the risk starts with the next release. Low.

**H-5. Three `#[allow]` attributes suppress nothing.**
Raised as P1-12-3. Changing every allow to `#[expect]` showed three unfulfilled:
`src/mcp/http.rs:840`, `src/vault/query.rs:1793` and `tests/vault_fixture/mod.rs:70`.
The refuter notes the last one is redundant, not inert, in two of three test crates. A
nit.

## Design options for each failing check, and my recommendation

The auditors wrote two to four options per check, with sizes and risks. They are
summarised here. Sizes are rough.

**1.1 Blocking on the runtime.**
(A) Never take the session lock on the runtime thread: record the client's name inside
the `spawn_blocking` closure and keep a copy of the root for the error path, about 20 to
60 lines in `src/mcp/server.rs`. Then put a semaphore (a counter that admits a fixed
number of calls, for example 16 to 32) in front of `spawn_blocking`, allow each session
one running and one queued call, and move the exchange's file work, `authenticate` and
`Config::load` into `spawn_blocking`. About 100 to 150 lines in all.
(B) A fixed pool of worker threads behind a bounded queue for every tool call and
credential operation, about 300 lines.
(C) A multi-thread runtime. It only hides the problem, because N blocked callers still
take N threads.
*Recommendation: the first step of A now; it closes S-1, and the three auditors' tests
become regression tests. The rest of A before hosted mode leaves preview (S-4, S-5).
Never C alone.* Add a `clippy.toml` with disallowed methods for `std::fs` and
`std::process::Command` in async code, so a regression is caught.

**1.2 Locks.**
(A) A short "Locks" section in `docs/ARCHITECTURE.md`: the order and the poison policy,
about 15 to 30 lines.
(B) A plus a debug-only check that panics in tests when the order is broken, about 60
lines.
(C) A plus a `clippy.toml` listing the standard mutex guard under
`await-holding-invalid-types`, about 5 lines.
*Recommendation: A and C.* S-1 itself is fixed under 1.1; making the session a tokio
mutex or using `try_lock` were also offered, and both are riskier or piecemeal.

**1.3 Cancellation.**
For C-1: (A) count running tool calls and, at end of input, wait for them to finish
(bounded by the 30 s write-lock wait plus a margin) before exiting, about 30 to 60 lines;
(B) with A, set a closing flag that a write checks after taking the lock, before its
first byte, about 20 to 40 lines; (C) wrap the stdio transport so rmcp does not see end
of input until running calls have answered, about 80 to 120 lines, medium risk because it
works around rmcp's fixed 5 s wait.
For S-7: (A) count failed commit ticks per vault and show them in `status`; (B) at start,
holding `<root>/.lock`, remove a vault's `index.lock` only if it is older than the
process, with a log line; (C) start the commit's git in its own process group.
For C-3: see 1.9.
*Recommendation: C-1 with A and B now; they are low risk and remove the half-made
outcomes. Take C only if delivering the answer matters, and ask rmcp upstream to make the
5 s wait configurable. S-7 with A and B, and C as a cheap extra.*

**1.4 Shutdown.**
(A) Handle SIGTERM and SIGINT by running the existing end-of-input shutdown, and give the
commit thread a stop that runs one last commit, about 80 to 120 lines. It needs tokio's
`signal` feature, which adds `signal-hook-registry` as a dependency.
(B) Before cloning, the lease holder removes every `<id>.cloning-*` leftover, not only its
own, about 15 lines.
(C) For C-9, document that a client must keep reading after it closes standard input,
and ask rmcp upstream for a configurable wait.
(D) Set `panic = "unwind"` explicitly with a compile-time check, and install a panic hook
that writes one `exograph:` line, about 10 lines.
*Recommendation: B and D now; A before hosted mode leaves preview, once the owner accepts
the dependency (see the decisions). A also settles C-10 if the owner wants a final
commit. C now.*

**1.5 Bounds.**
For sessions: (A) shorter idle timeout and a hash set, about 10 lines, which reduces but
does not bound; (B) A plus a cap per credential and in total, answered with 429 or 503,
50 to 100 lines; (C) B plus closing an idle session's catalog connection.
For exchanges: (A) prune on a timer off the request path, about 20 lines; (B) A plus
counting exchanges against the issued root credential and capping its live descendants,
50 to 80 lines and a contract note.
*Recommendation: B for both.*

**1.6 Change detection.**
(A) Skip and count an unreadable note or folder, and show the count in `status`, about
20 lines (S-6).
(B) Keep the last vault summary in the catalog instead of in memory, and count a missing
shard as behind, about 40 lines (C-6, C-7).
(C) Add the change time and inode to the summary, about 5 lines (C-8).
(D) A forced full pass every N minutes as a backstop.
*Recommendation: A, B and C. D only if a later audit finds another state the summary
misses.*

**1.7 Limits.**
For tool arguments: (A) caps in the contract and the validator: about 1,024 characters
and 64 segments for a path glob, about 20 unique sources per observation, and no control
characters in a query, small; (B) bound the output: compile the glob once per call, cap
the length of a written line, and give `fit_answer` a last guard that shortens any long
string or answers "too large"; (C) a work budget per call, large.
For file content: (1) fix each hot spot: compare a new link only with the last one, keep a
bounded top list in note search, skip over-long write-log lines, answer an over-limit
note with its own error and count it in `status`, about 150 to 300 lines; (2) explicit
work budgets per note and per search, written into the contract; (3) index vaults one at
a time, so a slow note delays only its own vault, large.
*Recommendation: arguments A plus the `fit_answer` guard from B; content option 1 plus the
search budget from option 2. Keep the per-call budget and option 3 for later.*

**1.8 Tests.**
(1) Make the suite trustworthy under load: replace wall-clock limits with counts of
work, give `audit_p0_04b` a fixed date, and fix the P0 H-20 race; one to two days.
(2) Move the new tests of `tests/audit_p1_08a.rs`, `08b`, `08c` and `08d` into the
crate's own tests; small, no change in behaviour.
(3) Add `.cargo/mutants.toml` and a CI job that mutates only the lines a pull request
changes (`--in-diff`).
*Recommendation: (1), then (2), then run the 1,860 mutants that were not run on an idle
machine (the write path, `index.rs` and the HTTP code first), then (3).*

**1.9 Property tests.**
(A) Order each note's log entries by their checksum chain before time: about 40 lines,
fixes case (b) of C-3 only.
(B) Keep a root-wide write counter under the existing write lock and record it in each
log line: 30 to 60 lines plus a contract note, fixes both cases exactly. It adds a field
to the v2 log format.
(C) Rewrite contract rule 73 to say which of two identical writes in one second gets the
credit is arbitrary.
*Recommendation: B, if the owner accepts the format addition; otherwise C, which matches
the decision already recorded for case (a).* Add the harness's 64-case run (about 80 s)
to CI.

**1.10 Fuzzing.**
For C-4: (A) treat a NUL and other control characters as word separators before building
the search phrase, about 5 lines; (B) refuse control characters in queries; (C) map any
search-engine error to `invalid_argument`, which would hide future bugs.
For U-3: (A) compare a link only with the last span, 10 to 20 lines; (B) cap links per
line; (C) skip the full rebuild when no file changed.
*Recommendation: A for both, plus a scaling test that compares n with 2n links.*
`run-p1.sh` should also build the harness fuzz package, not only look for `fuzz/`.

**1.11 Determinism.**
For C-14: (a) sort the unreadable list, 3 lines; (b) a sorted directory-listing helper
used wherever a listing can reach a message, about 30 lines, which also covers two
hypotheses. For T-2: (a) counts of work instead of time; (b) move timed tests to their
own job; (c) raise the limits to 30 to 60 s.
*Recommendation: (b) for C-14, or (a) if time is short; (a) for T-2, with (c) as a
stopgap.*

**1.12 Lint and CI.**
(A) A `rust-toolchain.toml` pinning 1.100.1, `allow_attributes_without_reason`, a reason
on each allow, and the three stale allows deleted, about 10 lines.
(B) A plus `allow_attributes`, so every allow becomes `#[expect]`.
(C) Adopt all of `docs/audits/proposed/`, which also closes P0 H-10 and H-11 but needs
hundreds of annotations. Its `[lints.rust]` table must first be merged by hand with the
existing one, or cargo fails with "duplicate key".
*Recommendation: A plus the `allow_attributes` line from B. C on its own schedule.*

**1.13 HTTP transport.**
(A) Check Host and Origin in exograph's own routing, before any path: loopback names and
the bound address by default, a repeatable `--allowed-host` flag instead of turning the
check off, and a 403 for any Origin header, since no browser client is supported; 80 to
120 lines.
(B) Keep rmcp doing the checks and add a small Host check on the exchange, 30 to 50 lines.
(C) Document that the bearer token is the only defence against DNS rebinding.
*Recommendation: A before hosted mode leaves preview. It does not block a loopback-only
release, because the token is a real barrier.*

## Recommended order

**Before anyone else depends on the hosted server** (small changes, each with a
reproducer ready to un-ignore):

1. S-1: no session lock on the runtime thread.
2. S-2 and S-3: a session cap per credential and in total, and a hash set.
3. S-4: prune off the request path, exchanges counted per issued credential.
4. U-1, U-5, C-4: input caps in the contract and the validator; C-2: the `fit_answer`
   guard.
5. U-3, U-2, U-4: the linear link check, a bounded top list in note search, the
   write-log line cap.
6. C-1: wait for running writes at end of input, and the closing flag.
7. S-6, C-6, C-7, C-8: skip and count unreadable entries, reconcile the index files.
8. T-1 and the other new tests moved into the suite; T-2: counts of work instead of
   clocks.

**Before hosted mode leaves preview:** S-5 (the semaphore), S-7 (failed commits visible,
stale lock removed at start), U-6 and C-10 (signal handling and clone cleanup), C-11 to
C-13 (Host and Origin), H-2.

**Hygiene, at any time:** H-1, H-3, H-4, H-5, C-14, C-9 (document and report upstream),
C-5 (contract wording and a `status` count).

**Structural, scheduled after the release:** the 1,860 mutants not run and a mutation job
in CI, a work budget per tool call, indexing one vault at a time, and a worker pool for
tool calls.

**Decisions only the owner can make:**

- C-3: add a root-wide write counter to the v2 log format, or rewrite contract rule 73
  and the retry clause of 5.2 to match the "left open" decision in
  `docs/ASSUMPTIONS.md` line 1121?
- C-5: keep `not_found` for a note over 8 MiB and change contract 3.3's wording, or give
  it its own error code?
- C-10: should a clean stop of the hosted server commit pending writes, or is "commit at
  the next start" enough?
- Signal handling (1.4 option A) needs tokio's `signal` feature, which brings in
  `signal-hook-registry`. Accept that dependency?
- C-12 and C-13: is the bearer token the only defence against DNS rebinding by design (to
  be written into contract 7.4), or should the server check Host and Origin itself?
- Contract additions the fixes need: maximum lengths and item counts in
  `docs/contract/tools-v2.json`, the exchange limit counted per issued credential, the
  answer for a session over the cap (429 or 503), and `status` fields for skipped notes
  and failed commits.
- Does the 256 KiB answer cap cover error answers too (hypothesis 25)?
- C-1: work around rmcp's fixed 5 s wait (1.3 option C), or wait for rmcp upstream?
- Where the remaining 1,860 mutants run: once on an idle machine, or in a CI job that
  costs CI minutes?
- Carried over from P0: is a local process that changes files under the root part of the
  threat model? It decides how much S-6, U-4 and hypothesis 28 matter.

## Denominators

Each auditor classified every hit of its check's commands as an input-reachable defect,
an internal invariant (with the guarding code named by file and line), or not
applicable. The tables are in [`2026-12-p1-evidence/`](2026-12-p1-evidence/). Paired
auditors used different methods on the same check, so their hit counts differ and
overlap. The "input-reachable defect" column counts hit rows, not findings; one defect
often accounts for several rows. For check 1.8 a hit is a mutant, and an
"input-reachable defect" there is a test gap: a missed mutant whose behaviour a tool
argument, a file or a token reaches.

| Auditor | Check | Verdict | Hits classified | Input-reachable defect | Internal invariant | Not applicable | Findings raised | Reproduced | Refuted | Hypotheses | Distinct findings |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 01a | 1.1 | fail | 485 | 14 | 31 | 440 | 3 | 3 | 0 | 3 | S-1, S-4, S-5 |
| 01b | 1.1 | fail | 43 | 11 | 7 | 25 | 1 | 1 | 0 | 2 | S-1 |
| 02a | 1.2 | fail | 214 | 4 | 134 | 76 | 2 | 2 | 0 | 2 | S-1, H-1 |
| 02b | 1.2 | fail | 76 | 0 | 46 | 30 | 1 | 1 | 0 | 3 | H-1 |
| 03a | 1.3 | fail | 37 | 2 | 15 | 20 | 1 | 1 | 0 | 2 | C-1 |
| 03b | 1.3 | fail | 63 | 2 | 11 | 50 | 2 | 2 | 0 | 2 | S-7, C-3 |
| 04 | 1.4 | fail | 266 | 3 | 13 | 250 | 4 | 4 | 0 | 5 | U-6, C-9, C-10, H-2 |
| 05 | 1.5 | fail | 51 | 8 | 20 | 23 | 3 | 3 | 0 | 3 | S-2, S-3, S-4 |
| 06 | 1.6 | fail | 36 | 5 | 8 | 23 | 4 | 4 | 0 | 2 | S-6, C-6, C-7, C-8 |
| 07a | 1.7 | fail | 881 | 9 | 313 | 559 | 4 | 4 | 0 | 2 | U-1, U-5, C-2, C-4 |
| 07b | 1.7 | fail | 87 | 2 | 43 | 42 | 4 | 4 | 0 | 3 | U-2, U-3, U-4, C-5 |
| 08a | 1.8 | fail | 37 | 21 | 0 | 16 | 3 | 3 | 0 | 3 | T-2, T-8, T-9 |
| 08b | 1.8 | not determined | 600 | 3 | 0 | 597 | 1 | 1 | 0 | 3 | T-4 |
| 08c | 1.8 | fail | 19 | 6 | 4 | 9 | 3 | 3 | 0 | 3 | T-2, T-3, T-10 |
| 08d | 1.8 | fail | 24 | 10 | 0 | 14 | 4 | 4 | 0 | 2 | T-1, T-5, T-6, T-7 |
| 09 | 1.9 | fail | 9 | 3 | 0 | 6 | 2 | 2 | 0 | 2 | C-3 |
| 10a | 1.10 | fail | 12 | 3 | 0 | 9 | 1 | 1 | 0 | 2 | U-3 |
| 10b | 1.10 | fail | 15 | 1 | 0 | 14 | 1 | 1 | 0 | 1 | C-4 |
| 11 | 1.11 | fail | 54 | 1 | 23 | 30 | 2 | 2 | 0 | 3 | C-14, T-2 |
| 12 | 1.12 | fail | 43 | 0 | 0 | 43 | 3 | 3 | 0 | 1 | H-3, H-4, H-5 |
| 13 | 1.13 | fail | 76 | 4 | 21 | 51 | 3 | 3 | 0 | 2 | C-11, C-12, C-13 |
| **all 21** | | | **3128** | **112** | **689** | **2327** | **52** | **52** | **0** | **51** | **42** |

Totals: **3,128 hits classified**: 112 input-reachable defect rows, 689 internal
invariants, 2,327 not applicable (mostly test code, calls that run off the runtime
thread, and caught mutants). **52 findings raised, 52 reproduced, 0 refuted, 0
undetermined.** They collapse into 42 distinct findings. 51 hypotheses.

Verdicts per auditor are each auditor's own. Auditor 08b recorded "not determined",
because it could run only 42 of its 600 mutants; the other three 1.8 shards recorded a
fail. Mutants run per shard: 08a 423 of 1,222, 08b 42 of 600, 08c 123 of 364, 08d 141 of
403, which is 729 of 2,589.

Two cautions for whoever merges the audit files. One auditor saw
`tests/audit_p1_08c.rs` draw a `clippy::type_complexity` warning, and a refuter saw a
"useless `vec!`" warning in another auditor's test file, in an all-targets clippy run.
CI's `-D warnings` would reject either, so run CI's clippy command over the audit files
before merging. And the reproducer scripts and the timing-based tests were written and
run on a heavily loaded machine; rerun them on an idle one before relying on their
thresholds.

## Hypotheses

Things an auditor believed but could not reproduce. They are not findings and are not
counted above. Each line says what would confirm it.

**1.1 Blocking on the runtime**

1. [01a] A standard-error pipe that nobody reads blocks the runtime thread once it is full, because the server logs to it from that thread. To confirm: start `serve --http` with standard error on an unread pipe, fill it with log lines, and show that a request hangs.
2. [01a] A read sent right after start answers `internal: sqlite: no such table: meta` (P0 H-20 again). To confirm: loop `read` or `search` right after `serve` starts and count the error codes.
3. [01a] git's helper threads (one or two per git process) could take the server to about 1,500 threads. To confirm: rerun P1-01a-2's harness with `history` calls on a mirrored repository and count threads.
4. [01b] Per-request file work on the HTTP runtime thread (`authenticate`, `Config::load`, the exchange, the session factory) stalls others on a slow filesystem. S-4 shows part of it. To confirm: a slow or contended filesystem, or thousands of credential files, making another client wait seconds.
5. [01b] Once S-1 is fixed, one stdio client can pipeline enough calls to park up to 512 blocking threads. To confirm: after the fix, pipeline several hundred calls behind a long one and count the threads.

**1.2 Locks**

6. [02a] A hosted write queued behind a slow read of its own session holds the global write lock, so every session's writes and the commit tick wait for that read. To confirm: an HTTP test with a reliably slow read in session A, then a write in A, then a write in B that ends only after A's read.
7. [02a] An unread standard-error pipe stalls the runtime thread through the standard-error lock (the same mechanism as 1). To confirm: more than 64 KiB of log lines into an unread pipe, then time an unrelated request.
8. [02b] Under write load, tool calls on the process that holds the indexer lease are much slower than on readers (9.1 s against under 0.5 s). To confirm: time each call per server in one run and take a stack sample of the indexer during a slow call.
9. [02b] Hosted writes can wait a long time behind one another and behind commits (68.7 s worst, retries included). To confirm: time single `note_append` calls under 20 sessions and show one past a stated bound, or one failing after 30 s on `.lock`.
10. [02b] The server's path for a tool call that panics was never exercised end to end, because no reachable panic is known. To confirm: a panic input replayed through stdio and HTTP under load, then a check that the same and new sessions still answer.

**1.3 Cancellation**

11. [03a] A git process that `run_git` kills (time limit or shutdown) leaves lock files that block later commits or fetches. To confirm: kill a hosted `git add` or commit, or a mirror fetch, while it holds its lock, and show the next commit or sync failing.
12. [03a] git output that is slow to drain becomes an empty success (`src/git/mod.rs:654`). To confirm: a git that exits 0 while a child keeps its output open for more than 30 s, and a caller acting on the empty output.
13. [03b] A cancel followed by end of input can abandon a write midway (C-1's mechanism). To confirm: hold `<root>/.lock`, send `note_append`, then the cancel, then end of input, and release the lock at a range of moments; look for a log entry without its line or a leftover temporary file.
14. [03b] One read failed under load in a fresh stdio server, probably P0 H-20. To confirm: a recorded error text naming "no such table: meta".

**1.4 Shutdown**

15. [04] A panic in the hosted commit thread ends hosted commits for the life of the process while writes are still acknowledged. To confirm: a reachable panic in the commit code, or a fault-injection build, followed by a write that is never committed.
16. [04] A tool call that outlasts rmcp's 5 s wait after end of input is cut at exit. C-1 reproduces this. To confirm: as `reproducers/2026-12-p1/03a-1.sh` does.
17. [04] An orphaned git fetch, from a signal during a poll, collides with the next server's fetch of the same mirror. To confirm: a variant of `04-1.sh` with an existing mirror, a slow fetch, a SIGTERM and an immediate second server, looking for "cannot lock ref".
18. [04] Calls made during the first index pass of a fresh root fail with `internal: ... no such table: meta` (5 of 6 scratch runs; P0 H-20). To confirm: a test that loops `read` during the first pass and asserts no internal error.
19. [04] The ssh helper of a git that the server kills at end of input can outlive the server for up to about 60 s. To confirm: record the helper's process id in `04-1.sh`'s end-of-input case, with a real ssh to a host that does not answer.

**1.5 Bounds**

20. [05] Blocking tool calls have no concurrency bound (S-5 shows one form). To confirm: a large index with slow searches, many clients sending calls and disconnecting, and the thread count and memory sampled until the queue grows.
21. [05] When all 4,096 keys of the exchange-attempt map are refusing, a new credential's failures are not counted at all. To confirm: 4,096 credentials each at its limit, then more than 10 exchanges from a fresh one. Probably infeasible because of S-4's slowdown.
22. [05] The hosted session map keeps entries after rmcp's idle timeout until the next open or DELETE. To confirm: a 5-minute idle test. It is bounded by the peak number of sessions, so it adds nothing to S-2.

**1.6 Change detection**

23. [06] A same-size edit within one timestamp tick is missed without any tool setting the time, on filesystems with coarse timestamps. To confirm: a Linux kernel older than 6.13 or a coarse-timestamp mount, two same-size writes back to back while the server polls, then a search for the second write's word.
24. [06] An edit to `exograph.toml` is not picked up by a running server. To confirm: add a repository or a team under a running server and check `status` after several ticks.

**1.7 Limits**

25. [07a] Error answers are not size-capped and repeat the offending value (100,000-character arguments gave 100 KB errors). To confirm: a contract statement that the 256 KiB cap covers errors; then a 300 KB note name over HTTP.
26. [07a] A stdio client can send frames of any size, because rmcp's frame reader has no length limit. To confirm: a frame of several hundred MB while watching peak memory. The impact is probably nil, since the sender is the local client.
27. [07b] Operator chains such as `a=a=a=...` get past the bracket-nesting limit and cost about 1 GB of memory per 2 MiB source file. To confirm: a per-file memory budget agreed with the owner, then a test per grammar at the file-size limit, measured in a child process.
28. [07b] Between the size check and the read, a note swapped for a link to `/dev/zero` is read without limit (the P0 R-2 and W-1 race class). To confirm: a thread that swaps a note for such a link during `sync`, with peak memory measured.
29. [07b] Many notes sharing one title, plus many `[[Title#^id]]` pointers, make a vault pass cost pointers times notes times observations. To confirm: 2,000 notes titled T and 100,000 pointers, timed against the same pointers aimed at a unique title.

**1.8 Tests**

30. [08a] Twelve more mutants of the RFC 3339 time parser (second and offset ranges, offset minutes, two-digit fields) may survive the whole suite. To confirm: rerun stage 2 for 277:24, 280:35 and 290:21 on an idle machine.
31. [08a] Nothing pins the sign of the time-zone offset in the date stamped on note lines (`src/util.rs:426:38`). To confirm: rerun that mutant against the whole suite on an idle machine.
32. [08a] Two index passes at once in one process can crash it with SIGBUS (signal 10), which would be worse than P0 H-20: the `audit_p0_06a` race test died that way twice in about ten runs. To confirm: loop that test on unmodified `b0ae803` under load, capture the signal and a backtrace, and check whether a server indexing from two threads can hit it.
33. [08b] A folder name that the filesystem folds to `sources` but the text checks do not know would leave an untested guard as the only defence. To confirm: such a name on APFS or another filesystem; none was found.
34. [08b] The 558 write-path mutants not run may hide gaps where data loss matters most (`write_atomically`, temporary names, the write lock, `insert_block`, all of `index.rs`). To confirm: run them on an idle machine (10 to 20 hours at 2 jobs) or in CI shards.
35. [08b] Running only 13 of 59 integration test files per mutant may report as missed a mutant another file catches. To confirm: run each missed mutant against the whole suite.
36. [08c] The poll interval of `run_git`'s wait loop is unpinned; mutant `src/git/mod.rs:649:24` turns it into a busy spin. To confirm: a stage 2 run, then a test that measures CPU time during a 2 s `run_git`.
37. [08c] No test pins that a mirror whose HEAD holds a full object id is accepted (mutant `src/git/mirror.rs:199:31`). To confirm: a stage 2 run, then a test that writes a full id into a mirror's HEAD and opens it.
38. [08c] More gaps hide among the 241 git mutants not run, most importantly the tree-walk budget, `blame_since` and the `diff_lines` cap. To confirm: the listed cargo-mutants command on an idle machine (about 120 mutants).
39. [08d] The mutation score of `src/mcp/http.rs`, `src/access/identity.rs` and `src/access/vault_id.rs` is unknown (262 mutants not run). To confirm: the listed commands on an idle machine.
40. [08d] Three library tests with wall-clock limits fail under load. T-2 confirms this. To confirm: `cargo nextest run --lib` on a loaded runner.

**1.9 Property tests**

41. [09] Between syncs, search results depend on the current file, not only the index. This matches `docs/ARCHITECTURE.md` and is not a defect claim. To confirm: only if the owner expects search to answer from the index alone.
42. [09] The fixed tests in `tests/audit_p1_09.rs` pass on Linux. To confirm: run them in an Ubuntu 24.04 container.

**1.10 Fuzzing**

43. [10a] The note parser has other per-line or per-note costs that grow with the square of the input (`#stated` tags, author stamps, `@effective` tokens, frontmatter continuation lines). To confirm: time `parse_note` at n and 2n of each, looking for a ratio near 4.
44. [10a] While a hostile note is present, the server's background indexer stays busy and blocks other vault passes. To confirm: `serve` on a root holding the `10a-1.sh` note, measuring how long a newly appended line takes to become searchable.
45. [10b] Code search has no time budget per call, so a regex near the compile limit over a large repository may run for a long time. To confirm: time a regex with no literal, such as `(?i)\w{60}\s\w{60}`, over several hundred MB of text through `exograph call`.

**1.11 Determinism**

46. [11] The refusal of a mirror that contains links names a different link depending on directory order. To confirm: a mirror with two links under `objects/`, refused on APFS and on ext4 or tmpfs.
47. [11] A vault-walk error names a different unreadable folder depending on order. To confirm: two unreadable subfolders, indexed on two filesystems.
48. [11] The 1,548 recorded answers that rule 8 compares against may differ from run to run; they were not available. To confirm: rerun their recording procedure 20 times on `b0ae803` and compare.

**1.12 Lint and CI**

49. [12] After the next stable release (1.101), local clippy and CI's pinned clippy will disagree. To confirm: run `cargo +1.101 clippy --locked --workspace --all-targets -- -D warnings` on `b0ae803` and compare with 1.100.1.

**1.13 HTTP transport**

50. [13] Behind the TLS proxy, one credential holder can take all 32 connection places of the proxy's address with long-lived `GET /mcp` event streams and shut out every other client. To confirm: a `--allow-remote` server, 32 sessions each holding a stream, then a 33rd connection from another client closed at once. The limit is documented (contract 7.4), so this may be accepted design.
51. [13] Refused DNS-rebinding requests leave no trace in the server's log, because rmcp reports them through a logging system the server does not set up. Already observed; a defect only if the owner wants refusals logged.

## What this run did not cover

- **tokio-console.** Not used. It needs `console-subscriber` in `Cargo.toml` and code in
  `src/`, which the audit may not change. Stack samples and ping delays stand in, so the
  "no never-yielded warnings" clause of 1.1 is undetermined.
- **Most mutants.** 1,860 of the 2,589 mutants in the P1 modules were not run, because
  of the three-hour time box on an overloaded machine. Not run at all: `src/vault/authors.rs`,
  `parse.rs` and `query.rs`, the rest of `src/util.rs`, all of `src/vault/index.rs`,
  most of `writelog.rs` and `append.rs` (including `write_atomically`, `insert_block` and
  `append_impl`), the git tree-walk budget, blame and diff limits, and all of
  `src/mcp/http.rs`, `src/access/identity.rs` and `src/access/vault_id.rs`. The second
  stages used targeted test sets, not the whole suite.
- **The recorded answers.** The 1,548 recorded answers of rule 8 are not in the
  repository and were not found on the machine. Check 1.11 used a 51-call substitute.
  The 20 single-threaded runs of the whole suite on macOS were not done: one run took
  more than 95 minutes for 20 of 54 test binaries.
- **Platforms.** macOS on APFS throughout. Some auditors ran their ordinary tests in an
  Ubuntu 24.04 container (checks 1.1, 1.2, 1.3, 1.4, 1.6 and 1.11). The others' tests,
  and every slow stress test, ran on macOS only. Nothing ran on Windows, on a
  case-sensitive macOS volume or on a network filesystem.
- **Power loss.** Not tested; only signals and `kill -9`. The power-loss variants of S-7
  and U-6 rest on reading the code.
- **Signals.** SIGHUP and SIGQUIT were not tried. A signal during a hosted commit or a
  fetch was tested only through S-7's script; check 1.4 tested clones only.
- **Transports in the harnesses.** The property harness and the fuzz targets call the
  tools in-process (`call_tool`); they do not go through stdio or HTTP. rmcp's JSON-RPC
  framing was not fuzzed. The fuzzer kept inputs under about 2.3 KB, and its test
  repository is small, so it cannot see costs that need large inputs.
- **Memory-heavy runs.** Stopped on purpose to protect the shared machine: a search over
  40 notes of 4 MiB (heading for about 13 GB), and one search over a 200,000-file
  repository. The 30-minute figure for an 8 MiB link note was not repeated.
- **Other gaps.** Hosted writes beside local writers were not retested (P0 D-5). The
  poison policy was not tested through a real tool-call panic, since none is reachable.
  No test waited out the 5-minute session idle timeout. A newer clippy could not be
  compared with CI's. The `rust-toolchain.toml` override was not exercised live. rustdoc
  warnings are not checked in CI and were not raised.
- **Script additions.** Most auditors proposed commands to add to `run-p1.sh` so their
  check reruns mechanically. They are in the structured results and have not been applied.
- **Missing summaries.** The 08b and 08c auditors could not write their mutation summary
  files; the outcome files, `counts.tsv` files and hits tables hold the same data.

## How this run was carried out

1. One agent installed cargo-mutants, cargo-nextest and cargo-fuzz (`cargo install
   --locked`) and a minimal nightly toolchain, then ran `run-p1.sh` once on `b0ae803`. It
   wrote the raw output, [`versions.txt`](2026-12-p1-evidence/versions.txt) and
   [`counts.tsv`](2026-12-p1-evidence/counts.tsv).
2. 21 auditors, each with its own build directory, took one check or one half of a check.
   Paired auditors used different methods: one enumerated from the hits, the other
   attacked from outside the server. Check 1.8 was split into four shards by module, each
   with a three-hour time box. Fuzzing and property tests live in two separate harness
   packages, so the product's `Cargo.toml` and `Cargo.lock` did not change.
3. Some auditors (01a, 03a, 06, and partly 08b) found files left by an earlier,
   interrupted attempt at their task. They treated those as drafts and reran every
   command and test themselves.
4. All auditors shared one 16-core machine at once, with load averages from 30 to 155.
   Wall-clock timings are therefore noisy. Where it mattered, the auditors compared CPU
   time or early against late measurements instead.
5. **Incident: the disk filled briefly.** On 2026-12-14 at about 05:59 UTC the disk
   reached 0 GB free for a short time. Test runs of the 08a and 08c shards saw
   "storage full" errors, and an 03a build failed to compile (the rebuild succeeded).
   **Mutation outcomes recorded in that window may count a mutant as caught because a
   test failed on the full disk, not on the mutation.** That would make the scores look
   better than they are; it cannot hide a missed mutant. The 08a shard already lists one
   verdict caused by the full disk among its 12 untrusted ones. Afterwards a watchdog
   killed mutant test processes whenever free space fell below 12 GB.
6. One more incident: to stop its own test run, the 08c auditor used a `pkill` pattern
   that matched two processes, one of which may have belonged to another auditor. No
   other auditor's log shows a signal, but it cannot be ruled out.
7. Each auditor's findings then went to a fresh Opus 5.5 refuter that had seen none of the
   auditor's reasoning, only each finding's claim and reproducer. Its job was to refute
   each one: run the reproducer, check that it asserts the correct behaviour through a
   real surface, and judge the reach and severity. Every auditor raised at least one
   finding, so there were 21 refuters.
8. This file deduplicates the 52 raised findings into 42, ranks them, and records the
   refuters' notes on severity and the cases where a reproducer did not fail for them.

Nothing was fixed. The fixes wait for the owner's decisions above.

## Appendix A: raised findings and their reproducers

Run an ignored Rust reproducer with
`cargo test --locked --test audit_p1_<tag> -- --ignored --exact <test name>`. Run a
script with `bash docs/audits/reproducers/2026-12-p1/<script> <path to the exograph
binary>`; it exits 1 when the defect reproduces. Test files are under `tests/` at the
repository root; every other path below is relative to `docs/audits/`.
Several reproducers measure time or memory on a loaded machine; the Refuter column says
where one did not fail in the refuter's run.

| Finding | Raised as | Refuter | Reproducer |
|---|---|---|---|
| S-1 | P1-01a-1 | reproduced | rust test: tests/audit_p1_01a.rs, stdio_a_second_call_does_not_stop_a_ping and http_a_second_call_in_one_session_does_not_stall_the_server |
| S-1 | P1-01b-1 | reproduced | rust test: tests/audit_p1_01b.rs, finding_stdio_ping_waits_behind_a_long_call_when_a_second_call_is_queued and finding_http_other_client_waits_behind_one_clients_long_call |
| S-1 | P1-02a-1 | reproduced | rust test: tests/audit_p1_02a.rs, stdio_a_ping_is_answered_while_a_second_call_waits_for_the_session, http_a_second_call_in_a_busy_session_does_not_hold_up_another_session and stdio_a_ping_is_answered_after_a_failed_call_while_the_next_call_waits |
| S-2 | P1-05-1 | reproduced | rust test: tests/audit_p1_05.rs, one_credential_cannot_exhaust_the_servers_descriptors_with_sessions and one_credentials_idle_sessions_take_bounded_memory |
| S-3 | P1-05-2 | reproduced, but the shipped test passed in the refuter's run; the defect rests on the refuter's profile and benchmark | rust test: tests/audit_p1_05.rs, opening_a_session_does_not_get_slower_with_the_sessions_alive |
| S-4 | P1-01a-3 | reproduced | rust test: tests/audit_p1_01a.rs, http_credential_exchanges_do_not_stall_other_sessions (about 3 minutes; AUDIT_EXOGRAPH_BIN selects a release binary) |
| S-4 | P1-05-3 | reproduced | rust test: tests/audit_p1_05.rs, exchanges_from_one_credential_stay_bounded_and_do_not_slow_down |
| S-5 | P1-01a-2 | reproduced | rust test: tests/audit_p1_01a.rs, http_waiting_writes_do_not_take_every_thread_or_stall_reads |
| S-6 | P1-06-2 | reproduced | rust test: tests/audit_p1_06.rs, one_unreadable_note_does_not_freeze_the_vault_index and one_unreadable_directory_does_not_freeze_the_vault_index (run as a non-root user) |
| S-7 | P1-03b-2 | reproduced | script: reproducers/2026-12-p1/03b-2.sh (SIGNALS=INT, TERM or KILL); rust test: tests/audit_p1_03b.rs, a_lock_left_by_an_interrupted_commit_does_not_stop_hosted_commits |
| U-1 | P1-07a-1 | reproduced | script: reproducers/2026-12-p1/07a-1.sh; rust test: tests/audit_p1_07a.rs, p1_07a_1_a_path_glob_longer_than_any_path_is_refused |
| U-2 | P1-07b-2 | reproduced | rust test: tests/audit_p1_07b.rs, a_note_search_does_not_hold_every_matching_line; script: reproducers/2026-12-p1/07b-2.sh [notes] |
| U-3 | P1-07b-1 | reproduced at 200,000 links; the script printed 'no defect' at 100,000 | rust test: tests/audit_p1_07b.rs, links_on_one_line_cost_no_more_than_links_on_many_lines and a_write_does_not_wait_for_a_note_of_many_links_in_another_vault; script: reproducers/2026-12-p1/07b-1.sh [links] |
| U-3 | P1-10a-1 | reproduced at the default size; the script printed 'not reproduced' at 50,000 links | script: reproducers/2026-12-p1/10a-1.sh <release binary> [n, default 200000]; rust test: tests/audit_p1_10a.rs, links_on_one_line_cost_no_more_than_links_on_many_lines |
| U-4 | P1-07b-3 | reproduced | rust test: tests/audit_p1_07b.rs, a_write_log_line_is_not_read_whole_whatever_its_length; script: reproducers/2026-12-p1/07b-3.sh [MiB] |
| U-5 | P1-07a-2 | reproduced | rust test: tests/audit_p1_07a.rs, p1_07a_2_an_observation_citing_one_source_8000_times_is_refused_or_cites_it_once |
| U-6 | P1-04-1 | reproduced when only the server is signalled; not when the whole process group is | script: reproducers/2026-12-p1/04-1.sh (needs bash, git, perl, mkfifo) |
| C-1 | P1-03a-1 | reproduced | rust test: tests/audit_p1_03a.rs, a_stdio_write_in_flight_at_end_of_input_is_not_abandoned_by_exit; script: reproducers/2026-12-p1/03a-1.sh (SWEEP=1 for the timing sweep, output in 2026-12-p1-evidence/03a-1-sweep.txt) |
| C-2 | P1-07a-3 | reproduced | rust test: tests/audit_p1_07a.rs, p1_07a_3_read_detailed_stays_under_the_answer_cap |
| C-3 | P1-03b-1 | reproduced | script: reproducers/2026-12-p1/03b-1.sh; rust test: tests/audit_p1_03b.rs, a_retry_gets_the_credit_whatever_the_session_ids (control a_retry_gets_the_credit_when_its_session_sorts_later passes) |
| C-3 | P1-09-1 | reproduced; the case is listed as left open in docs/ASSUMPTIONS.md | rust test: tests/audit_p1_09.rs, a_retry_from_another_session_in_the_same_second_gets_the_credit; proptest: harness/2026-12-p1-props/tests/state_machine.rs, two_sessions_of_one_chain_agree_with_the_model, seed in proptest-regressions/narrow.txt |
| C-3 | P1-09-2 | reproduced | rust test: tests/audit_p1_09.rs, identical_lines_of_two_sessions_in_one_second_keep_their_own_writes; the same proptest |
| C-4 | P1-07a-4 | reproduced | rust test: tests/audit_p1_07a.rs, p1_07a_4_a_nul_in_a_words_query_over_notes_is_not_an_internal_error |
| C-4 | P1-10b-1 | reproduced | rust test: tests/audit_p1_10b.rs, a_nul_byte_in_a_words_query_is_not_an_internal_error; script: reproducers/2026-12-p1/10b-1.sh |
| C-5 | P1-07b-4 | reproduced; the behaviour is a recorded decision in docs/ASSUMPTIONS.md | rust test: tests/audit_p1_07b.rs, read_of_a_note_over_the_size_limit_is_not_not_found; script: reproducers/2026-12-p1/07b-4.sh |
| C-6 | P1-06-3 | reproduced | rust test: tests/audit_p1_06.rs, a_deleted_repository_shard_is_rebuilt |
| C-7 | P1-06-4 | reproduced | rust test: tests/audit_p1_06.rs, a_deleted_catalog_is_refilled |
| C-8 | P1-06-1 | reproduced | rust test: tests/audit_p1_06.rs, a_same_size_edit_that_keeps_the_mtime_is_reindexed |
| C-9 | P1-04-3 | reproduced | rust test: tests/audit_p1_04.rs, stdio_eof_with_a_slow_reader_still_gets_whole_answers |
| C-10 | P1-04-2 | reproduced; the refuter rejects the auditor's reading of the contract | rust test: tests/audit_p1_04.rs, a_hosted_write_is_committed_before_the_server_exits_on_a_signal (control a_running_hosted_server_commits_the_write_within_commit_seconds passes) |
| C-11 | P1-13-1 | reproduced | rust test: tests/audit_p1_13.rs, the_exchange_checks_the_host_like_mcp |
| C-12 | P1-13-2 | reproduced; the refuter calls it a deliberate design choice | rust test: tests/audit_p1_13.rs, allow_remote_keeps_host_validation |
| C-13 | P1-13-3 | reproduced for loopback mode; the test stops before its --allow-remote half | rust test: tests/audit_p1_13.rs, a_foreign_origin_is_refused |
| C-14 | P1-11-1 | reproduced | rust test: tests/audit_p1_11.rs, p1_11_1_credential_list_reports_unreadable_files_in_a_fixed_order |
| T-1 | P1-08d-1 | reproduced | missed mutants: 2026-12-p1-evidence/08d-mutants/run1-access-credential-reach/missed.txt and stage3-no-fail-fast/failing-tests-per-mutant.tsv; pairing tests tests/audit_p1_08d.rs, a_token_whose_id_is_a_path_reads_no_file_outside_credentials and a_token_with_a_malformed_secret_names_no_credential |
| T-2 | P1-08a-3 | reproduced | recorded output: 2026-12-p1-evidence/08a-mutants/test-failures-not-caused-by-the-mutant.txt; untrusted verdicts listed in 2026-12-p1-evidence/08a-hits.tsv |
| T-2 | P1-08c-3 | reproduced only with added load; both tests passed 3 of 3 at ambient load | recorded output: 2026-12-p1-evidence/08c-mutants/timing-assertion-failures.txt |
| T-2 | P1-11-2 | reproduced only with 48 added busy loops; 5 of 5 runs passed at load 8 to 13 | script: reproducers/2026-12-p1/11-2.sh <the library unit-test binary> 5 (build it with cargo test --locked --lib --no-run) |
| T-3 | P1-08c-1 | reproduced | missed mutants: 2026-12-p1-evidence/08c-mutants/missed.txt and stage2-g1/missed.txt (mod.rs:497); scripts in 08c-mutants/scripts/; pairing tests in tests/audit_p1_08c.rs |
| T-4 | P1-08b-1 | reproduced | missed mutants: 2026-12-p1-evidence/08b-mutants/selected/missed.txt (append.rs:261); pairing tests in tests/audit_p1_08b.rs |
| T-5 | P1-08d-2 | reproduced | missed mutants: 08d-mutants/run1-access-credential-reach/missed.txt (credential.rs:140:13, 141:13); pairing test tests/audit_p1_08d.rs, a_credential_file_of_another_version_or_with_a_bad_parent_is_refused |
| T-6 | P1-08d-3 | reproduced | missed mutants: 08d-mutants/run1-access-credential-reach/missed.txt (credential.rs:280:19, 320:19); pairing test tests/audit_p1_08d.rs, a_credential_store_that_cannot_be_read_is_an_error_not_empty |
| T-7 | P1-08d-4 | reproduced | missed in run 1, caught by chance later: 08d-mutants/run1-access-credential-reach/missed.txt, stage2-misses-wider-tests/ and stage3-no-fail-fast/; pairing test tests/audit_p1_08d.rs, the_state_of_a_child_follows_its_own_parent_and_no_other_credential |
| T-8 | P1-08a-1 | reproduced | missed mutants: 2026-12-p1-evidence/08a-mutants/phase2b/missed.txt (util.rs:210:33) and phase2c/missed.txt (util.rs:220:48), commands in 08a-mutants/summary.txt; pairing test in tests/audit_p1_08a.rs |
| T-9 | P1-08a-2 | reproduced | missed mutant: 2026-12-p1-evidence/08a-mutants/phase2c/missed.txt (util.rs:255:22); pairing test tests/audit_p1_08a.rs, rfc3339_times_honour_offset_minutes_and_refuse_malformed_fields |
| T-10 | P1-08c-2 | reproduced | missed mutant: 2026-12-p1-evidence/08c-mutants/missed.txt and stage2-g1/missed.txt (mod.rs:426:36); pairing test tests/audit_p1_08c.rs, a_transfer_limit_of_zero_seconds_is_the_default_and_not_zero |
| H-1 | P1-02a-2 | reproduced | command: git grep -n -i -E "lock order\|order of (the )?locks\|locks? (are\|is) (always )?taken\|poison" -- 'docs/*.md' 'README*' 'src/**/*.rs' ':!docs/audits' |
| H-1 | P1-02b-1 | reproduced | command: grep -rniE "lock order\|lock ordering\|order of (the )?locks\|locks? (are\|is) (always )?taken in\|poison" docs README.md --include='*.md' \| grep -v '^docs/audits/' \| wc -l (prints 0), and the same pattern without poison over src (prints 0) |
| H-2 | P1-04-4 | reproduced | command: grep -c 'panic *=' Cargo.toml; ls .cargo/config.toml; grep -rn 'set_hook\|take_hook' src \| wc -l (prints 0, no such file, 0) |
| H-3 | P1-12-1 | reproduced | rust test: tests/audit_p1_12.rs, p1_12_1_cargo_toml_turns_on_allow_attributes_without_reason and p1_12_1_every_allow_attribute_says_why |
| H-4 | P1-12-2 | reproduced | rust test: tests/audit_p1_12.rs, p1_12_2_a_toolchain_file_pins_the_release_ci_uses |
| H-5 | P1-12-3 | reproduced | command: in a scratch copy made with git archive b0ae803, change every #[allow( and #![allow( to expect, then cargo clippy --locked --workspace --all-targets --keep-going -- -D warnings (three expectations unfulfilled) |
