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
  To compare previews run again with `--check "$APPROVED"` using that
  saved value, including `sha256:`. The command re-reads each permitted
  observation and checks
  a digest over the resolved root path, caller chain, ordered references
  including revisions, complete policy including destination, selection
  report and exact payload bytes. A mismatch withholds the entire payload.
  This is a comparison against a trusted receipt, without signature or
  destination authentication. Anyone can generate a new preview. A new
  note can challenge the quote without changing this receipt.

## Release the approved bytes locally

Use `--release` at handoff. Keep the same inputs and supply the **separately
approved receipt**, including `sha256:`. Never take approval automatically
from a fresh preview. To try this, insert the following before the closing
`)` of the offline block above and run the combined example. Review the
report before pasting the approved receipt at the prompt.

```sh
printf 'Approved receipt: ' >&2
IFS= read -r APPROVED
preview --release "$APPROVED" > "$work/payload.json" || exit $?
jq -j .payload "$work/report.json" | cmp - "$work/payload.json"
wc -c < "$work/payload.json"
```

On success stdout contains exactly the reviewed UTF-8 JSON array, without
the envelope or a trailing newline (72 bytes here). Check the exit status
before using any output. Use a fresh private file because shell redirection
creates or truncates it even on refusal. Keep stderr separate. The command
does not send the bytes anywhere or verify who receives stdout.

Release checks the receipt and destination, then calls local `status` under
the same caller chain. A skipped file in any readable vault could hide a
correction. For each included location it repeats the scoped revision and
quote check, rejects unresolved source or review pointers and checks
both replacement lists in `read`. A one-hop `links` query for incoming
relations catches explicit contradictions too. It requests no linked
text. Endorsements and ordinary mentions alone leave the approval intact.
Any visible replacement or contradiction, even a future one, stops the
whole release. Review the evidence and make a fresh selection. A new
receipt alone cannot override a challenge.

On refusal stdout is empty and stderr says `Review required` with a reason.
Release uses the preview statuses below and adds `replaced` for a visible
replacement and `contradicted` for an objection. A skipped file, incomplete or
paged response, lost access or missing evidence means `unavailable`, never
proof that no correction exists. Refusal exits 1, or 2 for invalid input
(`invalid_input`). Supply exactly one receipt and one
destination. Combining `--check` and `--release` is invalid.

## Read the preview result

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

## Limits

Keep the root and grants stable. Calls are separate, with a ten-second
timeout each. Release uses up to 33 calls and cannot prevent concurrent
changes or undo a write to stdout. Local process arguments can reveal paths.
Protect the policy, references, preview, receipts and output like the notes.
Only explicit, visible links to the selected lines are checked. Unlinked
disagreements, hidden notes, source contents, code drift, truth and semantic
support are outside this check. Use the citation verifier separately for
effective dates. No copy tracks later edits or access changes, and no
other tool is forced to honor this
preview. This extends the [export-1 question](../../eval/context-export.md)
to destination-specific evidence selection only.
