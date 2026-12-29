# Which evidence still supports this choice?

A release needs passing tests, spare capacity **and** approval for this build.
A second review can provide a separate route. A passing test in one route
cannot fill a gap in another. This example checks a small JSON record against
a synced Exograph root and lists every group that qualifies for the reader.
It never approves a release or edits the decision.

## Replay with a fresh reader

From the checkout on Linux with Python 3.10+ and Cargo, run

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
EXOGRAPH=rattle/rust/target/debug/exograph python3 examples/joint-evidence/test_joint.py -v
```

The [continuity question about rc3](../../eval/continuity/README.md) asks if
it may go out to everyone. A rule accepting any positive link would take
the passing test as enough. Maya has approved only rc2 for testers. The
test uses the frozen activity and release thread and records her answer
about rc3 as an unmet requirement. The reader finds no qualifying group
and names the missing approval. This tests a human classification and the
group logic, without a model.

The other cases use invented variants. In one, both groups qualify.
A `[supersedes]` line in a different note withdraws the original approval.
Only `separate review` now qualifies, including after an index rebuild.
Another case checks an inaccessible condition. Each run uses temporary
homes and each check starts a new reader.

## Save the rule alongside the handoff

1. Follow the [memory workflow](../memory-workflow/WORKFLOW.md). Read the
   decision and observations in detail. Use `loc` to form each
   `vault:relative/path.md#^line_id`. Select a dated `[decision]` line
   for the exact choice. Each condition needs its own dated observation
   with a single direct `src:` citation to a document under `sources/`.
2. Inspect that source yourself. Copy its full `loc.checksum` into
   `source_id`. Give every copy or paraphrase of one event the same
   stable `origin` label, even across vaults. Record the assessment as
   `met` or `unmet`. For a condition with no evidence yet use a null
   reference, as in `{"role":"approval","ref":null,"kind":"human_choice"}`.
   Copy a shared condition exactly into each route. Never omit a prerequisite.
3. Save the JSON outside the vault in a location private to its intended
   readers. Each named alternative in `any_of` must include **all** its
   requirements in `all_of`. Repeat shared conditions in every route
   that needs them. Use group IDs and roles safe for the whole audience.
   The record itself contains references and assessments. Keep it and
   the report within their respective access boundaries.

The tests use this record for the three-condition case.

```json
{
  "decision": "org:release.md#^44c979fc328d",
  "any_of": [
    {
      "id": "normal",
      "all_of": [
        {
          "role": "tests", "ref": "org:ci-report.md#^db4d16dd633f",
          "origin": "CI", "result": "met",
          "source_id": "sha256:ffaa52f3cf34dc6180536684361db06e425998b1cfb77be359b21177f749e7d0"
        },
        {
          "role": "capacity", "ref": "org:lab-report.md#^6fcda1a6f679",
          "origin": "Lab", "result": "met",
          "source_id": "sha256:b3d84e47d73990334469b45746f1053bc8d5bc4c0ddbbf3592c2af4de5770a7b"
        },
        {
          "role": "Maya approval", "ref": "org:meeting-report.md#^9454985bb4f3",
          "origin": "Meeting", "result": "met",
          "source_id": "sha256:f8ded2ee2653d3e685e8aa0bc8df7e0958fe392bc612c2f6a2e7274dd9634131"
        }
      ]
    }
  ]
}
```

## Recheck as the receiver

