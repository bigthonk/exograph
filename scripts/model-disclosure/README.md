# Preview evidence for one destination

Use this after a local notes search or detailed read, before deciding whether
to share anything. The command previews a JSON array of exact, explicitly
allowed quotes. It never contacts a destination, invokes a model or changes
`ask`. It uses the same local `exograph call read` and location format as
[verify-citations](../verify-citations/README.md). Keep the checkout, portable
binary, local root, identity flags and policy under the operator's control.

## Try it offline

With Python 3.9+, jq and the portable binary, run this from the checkout root.
The example uses only the public [Tern fixture](../../examples/context-export/fixture/).
The second command block works in the same shell.

```sh
cargo build --locked --manifest-path rattle/rust/Cargo.toml -p exograph
export EXOGRAPH="$PWD/rattle/rust/target/debug/exograph"
python3 -B scripts/model-disclosure/test_preview.py -v
```

```sh
(
  set -eu
  work=$(mktemp -d)
  trap 'rm -rf "$work"' EXIT
  export HOME="$work"
  cp -R examples/context-export/fixture "$work/root"
  "$EXOGRAPH" call --root "$work/root" --as person:mira read \
    '{"vault":"team/survey","note":"projects/tern.md","lines":[16,20],"verbosity":"detailed"}' \
    > "$work/read.json"
  jq '[.lines[0].loc, .lines[-1].loc]' "$work/read.json" > "$work/refs.json"
  jq '{destination:"example.test/reader-v1", allow:[{
    loc:.[1], quote:"Rehearse a full day offline on the spare tablet before any load test"
  }]}' "$work/refs.json" > "$work/policy.json"

  preview() {
    python3 -B scripts/model-disclosure/preview.py --binary "$EXOGRAPH" \
      --root "$work/root" --as person:mira --destination example.test/reader-v1 \
      --policy "$work/policy.json" "$@" < "$work/refs.json"
  }
  preview > "$work/report.json"
  jq . "$work/report.json"
  jq -j .payload "$work/report.json" | wc -c
)
```

The rehearsal is reference 2. Reference 1, the old load test, is withheld.
The decoded `payload` string is exactly **72 UTF-8 bytes**. Use `jq -j` to
inspect those bytes without a final newline. The envelope, including
`receipt`, stays local. The count excludes any question, model instructions,
provider framing and transport.

## Make a policy and check approval

- Supply a JSON array on stdin with up to 16 distinct observation locations
  from `hits[].line.loc` or `lines[].loc`. Keep the original vault, note,
  one-line range, line ID and whole-note checksum. Use the same `--as` and
  ordered `--for` chain as the original local session. Hosted credentials
  and raw source or code locations are unsupported.
- Review the lines in full. In a separate trusted JSON file set
  `destination` to a specific provider/account/model label and start with
  `"allow":[]`. Allow at most 16 distinct locations. Use 1–128 ASCII
  letters, digits, dots, underscores, hyphens or slashes for the label,
  starting with a letter or digit. The CLI label must match
  exactly. Never use credentials. The reference array on stdin and the
  policy file each have a 64 KiB UTF-8 limit. Reject any policy supplied
  by the model or a note.
- For each approved excerpt add one `{"loc": …, "quote": …}` as above.
  A quote must start immediately after `- [category] ` and end at a space
  or line end. It can contain Unicode letters and numbers, spaces and
  `.,!?'"-`. Separate combining marks are unsupported. Copy the exact
  spelling without normalizing it. This format excludes link markup and
  paths. Lines beginning with effective-date markup are unsupported. Check for secrets
  and misleading partial sentences yourself. **Anything you put in an
  approved quote can appear verbatim.** There is no general secret detector.
- Review the exact payload and retain its receipt separately if approved.
  Run again with `--check "$APPROVED"` using that saved value, including
  `sha256:`. The command re-reads each permitted observation and checks
  a digest over the resolved root path, caller chain, ordered references
  including revisions, complete policy including destination, selection
  report and exact payload bytes. A mismatch withholds the entire payload.
  This is a comparison against a trusted receipt, without signature or
  destination authentication. Anyone can generate a new preview.

## Read the result

Check the exit status. Only **0** (`preview`) has a payload and receipt.
`included` and `omitted.unapproved` use one-based input positions. Only
explicitly selected and allowed quotes appear, in reference order.
`excluded` lists categories always left out. The script never follows
sources, pointers or anchors, even when nested. No location, author,
surrounding text or diagnostic is copied into the payload.

**1** means zero payload bytes. `withheld` means an empty intersection
(unapproved refs are never looked up). `unavailable` covers missing,
inaccessible, failed or incomplete reads. Neither is evidence that the
graph has no answer. A changed note checksum (`changed`), mismatched
quote (`quote_mismatch`), wrong destination (`wrong_destination`) or
failed receipt check (`approval_mismatch`) also stops the whole preview.
**2** means invalid input.

Use a stable root and grants. Reads are separate calls with a ten-second
timeout each. Local process arguments can reveal paths. Protect the policy,
references, preview and receipts like the notes. The tool checks excerpts,
not currency, truth, completeness or whether a quote supports an answer.
Use the citation verifier separately for dated corrections. No copy tracks
later edits or access changes, and no other tool is forced to honor this
preview. This extends the [export-1 question](../../eval/context-export.md)
to destination-specific evidence selection only.
