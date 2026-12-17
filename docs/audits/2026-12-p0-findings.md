# Rust audit, tier P0: findings (December 2026)

| | |
|---|---|
| Commit audited | `82c8c3f` (`82c8c3f97b7ae4b9f9d80a7b658f7c9693087860`), the tip of `main` after pull request 15 merged `drop-schema-1`. This is the code that will be released. |
| Branch the audit files are on | `audit-p0`, made from that commit. No product code, lint setting or dependency was changed. |
| Specification | [`rust-audit-spec.md`](rust-audit-spec.md), tier P0 (checks 0.1 to 0.12) |
| Tools | rustc and cargo 1.100.1, clippy 0.1.100, git 2.39.5, cargo-deny 0.22.3, cargo-audit 0.23.0, gitleaks 8.30.1, trufflehog 3.100.1 ([`versions.txt`](2026-12-p0-evidence/versions.txt)) |
| Raw counts | [`counts.tsv`](2026-12-p0-evidence/counts.tsv), written by [`run-p0.sh`](run-p0.sh) |
| Evidence | [`2026-12-p0-evidence/`](2026-12-p0-evidence/): one table per auditor, with every hit classified |
| Reproducers | `tests/audit_p0_<tag>.rs` (26 files) and [`reproducers/2026-12-p0/`](reproducers/2026-12-p0/) (30 scripts) |
| Platform | macOS on Apple silicon, APFS. Nothing was run on Linux or Windows. |

## The result in plain language

**All twelve checks fail.** Most failures are narrow, though, and the boundaries that
matter most held under heavy attack:

- **No caller read another vault's notes.** Nine callers, each with about 6,800 hostile
  requests over each of four ways in (the library call, `exograph call`, a stdio session
  and hosted HTTP), saw zero leaks. Every answer was byte-for-byte the same as from a
  root that holds only the caller's own vaults (check 0.4).
- **No tool argument escaped a vault or reached a git command line.** That covers 2,966
  hostile path cases and 1,356 hostile git-shaped values (checks 0.2 and 0.3).
- **No note was ever left half-written.** 4,500 writers were killed with `kill -9` at
  every moment of a write. Each note was either the exact old bytes or the complete new
  content (check 0.5).
- **No two writers interleaved.** 1,000-round races ran in six arrangements of threads,
  processes, stdio and HTTP (check 0.6).
- **No input crashes a released server.** About a million hostile inputs went through
  parsers, tools and indexing. The two panics that tool calls or files can reach need a
  debug build, and even there a tool call that panics is caught and answers `internal`
  for that one call. Two more panics are in the command-line tool: one needs the
  operator to type a malformed value, the other a closed output pipe (check 0.7).
- **No secret leaked.** A token planted as a canary never appeared in any output, log,
  file or index. Only its SHA-256 is stored, in a file with mode 0600 outside every
  vault (check 0.11).

What fails falls into five groups:

1. **The git history is not ready to publish (check 0.1).** The tree at `82c8c3f` is
   clean. The history behind it still holds personal material that was removed from
   the files for publication, and pull-request refs on GitHub serve an older history
   still. The fix is a publishing decision, not a code change: publish one fresh commit
   of the tree.
2. **Symbolic links and swapped files inside a vault (checks 0.2 and 0.4).** A
   symbolic link placed in a vault's bookkeeping folder makes `read` and `search`
   return another vault's author record (R-1). This is the most reachable code defect
   in the audit. Other variants need someone who can change files in the root while
   the server runs.
3. **Hosted mode trusts each vault's own git settings (check 0.3).** A vault prepared
   by someone else, with a git filter in its configuration, runs that program when the
   hosted server commits (G-1). It can also redirect the commit outside the vault
   (W-2). No tool caller and no `git push` can do this. Someone has to place such a
   vault into the root.
4. **Write-path corner cases (checks 0.5, 0.6 and 0.12).** None of them loses note text.
   They lose write provenance (the log entry that says who wrote a line), delete files
   with one particular name shape, leave a vault without git after a kill at the wrong
   moment, or make a hosted commit record half of a write made by a second process.
5. **Release hygiene (checks 0.7 to 0.11).** Lint settings the spec requires are
   missing. `deny.toml` lacks two keys. A yanked serde version is locked. `unsafe` is
   forbidden only in the library and the binary. Two arithmetic overflows show up only
   in debug builds. The `#[expect(..., reason)]` annotations the spec asks for are
   absent.

**Numbers.** 29 auditors classified 10,970 command hits and raised 65 findings. Each
finding then went to a fresh Opus agent that saw only the claim and the reproducer. 63
were reproduced, 2 were refuted and none was left undetermined. The 65 collapse into
**47 distinct findings**, because paired auditors often found the same defect. One of
the 47 (H-5) is refuted. One more (R-4) is reproduced as behaviour, but whether it is a
defect is contested; see its entry. 75 hypotheses remain unconfirmed and are listed
separately.

