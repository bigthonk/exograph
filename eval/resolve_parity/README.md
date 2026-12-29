# Which line does a correction replace?

Run this offline beside the [tier 1 oracle](../../docs/EVAL.md) or after the
[rewrite checks](../../CONTRIBUTING.md). [resolution_cases](../resolution_cases/)
judges a client's answer. Here the questions go directly to the binary's
`read` and `links` tools, including when a pointer should find **no line**.
The runner creates temporary roots, homes and a disposable local credential.
It starts `exograph serve` over stdio and loopback HTTP. It needs no external
server, model, existing credential, vault or index.

From the repository root with Python 3.9 or later, using the same Cargo binary
as the rewrite tests (adjust the path if you set `CARGO_TARGET_DIR`):

```sh
python3 eval/resolve_parity/parity_test.py
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
binary=rattle/rust/target/debug/exograph
python3 eval/resolve_parity/run.py --binary "$binary"
python3 eval/resolve_parity/run.py --binary "$binary" --wrong-edge  # expect exit 1
python3 eval/resolve_parity/run.py --binary "$binary" --stale-edge  # expect exit 1
```

On x86-64 Linux with AVX2 and the [Rattle toolchain](../../rattle/TOOLCHAIN.md),
add the native executable from the same checkout:

```sh
(cd rattle && bazel build //rt/crates/exograph:exograph_rt)
python3 eval/resolve_parity/run.py --binary "$binary" \
  --native rattle/bazel-bin/rt/crates/exograph/exograph_rt
```

With no `--native`, the report says that comparison was skipped. With it, each
binary must pass independently and give equal JSON replies on the same calls
(plus equal `stderr` on one-shot and clean `exograph call` probes; `serve` logs
carry ephemeral root paths and ports and are checked separately for leaks and
exit status). Use trusted binaries. The runner cannot establish their build
provenance. This check runs manually, outside CI.

## Where the expectations come from