Choose the root, trusted binary, caller and expected decision independently.
Local stdio trusts your asserted identity. Repeat `--for` in chain order.
The default scope is the decision's vault. Add `--vault team/fernway`
for each additional vault you intend to consult. The server still applies
[the caller's reach](../../docs/CONTRACT.md#73-who-reaches-what).

```sh
python3 examples/joint-evidence/joint.py --root "$ROOT" --binary "$EXOGRAPH" \
  --as agent:scout --for person:tomas --decision 'org:release.md#^44c979fc328d' < rule.json
```

Read `groups[].requirements` for the role, disposition and reason.
A verified source includes the exact reference, source ID, location,
origin, recorded result and observation provenance. An unavailable
condition shows only its role, `unknown` and `unavailable`. Absence, denial,
a changed source and exclusion from scope look alike. An explicit null
reference gives `unknown` with reason `unrecorded`.

| Status | Exit | Meaning |
| --- | --- | --- |
| `qualifies` | 0 | At least one entire group holds. `qualifying` names each one. |
| `fails` | 1 | Every group has a known failure, even if some other requirements are unknown. |
| `unknown` | 2 | Nothing qualifies and a group remains undecided, or the rule or decision could not be checked. |

A visible unmet, expired, future or superseded observation fails its slot.
Repeating an origin label, source checksum or source document within a
group of positive results fails that group with `shared_origin`. An otherwise
current observation with an incoming contradiction is `unknown` with reason
`disputed`. Its reference and source ID remain visible only after the source
check passes. A pending replacement gives `unavailable`. Review changes and
renew the record explicitly. A missing, disputed or inactive decision, a
malformed record or a failed session yields no groups.

## Which one item would help?

Read `review.alternatives` in the same command's output. For each undecided
group, `needs` lists exactly its unknown requirements in rule order. Each
one is necessary because the group requires all of them. The shortest
lists come first, with ties in input order. Failed groups stay in `groups`
for diagnosis. A known failure blocks the entire route even when another
requirement lacks evidence. Qualifying groups need no review entry.

When preparing the rule, mark a missing measurement with
`{"role":"capacity","ref":null,"kind":"observation"}` and a pending choice
with `{"role":"Maya extended approval","ref":null,"kind":"human_choice"}`.
If you leave out `kind`, ask the owner what the role requires. Only the
authorized person can make a choice. More measurements cannot replace it.

For example, suppose the normal route has approval and passing tests,
the extended route still needs a separate approval and an inspection
the reader cannot verify, and both need the same capacity measurement.
A third route failed a mandatory test.
The `review` object looks like this.

```json
{
  "partial": true,
  "truncated": false,
  "conditions": {
    "c1": {"role": "capacity", "reason": "unrecorded", "kind": "observation"},
    "c2": {"role": "Maya extended approval", "reason": "unrecorded", "kind": "human_choice"},
    "c3": {"role": "inspection", "reason": "unavailable"}
  },
  "alternatives": [
    {"group": "normal", "needs": ["c1"]},
    {"group": "extended", "needs": ["c1", "c2", "c3"]}
  ]
}
```

Record a verified positive measurement in both slots, sync and rerun.
Only `normal` qualifies. The extended route still needs a human choice
and verification of the inspection.
The [Kestrel follow-up question](../../eval/reasoning_gate/#ask-for-one-missing-record)
tests the same distinction between asking for an inspection and asking
for an endorsement.

- IDs like `c1` apply only to this report. For unrecorded conditions,
  matching roles and kinds across groups mean the same prerequisite.
  An omitted kind matches only another omitted kind. A matching role
  alone cannot tell you whether an unclassified slot needs a human choice.
  Include the build, subject or other scope in the role when it differs.
  Repeated slots within one group always need independent witnesses.
- A `disputed` item calls for resolving a contradiction. Check its exact
  reference and source revision. Only matching roles, references, revisions,
  origins and assessments share a dispute. The recorded `result` is the
  assessment under dispute. An `unavailable` item needs
  verification by an authorized reader. These slots stay separate even
  when the hidden records coincide. A one-item list alone guarantees
  neither access nor a positive, independent result.
- `--limit 1` shows only the shortest route in the summary. The default
  is all 16 possible routes. `partial` is true if a viable route has
  unavailable evidence or the limit omitted routes (`truncated`).
  The full group checks and exit status are unchanged. No `review`
  means the check itself was unavailable.

## Limits

- The [watch](../decision-watch/) and [decision record](../decision-record/)
  clients use only `status`, detailed `read` and `links` here. Sync after edits.
  Checks use today's local date and the indexed links. A line without a
  server-reported validity interval cannot qualify. There is no atomic
  snapshot. Recheck on a stable root after changes. The reader checks the
  source revision using its first line's location and full file checksum.
- A person chooses the roles, origins and results. This cannot authenticate
  them, interpret prose, trace indirect citations, detect unmarked rewrites,
  or establish independence or authority. A whole document counts once
  even if it records multiple events. Follow normal approval procedures.
- Input is limited to 64 KiB, 16 unique groups and 64 total conditions.
  Only these two levels of grouping are supported. No empty groups,
  recursive rules or duplicate keys. Labels are 1–128 printable characters
  with no leading or trailing whitespace.
  The client allows 2,000 lines per observation note, eight pages of 100
  relations per line and 120 seconds per session. Incomplete reads, skipped
  files, ambiguous lines and budget limits can prevent an answer.
