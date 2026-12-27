# Where did the relay hunch become a fact?

Three reports repeat a guess about a relay. In [the reports](eval/reports.md),
the brief still says “could trip” on line 4. The digest says “trips” on
line 5. The bulletin repeats the digest. **Ask about the change from
brief to digest**, even if the bulletin is the report you started with.

## Try it offline

From the repository root with Python 3.9+, Git and Cargo, run

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH="$PWD/rattle/rust/target/debug/exograph"
python3 -B examples/claim-audit/relay.py --binary "$EXOGRAPH" --tip bulletin
python3 -B examples/claim-audit/relay.py --binary "$EXOGRAPH" --tip bench
python3 -B examples/claim-audit/relay.py --binary "$EXOGRAPH" --tip shutdown
python3 -B examples/claim-audit/relay.py --binary "$EXOGRAPH" --tip notice --as person:bob
python3 -B -m unittest discover -s examples/claim-audit -v
```

Each demo syncs synthetic notes in a temporary home with fetching disabled.
Bob's command exits 1. The tests compare his entire answer before and after
removing the inaccessible intermediate, and check both readers again after
deleting and rebuilding the index. No model or credentials are needed.

| Tip | Expected result for Alex |
| --- | --- |
| bulletin, summary | Review the digest's hunch → confirmed and the summary's inferred → confirmed, respectively |
| bench, cautious | A chamber test passed, then a report lowered certainty |
| reused, failed | Review a reused receipt and a failed test presented as confirmation |
| shutdown, after-choice | Alex authorized a shutdown. Review the later claim that this proved the threshold |
| notice | Review analysis → notice. Bob can only see the notice on this path |
| brief, unlinked | No increase on the first path. No derivation recorded on the second |

[The labels](test_audit.py) score the exact pair on each of these eleven
paths. Six upgrades found, no extra flags and zero false alarms on five
negative controls. The tests also adapt the explicit line pointer and
answer from the [mixed handoff](../../eval/mixed_handoff/README.md)
`guess-became-fact` trace. The reader failed `guess_kept` there. The
audit points from the recorded hunch to the reader's “confirmed”.

## From the memory workflow

1. Follow the [workflow](../memory-workflow/WORKFLOW.md) to check identity,
   scope, replacements and source text. Pick a report and a single
   proposition, including its conditions. Keep the reader and acting chain
   fixed on a stable, synced root.
2. Use Markdown source notes under `sources/` in the formats below.
   These are local conventions for an explicit handoff log. If adapting
   existing reports, preserve their wording and only record derivations
   they actually identify. Exograph's `stated` means someone said it.
   Use `confirmed` only for an explicit assertion of certainty.
3. Select each allowed vault and path explicitly. Repeat `--claims`,
   `--decisions`, `--runs` and parent `--for` flags as needed. Only select
   decision logs whose human authority you checked and runner records you
   trust. Set `--tip` to the vault, path and ID of the report to review.

```sh
python3 -B examples/claim-audit/audit.py --binary "$EXOGRAPH" --root "$ROOT" \
  --as person:alex --tip org sources/reports.md after-choice \
  --claims org sources/reports.md --decisions org sources/choices.md \
  --runs org sources/runs.md
```

4. Read `path` from oldest to newest. Each candidate gives the two
   assertions, their certainty, vault, path, one-based line and checksum,
   plus a question for a reviewer. Reopen the sources with `read` and ask
   for the evidence before acting. The audit never edits a claim.

## What counts

Use the exact first heading shown in each fixture, then one JSON object
per nonblank line. Use nonempty strings without surrounding whitespace.

- [Claims](eval/reports.md) have an `id` unique in the note, exact `claim`
  key, `text` and `certainty` in increasing order of strength (`hunch`,
  `inferred`, `confirmed`). A noninitial report specifies `derived_from`
  as `[vault, note, id]`. Only this pointer and a matching claim extend
  the path. Equal wording, later dates and other reports in the same
  note establish no link.
- [Decisions](eval/choices.md) have `id`, `claim`, `text`, `derived_from`
  and `decided_by` naming a person. Choosing to act on a hunch leaves
  the hunch in place. Compare the next assertion with the last assertion
  before the decision.
- A claim can cite a `run` from the [execution notes](eval/runs.md)
  used by [reproduction-check](../reproduction-check/). Keep a stable
  runner ID per execution within the claim across all selected notes.
  A matching, unambiguous `pass` first cited at the upgrade counts as
  visible verification. Repeating an earlier run, citing a non-pass or
  just copying text provides no new support at that step.

## Coverage and limits

Exit 0 means `review` or `no candidates` on the recorded path. Exit 1
means `partial`. Check `gaps` even if visible transitions remain. The walk
stops at an unresolved pointer, cycle or 128 records. A malformed, cut,
truncated, unavailable or checksum-mismatched note is omitted whole.
Each note read requests up to 2,000 lines. A missing or conflicting
receipt or an incomplete set of selected execution notes leaves verification
unresolved. A gap earlier in the path can also prevent deciding whether
a passing receipt is new (`unknown prior use`). In both cases a visible
increase still gets a review question. Exit 2 indicates a usage or server
error.

The [stdio client](../why/) calls only `read` under the asserted identity.
Use it on a trusted machine. The server enforces access and the audit
has no fallback identity. Keep output within that reader's audience.
Even a public pointer or quote can disclose sensitive details.
Separate reads have no shared snapshot. The audit cannot authenticate
records, prove independence or truth, discover unrecorded copying or
rule out evidence elsewhere. A flag is a question about what is visible.