The native [Resolver contracts](../../rattle/rt/crates/exo_notes/src/resolve.rt)
equate `candidates` and `resolve` with functions of **one vault's** paths and titles
in insertion order in [Resolve.antt](../../rattle/rt/crates/exo_notes/specs/Resolve.antt).
These are different operations. For a correction with a line id,
[`target_with` and `holder`](../../rattle/rt/crates/exo_notes/specs/Writes.antt)
take the first candidate holding that id. A source citation uses `resolve`
with source preference. [cases.py](cases.py) lists the expected direct edges
by hand. Neither binary supplies the answers. Line ids and checksums come from
the Markdown bytes by [contract 4.4](../../docs/CONTRACT.md#44-line-ids-and-pointers).

| Native clause or surrounding rule | Witness and observable result |
|---|---|
| `strip_lead`, `attempt_all`, `by_path`, `titled`, `stemmed`, `file_stem` | In `precedence`, `.//rules/hours.md`, `/rules/hours` and stem `hours` find the original. Path plus `.md` beats title and title beats stem even when only the lower priority match has the id. |
| `candidates`, `nonempty_or`, `before_heading`, `hash_from`, `heading_cut` | `Hours #day#time` falls back to the trimmed prefix. In `literal`, title `Hours#day` wins outright, even when the requested id is only in `Hours`. |
| `equal_from`, `candidates` and `Writes.holder` | In `holder`, of three notes titled Hours in path order, the first lacks the line. Both later notes hold identical text. The outgoing edge and the reverse replacement must select `rules/hours.md` before `z.md`. |
| `after_slash`, `file_stem`, `stem_from` | In `stems`, two notes hold the same line and have the same stem. The padded target resolves to `a/b/hours.md` before `rules/hours.md` despite reverse creation order. |
| `resolve`, `attempt`, `find`, `accepts`, `layer_of` | In `source`, a citation with a heading selects `sources/log.md` over a derived namesake. An exact path with no source match still finds a derived note. A missing citation stays unresolved. |
| `heading_cut`, `Writes.found_or` and contract 4.4 | In `unresolved`, a missing title, a wrong id and a heading alone yield explicit false pointers, no outgoing edge and no replacement on the old line. |
| [Build.pointer_close and closes_of](../../rattle/rt/crates/exo_notes/specs/Build.antt) | `precedence` has four corrections in reverse date order. All four appear and the earliest date closes the original. `before → late → chain` adds a correction and then replaces it, checking both direct edges. `pending → arrived → changed` adds a missing target then edits it, resolving and breaking the same pointer. |
| Per-vault inputs and [access rules](../../docs/CONTRACT.md#7-version-2-scopes-identity-and-access) | `vaults` has identical titles and paths in two vaults. Ali can read both local corrections. An org pointer whose id exists only in the team vault stays unresolved. Bo's `limited` view must match `control` without the team files, including explicit `not_found` answers on both tools. |
| Direct resolution | In `cycle` a correction in East points into West and a correction in West points back to the correction in East. Both edges survive. This is a cycle of notes. The line ids include the pointers themselves, so this fixture does not form a cycle of line ids. |

Each sequence reuses a temporary root with an isolated home and a fresh
`exograph call` process per request. The runner checks the note bytes and every
observation, including the pointer flag, dates, reverse locations and span
summary. It compares all outgoing edges at depth one, including multiplicity,
vault, path, checksum, line number and id. Missing observations, incomplete pages,
timeouts, unexpected errors and mismatches fail the run. A denial is checked
separately and never counted as an empty edge list. Diagnostics use fixture
labels and replace unknown locations with `?`.

To replay a counterexample, rerun the same command and look up the named case.
`--wrong-edge` changes just the expectation for `holder` to `edit supersedes copy`.
The real edge should read `edit supersedes old`. `--stale-edge` keeps the obsolete
`edit supersedes alpha_old` expectation on `warm_fs_vanished` after `a/hours.md`
disappears, proving detection on both `read` pointers and `links` edges.
[parity_test.py](parity_test.py) also supplies reversed, duplicated, omitted,
stale-reverse, ambiguous-title, leaking and cross-vault replies to the judge.

## Warm readers and access changes

[warm.py](warm.py) keeps a primary reader connected through each four-step
sequence. It runs `exograph sync` and waits 4.2 seconds before opening the
readers, past the [three-second threshold](../../rattle/rust/crates/exo_git/src/stamp.rs)
for reusing unchanged note bodies (#949). At every step a fresh `exograph call`
process must agree with each MCP tool reply. The primary reader checks the
whole graph. Each extra reader checks one query against that same graph.
Both the warm and fresh answers must meet the following expectations.

- `read` returns the exact note, pointer flags, `superseded_by`, `superseded`
  and validity dates. Title lookup returns the unique note or the exact
  ordered list of ambiguous candidates.
- `links` in both directions returns the complete depth-one edge set and
  the reader's current vaults.
- Hidden notes must give an explicit `not_found` on all three calls. Missing
  data, incomplete pages and errors such as a timeout fail the check.

The runner checks for hidden claims (including unique sentinel text), line
ids, checksums, paths and vault names in replies, MCP frames, HTTP headers
and new server log output. It allows values shared with visible notes and
identifiers supplied by the request. Failures on denied calls use labels like
`hidden#0`. These are checks for specific fixture strings, so they cannot rule
out arbitrary encodings or partial disclosures.

### File permissions over stdio

The primary `exograph serve --as person:ali` reader starts each view by
reading `a/hours.md`. Seven other processes each repeat one query as their
first and only request in every view. They read the pointing note, follow
its outgoing links, look up `Hours`, query incoming links on each of the
three candidates, or read the replacement. This exposes stale answers that
a preceding request could otherwise refresh.

| Step | Change in the org vault | Expected result |
|---|---|---|
| `warm_fs_initial` | `a/hours.md` holds the old line. `m/hours.md` lacks it. `z/hours.md` also holds it but starts unreadable. | Both the correction and the citation in `changes.md` target `a/hours.md`. |
| `warm_fs_vanished` | `chmod 000 a/hours.md` | The correction has `resolved: false` and no edge. The citation and unique title lookup move to `m/hours.md`. |
| `warm_fs_replaced` | `chmod 600 z/hours.md` | The correction targets `z/hours.md`. The citation stays on `m/hours.md`. Only these two title candidates appear. |
| `warm_fs_restored` | `chmod 600 a/hours.md` | Both edges return to `a/hours.md` by path order. The other two notes lose their reverse edges and the replacement loses its closing date. |

### Team access over HTTP

The primary and nine extra loopback servers share one disposable credential
from `exograph credential issue`. Each opens a session with MCP protocol
`2025-06-18`. One extra reader repeats the unscoped title lookup. For each
team, four others independently repeat a target read, an incoming link query,
a correction read and an outgoing link query. Each runs just that query in
every view, including replacement and restoration. Separate servers prevent
one request from refreshing another reader's in-memory cache.

The runner atomically replaces `exograph.toml` to move Ali from `shed` to no
team, then to `barn`, then back to `shed`. The four examples are
`warm_http_initial`, `warm_http_revoked`, `warm_http_replaced` and
`warm_http_restored`. The org and both team vaults contain `Hours` with
distinct claims. Each correction resolves within its vault. Only accessible
vaults may contribute title candidates.

### When to reconnect

Stdio keeps its startup identity and team configuration. Restart the process
after a membership change. The separate `stdio_boundary` example opens a
reader without sync or a settle wait. Removing Ali from `shed` changes the
fresh process's answer immediately. The old stdio reader still sees the team
note until reconnect, when the new reader must match the fresh process.
File permission changes within a reachable vault take effect without restart.

HTTP [refreshes access](../../rattle/rust/crates/exo_cli/src/tools.rs) for
each tool call. Keep the same session for team changes. A revoked or expired
credential requires a new credential and session. Removing the caller can
also prevent authentication. These credential changes and invalid config
files are outside this sequence.

## Limits

These are finite observations of the supplied executables. Only the native
contracts have proofs. The public tools hide internal note numbers, full lists
of rejected candidates, and the fallback index retained when no candidate holds
the id. Real vaults cannot supply duplicate identical paths in one vault.
The [parser](../../rattle/rust/crates/exo_vault/src/parse.rs) trims the target
before resolution, so the padded example cannot isolate `strip_lead`'s trim.
These calls cannot establish the trim laws, arbitrary byte handling, or behavior
on invalid UTF-8. The examples omit write warnings, multi-hop traversal,
network filesystems, concurrent write races and deciding which claim to believe.
The access checks cover these calls, transports and readers only.

`warm_fs_*` requires a non-root POSIX user on a filesystem enforcing
`chmod 000`. Running as root fails with `no usable result`. Waiting makes
unchanged files eligible for reuse under local timestamp assumptions.
The public calls cannot show whether the reader actually reused cached data.

`warm_http_*` requires permission to bind ephemeral loopback ports. The
client sends the same validated `Mcp-Session-Id` on subsequent requests
and rejects conflicting echoes. It cannot inspect server-side session reuse.
The portable server exits 0 on `SIGTERM`. Native `exograph_rt` currently
uses the default signal disposition. The runner accepts either shutdown
status and rejects any other.

The runner pins the bytes of `Resolve.antt` to catch drift. If they change,
review the table and fixtures against the new clauses before updating `DIGEST`
in [run.py](run.py). This guard does not check the surrounding specs or proofs.
