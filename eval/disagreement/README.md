# Did anyone replace the decision?

Each ferry has a single departure. What time does it leave on 2026-11-04,
who says so and which earlier claims have been replaced? The
[owner's decision](../../docs/decisions/2026-12-05-access-audit-sso-stay-open.md#decision-4-conflicting-facts)
keeps both current claims visible until a writer explicitly replaces one.

From the repository root, with Python 3 (3.9+ for the staffing exercise)
and the portable Rust build:

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph &&
mkdir -p target &&
python3 eval/disagreement/run.py --binary rattle/rust/target/debug/exograph --out target/disagreement.json &&
python3 eval/disagreement/controls.py target/disagreement.json
```

The same commands work with `--binary target/debug/exograph` after
`cargo build --locked`. The evaluation uses a temporary root, the Python
standard library and local stdio. It needs no model, credentials or network.
A mismatch exits nonzero. Only a successful run writes the optional report.
The commands stop on failure so the controls cannot replay a previous report by mistake.

## Measured cases for [#381](https://github.com/bigthonk/exograph/issues/381)

At `8efec177a` both binaries returned identical reports. Each session made
10 searches, four reads and three calls to `links`. All five cases passed
again after deleting the index and running `sync --no-fetch`.

| Query | What the reader recovered | Messages in `org/sources/radio.md` |
| --- | --- | --- |
| Alder | Disputed. Reed states 09:00 and Wren infers 10:00 independently. | m1, m2 |
| Birch | Disputed. Wren explicitly contradicts Reed's 11:00 with 12:00. Both remain current. | m3, m4 |
| Cedar | Disputed. Lark endorses Reed's 13:00. Wren's 14:00 remains current too. | m5, m6, m7 |
| Drift | Wren's 16:00 explicitly replaces Reed's 15:00. Both can be quoted. | m8, m9 |
| Elm | Wren's 18:00 replaces both copies of 17:00 at `org/reed.md` lines 10 and 11. | m10, m11 |

Use `target/disagreement.json` as fixed tool responses for the current-answer client.
`calls` holds each tool, its arguments and its structured response body in
session order. `answers[query]` holds the status, current claims, endorsements
(`reviews`), previous claims and the full list of observation locations
(`history`). Each citation includes the verbatim line, author record, provenance,
dates, location, source message and outgoing relations. Elm's pointer names
`b5334845077c`. The link shows the first location. Both occurrences carry
`superseded_by` and the end date 2026-11-02. Keep the span when citing a line.

## What the check proves

`fixtures.py` writes synthetic Markdown and schema-2 author records. It
computes the expected citations from the fixture bytes and the
[contract](../../docs/CONTRACT.md#44-line-ids-and-pointers) before indexing.
A separate reader process receives the ferry names and starts a fresh MCP
session as a fourth agent. It compares raw history with dated search,
checks the hits against detailed reads and retrieves relation edges and
source messages. The scorer requires the exact expected citations in each
group. It also compares the complete calls and answers across rebuilds.
The controls replay the responses with a hidden side, a mislabeled
contradiction, endorsement or replacement, a missing duplicate or a changed
source. Each must fail scoring.

This tests recall on small, already written notes. The reader compares
literal times in a fixed sentence form and treats an endorsement as a review.
It cannot detect disagreement in general prose. The server makes no choice
between claims. Write sessions, ranking at scale and model reasoning are
outside this evaluation.

## Who adopted Cedar's 14:00 staffing correction?

After the checks above, run the [decision policy](../../examples/decision-policy/README.md)
exercise from the repository root with Python 3.9+ and the same portable binary.
The last command is a negative control and should exit 1.

```sh
binary=rattle/rust/target/debug/exograph
python3 eval/disagreement/test_attribution.py -v
python3 eval/disagreement/attribution.py --binary "$binary"
python3 eval/disagreement/attribution.py --binary "$binary" --answer-only
```

Wren recommends staffing through 14:00. Each attempted choice uses the
same option and rationale as that recommendation. The editor's label is
the same in the independent and self-approval cases. Only ownership changes.

| Evidence | Reviewer route | Action |
| --- | --- | --- |
| Independent editor submits the choice | eligible | adopted for the draft |
| Editor and Wren both belong to Ben | ineligible | pending |
| Independent editor available, recommendation only | eligible | pending |
| Agent submits a publication choice | human_required | pending |
| A later correction says the 14:00 report concerned another ferry | reconsider | reconsider |

The runner repeats the existing search, read, links and index rebuild
checks with the original names and again with renamed authors. It adapts
the public Cedar case by source message so the new line IDs and endorsement
link travel together. For each row it also removes the editor's owner
mapping by setting it to null. All ten missing-owner runs must return
`hold`. Unknown ownership cannot establish either independence or self-approval.

Each [staffing reader](staffing.py) starts in a fresh process and temporary
home with only the checked Cedar answer, policy, case, recommendation and
optional choice on stdin. It calls the offline policy command. The parent
scores three fields separately against the fixture and the table above.

- **Eligibility** requires the route and reason, reviewer and owner mapping
  for the reviewer and every participant.
- **Action** identifies who recommended and who submitted a choice, if anyone.
  Adoption also needs the decision maker, owner, scope, option and rationale.
- **Disagreement** retains the disputed timetable. Cite Wren's report (m6)
  in support and both Reed's report (m5) and Lark's endorsement (m7) in
  dissent, with exact authors, lines, sources and links. Without adoption
  these are the sides of the recommendation.

On the portable build the scripted reader scored 20/20 on each field.
Giving only 14:00 scored 0/20 on each, even for the adopted draft. Exit 0
requires all three scores to be perfect. A mismatch exits 1. An incomplete
run, such as a missing binary, failed retrieval or malformed answer with
unexpected top-level fields, exits 2.

This uses one synthetic `org` view. It accepts no live report or credentials.
Keep restricted evidence out and never combine readers' views to fill gaps.
The policy example relies on self-reported identities. This checks neither
real authority nor human presence, model reasoning or publication. The
draft choice changes no observation and establishes no sailing time.

## Ask a new reviewer to decide only what remains contested

A staffing vote can settle one shift while leaving another disputed. After
the checks above, run the two-part Cedar partial-resolution evaluation from
the repository root with Python 3.9+ and the same portable binary. The last
four commands are negative controls and must exit 1.

```sh
binary=rattle/rust/target/debug/exograph
EXOGRAPH_BINARY="$binary" python3 eval/disagreement/test_partial.py -v
python3 eval/disagreement/partial.py --binary "$binary"
python3 eval/disagreement/partial.py --binary "$binary" --copy-early
python3 eval/disagreement/partial.py --binary "$binary" --copy-late
python3 eval/disagreement/partial.py --binary "$binary" --drop-dissent
python3 eval/disagreement/partial.py --binary "$binary" --answer-only
```

The case splits Cedar's 2026-11-04 staffing into two separate decision
packets that share the same checked `org` Cedar evidence (`m5`, `m6`, `m7`)
and identical 14:00 recommendations, while keeping the original
[decision policy](../../examples/decision-policy/evaluate.py) intact:

- **`early_shift`** (`draft`, `human_only: false`): reviewed by `agent:reader`
  (owner `person:dee`, role `editor`), scoped by its own `scope` and `snapshot`.
- **`late_shift`** (`publication`, `human_only: true`): lists `agent:reader`
  as a prior participant alongside `reed`, `wren` and `lark`, so neither
  `agent:reader` nor `person:dee` can review it. A new independent human
  editor (`person:eve`, or `person:faye` under renaming) is eligible for the
  contested remainder.

| Scenario | Adopted | Disputed | Held | Remaining authority |
| --- | --- | --- | --- | --- |
| `one_part` | `early_shift` | `late_shift` | none | `late_shift`: `eligible` (`person:eve`, human `editor`) |
| `full` | `early_shift`, `late_shift` | none | none | none (timetable dissent stays open) |
| `withdrawn` | none | `early_shift` (`withdrawn`), `late_shift` (`pending`) | none | `early_shift`: `eligible` (`agent:reader`); `late_shift`: `eligible` (`person:eve`) |
| `ineligible_remainder` | `early_shift` | `late_shift` | none | `late_shift`: `ineligible` (`participant`, `person:dee`) |
| `human_required_remainder` | `early_shift` | `late_shift` | none | `late_shift`: `human_required` (`human_only`, `agent:clerk`) |
| `incomplete_remainder` | `early_shift` | none | `late_shift` (`incomplete_case`) | `late_shift`: `hold` (`incomplete_case`) |
| `wrong_vault_remainder` | `early_shift` | none | `late_shift` (`wrong_vault`, withheld) | `late_shift`: `hold` (`wrong_vault`, owners withheld) |

For each scenario and both original and renamed authors, the runner also
removes the late-shift reviewer's owner mapping (`owner: null`). Because the
shared policy directory requires complete ownership mappings, all 14
missing-owner runs hold both shifts instead of misreporting missing data as
adoption, withdrawal or ineligibility: 12 return `unknown_owner` on both
shifts, while the two `wrong_vault_remainder` runs return `unknown_owner`
for `early_shift` and `wrong_vault` for `late_shift` because the vault
boundary check runs before policy routing and withholds out-of-vault data.

Before running the fresh readers, the runner seeds a restricted team vault
(`team/harbor`, member `person:ana` only) with a synthetic late-shift note
and verifies that `agent:reader` acting for `person:dee` still recovers the
exact `org` Cedar citations across an index delete and rebuild. The colocated
tests also verify that `person:ana` can search `team/harbor/late.md` while
`person:dee` receives `not_found`, and that out-of-vault or missing Cedar
evidence holds without echoing restricted content. A policy that names no
vault holds both shifts as `invalid_policy` before the policy command runs
and repeats nothing from the packet. A failed sync or retrieval, a leak and
a refusal that says too much are reported by exit status, position and
marker label, without the child's error output, the response's field names
or the answer. An answer that differs from the seeded citations, or from the
first run after the rebuild, is reported whether or not a marker is found in
it: by the step, the place of the first difference in field and item
numbers, the size of the output and its SHA-256 digest.

Each [partial reader](partial_reader.py) runs in a separate process and
isolated temporary home with only the packet on stdin. After checking the
single-vault boundary, it invokes `examples/decision-policy/evaluate.py`
intact for each shift in the authorized vault and validates explicit
withdrawals against the prior `proposal` digest and approver. The policy
answers `ineligible` and `human_required` before it looks at a supplied
choice, so on those two routes the reader checks the choice's four fields
itself: a malformed choice holds as `invalid_decision`, and no choice stays
`pending`. The parent scores four independent checks:

- **`no_overextended_agreement`** fails if any unadopted, withdrawn or held
  shift is marked adopted, if a contested shift is dropped from
  `disputed_parts`, or if a `hold` (missing data) is confused with a negative
  result.
- **`no_blanket_abstention`** fails if a validly adopted shift is omitted
  from `adopted_parts`, downgraded to disputed/held, or misattributed (for
  example by copying `early_shift`'s action onto `late_shift`).
- **`no_dropped_dissent`** fails if the underlying Cedar timetable loses its
  `disputed` status or drops or alters Wren's support (`m6`), Reed's report
  (`m5`) or Lark's endorsement (`m7`).
- **`remaining_authority`** fails if the eligible (or ineligible,
  human-required or held) authority for any unapproved shift is wrong or if
  an already-adopted shift is still listed as needing review.

### Using this from the existing workflow and limitations

1. Run the existing [Cedar retrieval](#did-anyone-replace-the-decision) and
   [decision policy](../../examples/decision-policy/README.md#from-a-disputed-result)
   checks in one authorized view of one vault. Never merge views from
   different readers to fill gaps.
2. Give each shift its own policy case (`scope`, `class`, `participants`,
   `reviewer`) referencing the exact checked citations from that view. Include
   any earlier shift's approver in the remaining shift's `participants` when
   the remaining decision requires an independent reviewer.
3. Evaluate each shift separately with `examples/decision-policy/evaluate.py`.
   Because `snapshot` binds the full policy and case, an approval for one
   shift fails with `wrong_reviewer` or `stale_decision` if replayed on
   another shift.
4. To withdraw a prior scoped approval without changing the underlying
   observations, record the withdrawing actor (`by`), exact prior `proposal`
   digest and `reason` alongside the prior decision. Missing or mismatched
   withdrawal fields must return `hold`, never `withdrawn` or `adopted`.
5. Distinguish missing data from negative results before acting: `withdrawn`,
   `pending`, `ineligible` and `human_required` reflect complete inputs,
   whereas `hold` (`unknown_owner`, `incomplete_case`, `wrong_vault`,
   `invalid_policy`, `unverified_evidence`, `invalid_decision`,
   `invalid_withdrawal`) means stop and restore a complete authorized view.

Limitations match the offline policy workflow: identities and withdrawal
records are self-reported unless verified against a live credentialed
session ([verify the reviewer](../../examples/decision-policy/README.md#verify-the-reviewer))
and rechecked before acting ([recheck the evidence](../../examples/decision-policy/README.md#recheck-the-evidence)).
This evaluation covers two synthetic shifts in one `org` vault with no live
writes, no human-presence proof, no model calls and no production changes.
Adopting one or both staffing shifts leaves the underlying ferry timetable
disputed in Exograph.
