# Would the ramp decision still have support without the dispatch?

Four reports that the Quay Street lift is closed lead to the same dispatch.
Priya also visited the lift. Remove the dispatch from the graph in memory
and **four paths disappear, one remains**. The objection to taking the ramp
stays on record. A reviewer can open the field report and weigh the objection.

## Try the synthetic case

From the repository root with Python 3.9+ and Cargo, run

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH="${CARGO_TARGET_DIR:-$PWD/rattle/rust/target}/debug/exograph"
python3 -B examples/decision-sensitivity/demo.py --binary "$EXOGRAPH"
python3 -B examples/decision-sensitivity/demo.py --binary "$EXOGRAPH" --joint
python3 -B examples/decision-sensitivity/demo.py --binary "$EXOGRAPH" --discover
python3 -B -m unittest discover -s examples/decision-sensitivity -v
```

Only the demo and tests create notes and run `sync --no-fetch`, in temporary
homes. No model, account or remote server is needed. Without `EXOGRAPH` the
tests replay public tool replies and skip the portable server checks.

The [continuity lift question](../../eval/continuity/README.md) asks how
many observations underlie five reports. The [lineage example](../source-lineage/)
finds two visible origins. The replay test takes one more step. Excluding
the Digest also breaks Scout's path, leaving three paths to **both** origins.
[The demo](demo.py) makes the operator's dispatch a separate observation so
that you can instead exclude it and lose **all** routes to the bulletin.

With `--joint`, the demo also excludes Priya's visit. One report shows
which paths survive both exclusions in `remaining`, summarizes each
omission separately in `single_omissions` and keeps the objection in `reviews`.

| Excluded observations | Paths left | Distinct origins left |
| --- | ---: | ---: |
| Dispatch | 1 | 1 |
| Visit | 4 | 1 |
| Dispatch and visit | 0 | 0 |

## Use your own decision

1. Follow the [memory workflow](../memory-workflow/WORKFLOW.md) to check
   identity, scope and replacements. Use detailed `read` and
   [source lineage](../source-lineage/) to select the exact choice and
   the observations you want to test. Copy their vault-relative note paths
   and 12-digit line IDs. They must belong to the same vault. A note under
   `sources/` is a document. Select the observation citing it.
2. On a stable, synced local root, keep the same identity and repeat
   `--for` for acting parents as needed. Repeat `--exclude` to test up to
   eight distinct observations together. The decision itself cannot be
   excluded. Choose the group explicitly, for example two reports that
   depend on the same feed.

```sh
python3 -B examples/decision-sensitivity/what_if.py --binary "$EXOGRAPH" \
  --root "$ROOT" --as person:alex --vault org \
  --decision "$CHOICE_NOTE" "$CHOICE_ID" \
  --exclude "$REPORT_NOTE" "$REPORT_ID" --exclude "$OTHER_NOTE" "$OTHER_ID"
```

3. Inspect the hypothetical JSON. Each path runs from the choice to a
   source or code pin. Open each `loc` with `read` and check the checksum or
   commit. Inspect `reviews` in the original direction. Contradictions and
   replacements remain visible even when the hypothetical removes one end.

With one `--exclude`, `excluded` is a single location. With several, it
lists locations sorted by note and line ID. Compare `remaining` with the
path and origin counts in `single_omissions`. Each row omits just that
observation from the original walk. **`joint_loss` is true when every
single omission leaves a path and the group leaves none.** A smaller
group might do the same. Use `--discover` below to look for such groups.
Neither mode establishes which observations would fail together.

| Result | Meaning for the paths in this view |
| --- | --- |
| `support remains` | Some paths were lost and at least one remains. |
| `no remaining paths` | Every resolved path contained at least one excluded observation. |
| `unchanged` | All selections were found and none lay on a support path. |
| `unknown` | Inspect `unknowns`. Lists can be partial. A null list means the comparison was unavailable. |

Exit 0 covers the first three answers, 1 means unknown and 2 means invalid
arguments. When coverage is incomplete, `joint_loss` is null and counts
cover only resolved paths. An empty list cannot rule out more paths.
If any selection is unavailable, the whole comparison is unavailable.

## Find the smallest losses

Keep the same identity, vault and decision. Replace all the `--exclude`
arguments with `--discover` to search the observations on the visible paths.

```sh
python3 -B examples/decision-sensitivity/what_if.py --binary "$EXOGRAPH" \
  --root "$ROOT" --as person:alex --vault org \
  --decision "$CHOICE_NOTE" "$CHOICE_ID" --discover
