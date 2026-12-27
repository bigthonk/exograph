# Which line does a correction replace?

Run this offline beside the [tier 1 oracle](../../docs/EVAL.md) or after the
[rewrite checks](../../CONTRIBUTING.md). [resolution_cases](../resolution_cases/)
judges a client's answer. Here the questions go directly to the binary's
`read` and `links` tools, including when a pointer should find **no line**.
No server, model, credential, existing vault or index is needed.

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

[warm.py](warm.py) extends the one-shot examples with long-lived readers run
after `exograph sync` and a 4.2 s settle wait (past `exo_git::SETTLE_SECONDS = 3`)
so unmodified notes satisfy the timestamp conditions eligible for settled-body
reuse (#949). Every step checks forward links (`links direction="out"` and `read`
pointers), reverse links (`links direction="in"`, `read` `superseded_by`,
`superseded` and `valid.to`), title-only `read` lookups, explicit `not_found`
answers on hidden notes, zero leakage of hidden sentinel claims, line ids,
checksums, unrelated paths or vaults across both raw MCP responses (headers/envelopes)
and server logs, and exact JSON equality with a fresh `exograph call` process.
Denied probes use opaque `hidden#N` labels so diagnostics never echo hidden
paths or vault names.

- **Filesystem permission changes over warm stdio sessions (`warm_fs_*`):** Four
  `exograph serve --as person:ali` processes warm on the initial settled view so
  that after `chmod 000 a/hours.md` each of revoked-note `read`, pointing-note
  `read`, pointing-note outgoing `links` and title-only `read` runs as the very
  first request on an independent warm reader. The primary session stays
  connected across all four transitions without reconnect:
  1. `warm_fs_initial`: `a/hours.md` (holds `old` + sentinel) and `m/hours.md`
     (lacks `old`) are readable; `z/hours.md` (holds `old` + sentinel) is
     `chmod 000`. Both `edit` (`supersedes`) and `cite` (`src`) target `a/hours.md`.
  2. `warm_fs_vanished`: `chmod 000 a/hours.md` while `changes.md` and
     `m/hours.md` stay untouched. `edit` becomes explicitly unresolved (`resolved: false`),
     its outgoing edge drops, `cite` shifts to `m/hours.md` (forward and reverse),
     `read(note="Hours", vault="org")` resolves unambiguously to `m/hours.md`,
     and neither hidden note leaks.
  3. `warm_fs_replaced`: `chmod 600 z/hours.md` while `a/hours.md` stays hidden.
     `edit` resolves to `z/hours.md` (forward and reverse `superseded_by`/`links in`),
     `cite` remains on `m/hours.md`, and title lookup lists only `[m/hours.md, z/hours.md]`.
  4. `warm_fs_restored`: `chmod 600 a/hours.md`. Both `edit` and `cite` switch
     back to `a/hours.md` (path order), `z/hours.md` drops its reverse
     `supersedes` edge, `superseded_by` and `valid.to`, and `m/hours.md` drops
     its reverse `src` edge.
- **Team membership changes over warm HTTP MCP sessions (`warm_http_*`):** Three
  `Mcp-Session-Id` sessions on one `exograph serve --http 127.0.0.1:0` server
  (bearer token from `exograph credential issue`, validated non-empty session
  ids) warm on `ali` in `["shed"]` so that after revoking `shed` each of revoked
  `read`, revoked incoming `links` and cross-vault title `read` runs as the very
  first request on an independent warm HTTP session. The primary session stays
  connected across atomic `exograph.toml` edits moving `ali`'s teams through
  `["shed"]` (`warm_http_initial`), `[]` (`warm_http_revoked`), `["barn"]`
  (`warm_http_replaced`) and `["shed"]` (`warm_http_restored`). Three vaults
  (`org`, `team/shed`, `team/barn`) each hold a duplicate-titled `Hours` note
  with distinct sentinels. Each step checks forward/reverse links, cross-vault
  title resolution (`read(note="Hours")` without `vault`), `vaults` scope lists,
  explicit `not_found` for hidden vaults, zero leaks (including raw SSE frames,
  HTTP headers, server logs and tokens), and exact parity with `exograph call`.
- **Session boundaries requiring reconnect (`stdio_boundary`):**
  - **Stdio `exograph serve`:** `[people.*]`, `[agents.*]`, `organisation` and
    `--as`/`--for` identity are read once at process start (`Follow` reloads only
    `[[repo]]`). Membership changes in `exograph.toml` therefore require
    reconnecting (starting a new `exograph serve` process); `stdio_boundary`
    verifies both that an open stdio session keeps its startup `team/shed` reach
    after `exograph.toml` removes `shed` and that a reconnected stdio session
    immediately drops `team/shed` and matches `exograph call`. Filesystem
    permission changes (`chmod`) on notes inside reachable vaults do not require
    reconnect.
  - **HTTP `exograph serve --http`:** `SessionTools::refresh_access` reloads
    `exograph.toml` people, agents and organisation on every request for an open
    `Mcp-Session-Id`, so team changes apply without reconnect. Reconnecting or
    re-authenticating is still required when a bearer token is revoked or expires
    or when the caller's person/agent is removed from `exograph.toml` (HTTP 401);
    an unreadable or invalid `exograph.toml` fails closed with HTTP 503 until fixed.
  - **Pagination cursors:** Cursors expire when readable vault contents change,
    requiring a fresh query from the first page.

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

`warm_fs_*` requires a non-root POSIX user on a filesystem that enforces
`chmod 000`; running as `uid 0` fails with `no usable result` rather than
reporting a false pass or a false leak. Settled-cache warmups wait 4.2 s per
root using local filesystem timestamps; because these checks are black-box over
the public MCP tools, they establish conditions eligible for settled-body reuse
but cannot directly observe internal cache hits (a binary that reloads every
note on every call can still pass). `warm_http_*` binds loopback
`127.0.0.1:0` and issues a temporary local credential inside an isolated
temporary root; the token is never written to output or diagnostics. The
portable HTTP server exits 0 on `SIGTERM`; the native `exograph_rt` binary
currently uses the default `SIGTERM` disposition (`-SIGTERM`), so shutdown
accepts both and rejects any other exit status.

The runner pins the bytes of `Resolve.antt` to catch drift. If they change,
review the table and fixtures against the new clauses before updating `DIGEST`
in [run.py](run.py). This guard does not check the surrounding specs or proofs.
