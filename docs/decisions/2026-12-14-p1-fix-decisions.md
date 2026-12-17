# Decisions that let the P1 fixes go ahead

- Date: 2026-12-14
- Decided by: the owner, choosing from the options the P1 audit put forward
  (`docs/audits/2026-12-p1-findings.md`, "Decisions only the owner can make")
- Status: in effect

## Decision

The owner chose to fix every P1 finding except the structural items, and took four
decisions so the fixes could go ahead:

1. **Scope.** Every finding of the P1 audit is fixed now, except the structural work:
   the 1,860 mutants that were not run, a mutation job in CI, a budget of work per tool
   call, indexing one vault at a time, and a pool of worker threads.
2. **The project may enable tokio's `signal` feature**, which adds
   `signal-hook-registry` (MIT OR Apache-2.0) as a dependency. Both servers handle
   SIGTERM and SIGINT with the shutdown that end of input runs. The hosted server
   commits pending writes once more before it exits (audit C-10, U-6). The crate is
   recorded in `docs/DEPENDENCIES.md`.
3. **Write credit is exact.** Each write-log line records a write counter, taken under
   the root's write lock, so a retry gets the credit whatever its session and second,
   and two identical lines keep their own writes (audit C-3). The field is optional in
   the v2 format: older lines without it are read as before.
   *Changed in the fix, confirmed by the owner on 2026-12-16:* the owner chose a
   root-wide counter. The fix counts per vault instead. A root-wide number in a
   vault's log, which hosted mode commits to that vault's git, would let the vault's
   readers count the writes made to vaults they cannot read. That breaks the rule that
   no answer or log tells a caller anything about a vault outside its reach (contract
   rule 80), and the P0 leak test `audit_p0_04b` fails with it. Crediting needs order
   only within one vault's log, so a per-vault counter credits exactly too.
4. **The HTTP server checks `Host` and `Origin` itself,** on every route, as a second
   line of defence behind the token (audit C-11 to C-13). Allowed hosts are the
   loopback names, the bound address and any name given with the new repeatable
   `--allowed-host` flag. `--allow-remote` no longer turns the check off. A request with
   an `Origin` header is refused, since no browser client is supported.

## Defaults the lead chose where the owner did not decide

- **A note over 8 MiB** still answers `not_found`. The message names the limit,
  contract 3.3 says so, and `status` counts such notes under `vault.skipped.oversize`
  (audit C-5).
- **The 256 KiB answer cap covers error answers too.** An error answer over the cap
  keeps the first 4 KiB of its text.
- **Anchor cost (beside U-3).** Each `code://` anchor on a line read the line to its
  end, a second quadratic beside the one U-3 names. It is fixed with U-3.
- **P0 H-20**, scheduled nowhere before, is fixed with the vault pass: an index file is
  made whole under a temporary name and linked into place.
- **End of standard input** (audit C-1): the stdio server waits up to 35 seconds for
  the calls it has received, running or waiting their turn, then refuses any write
  that has not started. A write under way is finished. rmcp writes answers for only 5
  seconds after end of input, and its fixed wait was not worked around, so a long call
  is finished but may go unanswered. Clients are told to keep reading until the process
  exits (audit C-9, documented, not fixed).
- **Hosted limits.**
  - An issued credential and everything exchanged from it share a limit of 32 open
    sessions, and the server allows 128. Both are lowered when the process has few
    free file descriptors at start.
  - A session over its share gets `429`; the server at its total gives `503`.
  - Calls sent at once in one session wait their turn, up to 32 waiting, so clients
    that send parallel tool calls keep working. A cancel takes a waiting call out,
    without an answer. A dropped connection does not: the MCP specification lets the
    client resume the stream and read the answer.
  - Over stdio there is no bound on waiting calls, as before.
  - Exchanges are counted per issued credential's line: 10 per 60 seconds, and at most
    64 live exchanged credentials.

## Contract changes made by the fixes

The contract is frozen, so the edits the fixes made are recorded here.

- **3.1 (U-1, U-5).** A `path` glob is at most 1,024 characters and 64 segments. An
  observation cites at most 20 sources, none twice at the same place. No written line
  is longer than 65,536 bytes (`invalid_line`). `docs/contract/tools-v2.json` carries
  the same bounds.
- **3.2 Cuts and rule 76 (C-2).** The cap covers error answers. A last guard shortens
  every other string except locations, ids and cursors, then the longest nested list.
  An answer still over the cap is refused with `invalid_argument`. Error text over the
  cap keeps its first 4 KiB.
- **3.2 `SearchResult.partial` and rule 75 (U-2).** A notes search stops ranking after
  100,000 hits and says where it stopped (`vault`, `note`).
- **3.2 `StatusResult.vault` (C-5, S-6, S-7).** New fields:
  - `skipped.oversize`: notes over 8 MiB;
  - `skipped.unreadable`: notes, folders and log files the server could not read;
  - `failed_commits`: hosted only, commit ticks in a row that failed.
- **3.3 error table.**
  - `not_found` covers a note over 8 MiB.
  - `refused` covers a call sent while its session has 32 calls waiting.
  - `internal` covers a write refused because the server is stopping.
- **5.2 and rule 73 (C-3).** Log lines gain `order`, the vault's write counter. The log
  is taken in that order. Lines without it fall back on time, then session id.
- **7.4.**
  - A new Host and Origin bullet, with rule 51 extended to match.
  - Session and exchange limits per credential line.
  - The per-session call queue.
  - A new "Stopping" bullet: signals, the 35-second wait for calls running or
    queued, the 5-second answer window over stdio.
- **7.7 (C-10, S-7).**
  - The hosted server commits once more when it stops.
  - A failed commit is counted in `status`.
  - At start, a stale `.git/index.lock` older than the server is removed and logged.

Choices the contract leaves open are recorded in `docs/ASSUMPTIONS.md`; the lock order
and the poison policy are in `docs/ARCHITECTURE.md`, "Locks" (audit H-1).

## Behaviour changes, accepted by the owner

The owner accepted them on 2026-12-16. They are listed in
`docs/audits/2026-12-p1-fixes.md`, "Behaviour changes".

## Still open

- **Owner decisions, not taken here:**
  - whether to work around rmcp's fixed 5-second wait at end of input (C-1, C-9);
  - whether status should show write-log lines dropped for their size;
  - a bound on waiting calls over stdio, which has none.
- **Structural, after the release:**
  - the 1,860 mutants not run, and a mutation job in CI;
  - a work budget per call;
  - indexing one vault at a time;
  - a worker pool.
