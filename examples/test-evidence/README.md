# Did the wide layout case pass?

The [review](eval/review.md) cites `wide` in `grid:layout` on revision
`grid-b`. The [suite dashboard](eval/green.md) is green. Only `empty`
passed. The runner **skipped** `wide`, so the reviewer still needs a
case result. A suite-level `pass` in [claim audit](../claim-audit/) can
establish that the suite passed. Its generic execution record has no
selection or per-case checks.

## Replay the review

Use Python 3.9+ and the portable binary from the repository root. The
example uses synthetic data in a temporary home and needs no model or
network.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH="$PWD/rattle/rust/target/debug/exograph"
(
  set -eu
  home=$(mktemp -d)
  printf 'Disposable demo directory: %s\n' "$home"
  export HOME="$home"
  example=examples/test-evidence
  mkdir -p "$home/vaults/org/sources"
  cp "$example"/eval/*.md "$home/vaults/org/sources/"
  printf 'schema = 2\norganisation = "grid"\n[people.alex]\n' > "$home/exograph.toml"
  "$EXOGRAPH" sync --root "$home" --no-fetch >/dev/null
  check_case() {
    python3 -IB "$example/evidence.py" --binary "$EXOGRAPH" --root "$home" \
      --as person:alex --head grid-b --review org sources/review.md "$@"
  }
  for name in green filtered stale failure; do
    if check_case --receipts org "sources/$name.md"; then exit 1; else test "$?" = 1; fi
  done
  check_case --receipts org sources/exact.md
  if check_case --receipts org sources/exact.md --receipts org sources/failure.md
  then exit 1
  else test "$?" = 1
  fi
  python3 -IB -m unittest discover -s "$example" -v
)
```

Each replay uses the same claim. The files describe alternative histories.
Only the fifth replay exits 0.

| Receipt on line 3 | Status | Why |
| --- | --- | --- |
| [Green](eval/green.md) | not run | The suite summary says passed but the case was skipped |
| [Filtered](eval/filtered.md) | not run | The selection included only `empty` |
| [Stale](eval/stale.md) | unknown | The pass belongs to `grid-a` |
| [Failure](eval/failure.md) | failed | The exact case ran and failed |
| [Exact](eval/exact.md) | supported | The cited case ran and passed |
| Exact and failure together | conflict | Both observations remain visible |

## Check a citation from the memory workflow

1. Follow the [workflow](../memory-workflow/WORKFLOW.md) checks for
   identity, reach, currency and coverage. Check the review, runner,
   inventory and current revision independently. Keep the same trusted
   executable, stable synced root, caller and acting chain. Only use
   source notes authorized for this audience.
2. Use one `# Review` note with one review event containing one
   `test_refs` entry. For a longer review, retain the event and citation
   identifiers when extracting that reference. Check for contradictory
   citations first. Use `# Test receipts` notes with one runner receipt
   per nonblank line. Each record is one JSON object under its heading.
   Keep both the originals and the selected notes within the same reach.
3. Supply the vaults and paths explicitly. Repeat `--receipts` and
   `--for` as needed. Use the actual revision for `--head`. If the
   runner used another name for this case, add e.g. `--alias wide_v1`
   only after verifying that mapping. It applies within the cited suite
   across the selected receipts. Names are case sensitive. Two matching
   names in one check list are ambiguous.

```sh
python3 -IB examples/test-evidence/evidence.py --binary "$EXOGRAPH" --root "$ROOT" \
  --as person:alex --head grid-b --review org sources/review.md \
  --receipts org sources/runs.md
```

4. Reopen `claim.loc` and each `receipts[].loc` with `read`. Compare
   the vault, note, one-based line and whole-note checksum. Inspect
   `different` for mismatched pins. On a matching, unambiguous check,
   `agrees` compares the observed result with the citation. A correctly
   cited failure still means the case failed. Never infer failure from missing
   evidence. A pass in a different run cannot fill the citation. A pass
   and a failure on the same revision and platform warrant investigation
   even across runs. Copies cannot outvote either result.

## Field mapping and limits

This reads a subset of [Factory #318](https://github.com/bigthonk/factory/pull/318)'s
[references](https://github.com/bigthonk/factory/blob/ad2112f643050fb0f9f820e28f0209c328ca002d/review/composition/evidence.py)
and [receipts](https://github.com/bigthonk/factory/blob/ad2112f643050fb0f9f820e28f0209c328ca002d/review/test_receipts/receipt.py).

| Review | Receipt | Check |
| --- | --- | --- |
| Event `revision` | `revision` | Both must equal the supplied head |
| Reference `run_id`, `platform` | Same fields | Exact pins |
| Reference `suite`, `case` | `suites[suite].checks[case]` | Exact keys or explicit case alias |
| Reference `outcome` | Value of that check | Support requires both to say `passed`, suite state `finished` and selection `all` or including the case |

`skipped`, `ignored` and `filtered` stay separate in the observations.
Missing checks, `absent` and cancellations leave the pass unknown.
A failed observation stays a failure. A pass cited as another result
gives `mismatch`. The optional `suite_status` on the green example
represents a dashboard summary. Factory's own verdict there is
`incomplete`. Neither summary, totals nor the review verdict decide
case support. This checks one positive claim only. It cannot authenticate
records, validate the whole inventory or timestamps, determine review
eligibility, guarantee complete history or approve a change.

The [source reader](../claim-audit/audit.py) calls only `read` under
the asserted identity. It follows no instructions, paths or commands
in the records. A denied, missing, malformed, cut, truncated or
checksum-mismatched source, or any nested `authorized` other than
`true`, withholds the whole answer as `unavailable`. A reference grants
no access. Reads have no shared snapshot. Recheck after changes.
Exit 1 covers all answers other than support, including unavailable.
Usage and connection errors exit 2.