**What I would do before the first public release** is listed under
[Recommended order](#recommended-order). That section also lists the decisions only the
owner can make.

## Result per check

"Pass column" means the spec row's Pass column, taken literally. Where an auditor also
judged the row's "what to look for" text, that is noted.

| Check | Result | Why, in one line | Findings |
|---|---|---|---|
| 0.1 Secrets and private content in history | **Fail** | Tree clean and no real credential anywhere. History holds personal material the owner removed for publication, and GitHub pull-request refs hold an older history. | H-1, H-2, H-3, H-4 (H-5 refuted) |
| 0.2 Path containment | **Fail** | Tool arguments are contained. No single path module or lint exists, links in vault content are followed in three places, and check-then-open races exist. | W-1, W-3, R-1, R-2, R-3, U-1, U-2, H-10, H-22 |
| 0.3 Git invocation | **Fail** | Arguments are safe and no tool input reaches git. There are two call sites, not one. Vault filters run in hosted commits, and mirror commands keep hooks on and inherit the environment. | G-1, G-2, W-2 |
| 0.4 Authorization | **Fail** | Zero cross-vault reads. No type proves a vault was authorized, the credential exchange tells refusals apart, search timing depends on hidden notes, and read logs are written into read-only vaults. | R-4, R-5, W-4, H-9 |
| 0.5 Write durability | **Fail** | Notes are atomic under 4,500 kills. The write log has its own append path, new directories are not flushed, git durability is undecided, and four small defects. | D-1, D-2, D-3, D-6, D-7, D-8, D-9, H-21 |
| 0.6 Concurrency and locks | **Fail (narrow)** | The Pass column is met: no interleaving and no stale-lock deletion. Both auditors found the hosted commit outside the cross-process lock, against the row's "what to look for". | D-5, U-3, H-20 (and D-1) |
| 0.7 Panics | **Fail** | 416 lint hits, none reachable by input. Two overflows the lints miss panic in debug builds only. No hit carries `#[expect(..., reason)]`. | X-1, X-2, H-11, H-16 |
| 0.8 Stdout and panic posture | **Fail** | Serve mode prints only protocol frames, even while panicking. The lints are not configured, and the command-line tool panics on a closed pipe. | H-17 |
| 0.9 Dependencies | **Fail** | No advisories, and all 27 direct dependencies are what they claim to be. `yanked` and `wildcards` are not denied, and yanked serde 1.0.229 is locked. | H-12, H-13 |
| 0.10 Unsafe code | **Fail** | Zero first-party `unsafe`. `forbid(unsafe_code)` covers 2 of 28 crate targets. | H-14 |
| 0.11 Credentials | **Fail** | Canary never appears; only a hash is stored, mode 0600, outside every vault. Comparison is hand-written, not `subtle`. A password in a repository URL is copied around, and store modes are not checked on read. | H-7, H-8, H-15 |
| 0.12 Discarded errors | **Fail** | No vault write reports success after failing (114 fault cases). Index and fetch errors are swallowed or misreported. | D-4, H-6, H-18, H-19 |

## Findings, ranked by the spec's threat order

The order is the spec's: write outside the vault, cross-scope read, data loss on write,
git injection, panic as denial of service, unbounded resource use, then release hygiene.
Within a class, the findings that the fewest people can trigger come last.

"Who can trigger" uses four levels:

- **Caller**: anyone who can make a tool call.
- **Vault content**: anyone who can put a file in a vault the server indexes.
- **Root access**: someone who can change files in the server's root while it runs. In
  practice that is a local process or the operator.
- **Operator**: the person who configures and starts the server.

Every finding's reproducers are listed in [Appendix A](#appendix-a-raised-findings-and-their-reproducers).
The refuters' notes on severity are summarised where they changed the picture.

### Write outside the vault

**W-1. A link planted during `note_append` takes the write outside the vault.**
Raised as P0-02a-1. Who can trigger: root access, meaning a process that can rename
things inside a vault while the server runs. If a directory is swapped for a link
between the path check and the write, the note lands outside the vault (7 of 7 runs).
The path is checked, then opened again by name. A tool caller alone cannot do this.

**W-2. The hosted commit follows a vault's `.git` file or `core.worktree` out of the vault.**
Raised as P0-03b-2. Who can trigger: root access to a vault's `.git`. Hosted mode only.
The hosted commit then commits into a repository outside the root, or commits another
vault's files. The refuter rated it overstated, because whoever can edit `.git` can
usually read those files directly.

**W-3. When a vault directory is itself a symbolic link, the read log is written through it.**
Raised as P0-02b-1. Who can trigger: operator. The line written is a fixed-shape JSON
record the server controls; it does not contain text an attacker chooses. This is a
consistency defect that follows from R-3.

**W-4. A write adds a read-log file inside a vault the caller may only read, or no longer reads.**
Raised as P0-04a-4. Who can trigger: caller. Hosted mode commits that file. The
contract (row 89) specifies this behaviour, so it is a design question. Either the
read line in another vault is intended, and then the server should check that the
caller still reads that vault at write time, or it should move out of the vaults.

### Cross-scope read

**R-1. A symbolic link under `.exograph/authors/` serves the author record of a vault the caller cannot reach.**
Raised as P0-02a-3 and P0-02b-2. Who can trigger: vault content, meaning anyone who
can place a link in a vault the caller can read. Two independent auditors found it.
`read` and `search` show the linked record when they display a line's author. Only
files that parse as author records are served, not arbitrary files. The refuter noted
that a link to `/dev/zero` would read without end and exhaust memory. That case was not
run, to protect the shared machine. Whether a `git pull` into a shared vault can
deliver such a link is a hypothesis. **This is the most reachable code defect in the
audit.**

**R-2. A note swapped for a link during `read` is served from outside the vault.**
Raised as P0-02a-2. Who can trigger: root access. This is the read side of W-1
(7 of 7 runs). Any reader of that vault then receives a file the server account can
read.

**R-3. `read` follows a vault directory that is a symbolic link, which the indexer and the write path refuse.**
Raised as P0-02a-6 and P0-02b-3. Who can trigger: operator. The three code paths
disagree about linked vault directories. The refuters rated it low: the party who can
create the link already has full access.

**R-4. The credential exchange tells refusals apart and names the agent's owner.**
Raised as P0-04a-2 (reproduced) and P0-04b-1 (refuted). Who can trigger: a credential
holder in hosted mode, rate-limited to 10 exchanges a minute. `POST /credential/exchange`
answers differently for "someone else's agent", "an agent whose owner left" and "no
such agent", and two of the answers name the owner. The two refuters agree on the
behaviour and disagree on whether it is a defect. The spec asks for forbidden to be
indistinguishable from not found. Contract 7.3 and 7.4 ask for the refusal to carry its
reason, and owner names already appear in author records anyone can read. **This needs
an owner decision**: either change the contract, or keep it and record that agent names
and owners are not secret from credential holders.

**R-5. Search runs over every vault and filters afterwards, so its timing depends on notes the caller cannot read.**
Raised as P0-04a-3. Who can trigger: caller. Measured in-process on a debug build, with
4,000 hidden notes that all held the probed word. The refuter rated the impact
overstated: one hidden note, or a network between caller and server, would hide the
signal. Whether it can be measured over HTTP is a hypothesis.

### Data loss on write

No finding in this class loses the text of a note. They lose other files, write
provenance, or git history.

**D-1. Every write deletes files named `.<note>.<anything>.tmp` beside the note, including files the server did not make.**
Raised as P0-05a-4, P0-05b-3 and P0-06b-2; three auditors found it independently. Who
can trigger: vault content, or a person's own tool, in local mode. The cleanup of the
server's leftover temporary files matches too wide a name pattern. Common editors use
other names, so in practice the exposure is narrow.

**D-2. A writer killed between creating a vault folder and `git init` leaves a vault that never becomes a git repository.**
Raised as P0-05b-1. Who can trigger: a crash or kill at that moment. A focused sweep
hit it in 53 of 1,563 kills. Later writes succeed. Hosted mode never commits that vault
and tells no one.

**D-3. A write-log line that was cut short swallows the next write's log entry.**
Raised as P0-05a-1. Who can trigger: a short write, for example on a full disk, followed
by another write in the same session. The note survives. The entry that records who
wrote the next line is lost.

**D-4. A failed `note_append` can erase another session's landed write from the index.**
Raised as P0-12b-1. Who can trigger: a write that fails after its log line was written
(read-only or full directory). The note stays intact and searchable. The index loses
that write's id and logged read set, which is write provenance.

**D-5. A hosted commit can record half of a write made by another exograph process on the same root.**
Raised as P0-06a-1 and P0-06b-4. Who can trigger: root access, meaning a second
exograph process writing beside a hosted server. The hosted commit takes only a lock
inside its own process, not `<root>/.lock`. Contract 7.7 says the hosted server is the
only writer, but nothing enforces it. Nothing on disk is lost. One commit in the
history is inconsistent, and a later commit catches up.

**D-6. When the folder flush after the rename fails, the call reports failure although the note was already replaced.**
Raised as P0-05b-2. Who can trigger: a folder that can be written but not opened. The
test uses mode 0300, which is contrived. A retry with the old checksum gets
`stale_checksum`, which protects against a double write.

**D-7. What a write creates is not flushed in its parent directory.**
Raised as P0-05a-2 and P0-05a-5. That covers a new log file, a new directory and a new
vault, and also the credential store's rename, so a reported revocation could be undone
by a power loss. Who can trigger: a power loss or OS crash within seconds of a write.
This is shown by source listing, not by a power-cut test. Journaling filesystems
usually save the entry anyway.

**D-8. Git durability is not decided.**
Raised as P0-05a-3 and P0-05b-5. Hosted commits use git's defaults, so loose objects
and refs are not flushed, and no document says what the server promises about history.
After a power loss, a vault's repository can be damaged and later commits can fail.

**D-9. Hosted mode commits a killed writer's leftover temporary file into the vault's history.**
Raised as P0-05a-6 and P0-05b-4. Who can trigger: a kill during a write, followed by a
hosted commit. The refuter notes that nothing new is exposed, because the same text is
already committed in the write log. It is a permanent junk file in history.

### Git injection

**G-1. The hosted commit runs filter programs chosen by a vault's own git configuration.**
Raised as P0-03a-1 and P0-03b-1, with six variants. Who can trigger: root access, by
placing a vault directory that someone else prepared (`.git/config` included) into a
hosted root. `git clone` does not carry `.git/config`, so the vault has to be copied
as a directory. Hosted mode only. The effect is code execution as the server's user.
Hooks and fsmonitor are already switched off; filters are not. A tool caller cannot
plant the configuration, because `note_append` writes only `.md` files.

**G-2. Mirror git commands leave hooks on, inherit the environment and obey the mirror's own config.**
Raised as P0-03a-2 and P0-03b-3. Who can trigger: root access inside
`<root>/mirrors/<id>.git`. Remote content cannot plant hooks or config. The refuters
rated it hardening, not an exploitable injection, but it also runs the user's own
global hooks during every sync.

### Panic as denial of service

Both findings need a build with overflow checks, which means a debug or test build. The
release profile wraps silently, so both are harmless there. A tool call that panics is
caught and answers `internal` for that call only; the server keeps serving.

**X-1. A client-edited history cursor overflows an unchecked addition.**
Raised as P0-07r-1, P0-07ta-1 and P0-07tb-1; three auditors found it. Who can trigger:
caller. Cursors are not signed, so a caller can set the offset to the largest number,
and `src/mcp/tools/history.rs:729` adds to it without a check. In a release build only
the echoed offset is wrong.

**X-2. A mirrored repository whose head commit is dated `i64::MIN` overflows the churn window of `map`.**
Raised as P0-07r-2 and P0-07tb-2. Who can trigger: whoever controls a mirrored
repository's commits, unless the host runs `git fsck` on push, which rejects such a
date. The overflow is at `src/history/query.rs:1150`. In a release build the churn
count is 0 instead of 1.

### Unbounded resource use

**U-1. `note_append` opens a link at the writer's own author record and blocks on it while holding the root's write lock.**
Raised as P0-02a-4. Who can trigger: root access with a named pipe. Vault content may
be enough with a committed link to `/dev/zero`; the refuter reasoned this from the code
but did not run it. While it blocks, every write on the root stalls.

**U-2. Author-record files are read whole, with no size limit.**
Raised as P0-02a-5. Who can trigger: vault content. A 512 MiB record raised peak memory
from 17 MB to 554 MB.

**U-3. One session's write log grows with the square of its writes.**
Raised as P0-06b-3. Who can trigger: caller, by writing many times in one session. Each
log line repeats the whole read set so far. In hosted mode a vault's git reached
2.9 GiB of loose objects after about 1,200 one-line writes; `git gc` would compress
much of that. Contract 5.2 requires this behaviour, so the fix starts with a contract
change.

### Release hygiene

*Edited for publication (2026-12-16).* H-1 to H-5 are given here without their
detail, and the files of evidence behind them (`01a-*` and `01b-*`) are left out of the
public repository. They named where personal material sat in the old history. The
public repository starts from one fresh commit of the tree, which closes H-1 to H-4.

**H-1. Personal passages about the owner remained in the history of the release line.**
Raised as P0-01b-1. They were removed from the files at HEAD for publication, but were
still in most of the commits that would have been published.

**H-2. The owner's home directory path was in 12 commits of an older history.**
Raised as P0-01a-1 and P0-01b-3. GitHub still served those commits through
pull-request refs.

**H-3. A private name remained in test data in older commits.**
Raised as P0-01b-2. It is a legacy author name, replaced at HEAD. The refuter rated it
low.

**H-4. Two real third-party email addresses remained in older trees.**
Raised as P0-01b-5. They are already public as git authors of the repository the
evaluation indexes.

**H-5. (Refuted.) A home-relative path without an account name in 8 merge subjects.**
Raised as P0-01b-4. It identifies no one and is not counted as a finding.

**H-6. A failed fetch of a tracked ref is taken for a deleted ref.**
Raised as P0-12a-3. The mirror's copy is removed and `exograph sync` exits 0. A network
drop between the main fetch and the per-ref fetch is reported as a deleted ref, with no
error.

**H-7. A password in a repository URL is put on git's command line, copied into the mirror's config and the index, and quoted in errors.**
Raised as P0-11a-1. Who can trigger: operator. The copy that matters is the command
line, which other local users can see with `ps`.

**H-8. The modes of the credential store are not checked when credentials are read.**
Raised as P0-11a-2. If an operator makes `credentials/` world-writable, a local user can
plant a file that authenticates as anyone configured. The tool never sets that mode
itself.

**H-9. The vault scope is a public value whose default is every vault.**
Raised as P0-04a-1. Seven public read functions take no scope. No tool uses them today,
but a future tool that forgot the scope argument would compile and read every vault.

**H-10. There is no single path module and no lint.**
Raised as P0-02a-8. Filesystem calls sit in 17 files (109 lines), and paths are checked,
then opened again by name later. This is the root cause of W-1 and R-2, and the reason
check 0.2's lint clause fails.

**H-11. None of the panic-lint hits carries `#[expect(..., reason)]`.**
Raised as P0-07sb-1 for `src/syntax/`, but every 0.7 auditor reports the same: 416 hits,
0 annotations, and the lints are not configured. The evidence tables already hold a
reason for every hit.

**H-12. `deny.toml` does not deny yanked crates or wildcard version requirements.**
Raised as P0-09a-1 and P0-09a-2. The defaults are `warn` and `allow`. A wildcard
dependency passes the current policy.

**H-13. `Cargo.lock` pins serde, serde_core and serde_derive 1.0.229, which were yanked on 2026-12-08.**
Raised as P0-09a-3. No advisory exists for it. Updating to 1.0.230 makes the stricter
policy green; this was checked in a temporary copy.

**H-14. `forbid(unsafe_code)` covers the library and the binary only.**
Raised as P0-10-1. The 26 integration-test crates and the doctests accept `unsafe`; a
probe compiled `std::env::set_var` inside `unsafe` in `tests/vault.rs`. There is no
first-party `unsafe` today.

**H-15. Token digests are compared by a hand-written loop, not by `subtle` or `constant_time_eq`.**
Raised as P0-11b-1. The loop is constant-time in form, and no timing dependence was
measured. The refuter rated the impact as nil: the values compared are SHA-256 digests,
and leaking a digest's leading bytes does not reveal the token. It fails only the
letter of the Pass column.

**H-16. `exograph credential issue --expires` panics when the value ends in a multi-byte character.**
Raised as P0-07r-3 and P0-07ub-1. Who can trigger: operator, at the command line. The
command exits 101 before anything is written.

**H-17. The command-line tool panics with exit 101 when whatever reads its standard output has gone away.**
Raised as P0-08-1. The effect is cosmetic: a panic message instead of a clean failure.

**H-18. Errors are reported as the wrong thing.**
Raised as P0-12a-1 and P0-12a-2. `read` of a note that exists but cannot be read
answers `not_found`. `status` reports an empty, healthy vault when the catalog cannot be
read.

**H-19. After a read-only catalog is restored, indexing stays broken until the index is deleted by hand.**
Raised as P0-12b-2. `sync` reports the failure, but callers of search, status and
`note_append` are not told.

**H-20. A read beside the process that first builds the index answers `internal: sqlite: no such table: meta`.**
Raised as P0-06b-1. It is transient, and a retry succeeds.

**H-21. A note whose file name is 221 to 255 bytes long cannot be written.**
Raised as P0-05a-7. The temporary file's name becomes too long. Each attempt leaves a
log line.

**H-22. `note_append` accepts a note path that starts with `-`.**
Raised as P0-02a-7 as git injection. The refuter reclassified it, because no git command
of the server takes a note path. The spec row asks for such paths to be refused. The
risk falls on a person who later runs `rm *` or `git add *` in the vault without `--`.

## Design options for each failing check, and my recommendation

The auditors wrote two or three options per check with sizes and risks; they are in the
structured results and summarised here. Sizes are rough.

**0.1 History.**
(A) Publish to a new repository containing only `main`. This keeps commit ids, but the
history still holds H-1, H-3 and H-4.
(B) Rewrite the history once more and recreate the hosted repository: about half a day,
and every commit id changes.
(C) Publish one fresh commit of the HEAD tree in a new repository and keep the current
one private as the archive.
*Recommendation: C.* Every finding here is text the owner already removed at HEAD. A
fresh history removes all of it at once, and it is the only option that does not depend
on the audit having found everything. It also makes the GitHub pull-request refs (H-2)
irrelevant. Two costs: about 20 lines in the documents cite commit ids and need
rewording, and the build history is not public. Do not switch the existing repository
to public under any option until its `refs/pull/*` are dealt with.

**0.2 Paths.**
(A) One vault file module that hands out open handles and walks each path from an open
directory without following links. It needs a new dependency (cap-std or rustix) and
takes one to two weeks.
(B) Point fixes, about 150 lines over two to three days:
- route the three author-record reads through the link check and a 64 KiB cap;
- refuse a vault directory that is a link;
- refuse a note path that starts with `-`;
- open the last path step without following links.
(C) Like A, but on the standard library only, about a week.
*Recommendation: B now, A later.* B closes R-1, R-3, W-3, U-1, U-2 and H-22, the read
side of R-2, and everything vault content or a tool argument can reach. W-1 needs A.
**Owner decision:** is a local process that renames files inside a vault while the
server runs part of the threat model for the first release? If not, write that down in
SECURITY.md and keep the two race tests as known failures.

**0.3 Git.**
(A) Put `core.hooksPath=/dev/null` and `core.fsmonitor=false` in the one git wrapper,
route the second call site through it, and add `--end-of-options`: about 30 lines.
(B) Before running git in a vault, require `.git` to be a real directory and refuse
configuration keys outside a short allow-list (no filters, no `core.worktree`, no
includes): 100 to 150 lines.
(C) Build hosted commits without high-level git commands: 300 lines or more.
*Recommendation: A now, B before hosted mode is offered to anyone who did not create
their vaults.* Together they close G-1, G-2 and W-2. Clearing the environment is a
separate decision: it would break operators' fetch credentials and proxies, so if it is
done, do it with a documented allow-list. Separately, add an OSV-based advisory check
beside cargo-audit; ten 2026 gix advisories are missing from the RustSec database. None
affects gix 0.91.0.

**0.4 Authorization.**
(A) A sealed scope type that only the access module can create, taken by every query
function: 300 to 500 lines, mostly in tests, with no change in behaviour.
(B) Remove the default and make the unscoped functions crate-private: 50 to 100 lines.
(C) Filter by vault inside the SQL, for R-5.
*Recommendation: A*, because it is the only option that makes the first Pass clause
true. If time is short, do B and record the clause as open. R-5 can follow the
release. **Owner decisions:** R-4 (contract or spec) and W-4 (do read lines belong in
other vaults).

**0.5 Durability.**
(A) Harden each path where it is, about 150 lines in five files:
- check that the log ends in a newline before appending (D-3);
- add a parent-directory flush helper for new files and directories and for the
  credential store (D-7);
- set `core.fsync` on hosted commits (D-8);
- match only the server's exact temporary names (D-1) and exclude them from commits
  (D-9);
- create a vault by renaming in a folder that already holds its git repository (D-2);
- shorten temporary names (H-21).

(B) One write function for everything, which means changing the write log's file
layout.
(C) Fix only D-3 and H-21, and document the rest.
*Recommendation: A.* Then say in the contract that the log is append-only by design,
so the spec's "one write function" clause is answered on purpose. Power-loss claims
still need a power-cut test in a virtual machine.

**0.6 Concurrency.**
(A) The hosted commit takes `<root>/.lock` around `git add -A`: 20 to 30 lines.
(B) Refuse local writers beside a hosted server.
(C) Document only.
*Recommendation: A.* U-3 needs a contract change: log only what was read since the
previous write. H-20 is a small fix: create the catalog under a temporary name, and
treat "no such table" as not yet indexed.

**0.7 Panics.**
(A) Fix X-1, X-2 and H-16 in place with saturating arithmetic and a char-boundary
split: about 10 lines.
(B) Sign cursors with a per-root key, which closes the forged-cursor class: about 60 to
100 lines.
(C) Turn on the panic lints, and annotate the 416 hits with `#[expect(..., reason)]`
using the reasons already in the evidence tables. That is half a day to two days.
*Recommendation: A now, C before release* to meet the Pass column; it changes no
behaviour. B before hosted mode goes beyond one team. Also consider
`overflow-checks = true` in the release profile, so that a wrap becomes a caught error
instead of a silently wrong number. Separately: a panic during an index pass stops
every repository listed after the failing one, and the pass retries every poll.
Catching panics per repository costs about 20 lines.

**0.8 Stdout.**
(A) One non-panicking print function in `src/main.rs`, explicitly allowed, plus
`print_stdout`, `print_stderr` and `dbg_macro` denied everywhere else.
*Recommendation: A*, together with the release-profile decision under 0.7.

**0.9 Dependencies.**
(A) Add `yanked = "deny"` and `wildcards = "deny"` to `deny.toml`, and update serde to
1.0.230.
*Recommendation: A.* It is two lines and a three-crate lock update, and the stricter
check was shown green in a temporary copy.

**0.10 Unsafe.**
(A) Add `[lints.rust] unsafe_code = "forbid"` in `Cargo.toml`, plus the doctest
attribute: four lines, already shown to build.
*Recommendation: A.* A zero here means no unsafe in code this project wrote. rusqlite,
tree-sitter and its grammars carry C code, so this zero does not mean the binary has no
unsafe code.

**0.11 Credentials.**
*Recommendation:*
- refuse a password in a repository URL, and document ssh keys or a credential helper
  instead; create `mirrors/` with mode 0700 (H-7);
- refuse to read a credential store whose directory others can write, like ssh's
  StrictModes (H-8);
- use `subtle` for the comparison (H-15), or record in writing why the hand-written
  loop is kept.

The `subtle` option adds a dependency, which is the owner's call.

**0.12 Errors.**
*Recommendation:*
- keep a tracked ref unless the remote confirms it is gone, and report any other
  failure so that `sync` exits non-zero (H-6);
- credit writes in the index from the checksum chain (D-4);
- answer `internal` instead of `not_found` for an unreadable note (H-18);
- fix the mode of the catalog's side files so the stuck state cannot happen (H-19).

All four are small.

## Recommended order

**Before the repository is made public (owner's decision, no code):** H-1 to H-4, by
publishing a fresh history in a new repository.

**Before the first release (small code changes, each with a reproducer ready to
un-ignore):**

1. R-1, U-1, U-2: author-record reads through the link check and a size cap.
2. R-3, W-3, H-22: refuse linked vault directories and leading `-` in note paths.
3. G-2 (with part of 0.3): hooks and fsmonitor off in the git wrapper, one call site.
4. D-1, D-9, D-2, D-3, H-21: exact temporary names, atomic vault creation, the log-tail
   check.
5. X-1, X-2, H-16, H-17: saturating arithmetic, a char-boundary split, a
   non-panicking print.
6. H-12, H-13, H-14: `deny.toml`, serde 1.0.230, `[lints.rust] unsafe_code`.
7. H-6, H-18, D-4: fetch failure, wrong error codes, index provenance.

**Before hosted mode leaves preview:** G-1 and W-2 (vault git allow-list), D-5 (commit
under the root lock), U-3 (contract change to the read set), D-7 and D-8 (durability
decided and documented), H-7, H-8, H-19 and signed cursors.

**Structural, scheduled after the release:** H-10 (path module with handles, which
closes W-1 and R-2), H-9 (sealed scope type), H-11 (`#[expect]` annotations and the
lints), and R-5 (vault filter in SQL).

**Decisions only the owner can make:**

- Publish a fresh history or keep the current one (0.1).
- Is a local process changing files under the root in the threat model (W-1, R-2, U-1,
  G-1, G-2)?
- R-4: does the contract or the spec decide what a refused exchange says?
- W-4: do read lines belong in other vaults' logs?
- Release profile: turn on `overflow-checks`?
- May the project add `subtle` (H-15) and possibly cap-std or rustix (0.2 option A)?
- Clear git's environment, or keep inheriting it?
- Which address should the published commits carry? (Decided 2026-12-16: the owner's
  GitHub noreply address.)

## Denominators

Each auditor classified every hit of its check's commands as an input-reachable defect,
an internal invariant (with the guarding code named by file and line), or not
applicable. The tables are in [`2026-12-p0-evidence/`](2026-12-p0-evidence/). Paired
auditors (a and b) used different methods on the same check, so their hit counts differ
and overlap. The "input-reachable defect" column counts hit rows, not findings. One
defect often accounts for several rows.


| Auditor | Check | Verdict | Hits classified | Input-reachable defect | Internal invariant | Not applicable | Findings raised | Reproduced | Refuted | Hypotheses |
|---|---|---|---|---|---|---|---|---|---|---|
| 01a | 0.1 | fail | 1002 | 57 | 0 | 945 | 1 | 1 | 0 | 2 |
| 01b | 0.1 | fail | 2382 | 118 | 0 | 2264 | 5 | 4 | 1 | 2 |
| 02a | 0.2 | fail | 109 | 28 | 77 | 4 | 8 | 8 | 0 | 5 |
| 02b | 0.2 | fail | 2967 | 29 | 0 | 2938 | 3 | 3 | 0 | 7 |
| 03a | 0.3 | fail | 58 | 1 | 22 | 35 | 2 | 2 | 0 | 3 |
| 03b | 0.3 | fail | 99 | 8 | 30 | 61 | 3 | 3 | 0 | 2 |
| 04a | 0.4 | fail | 183 | 5 | 69 | 109 | 4 | 4 | 0 | 3 |
| 04b | 0.4 | fail | 27 | 1 | 8 | 18 | 1 | 0 | 1 | 2 |
| 05a | 0.5 | fail | 349 | 15 | 19 | 315 | 7 | 7 | 0 | 5 |
| 05b | 0.5 | fail | 156 | 2 | 14 | 140 | 5 | 5 | 0 | 3 |
| 06a | 0.6 | fail | 137 | 2 | 124 | 11 | 1 | 1 | 0 | 3 |
| 06b | 0.6 | pass | 49 | 1 | 23 | 25 | 4 | 4 | 0 | 4 |
| 07r | 0.7r | fail | 1099 | 4 | 649 | 239 | 3 | 3 | 0 | 2 |
| 07sa | 0.7 | pass | 116 | 0 | 116 | 0 | 0 | 0 | 0 | 0 |
| 07sb | 0.7 | fail | 116 | 0 | 116 | 0 | 1 | 1 | 0 | 2 |
| 07ta | 0.7 | fail | 96 | 0 | 96 | 0 | 1 | 1 | 0 | 1 |
| 07tb | 0.7 | fail | 96 | 0 | 96 | 0 | 2 | 2 | 0 | 2 |
| 07ua | 0.7 | pass | 101 | 0 | 73 | 28 | 0 | 0 | 0 | 1 |
| 07ub | 0.7 | fail | 101 | 0 | 73 | 28 | 1 | 1 | 0 | 2 |
| 07va | 0.7 | pass | 103 | 0 | 103 | 0 | 0 | 0 | 0 | 1 |
| 07vb | 0.7 | pass | 103 | 0 | 103 | 0 | 0 | 0 | 0 | 2 |
| 08 | 0.8 | fail | 61 | 6 | 25 | 30 | 1 | 1 | 0 | 3 |
| 09a | 0.9 | fail | 115 | 8 | 2 | 105 | 3 | 3 | 0 | 2 |
| 09b | 0.9 | pass | 27 | 0 | 0 | 27 | 0 | 0 | 0 | 1 |
| 10 | 0.10 | fail | 10 | 0 | 0 | 10 | 1 | 1 | 0 | 0 |
| 11a | 0.11 | fail | 255 | 2 | 61 | 192 | 2 | 2 | 0 | 3 |
| 11b | 0.11 | fail | 557 | 0 | 111 | 446 | 1 | 1 | 0 | 3 |
| 12a | 0.12 | fail | 466 | 5 | 15 | 446 | 3 | 3 | 0 | 6 |
| 12b | 0.12 | fail | 30 | 0 | 3 | 27 | 2 | 2 | 0 | 3 |
| **all 29** | | | **10970** | **292** | **2028** | **8443** | **65** | **63** | **2** | **75** |

Totals: **10,970 hits classified**: 292 input-reachable defect rows, 2,028 internal
invariants, 8,443 not applicable (for example test code, false matches and history
hits of placeholders). **65 findings raised, 63 reproduced, 2 refuted, 0 undetermined.**
The 63 reproduced collapse into 46 distinct findings; the refuted one that stands alone
(H-5) brings the total to 47. 75 hypotheses.

Verdicts per auditor are each auditor's own. The check results above combine each
pair. For 0.6, auditor 06b recorded a pass on the literal Pass column and still raised
D-5. For 0.7, the four "a" auditors recorded a pass on reachable panics and the "b"
auditors a fail; both groups report the missing `#[expect]` annotations.

The reproducer tests keep the ordinary suite green. All 26 `tests/audit_p0_*.rs` files
were run together on `82c8c3f`: 249 passed, 0 failed, 126 ignored. The ignored tests are
the finding reproducers, which fail by design, and the slow evidence tests. All 26
files are clean under `rustfmt --edition 2024 --check` and
`cargo clippy --locked --test <each> -- -D warnings`. One file, `audit_p0_07vb`, takes
about a minute in the ordinary run; mark its slowest test slow if that matters to CI.

## Hypotheses

Things an auditor believed but could not reproduce. They are not findings and are not
counted above. Each says what would confirm it.

1. **[01a] About the old history on the hosting service.** Left out for publication; a fresh repository makes it moot.
2. **[01a] About the old history on the hosting service.** Left out for publication; a fresh repository makes it moot.
3. **[01b] About the old history on the hosting service.** Left out for publication; a fresh repository makes it moot.
4. **[01b] About the old history on the hosting service.** Left out for publication; a fresh repository makes it moot.
5. **[02a] H-02a-1: read passes the raw `repo` argument into two stat calls before the config lookup** To confirm: A system-call trace of `exograph call read '{"repo":"../../x","path":"y"}'` (dtruss or strace, which need rights I did not have) showing a stat on a path outside the root. Looking the id up in the config before building any path would close it.
6. **[02a] H-02a-2: the session-number check lists .exograph/writes without the link check and reads <session>.jsonl whole** To confirm: A session that has written once (so its id is known); then a file or link named <that id>.jsonl placed in a month directory of any vault's .exograph/writes, pointing at a large file or a pipe; then one more note_append, measuring memory or a hang as in 02a-1.sh.
7. **[02a] H-02a-3: the same check-then-open window exists at the other places that list or check first and open by name afterwards** To confirm: The swapper thread of test a_note_swapped_for_a_link_during_a_read_is_not_served pointed at a note during a vault sync (then search for the outside text), at an author record during read_records, and at a log file during read_log; and the planter thread of P0-02a-1 pointed at .exograph/writes/<month> during a write.
8. **[02a] H-02a-4: a write-log file with one very long line is read into memory without a limit** To confirm: The method of 02a-1.sh: a 512 MiB file of zeros at <vault>/.exograph/writes/2026-12/000000000000.jsonl, then `exograph sync --no-fetch`, measuring peak memory.
9. **[02a] H-02a-5: a link to an endless device at an author record exhausts memory** To confirm: On an isolated machine or in a container with a memory limit: a link .exograph/authors/<id>.md -> /dev/zero plus a stamped line, then read with verbosity detailed; the process should grow until killed.
10. **[02b] Finding P0-02b-2 can be delivered by a git commit to a shared vault** To confirm: A test that commits the link in a clone of a vault repository, brings it to the server's working copy the way the product does, and repeats the read.
11. **[02b] A note name with a leading dash reaches a git command line** To confirm: A git invocation anywhere in src that takes a vault note path as an argument without `--` before it. This belongs to check 0.3.
12. **[02b] Windows drive and device names escape the vault on Windows** To confirm: Running the same cases on a Windows build, or a decision that Windows is unsupported.
13. **[02b] A link swapped in between the check and the open is followed** To confirm: A test with a second thread swapping file and link in a loop while reads and writes run, with a sentinel outside.
14. **[02b] The hosted commit thread commits inside the target of a linked vault directory** To confirm: A hosted-mode test with `vaults/person/alex -> bea`, a read, and a check for a new commit in bea's repository.
15. **[02b] Over-long note names answer `internal`, not `refused` (observed; for check 0.4)** To confirm: Nothing more is needed to observe it. Whether it is a defect depends on the error contract judged in check 0.4.
16. **[02b] A hard link in a vault serves the bytes of a file outside (observed; policy question)** To confirm: A decision on whether files with a link count above one should be refused.
17. **[03a] A remote that lies about its default branch can put an option-shaped value after `git symbolic-ref HEAD`** To confirm: A test with a small fake git:// server that answers ls-refs with `symref-target:--short` and advertises refs/heads/--short, showing the option is taken. Adding --end-of-options removes the question either way.
18. **[03a] A successful git command whose output pipe stays open is treated as having printed nothing** To confirm: A test that runs the wrapper against a git alias which starts a background child holding standard output and exits 0, then checks whether the call returns empty output without an error.
19. **[03a] Under reduced trust gix still opens the mirror** To confirm: Run the read-path test with the mirror directory owned by another user and confirm the mirror opens, reads work and nothing runs; or decide the server should refuse such a mirror and set bail_if_untrusted.
20. **[03b] H1: a remote can pass an option to `git symbolic-ref` through the name of its HEAD branch** To confirm: A git server written for the purpose (smart HTTP on 127.0.0.1) that advertises `symref=HEAD:-d` and a branch refs/heads/-d, then `exograph sync`. Git serving a local repository only ever names targets under refs/, so a file remote cannot show it; I did not start a network server.
21. **[03b] H2: with an older system git, a local-path source that is a partial clone can run a program during the server's clone** To confirm: Run that test with a git older than 2.39.4 (or the matching fix release of its line) on the PATH. Needs an operator who configured a local path to a repository someone else prepared.
22. **[04a] The search timing difference is measurable over HTTP** To confirm: Time 200 or more searches per word through `exograph serve --http` on loopback and on a real link, hidden word against absent word, and compare the least times.
23. **[04a] links, map and read (cited_by) have the same timing dependence as search** To confirm: The P0-04a-3 timing tests repeated with links and map calls against a root with many hidden notes that cite the same repository.
24. **[04a] In hosted mode the read line of P0-04a-4 is committed to the other vault's git under the server's identity** To confirm: Run the HTTP reproducer, wait for the commit timer, and read `git log` in vaults/team/platform.
25. **[04b] The exchange answers 403 where the contract says 400 for a name that is not an agent's** To confirm: The contract author says which reading is meant. If the first, this is a contract-versus-code mismatch (other, release hygiene). Fixing P0-04b-1 should settle it either way.
26. **[04b] Timing may tell an unreachable existing note from a missing one** To confirm: Time many repeated read and links calls over HTTP for each of the two cases and compare the distributions statistically.
27. **[05a] After a power loss leaves an empty loose object in a vault's git, the hosted server can never commit that vault again, and only standard error says so** To confirm: A power cut on a test machine or a virtual machine with an unflushed disk cache right after a hosted commit; then check 'git fsck' in the vault and whether any tool answer (status) reports that commits have stopped.
28. **[05a] The whole chain of finding 1 on a really full disk** To confirm: A hosted server or stdio session on a small volume: fill the volume so that a log append is cut short, free space, write again in the same session, and count the whole entries in that session's log file.
29. **[05a] sync_all is a full flush to the device on macOS** To confirm: Read library/std/src/sys/fs/unix.rs of rustc 1.100.1, or trace one note_append with dtruss on a machine where that is allowed.
30. **[05a] A hosted commit starts git's automatic maintenance, which may run in the background beside later writes (a lead for check 0.6)** To confirm: A vault with more than 6,700 loose objects, one hosted commit, and a look at the process list and at .git/gc.pid while the next tick runs.
31. **[05a] Every write lists the whole directory of the note to look for stale temporary files** To confirm: Time note_append in a directory with 100,000 files against one with 10.
32. **[05b] H1: new folder entries are not flushed, so a power cut after a reported success can lose a new note or a new log file** To confirm: A power-cut test: a VM or a block-device crash simulator (dm-log-writes or CrashMonkey on Linux) that drops unflushed metadata after a successful note_append into a new folder, then checks whether the note exists
33. **[05b] H2: a partial write-log line (from a short write on a full disk, or a power cut) swallows the next write's log entry** To confirm: A filesystem that returns a short write (an injected write error or a FUSE layer), or a power-cut test during append_json
34. **[05b] H3: a power cut after a hosted commit can leave the vault repository with a ref pointing at an unflushed loose object** To confirm: A power-cut test in a VM straight after a commit tick, then git fsck in the vault
35. **[06a] Deleting <root>/.lock by hand while a write holds it admits a second writer** To confirm: A test that pauses a real writer inside its critical section, removes .lock, runs a second writer on the same note, and shows a lost or doubled line. A reason to care would be a realistic way the file gets removed, such as `git clean -fdx` in a root that sits inside a git repository, or a sync tool.
36. **[06a] A panic after a write has landed leaves the session's write number unspent, so the next write reuses the same write id** To confirm: A panic in sync_vault or write_atomically reachable from vault content or arguments (check 0.7's territory), followed by a second note_append in the same session whose write-log line carries the same id as the first.
37. **[06a] On a network file system the advisory file locks may not exclude a process on another machine** To confirm: Two machines sharing one root over NFS, each running the two-process race test, with a round in which both writers win.
38. **[06b] The owner's own commits could capture the server's partly written temporary files** To confirm: A long run with a slow disk or large notes that finds a commit adding '.<note>.<hex>-<hex>.tmp', especially one with partial content.
39. **[06b] The indexer's vault pass fails with SQLITE_BUSY inside one process** To confirm: A trace showing two write connections to the catalog in the indexer process at once, and a case where the index stays stale with no later change.
40. **[06b] The hosted commit retry has no count bound and is invisible to callers** To confirm: A long run showing indefinite retries and no status-tool signal. Then a design decision on whether that is acceptable.
41. **[06b] The catalog WAL grows far past its 16 MB limit under readers** To confirm: WAL size measured over time with and without reader processes.
42. **[07r] A vault note of more than 4,294,967,295 lines truncates line numbers cast to u32** To confirm: A note of 4 GiB or more placed in a vault, then read with lines past 2^32, to see whether wrong lines are served. Memory use would probably fail first, which would make this resource exhaustion rather than truncation.
43. **[07r] A huge [fetch] poll_seconds overflows Instant + Duration in the retry back-off** To confirm: exograph serve with poll_seconds = 9223372036854775807 and a repository whose sync fails, then watch stderr for 'an index pass panicked: overflow when adding duration to instant'. Operator configuration only.
44. **[07sb] A native crash in a tree-sitter grammar (C code) on some input** To confirm: cargo +nightly fuzz on syntax::extract per grammar for 10 minutes each (spec row 1.10). cargo-fuzz is not installed here.
45. **[07sb] A content that panics the index pass would stall indexing in serve and abort 'exograph sync'** To confirm: A test that makes one blob panic during the index pass (for example once a real panic source exists elsewhere), then shows serve never finishing indexing and 'exograph sync' exiting on a panic.
46. **[07ta] A panic inside an index pass is contained the same way a tool panic is** To confirm: A repository or vault input that panics during sync_all, served by `exograph serve`: the server keeps answering and indexes the next commit.
47. **[07tb] In a release build both overflows wrap silently instead of panicking** To confirm: Build with --release and rerun both reproducers through exograph call: the calls should answer, with a small wrapped offset in the next cursor for P0-07tb-1
48. **[07tb] The background indexer and its lock survive a panic** To confirm: An input that panics inside sync while exograph serve runs, followed by status showing the indexer still ticking
49. **[07ua] TreeWalk::measure would loop forever on a tree that contains itself** To confirm: A SHA-1 collision object, or a repository format that does not hash trees. Neither is practical. This is listed for completeness and is not a lint hit in this group (the lint hits at 191 and 215 are safe either way).
50. **[07ub] Sync time of a mirrored repository grows faster than its size in syntax linking (unbounded resource use; src/syntax, outside this group)** To confirm: Time a release build syncing the same generated repository (hostile_source_files_are_synced_and_served_full builds it), and a series of repositories that doubles the files sharing definition names. Quadratic growth, or minutes at a size real repositories reach, would confirm it.
51. **[07ub] A search query containing NUL becomes an internal SQLite error (input validation; outside this group)** To confirm: Check whether the query text is bound as a SQL parameter or spliced into an FTS expression, and whether a NUL can change the meaning of the query
52. **[07va] One panicking note would keep every vault of the root out of the index** To confirm: Any genuinely input-reachable panic in the index path, found by another group, placed in one vault: see whether search in other vaults stops returning that root's notes.
53. **[07vb] status sums per-vault counts with unchecked addition: a panic in debug builds, silent wrap in release (outside src/vault/)** To confirm: A way for a vault file or a tool argument to make the indexer write a count near u64::MAX. Or a release profile with overflow-checks = true (spec item 2.7 recommends it), which would make the same catalog state panic in release too. The owner of the status.rs share (group for src/mcp/tools) should classify it.
54. **[07vb] A NUL byte in a words-mode search query is answered as an internal error, not invalid_argument (not a panic; aside)** To confirm: Find where the words-mode terms are tokenised and check whether NUL is meant to be refused as invalid_argument. That is a question for the error-handling or input-limits checks (0.12, 1.7), not 0.7.
55. **[08] A panic in the async part of a tool-call handler would leave the client waiting for an answer that never comes** To confirm: An input that makes code outside spawn_blocking panic. Fuzzing tools/call params and clientInfo through a stdio session with a per-request deadline would find one if it exists.
56. **[08] If the hosted commit thread panicked, hosted commits would stop silently while writes go on being accepted** To confirm: A vault state or git output that makes commit_vault or commit_pending panic, followed by a note_append over HTTP that never gets committed while the server still answers.
57. **[08] rmcp answers some malformed stdio lines with an error message that has no id field** To confirm: A strict MCP client that rejects the message or closes the session on it.
58. **[09a] CI's cargo-deny job runs a different cargo-deny version and no --locked** To confirm: Read the action's entrypoint at commit bb119f768ea2 for its cargo-deny version and arguments, then rerun 09a-1.sh and 09a-2.sh with that version.
59. **[09a] rmcp's build script can rewrite core.hooksPath of an enclosing git repository in a vendored layout** To confirm: In a temp git repository that has a .githooks directory, vendor the dependencies into vendor/, build, then run `git config core.hooksPath`.
60. **[09b] tree-sitter-rust 0.24.2 was published from a commit that is not in the upstream repository** To confirm: Nothing to confirm as a defect. Optionally, the upstream maintainers could say where e2bee853694a came from.
61. **[11a] H1: the type that holds a new token would print it if it were ever formatted for debugging** To confirm: A code path that formats an Issued or a Result<Issued> with {:?}, for instance a later unwrap, expect, dbg! or log line. A hand-written Debug that prints the id and leaves the token out would close it for good.
62. **[11a] H2: git's error text is passed on unfiltered, so with some URL forms or git versions a URL password would reach the sync report, the index and the server's log** To confirm: `exograph sync` on a root whose [[repo]] url is a git:// URL with userinfo, then a search of the report, of the meta table of index/catalog-v1.sqlite and of the log for the password; and the same test of the http form with the oldest git the project supports.
63. **[11a] H3: rotating or removing a URL password in exograph.toml leaves the old one in the mirror's git config** To confirm: Sync, change the password in exograph.toml, sync again, and read mirrors/<id>.git/config.
64. **[11b] The 'store outside every vault' refusal is by path text; a credentials/ that is a symlink into a vault is accepted (reproduced, operator-only)** To confirm: A way for a tool caller or vault content to create or replace <root>/credentials. I found none: note_append refused every symlink and every path outside the vault I tried. It would also matter if a hosted commit (`git add -A`) then put the digest file into a shared vault's git history; I did not run that.
65. **[11b] The exchange answer carries a token without Cache-Control: no-store** To confirm: A proxy or client in the deployment path that stores POST 200 answers, with the exchanged token later found in its cache or log. Most caches do not store POST answers by default.
66. **[11b] A password in a [[repo]] URL is accepted and travels to git's command line and the index catalog** To confirm: A reachable remote with a URL password: scan status, sync and server log output after a successful and a half-failed fetch, and the mirror's git config. I tested only the failing case, against a closed loopback port.
67. **[12a] H1: git output that arrives late becomes empty output on success** To confirm: A git invocation through run_git whose helper inherits stdout and outlives git by 30 s (for example a remote helper or ssh mux), with a caller that acts on the output.
68. **[12a] H2: an unreadable refs/notes/ai is taken for an absent one** To confirm: A mirror with a damaged loose or packed ref for refs/notes/ai while other refs resolve, then `exograph sync` exit 0 with the note rows gone.
69. **[12a] H3: the case-fold spelling check of a vault directory is skipped when the parent cannot be listed** To confirm: On a case-insensitive file system, vaults/person at mode 0311 with a directory bob, then note_append to vault person/bOb succeeding into bob.
70. **[12a] H4: a failed git init plus a failed removal leaves a vault without .git** To confirm: git init fails after writing something the removal cannot delete, then a later write succeeds and hosted mode never commits it.
71. **[12a] H5: an unreadable directory on the way to a note also reads as not_found** To confirm: chmod 000 on projects/, then `read` of projects/p.md answers not_found.
72. **[12a] H6: search silently drops the hits of a note that cannot be read** To confirm: A decision on whether search should flag an unreadable note, then a test of that decision.
73. **[12b] A crash between the log append and the note rename also triggers P0-12b-1** To confirm: A script that kills (SIGKILL) a note_append between the log append and the rename, for example by pausing the process with a debugger or a FIFO, then writes from another session within the same second and checks `read` for the write_id.
74. **[12b] A partial write-log line (disk full mid-append) can join the session's next entry and lose it** To confirm: On Linux, a small tmpfs or ulimit -f under a stdio session with two writes, then check that both landed writes are indexed.
75. **[12b] In hosted mode, a write made while the vault's .git is missing stays uncommitted after .git returns** To confirm: Keep the server running longer, or make a second write, and check whether the earlier write is committed. Restart the server and check the commit at start.

## What this run did not cover

- **Platforms.** Everything ran on macOS (APFS, case-insensitive), with git 2.39.5. Not
  Linux, Windows, a case-sensitive or network filesystem, or another git version.
- **Power loss.** `kill -9` cannot drop the operating system's cache, so D-7, D-8 and
  the matching hypotheses rest on source listings. A power-cut test in a virtual
  machine (or a block-device crash simulator) would settle them.
- **The hosting service.** The auditors had no network access to GitHub. One refuter
  did list the remote's pull-request refs, which is how H-2's exposure there was
  confirmed. Pull-request titles, descriptions and comments were not reviewed (see
  the hypotheses).
- **Memory-exhaustion cases.** These were not run on the shared machine: the links to
  `/dev/zero` in R-1 and U-1, and a 4 GiB note.
- **Arithmetic.** 207 of the 611 arithmetic-lint hits in check 0.7's residual run were
  listed but not examined.
- **Fuzzing.** Not run. cargo-fuzz and a nightly toolchain are tier P1 (row 1.10).
- **Script additions.** Several auditors proposed commands to add to `run-p0.sh` so
  their check reruns mechanically. They are in the structured results and have not yet
  been applied to the script.

## How this run was carried out

1. `run-p0.sh` ran every mechanical command once on `82c8c3f` and wrote the raw output
   and [`counts.tsv`](2026-12-p0-evidence/counts.tsv).
2. 29 auditors, each with its own build directory, took one check or one half of a
   check. Paired auditors used different methods: one enumerated from the hits, the
   other attacked from the inputs. Neither saw the other's work.
3. The first session ran the auditors on Fable 5.2. That session ended with 11 of 29
   finished (01a, 01b, 02a, 02b, 03a, 03b, 04a, 05a, 06a, 11a, 11b). A second session
   ran the remaining 18 on Opus 5.5. The 14 that had been interrupted were told to
   treat their predecessor's files as unverified drafts and to rerun every command and
   test themselves.
4. Each auditor's findings then went to a fresh Opus 5.5 agent that had seen none of
   the auditor's reasoning, only each finding's claim and reproducer. Its job was to
   refute each one: run the reproducer, check that it asserts the correct behaviour
   through a real surface, and judge the threat class. That came to 24 refuters, one for each auditor that raised a finding.
5. This file deduplicates the 65 raised findings into 47, ranks them, and records the
   refuters' severity notes.

Nothing was fixed. P1 waits for the owner's decisions on these findings.

## Appendix A: raised findings and their reproducers

Run an ignored Rust reproducer with
`cargo test --locked --test audit_p0_<tag> -- --ignored --exact <test name>`. Run a
script with `bash docs/audits/reproducers/2026-12-p0/<script> <path to the exograph
binary>`; it exits 1 when the defect reproduces. One script, `05b-5.sh`, exited 0 in the
refuter's run of 200 kills; its broad sweep hits the window about once in 900 kills.
P0-05b-1 rests on its Rust test and on the refuter's own focused sweep, which hit it
every time.

| Finding | Raised as | Refuter | Reproducer |
|---|---|---|---|
| W-1 | P0-02a-1 | reproduced | rust test: tests/audit_p0_02a.rs, test a_link_planted_during_a_write_does_not_take_it_outside_the_vault |
| W-2 | P0-03b-2 | reproduced | rust test: tests/audit_p0_03b.rs, tests p0_03b_2_a_hosted_commit_writes_no_repository_outside_the_vault and p0_03b_2_a_hosted_commit_holds_only_file... |
| W-3 | P0-02b-1 | reproduced | rust test: tests/audit_p0_02b.rs, test finding_1_no_log_is_written_through_a_linked_vault_directory (line 2146); also script docs/audits/reproducers... |
| W-4 | P0-04a-4 | reproduced | rust test: tests/audit_p0_04a.rs, tests a_write_changes_nothing_in_a_vault_outside_the_write_reach and a_write_changes_nothing_in_a_vault_the_caller... |
| R-1 | P0-02a-3 | reproduced | rust test: tests/audit_p0_02a.rs, test an_author_record_that_is_a_link_is_not_read |
| R-1 | P0-02b-2 | reproduced | rust test: tests/audit_p0_02b.rs, test finding_2_an_author_record_behind_a_link_is_not_served (line 2191); also script docs/audits/reproducers/2026-... |
| R-2 | P0-02a-2 | reproduced | rust test: tests/audit_p0_02a.rs, test a_note_swapped_for_a_link_during_a_read_is_not_served |
| R-3 | P0-02a-6 | reproduced | rust test: tests/audit_p0_02a.rs, test a_vault_directory_that_is_a_link_is_not_read (the passing half is a_vault_directory_that_is_a_link_is_not_wri... |
| R-3 | P0-02b-3 | reproduced | rust test: tests/audit_p0_02b.rs, test finding_3_read_serves_nothing_through_a_linked_vault_directory (line 2277); also script docs/audits/reproduce... |
| R-4 | P0-04a-2 | reproduced | rust test: tests/audit_p0_04a.rs, test the_exchange_endpoint_answers_alike_for_an_agent_out_of_reach_and_one_that_is_not_there |
| R-4 | P0-04b-1 | refuted | rust test: tests/audit_p0_04b.rs::over_http_the_exchange_refuses_anothers_agent_as_one_that_does_not_exist; also docs/audits/reproducers/2026-12-p0/... |
| R-5 | P0-04a-3 | reproduced | rust test: tests/audit_p0_04a.rs, tests search_time_does_not_grow_with_the_notes_of_vaults_out_of_reach and search_time_does_not_depend_on_the_words... |
| D-1 | P0-05a-4 | reproduced | rust test: tests/audit_p0_05a.rs, test finding_4_a_write_must_not_delete_a_file_the_server_did_not_make |
| D-1 | P0-05b-3 | reproduced | rust test: tests/audit_p0_05b.rs a_write_keeps_the_files_it_did_not_make; docs/audits/reproducers/2026-12-p0/05b-4.sh (tracked file, via the binary)... |
| D-1 | P0-06b-2 | reproduced | rust test: tests/audit_p0_06b.rs a_write_leaves_alone_a_file_it_did_not_create; also docs/audits/reproducers/2026-12-p0/06b-2.sh |
| D-2 | P0-05b-1 | reproduced | script: docs/audits/reproducers/2026-12-p0/05b-5.sh (kill sweep); tests/audit_p0_05b.rs a_vault_left_without_git_by_a_killed_writer_becomes_a_rep... |
| D-3 | P0-05a-1 | reproduced | rust test: tests/audit_p0_05a.rs, test finding_1_a_cut_short_log_line_must_not_swallow_the_entry_of_the_next_write; supporting script docs/audits/re... |
| D-4 | P0-12b-1 | reproduced | rust test: tests/audit_p0_12b.rs::a_failed_write_does_not_erase_a_landed_write_from_the_index (also docs/audits/2026-12-p0-evidence/12b-driver-aband... |
| D-5 | P0-06a-1 | reproduced | rust test: tests/audit_p0_06a.rs: a_hosted_commit_holds_no_half_of_a_write_by_another_process (second writer is the test process, through the call p... |
| D-5 | P0-06b-4 | reproduced | script: docs/audits/reproducers/2026-12-p0/06b-4.sh; also docs/audits/reproducers/2026-12-p0/06b-writers.sh mixed |
| D-6 | P0-05b-2 | reproduced | rust test: tests/audit_p0_05b.rs a_call_that_reports_failure_has_left_the_note_as_it_was; also docs/audits/reproducers/2026-12-p0/05b-2.sh case 03 |
| D-7 | P0-05a-2 | reproduced | command: python3 docs/audits/tools/src_grep.py '\.sync_all\(\)/\.sync_data\(\)/sync_dir\(/F_FULLFSYNC/fsync' / grep '^code' ; sed -n '448,481p' sr... |
| D-7 | P0-05a-5 | reproduced | command: sed -n '251,273p' src/access/credential.rs ; sed -n '396,411p' src/access/credential.rs (output recorded in docs/audits/2026-12-p0-eviden... |
| D-8 | P0-05a-3 | reproduced | script: docs/audits/reproducers/2026-12-p0/05a-3.sh |
| D-8 | P0-05b-5 | reproduced | command: git grep -n -i -E 'core\.fsync/fsyncmethod' -- src docs ':!docs/audits' / wc -l |
| D-9 | P0-05a-6 | reproduced | rust test: tests/audit_p0_05a.rs, test finding_6_a_leftover_temporary_file_must_not_enter_the_vault_history |
| D-9 | P0-05b-4 | reproduced | script: docs/audits/reproducers/2026-12-p0/05b-3.sh part 2b |
| G-1 | P0-03a-1 | reproduced | rust test: tests/audit_p0_03a.rs: a_hosted_commit_runs_no_program_named_by_the_vaults_git_config and a_hosted_commit_names_its_writes_whatever_the_v... |
| G-1 | P0-03b-1 | reproduced | rust test: tests/audit_p0_03b.rs, test p0_03b_1_a_hosted_commit_runs_no_program_named_by_the_vault |
| G-2 | P0-03a-2 | reproduced | rust test: tests/audit_p0_03a.rs: a_hook_in_a_mirror_does_not_run_when_the_mirror_is_fetched and a_fetch_reads_the_configured_url_whatever_the_mirro... |
| G-2 | P0-03b-3 | reproduced | rust test: tests/audit_p0_03b.rs, test p0_03b_3_mirror_commands_run_no_hook |
| X-1 | P0-07r-1 | reproduced | rust test: tests/audit_p0_07r.rs::p0_07r_1_forged_history_cursor_offset_is_not_an_internal_error |
| X-1 | P0-07ta-1 | reproduced | rust test: tests/audit_p0_07ta.rs, a_forged_cursor_offset_does_not_panic_history (ignored); also docs/audits/reproducers/2026-12-p0/07ta-1.sh |
| X-1 | P0-07tb-1 | reproduced | rust test: tests/audit_p0_07tb.rs a_history_cursor_with_a_huge_offset_gets_a_page_or_an_invalid_argument |
| X-2 | P0-07r-2 | reproduced | rust test: tests/audit_p0_07r.rs::p0_07r_2_a_minimum_head_commit_time_does_not_break_map; also docs/audits/reproducers/2026-12-p0/07r-2.sh <binary> ... |
| X-2 | P0-07tb-2 | reproduced | rust test: tests/audit_p0_07tb.rs a_head_commit_at_the_smallest_time_gets_a_map_or_an_error |
| U-1 | P0-02a-4 | reproduced | rust test: tests/audit_p0_02a.rs, test a_link_at_the_writers_own_author_record_is_not_opened |
| U-2 | P0-02a-5 | reproduced | script: docs/audits/reproducers/2026-12-p0/02a-1.sh |
| U-3 | P0-06b-3 | reproduced | script: docs/audits/reproducers/2026-12-p0/06b-3.sh |
| H-1 | P0-01b-1 | reproduced | evidence left out for publication |
| H-2 | P0-01a-1 | reproduced | evidence left out for publication |
| H-2 | P0-01b-3 | reproduced | evidence left out for publication |
| H-3 | P0-01b-2 | reproduced | evidence left out for publication |
| H-4 | P0-01b-5 | reproduced | evidence left out for publication |
| H-5 | P0-01b-4 | refuted | evidence left out for publication |
| H-6 | P0-12a-3 | reproduced | rust test: tests/audit_p0_12a.rs, a_failed_fetch_of_a_tracked_ref_is_reported_and_keeps_the_ref |
| H-7 | P0-11a-1 | reproduced | rust test: tests/audit_p0_11a.rs: a_password_in_a_repository_url_stays_in_the_config, a_password_in_a_repository_url_is_not_on_a_command_line, a_con... |
| H-8 | P0-11a-2 | reproduced | rust test: tests/audit_p0_11a.rs: a_credential_planted_in_a_world_writable_store_does_not_authenticate |
| H-9 | P0-04a-1 | reproduced | rust test: tests/audit_p0_04a.rs, test the_scope_of_a_read_cannot_be_made_outside_the_access_module; supporting commands C2 and C7 in docs/audits/20... |
| H-10 | P0-02a-8 | reproduced | command: git ls-files / grep -ci "clippy.toml" ; git grep -nE "disallowed[-_](methods/types)" -- . ":!docs/audits" / wc -l ; git grep -nE "^\[(wor... |
| H-11 | P0-07sb-1 | reproduced | command: git grep -nE '#!?\[(expect/allow)\(' -- src/syntax / grep -v extract_tests / wc -l |
| H-12 | P0-09a-1 | reproduced | script: docs/audits/reproducers/2026-12-p0/09a-1.sh |
| H-12 | P0-09a-2 | reproduced | script: docs/audits/reproducers/2026-12-p0/09a-2.sh |
| H-13 | P0-09a-3 | reproduced | script: docs/audits/reproducers/2026-12-p0/09a-3.sh |
| H-14 | P0-10-1 | reproduced | script: docs/audits/reproducers/2026-12-p0/10-1.sh; also tests/audit_p0_10.rs::every_crate_target_forbids_unsafe_code (ignored) |
| H-15 | P0-11b-1 | reproduced | command: cargo tree --locked -i subtle; cargo tree --locked -i constant_time_eq; grep -c -E '^name = "(subtle/constant_time_eq)"' Cargo.lock; git ... |
| H-16 | P0-07r-3 | reproduced | rust test: tests/audit_p0_07r.rs::p0_07r_3_an_expiry_ending_in_a_multibyte_character_is_refused_not_a_panic |
| H-16 | P0-07ub-1 | reproduced | rust test: tests/audit_p0_07ub.rs credential_issue_with_a_multibyte_expiry_is_refused_without_a_panic; also docs/audits/reproducers/2026-12-p0/07ub-... |
| H-17 | P0-08-1 | reproduced | rust test: tests/audit_p0_08.rs::a_command_whose_reader_has_gone_fails_without_a_panic |
| H-18 | P0-12a-1 | reproduced | rust test: tests/audit_p0_12a.rs, reading_an_unreadable_note_is_internal_not_not_found |
| H-18 | P0-12a-2 | reproduced | rust test: tests/audit_p0_12a.rs, status_does_not_report_an_empty_vault_when_the_catalog_cannot_be_read |
| H-19 | P0-12b-2 | reproduced | rust test: tests/audit_p0_12b.rs::a_sync_recovers_once_a_read_only_catalog_is_restored and ::a_landed_write_becomes_searchable_once_a_read_only_cata... |
| H-20 | P0-06b-1 | reproduced | script: docs/audits/reproducers/2026-12-p0/06b-1.sh; also tests/audit_p0_06b.rs a_read_beside_the_first_index_pass_never_fails_with_internal |
| H-21 | P0-05a-7 | reproduced | rust test: tests/audit_p0_05a.rs, test finding_7_a_note_with_a_long_name_can_be_appended_to |
| H-22 | P0-02a-7 | reproduced | rust test: tests/audit_p0_02a.rs, test a_note_path_that_starts_with_a_dash_is_refused |
