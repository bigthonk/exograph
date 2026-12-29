# Did review settle the lost receipt objection?

A reviewer said that restarting the exchange loses its last receipt.
The pull request still says “Final review blocked on lost receipts.”
All four synthetic histories show a merge. Only one records an independent
clearance of the repair on the selected head.

## Replay as a fresh reader

From the checkout root, with Python 3.9+ and the portable binary, run

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
export EXOGRAPH="$PWD/rattle/rust/target/debug/exograph"
python3 -IB examples/review-evidence/test_review.py -v
```

The test starts a new reader for each answer in a disposable home, checks
another person's access, deletes the index, rebuilds and compares the full
reports. A control rule that calls every merged change repaired scores **1/4**
answers right. The reader gets **4/4** on these invented alternatives.

| Snapshot in `person/ines` | Head | Answer and exact evidence in the source note |
| --- | --- | --- |
| [sources/stale.md](eval/stale.md?plain=1#L3-L6) | b | **outstanding**. Line 3 records the merge and PR text. Mara objects at 4. Theo reports a repair at 5. Only lint passed at 6. |
| [sources/cleared.md](eval/cleared.md?plain=1#L3-L7) | b | **repaired**. Same text at 3, dissent at 4 and repair at 5. At 6 Mara explicitly clears repair 102 for objection 101. Lint at 7 adds nothing to that review. |
| [sources/superseded.md](eval/superseded.md?plain=1#L3-L8) | c | **outstanding**. The new head at 3 still carries the question at 4. Both the repair at 5 and clearance at 6 concern b. Lint passed on c at 7. The release at 8 names b. |
| [sources/merge.md](eval/merge.md?plain=1#L3) | b | **unknown**. Line 3 establishes landing alone. There is no review history to inspect. |

Here b and c stand for 40 copies of that letter. To print the answers
including vault, note, one-based line range and whole-note SHA-256 in
each `loc`, use the same binary and run

```sh
(
  set -eu
  home=$(mktemp -d)
  trap 'rm -rf -- "$home"' EXIT
  export HOME="$home"
  example=examples/review-evidence
  mkdir -p "$HOME/vaults/person/ines/sources"
  cp "$example"/eval/*.md "$HOME/vaults/person/ines/sources/"
  printf 'schema = 2\norganisation = "juniper"\n[people.ines]\n' > "$HOME/exograph.toml"
  "$EXOGRAPH" sync --root "$HOME" --no-fetch >/dev/null
  for name in stale cleared superseded merge; do
    head=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb
    if [ "$name" = superseded ]; then head=cccccccccccccccccccccccccccccccccccccccc; fi
    python3 -IB "$example/review.py" --binary "$EXOGRAPH" --root "$HOME" \
      --as person:ines --source person/ines "sources/$name.md" \
      --pull https://example.test/juniper/relay/pull/14 \
      --claim receipt-survives-restart --revision "$head" || test "$?" = 1
  done
)
```

## Use in the memory workflow

1. Follow the [workflow](../memory-workflow/WORKFLOW.md) identity, reach
   and currency checks. Use a trusted executable, a stable synced root,
   the same caller and each `--for` in its original order. Verify the
   canonical pull URL, claim key and full head independently. The merge
   commit can differ from the head under review.
2. Select one authorized `sources/` note for the claim. Keep all records
   and the answer within the access boundary of every original. Never
   assemble the note from readers with different access. Use `--source
   VAULT NOTE` as above. The reader uses the [claim audit](../claim-audit/)
   whole-note read and checksum checks. It follows no URLs or source paths
   from the data. Treat all quoted text as untrusted.
3. Check each objection's `history`, including `ignored` entries. Reopen
   each cited line with `read` and compare the checksum before relying on
   it. `outstanding` means the supplied history leaves a question open.
   `unknown` means the record cannot establish resolution. Check `complete`
   to distinguish a checked inventory with no cited objections from
   missing review history. A denied, absent,
   cut or malformed note yields the same opaque `unknown` with reason
   `unavailable`. Do not infer that nobody objected or that a test failed.
4. Report review, merge, release and test evidence separately. `repaired`
   means all cited objections have independent review clearance here.
   `dismissed` means all were explicitly set aside. `mixed` combines the
   two. A gap takes precedence over an open question, which takes precedence
   over either disposition. Exit 0 requires `repaired`, 1 covers all other
   answers and 2 signals an invocation or connection error.

## Preparing the offline records

Use the [cleared fixture](eval/cleared.md) as a template. This is a
human-curated projection of the [offline forge exports](../../eval/forge_sources/),
one JSON object per nonblank line under `# Review evidence`. The extra
annotations are local to this example. No GitHub collection, routing,
credentials or model are involved.

- First give the full `pull` URL, `claim`, PR author `user`, `head.sha`,
  `merged`, `merge_commit_sha` (null before merge) and description `body`.
  List the original objection review IDs in `objections` and all selected
  review IDs in `review_ids`. Set `complete` true only after checking the
  inventory for the claim, including reopenings. An incomplete inventory,
  missing cited row or empty objection list cannot establish clearance.
- Preserve the forge review fields including the positive numeric ID,
  author, full commit, state, body and UTC submission time to the second.
  Use one unedited review per action. Annotate each with `pull`, `claim`,
  a stable `scope` key and `kind`. An `objection` is a changes request.
  Each subsequent action names that original ID in `objection`. A `repair`
  is a COMMENTED review reporting the change. A `clear` is an APPROVED
  review explicitly naming the latest repair ID in `repair`. A `dismiss`
  is an APPROVED review explicitly explaining why the objection was set
  aside. Never label blanket approval or the forge's DISMISSED state
  as either of these. A `reopen` is another CHANGES_REQUESTED review.
- Resolution must follow the original objection and match its claim,
  scope and the selected head. Older dissent remains in view. A new
  matching repair resets clearance. A later reopening that explicitly
  names the objection also resets it, even if the pins conflict. Check
  the discrepancy before proceeding. Tied times on one objection leave
  its order unknown. Independence here excludes the pull author and all
  preceding repair authors for that objection across revisions, comparing
  logins without case. Verify identities, aliases, authority, timestamps,
  completeness and the meaning of each annotation separately.
- Optional `check` and `release` rows name the same pull and an exact
  `commit_id`. A check records a name, claim and passed, failed or skipped
  outcome. `matches` compares only claim and revision. A release records
  a tag. Empty lists mean no observations supplied. Neither can settle
  dissent. For actual case results use [test evidence](../test-evidence/).
  For build provenance see the [release replay](../../eval/forge_sources/README.md#did-the-dispatch-release-ship-the-60-second-wait).

The example accepts a narrow subset of forge records. Use a canonical
`https://forge/owner/repo/pull/number` URL, full lowercase commit IDs,
and ASCII letters, digits or `._:-` for claim keys, scopes, check names
and tags. Logins must start with an ASCII letter or digit and otherwise
use letters, digits, underscores or hyphens. Bot names with brackets,
tags containing slashes, provisional merge commits on unmerged pulls,
edited reviews, DISMISSED states and unexpected fields are unsupported.
Keep such evidence for manual review. Never omit it to obtain clearance.

This reader cannot authenticate a forge export, discover omitted records,
interpret free prose, establish ancestry or prove which code ran. It answers
for one supplied snapshot. Keep different heads and alternative histories
in separate notes.
