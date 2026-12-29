# Would a retry save the decision twice?

Reed expects one copy. Wren expects two. The dock team currently retries a
write on the latest checksum without looking for the decision. Its only
measurement was taken **before** the retry. A fresh reader can propose a way
to tell the predictions apart, ask a person to authorize it and reconsider
that choice when the evidence arrives.

## Try it

From the repository root on Linux with Python 3.11+, Git and Cargo, run the
following commands. The example uses the standard library and a disposable
home. The experiment itself needs no model, account, network or running server.

```sh
cargo build --manifest-path rattle/rust/Cargo.toml --locked -p exograph
export EXOGRAPH_BIN="$PWD/rattle/rust/target/debug/exograph"
python3 -B -m unittest discover -v -s examples/investigations
work=$(mktemp -d)
investigate() {
    python3 -B examples/investigations/investigate.py --state "$work/state" \
        --binary "$EXOGRAPH_BIN" "$@"
}
investigate read | tee "$work/before.json"
```

Check the vault, choice, competing claims, existing counts, test and budget.
Stop here unless a person approves this exact proposal. The next command
uses its fingerprint. Keep the same private state directory across sessions.

```sh
proposal=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["proposal"])' < "$work/before.json")
investigate approve "$proposal" > "$work/request.json"
investigate run < "$work/request.json" > "$work/result.json"
investigate read
investigate accept < "$work/result.json"
investigate read
```

Each invocation starts a new reader. Expect `needs approval`, then
`awaiting verification` after the run. The result alone changes no assessment.
After acceptance, `human review` shows the same adopted choice and both
claims alongside a new observation. Here the three counts were `[1, 2, 2]`.
The proposed change is to check for the earlier write before retrying.

The [interrupted writes evaluation](../../eval/interrupted_writes/README.md)
asks “Did my write land?” This example tests a specific unsafe response to a
lost reply. It uses the evaluation's disposable team note and discards the
first `note_append` response. Another reader counts matching lines and
checks the note on disk. The writer repeats the same decision with the
**new** checksum. Two more sessions count again, before and after deleting
and rebuilding the index. The test does not simulate a network fault or
test a repeat with the original checksum.

| Copies after first write, retry, rebuild | Interpretation |
| --- | --- |
| 1, 2, 2 | `duplicate_save` supports the first hypothesis |
| 1, 1, 1 | `single_save` refutes it in this fixture |
| Missing or inconsistent counts | Inconclusive |
| Executor error, timeout or interruption | Failed |

## Import the exploration sample

