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
results. No external queue or live vault is connected.
