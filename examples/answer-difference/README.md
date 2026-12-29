# Why did one caller say Birch could sail and the other say no?

Both asked about 3 April. Both required Dispatch and Safety clearance.
The first used a failed inspection. The second used the corrected log.
Try their [left](left.json) and [right](right.json) receipts from the
repository root with Python 3.9+ and the standard library.

```sh
cd examples/answer-difference
python3 -I compare.py left.json right.json | python3 -m json.tool
```

The report says `explained`. Only `revision` differs. Dispatch still
endorses Birch. Under `left.evidence`, Safety says `no` at
`org:safety.md#^c279630962ce`. Under `right.evidence`, the correction
`org:safety.md#^ee4a3f8f6639` says `yes`. Remove the correction from
**either** permit list and run again. The right replay becomes `unknown`
and the difference is `unexplained`.

## From the memory workflow

1. In the [memory workflow](../memory-workflow/WORKFLOW.md), each caller
   checks their own identity and scope. Agree on a public yes/no question,
   the names of its required checks and short labels for the snapshots
   being compared. Record each answer when given. Keep private reasons,
   caller names, vault lists, search ranks and whole-note checksums out.
2. Each caller independently reviews what they can cite for **both**
   snapshots. Use their own `search` and detailed `read` results, including
   replacements and objections. For example, on the synced synthetic
   root a local reader could run this command.

   ```sh
   exograph call --root "$ROOT" --as person:reader search \
     '{"query":"Kestrel","scope":["notes"],"verbosity":"detailed","limit":20}'
   ```

   Use your existing authorized session for a hosted memory. Local
   `--as` trusts the operator. Never run a lookup as the other person.
   Keep the earlier responses if you need the old revision. The old
   line may still be visible today with a different `valid.to` after a
   correction. A search by effective date uses today's snapshot.
3. Make one private file per caller following the examples. Set
   `effective` to the day asked about, `revision` to the snapshot used,
   `rule` to the actual rule (`all` or `any`) and `answer` to `yes`, `no`
   or `unknown`. Keep the question and check names identical. In `permit`
   include only observations the caller explicitly approves for this
   comparison. For each, copy the snapshot label, the line's `valid`
   interval and its `vault:note#^line_id` from `loc`. Classify its effect
   on one check as `yes` or `no` by hand. Omit unverified evidence.
4. Review the entire file before setting `share` to `true`. Give the files
   only to a trusted local operator allowed to read both. The operator
   sees even one-sided approvals. **Do not exchange the files.** Share
   only the reviewed report with the two participants. Even a line ID
   can help someone guess text. If the answers, labels, possible joint
   citations or check results cannot be disclosed, stop here.

The command reads only the two specified files. It has no server connection,
never follows a citation and sends nothing. It requires two explicit approvals
and intersects complete rows before replay. Changing a check, judgment,
revision, validity or citation breaks a match. Reordering and repeating rows
has no effect. No rejected rows, identifiers or counts appear in the report.

## Read the result

| Field | Meaning |
| --- | --- |
| `status` | Whether the two answers differ and the replay explains the difference. |
| `differences` | Which of the effective day, snapshot revision and explicit rule differ. When several differ, the replay tests them together. |
| `effective`, `revision`, `rule` | Each participant's approved inputs to the replay. |
| `reported` | The answer the participant agreed to disclose. |
| `checks`, `evidence` | Each check's result and the jointly approved lines applying in that exact snapshot on that day. Dates are full ISO days, inclusive from and exclusive to. |
| `replay` | What the stated rule yields from those checks alone. |

An empty or disputed check stays `unknown`. For `all`, one definite no
suffices for no and every check must say yes for yes. For `any`, one yes
suffices and every check must say no for no. Other cases stay unknown.

`explained` means both different, definite answers can be reproduced.
`unexplained` means the shared material cannot establish why they differ,
including when someone abstained. It says nothing about whether other
records exist. `same_answer` only compares the reports. Exit 0 covers all
three outcomes. Exit 2 means the files cannot be compared.

Use the exact JSON fields shown in the samples, with no duplicate keys.
Each file can hold up to 64 KiB of UTF-8. Give 1 to 32 distinct checks.
Question, revision, check and citation labels must each have 1 to 256
printable characters without surrounding whitespace. Use a short agreed
question in place of a whole prompt. Citations use the
[decision watch](../decision-watch/) form, such as
`team/harbor:decisions/refund limit.md#^0ca6a6b41913`. The line ID is 12
lowercase hexadecimal characters. The command rejects the replacement
character U+FFFD in citations and checks the form only.

This is a replay of human classifications. It cannot authenticate consent,
check snapshot completeness, verify a citation, recover permissions, or
prove what influenced a person. Use it only with trusted inputs. Never
authorize an action from a replay.

## Repeat the two-account check

Run from the repository root with Git, Python and the portable binary.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
EXOGRAPH="${CARGO_TARGET_DIR:-rattle/rust/target}/debug/exograph" python3 -B examples/answer-difference/test_compare.py -v
```

With Exograph 0.2.0 on PATH, run `python3 -B examples/answer-difference/test_compare.py -v`
instead of building it.

The [Kestrel evaluation](../../eval/reasoning_gate/) asks which plan may
sail. Its search baseline picks a plan even in `absent` and `restricted`.
Here we isolate Birch's two checks. In temporary homes the pilot sees a
team-only South pass in `restricted`. The reader sees the same public
checks in both cases. Holding the disclosed answers fixed, the tests
compare exit status, stdout and stderr byte for byte. They then add a
public failure and a dated `[supersedes]` correction, check the citation
against the example, compare effective days within one revision and
repeat retrieval after deleting the index. Only the tests create synthetic
roots and run `sync --no-fetch`. No model or network is needed.