At step 3 of [exploration](../exploration/README.md#use-it-between-tasks),
pass just the retry candidate's v1 request. This separate path supports
only the public retry fixture. Use the portable build from above. Start
in the repository root with a fresh private home for this example.

```sh
trial=$(mktemp -d)
install -m 755 "$EXOGRAPH_BIN" "$trial/exograph"
sample=examples/exploration/sample.json
python3 -IB examples/exploration/explore.py < "$sample" > "$trial/report.json"
python3 -c '
import json, sys
requests = [p["request"] for p in json.load(sys.stdin)["candidates"]]
retry, = [r for r in requests if r["test_id"] == "retry_after_ack_loss"]
print(json.dumps(retry))' < "$trial/report.json" > "$trial/request.json"
imported() {
    HOME="$trial" python3 -B examples/investigations/investigate.py \
        --binary "$trial/exograph" --state "$trial/state" \
        --import-request "$trial/request.json" "$@"
}
imported read | tee "$trial/preview.json"
```

Review the three observations, question, hypotheses, one-attempt limit,
fresh-checksum procedure and build. Stop unless you approve that exact
trial. The preview fingerprint authorizes it. The request ID stays the
same. Keep the request and private state across restarts.

```sh
token=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["proposal"])' < "$trial/preview.json")
imported approve "$token" > "$trial/issued.json"
imported run < "$trial/issued.json" > "$trial/result.json"
imported run < "$trial/issued.json" | cmp - "$trial/result.json"
imported accept < "$trial/result.json" > "$trial/verified.json"
imported read
```

Each call starts a fresh process. Replay returns the same receipt. After
verification, return the observation to the sample's history at event 9
(after its eight observations). Check `prior` for the original request
and attempt IDs. Only the rename candidate should remain.

```sh
python3 -c '
import json, sys
snapshot, verified = [json.load(open(path)) for path in sys.argv[1:]]
result = verified["observations"][0]["result"]
snapshot["readable_context_refs"] = result["result_refs"]
snapshot["history"].append(dict(request=verified["request"], result=result, closed_seq=9))
print(json.dumps(snapshot))' "$sample" "$trial/verified.json" | python3 -IB examples/exploration/explore.py
```

The adapter checks the request against the bundled sample and proposer,
including the exact Quill, Atlas and Loft premises. It accepts no custom
`--records` or external commands. `read` reports incompatible fields
without copying untrusted values. Keep the original file for inspection.
Missing coverage blocks approval. A failed, interrupted or inconclusive
trial spends the single attempt without settling the question.
Only a verified single copy refutes the duplicate hypothesis here.
Changing builds cannot renew the grant. The ledger is local to this
directory, so keep one state directory per audience and do not dispatch
the same request elsewhere. No decision is attached or changed. The HTTP
follow-up below requires `$work/state` from [Try it](#try-it). Keep that
ledger separate from `$trial/state`.

### Recheck local evidence before launch

For a worker that might wait, opt in **before approving**. In the import
walkthrough above, stop after the first `imported read`. Keep that request,
binary and unused state directory. This variant consults one trusted local
vault. It still runs the experiment in a separate disposable home.

This shell example prepares four synthetic notes in a new root. Each
[project note](../exploration/README.md#collect-from-one-vault) contains
only its project marker and the original finding. The permission names the
operation, test, exact request and exclusive UTC deadline. It cannot start
anything on its own.

```sh
root="$trial/current"
python3 - "$root" "$trial/request.json" "$sample" <<'PY'
from datetime import UTC, datetime, timedelta
import json, pathlib, sys

root, request, sample = map(pathlib.Path, sys.argv[1:])
notes = root / "vaults/team/dock/exploration"
notes.mkdir(parents=True)
(root / "exograph.toml").write_text(
    'schema = 2\norganisation = "city"\n[people.alex]\nteams = ["dock"]\n')
for row in json.loads(sample.read_text())["records"][:3]:
    project = row["project"]
    finding = "{seq} {trigger} {symptom}".format(**row)
    (notes / f"{project}.md").write_text(
        f"# {project}\n\n- [project] {project} #stated (2026-03-20)\n"
        f"- [finding] {finding} #stated (2026-03-20)\n")
expires = (datetime.now(UTC) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
operation = "run {test_id} {id}".format(**json.loads(request.read_text()))
(notes / "permission.md").write_text(
    f"# permission\n\n- [allow] {operation} {expires} #stated (2026-03-20)\n")
PY
checked_import() {
    imported --current-root "$root" --as person:alex --vault team/dock "$@"
}
checked_import read | tee "$trial/preview.json"
```

Inspect the chain, operation, deadline and `current` locations for
`a1`, `b1`, `c1` and the permission alongside the original proposal.
After human review, use `checked_import` in place of `imported` for
`approve`, `run`, `accept` and `read` above. Repeat `--for` in chain order
when acting for someone. Keep the same root, caller, vault and state.
Omitting the flags cannot bypass an issued check. The two modes cannot
exchange approvals. Local identity is asserted. Only use a trusted binary,
root, clock and operator with access to all three projects.

- Under the ledger lock, the worker checks `status`, searches and reads
  each exact note twice, checks access again and compares the pinned
  revisions and deadline before reserving the attempt. A direct
  `supersedes` pointer in another note stops launch even if the original
  file is unchanged. Any change to a pinned checksum, including whitespace,
  needs review.
- On `stale approval`, stop. A detected change to the pins, withdrawal or
  expiry invalidates the unused grant even if seen during `read`. Without
  a `proposal`, resolve the correction or permission with the owner first.
  Only the same three findings can qualify again. When `checked_import read`
  shows `stale approval` **with** a new `proposal`, the new revisions are
  eligible for review. Inspect and explicitly approve that token before
  launching. No replacement is followed automatically.
- Missing or denied reads, skipped files in readable vaults, partial
  replies and malformed notes can give `current evidence unavailable`.
  Restore access and check again. Temporary unavailability leaves the
  unused grant intact if the approved evidence still matches.
  Neither refusal starts a test, spends an attempt or refutes a hypothesis.
  A refused `run` exits 1 without a receipt. Once reserved, even a failed
  or interrupted attempt spends the grant. Replay and acceptance check
  access and the original request and build, without requiring an unexpired
  launch permission.

The two passes have a shared ten-second tool budget. They check only
these notes and visible supersessions. They cannot detect unlinked prose,
authenticate handwritten permission or notice changes restored between
checks. Reads and launch are separate operations. A correction, loss of
access or expiry can still race the last read, reservation and start.
Call `run` only when capacity is available.

## Lose a real HTTP reply

After accepting the local `[1, 2, 2]` result above, keep the same binary,
state and records. Run this separate follow-up from the repository root
(repeat `--records FILE` if you used it). It reads the ledger under its lock
and leaves the investigation and adopted choice unchanged.

```sh
python3 -B examples/investigations/hosted.py --state "$work/state" --binary "$EXOGRAPH_BIN"
```

Each case starts a disposable [hosted smoke](../hosted-smoke/) server on
loopback with its own home and temporary credentials. A writes the accepted
attempt ID and counts to a synthetic team note, records its checksum and
line and write IDs, then sends a decision through a one-request relay.
The relay checks the server's successful MCP append result before closing
the connection without sending a byte back. The sender must see a disconnect.
In the **before** control the relay drops the request before forwarding it.

A closes its session. B opens a fresh session with a different credential
and checks its scope. The blind control uses only the latest checksum.
The guided receiver checks the finding and every line in a detailed read
against the pre-send snapshot. One new matching decision with the next
write ID in A's session settles the question. Only an unchanged, complete
note permits B to save the decision under B's own identity on the original
checksum. Missing access, incomplete reads and ambiguous changes leave B
without a conclusion. B never gets the relay's receipt.

| Case | Copies before recovery, after recovery, after rebuild | B's action |
| --- | --- | --- |
| blind | 1, 2, 2 | Repeated the decision |
| lost | 1, 1, 1 | Found A's write |
| before | 0, 1, 1 | Saved once |
| identical | 2, 2, 2 | Found the new write beside an older identical one |
| ambiguous | 2, 2, 2 | Abstained on two new matches |
| denied | 1, 1, 1 | Abstained after losing team access |

The counts come from independent authorized reads by the fixture and
exclude the finding. For the denied case, the fixture stops the server,
removes B from the team and restarts it before B connects. The last read follows a clean
stop, deletion of `index/`, offline `sync --no-fetch` and restart. The
fixture checks the checksum and all citations across the rebuild. A citation
names the vault, note, line ID and write ID. Identical lines can share a
line ID. A null citation means unknown, never evidence of zero copies.
An unverified measurement, missing accepted result or any difference from
the table exits nonzero.

Run `python3 -B examples/investigations/test_hosted.py` to check all six
cases. Without `EXOGRAPH_BIN`, the tests build the portable binary with
Cargo, which may need network access to download build dependencies.

This tests one fixed observation format, sequential writes and trusted
synthetic inputs. Keep this example separate from real vaults. It has no
remote endpoint option. It does not test concurrent writers, hand edits,
power loss, TLS or a deployment proxy. An append acknowledgement does
not establish when the hosted server makes its periodic Git commit.

## From the memory workflow

1. Follow the [workflow](../memory-workflow/WORKFLOW.md) through checking
   identity, scope, replacements and sources. Keep both current claims.
   Only investigate a disagreement that could change the next decision.
2. [records.json](records.json) illustrates the input to this step. Use
   `--records FILE` before the command to try another synthetic snapshot.
   This example handles one decision (`d1`) in `team/dock`. The upstream
   reader supplies current flags, explicit dependencies, opaque IDs unique
   within that vault and counts in the order above. Set `complete` only
   after a complete search in that scope. Incomplete coverage or a missing
   decision stops the cycle. A missing count is `null`. A complete search
   with no measurements can still justify a test. Conflicting measurements
   go to a person. A decisive one needs no new work.
3. The human operator controls approval and the trusted executable.
   `approve` emits a JSON v1 request once. Its ID covers the scoped inputs,
   test plan and executable contents. Reordering records or changing another
   vault has no effect. A changed decision, claim, measurement or build
   requires fresh approval. Freshness here means matching current content,
   with no clock expiry.
4. `run` accepts only that request. Replaying it retrieves the first result.
   `read` can recover the issued request before execution or the pending
   result after execution. `accept` checks the whole v1 result against
   the current request and latest local attempt, including its opaque result
   reference, limitations and outcome recomputed from recorded counts.
   The accepted observation links back through the request ID. A rejected
   input exits nonzero. No reference is opened as a path.
5. For an accepted failure or inconclusive observation only, a person can
   authorize one more attempt with `investigate retry TOKEN` using the
   `retry` value from `read`. Pass that result to `accept` too. Two
   undecided attempts leave one persistent escalation to the owner. No
   command sends messages, creates tasks or edits the adopted decision.
   To adopt a change, have the owner review the evidence and use the
   workflow's separate preview and correction step.

## Limits

This is a local example. The private record is a synthetic exclusion check.
Do not put inaccessible data in a real export. The reader must already have
enforced access and checked prior observations. Keep the input, binary and
state under trusted operator control, stable during each command. The CLI
does not authenticate operators. It serializes callers with a local file
lock and reserves an attempt before execution. Losing the ledger loses
deduplication. Keep it private along with any exported JSON.

The executor can be replaced by supplying another measurement function to
`cycle` as in the [controls](test_investigate.py). It must measure the same
test and return the three counts or raise `RuntimeError` on failure.
The local adapter holds
the evidence behind `result_refs`. An outside executor needs its own trusted
resolver and verification of the underlying observations before accepting its
results. The retry experiment reads and writes a disposable vault.
The hosted follow-up uses separate disposable roots. Only the opt-in
import check reads the operator's evidence root. It makes no writes to
that vault. No external queue is connected.
