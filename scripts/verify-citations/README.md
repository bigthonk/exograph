# Check citations before a job acts

Run `verify.py` with Python 3.9+, the portable Exograph binary and a local
schema-2 root. It checks whether each cited observation still exists at
the expected revision and is effective on the requested day. **A pass says
nothing about whether the text supports the agent's claim.** Two conflicting
observations can both pass.

## From an agent answer

Have the agent return an array of `hits[].line.loc` from detailed notes
`search` or `lines[].loc` from detailed `read`. Keep the original locations.
Fetching new checksums before checking would hide edits. For example, this
is a citation from the [pager question](../../eval/current/README.md).

```json
[{
  "vault": "org",
  "note": "operations.md",
  "lines": [11, 11],
  "line_id": "c379ef6cd1d1",
  "checksum": "sha256:50be14b2e8303750a1f86bb6eb4458eb731e05ea38aa42190b2c6b5914bc6df6"
}]
```

Select the root, binary, date and caller in the trusted job. Use the same
`--as` and any `--for` flags in the same order as the agent's local session.
Only the JSON on stdin comes from the answer. Omit `--on` for today in UTC.

```sh
python3 scripts/verify-citations/verify.py --binary "$EXOGRAPH" --root "$ROOT" \
  --as agent:reader --for person:alex < citations.json > verdict.json || exit 1
# Continue with the job's other checks here.
```

The script only invokes `exograph call` with `status` and scoped, one-line
`read`. It never syncs, writes notes, changes caller, or retries without a
vault. Local identity assumes a trusted host. Hosted credentials are
unsupported. Protect the JSON like the notes, since it can include
locations of readable corrections. Reads are separate calls. Run on a stable
root with stable grants and recheck if anything changes before acting.

## Results

Stdout is one JSON object with `check: "structure"`, `ok`, the day `on` and
`results` in input order. Check the **exit status** even if parsing the JSON.

- **0** means every entry is `verified`.
- **1** means at least one entry is `invalid` or `incomplete`.
  An invalid citation has a reason of `line` (missing observation or wrong
  ID), `revision` (whole note checksum changed), or `not_effective`.
  For a line past the end, the verifier reads the first line in the same
  vault to confirm the path and checksum. A different note found by title
  or an empty file leaves the check incomplete.
  For `not_effective`, the `effective` array lists successors effective
  that day. An empty list can still mean an earlier rule applies, since the
  verifier never searches backwards. Review the new text before citing it.
  An incomplete check cannot establish an answer. Missing and inaccessible
  notes give the same result. Other causes include tool failure, a cut reply,
  any skipped file in the caller's reach, an unresolved source or review
  pointer, a successor with an unsupported path, missing dates, cycles or
  a traversal limit.
- **2** means malformed arguments or input. The response has `ok: false`
  and `error: "invalid_input"` without per-entry results.

Use 1–16 locations in at most 64 KiB of UTF-8 JSON. Exactly the five fields
shown above are required. Give a concrete [v2 vault ID](../../docs/contract/tools-v2.json)
(`org` or `team/`, `person/`, `agent/` followed by a name of up to 255
lowercase ASCII letters, digits and hyphens, starting with a letter or digit),
a relative printable `.md` path up to 1,024 characters without empty or
dot-prefixed components, colons or backslashes, one positive line number twice,
a 12-digit lowercase hex line ID and a full lowercase SHA-256 checksum.
Only observation lines are supported. Code anchors and raw source passages
need separate checks.

The verifier checks up to 16 distinct observations per citation, with a
10-second timeout per call. Set a timeout on the whole job as well, since
a full batch can take over 40 minutes if each call runs close to its limit.
It follows **all** `superseded_by` links, including
future changes, and checks each target's revision, ID and return pointer.
Validity includes `from` and excludes `to`. A visible future replacement
can leave the original verified until the change takes effect. If their
dates overlap, citing the original gives `incomplete`. Citing the replacement
itself can still give `verified` because traversal only follows successors.

A `supersedes`, `endorsed` or `contradiction` line needs a pointer. A missing
pointer or one that no longer resolves in that vault gives `incomplete`,
even if the review text and checksum are unchanged. Stop the job and check
the evidence. This result leaves the claim undecided. A resolved endorsement
can still be `invalid` with reason `not_effective` before its start date.

The day selects validity in the current records. The verifier does not
surface linked contradictions or unlinked corrections, reconstruct deleted
history, authenticate authors, or check source contents. See the
[contract](../../docs/CONTRACT.md) §§3.2, 4.2, 4.4 and 7.6.

## Offline shell job

Run from the repository root. This exercise uses a temporary home and the
public fixture. No model, account or network is needed with a built binary.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH="$PWD/rattle/rust/target/debug/exograph"
TZ=Pacific/Kiritimati python3 scripts/verify-citations/verify_test.py -v
TZ=Pacific/Honolulu python3 scripts/verify-citations/verify_test.py -v
```

The suite runs the verifier as a subprocess and checks the JSON and exit
status. The default-day test omits `--on` in two opposing time zones and
accepts either UTC date if midnight falls during a call.

```sh
(
  set -eu
  work=$(mktemp -d)
  trap 'rm -rf "$work"' EXIT
  export HOME="$work"
  cp -R eval/current/root "$HOME/root"
  "$EXOGRAPH" call --root "$HOME/root" --as agent:reader --for person:alex read \
    '{"vault":"org","note":"operations.md","lines":[11,11],"verbosity":"detailed"}' \
    > "$HOME/read.json"
  python3 -c 'import json, sys; print(json.dumps([json.load(sys.stdin)["lines"][0]["loc"]]))' \
    < "$HOME/read.json" > "$HOME/citations.json"
  check_day() {
    python3 scripts/verify-citations/verify.py --binary "$EXOGRAPH" --root "$HOME/root" \
      --as agent:reader --for person:alex --on "$1" < "$HOME/citations.json"
  }
  check_day 2026-01-31
  if check_day 2026-03-01; then exit 1; else test "$?" = 1; fi
)
```

The January check succeeds. In March the same citation fails and points
two hops ahead to `org/revisions.md` line 10.
