# Can a cached excerpt give away a revoked source?

Run this alongside the [served and cited evaluation](../README.md) when changing a
client that prepares a follow-up from a saved handoff. From the repository root
with Python 3.11 or later, run

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
EXOGRAPH_BINARY=rattle/rust/target/debug/exograph python3 eval/evidence_scope/visibility/test_visibility.py -v
```

For comparison with the frozen binary from the parent evaluation, run

```sh
cargo build --locked
EXOGRAPH_BINARY=target/debug/exograph python3 eval/evidence_scope/visibility/test_visibility.py -v
```

Each test makes a temporary home and invented vaults. No account, model or
network is needed. A nonzero exit means the fixture or a check failed.
The tests compare the whole packet and name mismatched fields. They include
deliberate copies of old diagnostics, citations and excerpts, one at a time.
An extra summary field or a quote passed off as part of the original question
also fails the comparison.

## What to check when resuming

Follow the [handoff workflow](../../../examples/handoff-acceptance/README.md).
Keep the original checklist private. Recheck it in a fresh session as the
receiver. Only the reviewed `--preview` reply is intended for the original
sender, subject to policy. The checker does not create a team summary.
Here `assemble` models a client that adds citations and quotes for local use.
It runs the checker's `evaluate` and `preview` on the same checklist each time.
For both explicit passes and failures it follows `links` and reads the cited
`m1` message again as the receiver. It carries forward only the exact question
supplied by the user.

Nora records a passing depth check in a team vault and a failed ramp check
in the organisation vault. Omar saves a packet while on the team. He then
leaves it. Nora can still open the tide log with its private canary. As a
control, Omar rejoins and only that source file is removed. His saved packet
is available to the client in both cases.

| Field | While authorised | After removal or with the source absent |
| --- | --- | --- |
| Preview diagnostics | No issue for depth | Depth is `unverified` |
| Source citations | Tide and dock locations with checksums | Dock only |
| Generated excerpts | Both log entries | Dock only |
| User text | Original question | Same question |

The explicit ramp failure stays `failed` throughout. The question stays
unresolved, so no packet authorises action. Omar's direct read of the tide
log returns `not_found` in both controls. His private checklist checks can
differ because the evidence note itself is readable in the absent case.
The new packets must match in full, also after rebuilding the revoked reader's
index. A neutral preview alone would miss a client that reused the old quote.

## Limits

Revocation cannot erase Omar's old copy or words someone already put in a
question. This fixture knows the original question and checks it exactly. It
cannot establish authorship or spot a paraphrase in arbitrary input. A manifest
already reveals its references, and the preview fingerprint permits guesses.
Keep both within their intended audience.

This tests local stdio with one source and one message per check. It does not
test hosted sessions, concurrent access changes between calls, a model's
summary, or other clients' caches. It changes no production behaviour.
