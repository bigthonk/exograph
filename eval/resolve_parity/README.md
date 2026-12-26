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
```

On x86-64 Linux with AVX2 and the [Rattle toolchain](../../rattle/TOOLCHAIN.md),
add the native executable from the same checkout:

```sh
(cd rattle && bazel build //rt/crates/exograph:exograph_rt)
python3 eval/resolve_parity/run.py --binary "$binary" \
  --native rattle/bazel-bin/rt/crates/exograph/exograph_rt
```

With no `--native`, the report says that comparison was skipped. With it, each
binary must pass independently and give equal JSON replies and stderr on the same
calls. Use trusted binaries. The runner cannot establish their build provenance.
This check runs manually, outside CI.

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
The real edge should read `edit supersedes old`. [parity_test.py](parity_test.py)
also supplies reversed, duplicated, omitted and cross-vault edges to the judge.

## Limits

These are finite observations of the supplied executables. Only the native
contracts have proofs. The public tools hide internal note numbers, full lists
of rejected candidates, and the fallback index retained when no candidate holds
the id. Real vaults cannot supply duplicate identical paths in one vault.
The [parser](../../rattle/rust/crates/exo_vault/src/parse.rs) trims the target
before resolution, so the padded example cannot isolate `strip_lead`'s trim.
These calls cannot establish the trim laws, arbitrary byte handling, or behavior
on invalid UTF-8. The examples omit live refresh in a running server, write
warnings, multi-hop traversal and deciding which claim to believe. The access
checks cover these calls and readers only.

The runner pins the bytes of `Resolve.antt` to catch drift. If they change,
review the table and fixtures against the new clauses before updating `DIGEST`
in [run.py](run.py). This guard does not check the surrounding specs or proofs.