```

The demo finds **dispatch and visit** without naming either one. Losing both
breaks all five paths to the two origins. The objection stays visible.
This hypothetical loss of support does not reverse the adopted choice.

1. Check `walk.complete` and `unknowns`. Discovery walks once. `paths` lists
   exact routes, including separate routes to a shared origin. Only intermediate
   observations can be excluded. The choice and the terminal source documents
   or code pins stay fixed. A direct citation survives every such exclusion.
2. Read `search.minimal_sets` in increasing size order. Each set breaks every
   path and every proper subset leaves a path. Sets can differ in size. For a
   choice citing just Digest and Paper, both copied from Dispatch, losing
   Dispatch alone or losing Digest and Paper together would suffice.
3. Each `excluded` list gives zero-based indexes into `search.candidates`,
   sorted by note and line ID. Each entry in `witnesses` gives a smaller
   exclusion (including the empty set) and the zero-based index of a surviving
   `path` in `paths`. To inspect a set in detail, pass its candidate locations
   back to `--exclude` on the same stable root.

Exit 0 means `minimal sets found` or `no observation cut`. The latter means
a direct citation cannot be removed this way. Exit 1 means `unknown`.
If the walk has a gap or no resolved support, `search` is null. Paths can
be partial, or null if the decision was unavailable.

The search tries at most eight exclusions per set and 4,096 combinations
in total, counting even supersets of known answers. `search.visited` counts
combinations against `max_combinations`. If either that limit or `max_size`
leaves combinations untried, `search.complete` is false and the result is
`unknown`. Listed sets still have witnesses. An empty partial list says
nothing about resilience. A direct citation settles the question with zero
combinations.

## What the graph says

- The named line defines the scope, including when it is an older choice
  or a claim. The command follows explicit outgoing `src`, `endorses` and
  resolved code anchors. A `[reason]` labelled `#stated` that points directly
  to the choice can also contribute its citations under the
  [decision record convention](../decision-record/CONVENTION.md).
  An uncited reason adds no path and leaves the comparison unchanged.
  A declared citation that cannot be resolved still makes the result unknown.
  Check the wording yourself. Other mentions, served context and guessed
  reasons supply no support. Contradictions in prose are outside this walk.
- Each path containing one or more selected locations appears once in `lost`.
  A surviving path to the same origin still counts. Origins group source
  documents by vault and path, code by repository and path, and whole commits
  by repository and ID. Counts prove neither independence nor truth.
  No path shows causation, establishes a majority or changes a decision.
- The command uses only `status`, `read` and `links` through local
  `exograph call`. This avoids starting a background indexer. Tests compare
  every file in the temporary root, including the index, after each run.
  The server enforces visibility under the asserted identity. Use a trusted
  machine and keep results within that audience. A declared citation with no
  visible edge leaves a gap. An entirely invisible relationship cannot be
  detected. Separate calls have no shared snapshot. Note references resolve
  to current versions. Check dates, supersessions and code drift separately.
- A missing or ambiguous line, missing origin, cycle, skipped inputs, changed
  checksum, failed or cut page or exhausted budget can leave an unknown.
  `status` combines skips across all vaults the caller can read. Even a skip
  in another readable vault leaves the result unknown because the server
  does not identify which vault had the gap. Links omit titles, so the
  comparison checks distinct target paths per relation and line ID.
  Two titles for the same note can also leave a gap.
  A derived note cited as a whole must have just one observation. As in
  source lineage, hand-authored notes can cite derived reports, while
  `note_append` accepts source documents as `src` targets. The walk allows
  eight hops and 128 edge visits, including incoming mentions checked for
  stated reasons. Discovery reports both caps and the visits used in `walk`.
  Observation reads allow 2,000 lines.
  Links allow four outgoing and twenty incoming pages of 50 per observation.
  A source needs only its location and checksum, so its text can be truncated.
