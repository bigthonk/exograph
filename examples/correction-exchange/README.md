# Carry a correction between separately administered projects

An organization may rely on a published result from another project without
exposing its own downstream decisions to the publisher. This example carries a
reviewed correction notice offline between two separately administered Exograph
roots using only the existing read-only MCP tools (`status`, `read`, `links`).
It adds no new Exograph server capability, schema, or installer changes.

- **Two roots, zero callbacks:** publisher commands read only the origin root;
  recipient commands read only the recipient root and import no networking
  modules.
- **Minimal notice:** crosses the boundary with an opaque origin identity,
  stable reference, revision lineage (`sequence`, `revision`,
  `superseded_sequence`, `superseded_revision`), effective date, human review
  basis, minimal permitted explanation, and content digest (`notice_id`).
- **Advisory preview only:** requires an explicit local recipient mapping,
  previews affected local references and same-vault downstream dependents,
  never writes to any Exograph vault, and never claims remote authority.
- **Safe delivery semantics:** handles out-of-order delivery (including
  multi-gap and partially connected histories), exact duplicates (including
  re-previewing when `local_refs` changes), stale notices, unknown publishers,
  unmapped references, and conflicting histories.
- **Access boundaries and completeness:** preserves per-caller vault access
  boundaries and separates missing/unavailable data (`dependents: null`,
  `complete: false`, exit `2`) from a verified negative result
  (`dependents: []`, `complete: true`, exit `0`).

## Try it

Use Linux with Python 3.10 or later and a built `exograph` binary on `PATH`
(or set `EXOGRAPH_BINARY=rattle/rust/target/debug/exograph`). The subshell
below creates two completely separate disposable roots in a temporary `HOME`,
publishes a human-reviewed correction from the origin root, deletes the origin
root before recipient preview, and previews the impact on a hidden local
decision in the recipient root.

```sh
(
  set -eu
  HOME=$(mktemp -d)
  export HOME XDG_CONFIG_HOME="$HOME"
  trap 'rm -rf "$HOME"' EXIT
  binary="${EXOGRAPH_BINARY:-exograph}"
  origin="$HOME/origin-cedar"
  recipient="$HOME/recipient-kestrel"
  mkdir -p "$origin/vaults/team/pub/sources" "$recipient"

  cat > "$origin/exograph.toml" <<'EOF'
schema = 2
organisation = "cedar-lab"
[people.clara]
teams = ["pub"]
EOF
  printf '# Calibration Audit\n\nm1 Drift observed above 35 C.\n' \
    > "$origin/vaults/team/pub/sources/audit.md"

  cat > "$recipient/exograph.toml" <<'EOF'
schema = 2
organisation = "kestrel-ops"
[people.dana]
teams = ["ops"]
[people.eli]
teams = ["ops"]
EOF

  # 1. Origin records initial result (50 C) and later a human-authored correction (35 C).
  r1_json=$("$binary" call --root "$origin" --as person:clara note_append \
    '{"vault":"team/pub","note":"public/results.md","title":"Public Results","observations":[{"category":"result","text":"Safe thermal threshold is 50 C","provenance":"stated","effective_from":"2026-01-15","date":"2026-01-15","unsourced":"initial release"}]}')
  l1=$(printf '%s\n' "$r1_json" | python3 -c 'import json,sys; print(json.load(sys.stdin)["written"][0]["line_id"])')
  cs=$(printf '%s\n' "$r1_json" | python3 -c 'import json,sys; print(json.load(sys.stdin)["checksum"])')

  r2_json=$("$binary" call --root "$origin" --as person:clara note_append \
    "{\"vault\":\"team/pub\",\"note\":\"public/results.md\",\"expected_checksum\":\"$cs\",\"observations\":[{\"category\":\"supersedes\",\"text\":\"Safe thermal threshold is 35 C [[Public Results#^$l1]]\",\"provenance\":\"stated\",\"effective_from\":\"2026-02-20\",\"date\":\"2026-02-20\",\"sources\":[{\"title\":\"Calibration Audit\",\"at\":\"m1\"}]}]}")
  l2=$(printf '%s\n' "$r2_json" | python3 -c 'import json,sys; print(json.load(sys.stdin)["written"][0]["line_id"])')
  "$binary" sync --root "$origin" --no-fetch >/dev/null

  # 2. Origin exports opaque baseline descriptor and previews + confirms the correction notice.
  origin_id="origin:9f4c2a7e1b8d3056"
  stable_ref="cedar-thermal-2026"
  base_json=$(python3 examples/correction-exchange/exchange.py describe-ref \
    --binary "$binary" --root "$origin" --as person:clara \
    --origin-id "$origin_id" --stable-ref "$stable_ref" \
    --line "team/pub:public/results.md#^$l1")
  base_rev=$(printf '%s\n' "$base_json" | python3 -c 'import json,sys; print(json.load(sys.stdin)["revision"])')

  pub_preview=$(python3 examples/correction-exchange/exchange.py publish \
    --binary "$binary" --root "$origin" --as person:clara \
    --origin-id "$origin_id" --stable-ref "$stable_ref" \
    --line "team/pub:public/results.md#^$l2" \
    --explanation "Thermal threshold lowered from 50 C to 35 C after laboratory review.")
  confirm=$(printf '%s\n' "$pub_preview" | python3 -c 'import json,sys; print(json.load(sys.stdin)["confirmation"])')

  python3 examples/correction-exchange/exchange.py publish \
    --binary "$binary" --root "$origin" --as person:clara \
    --origin-id "$origin_id" --stable-ref "$stable_ref" \
    --line "team/pub:public/results.md#^$l2" \
    --explanation "Thermal threshold lowered from 50 C to 35 C after laboratory review." \
    --out "$HOME/notice-2.json" --confirm "$confirm"

  # 3. Recipient records an adoption note and a hidden private decision, then maps them explicitly.
  adopt_json=$("$binary" call --root "$recipient" --as person:dana note_append \
    '{"vault":"team/ops","note":"external/cedar.md","title":"Cedar Threshold","observations":[{"category":"decision","text":"Adopt 50 C external thermal threshold","provenance":"stated","effective_from":"2026-01-20","date":"2026-01-20","unsourced":"adoption review"}]}')
  adopt_id=$(printf '%s\n' "$adopt_json" | python3 -c 'import json,sys; print(json.load(sys.stdin)["written"][0]["line_id"])')
  hidden_json=$("$binary" call --root "$recipient" --as person:dana note_append \
    '{"vault":"person/dana","note":"private/expansion.md","title":"Site-B Expansion","observations":[{"category":"decision","text":"Approve private site-B bid assuming 50 C headroom","provenance":"stated","effective_from":"2026-01-25","date":"2026-01-25","unsourced":"private review"}]}')
  hidden_id=$(printf '%s\n' "$hidden_json" | python3 -c 'import json,sys; print(json.load(sys.stdin)["written"][0]["line_id"])')
  "$binary" sync --root "$recipient" --no-fetch >/dev/null

  cat > "$HOME/mappings.json" <<EOF
{
  "schema": "exograph-correction-mappings/1",
  "mappings": [
    {
      "origin_id": "$origin_id",
      "stable_ref": "$stable_ref",
      "baseline_revision": "$base_rev",
      "baseline_sequence": 1,
      "local_refs": [
        "team/ops:external/cedar.md#^$adopt_id",
        "person/dana:private/expansion.md#^$hidden_id"
      ]
    }
  ]
}
EOF

  # 4. Delete the origin root completely before recipient preview.
  rm -rf "$origin"

  # 5. Dana sees both affected local references; nothing is written to the recipient vault.
  python3 examples/correction-exchange/exchange.py preview \
    --binary "$binary" --root "$recipient" --as person:dana \
    --mappings "$HOME/mappings.json" --notice "$HOME/notice-2.json" \
    --state "$HOME/receipts.json"

)
```

## Use this from the existing workflow

### Publisher workflow (origin root)

1. **Record and review the correction normally.** Use the usual
   [memory workflow](../memory-workflow/WORKFLOW.md) and `note_append` to
   append a `stated` `[supersedes]` line pointing at the previous revision
   (`[[Note Title#^<line_id>]]`) with a full `@effective:YYYY-MM-DD` date.
   The history must be linear. Forks and merges cause `ambiguous_chain`,
   including on `--historical` re-exports. Each intermediate `[supersedes]`
   ancestor also needs human review. An `unreviewed_ancestor` would leave a
   gap that a recipient could never fill. If an AI agent drafted a correction,
   a human must review it by appending a `stated` `[endorsed]` line pointing at
   that `[supersedes]` line. Active (unsuperseded) `[contradiction]` lines
   block emission until withdrawn.
2. **Choose opaque public identifiers.** Pick an opaque `origin_id` matching
   `origin:<16..64 lowercase hex>` (not your organization name, hostname, or
   URL) and a `stable_ref` (`[a-z0-9][a-z0-9._-]{2,63}`, rejected if it exposes
   a raw line ID, author ID, or organization name) that stays fixed across
   revisions. The same checks apply to the hex part of `origin_id`. Use random
   public identifiers independent of the private ones. Optionally create an
   owner-only (`0600`) random binary `--salt-file` (16..1,024 raw bytes, read
   unchanged). Keep it private and use the same salt for the baseline and
   every revision of that reference.
3. **Share the baseline descriptor once.** Run `describe-ref` on the initial
   published observation to give external consumers `(origin_id, stable_ref,
   revision, sequence, effective_date)` without exposing internal vault paths
   or line IDs.
4. **Preview, confirm, and transfer offline.** Run `publish` without `--out`
   first. Inspect the exact `notice` JSON, `withheld_structured_fields`, and
   `operator_review_required`. Automated checks block URI schemes
   (`<scheme>://`, `mailto:`), vault prefixes, and known internal identifiers
   collected from the target observation, its ancestors, successors inspected
   for historical export, and the review or dispute records read for approval.
   These include the root path, organization name, note paths and titles, raw
   line IDs, author IDs, actor names and cited source titles. Review the
   free-text `--explanation` (1..240 printable single-line characters) for
   permission to share it. Re-run `publish` with `--out <file>` and
   `--confirm <digest>`. Use a dedicated file outside the origin root in an
   existing directory, separate from `--salt-file`. Transfer the resulting
   `0600` JSON file through your authenticated offline channel. By default
   `publish` refuses already-superseded revisions. Pass
   `--historical` only when intentionally re-exporting an earlier reviewed
   revision from a linear history to help a recipient fill a missing gap.

### Recipient workflow (recipient root)

1. **Maintain an explicit mapping file outside the Exograph root.** Record each
   adopted external result in `mappings.json` (`schema:
   exograph-correction-mappings/1`) with its exact `origin_id`, `stable_ref`,
   `baseline_revision`, `baseline_sequence`, and the explicit `local_refs`
   (`VAULT:PATH.md#^LINE_ID`) in your root that depend on it. Notices from
   unknown publishers or unmapped references are rejected before the recipient
   root is resolved or the recipient Exograph server or state file is opened.
2. **Preview affected local references.** Run `preview` with your normal local
   caller identity (`--as person:<you>` or `--as agent:<name> --for
   person:<you>`), `--mappings`, `--notice`, and an optional `--state` receipt
   ledger path (in an existing directory outside the recipient root). Without
   a ledger, delivery is relative to the mapped baseline alone. Keep the mapping,
   ledger, and all preview output private to the recipient. Review these fields
   before recording receipt.

   - `delivery` (see below),
   - `local_refs_checked` (whether inspection ran) and `complete` (whether
     every mapped reference verified across two matching passes, or `null`
     for a classification that skips inspection),
   - each entry of `affected_refs` and its same-vault `dependents` (including
     explicit incoming line pointers from non-observation Markdown lines) and
     `local_supersessions`.

   `preview` never calls `note_append` and never modifies the vault or state
   file.
3. **Optionally record local receipt.** When `complete` is `true` and
   `ack_token` is present, run `ack --token <ack_token> --state <state>` to
   record receipt. Supply the same root, caller, mapping, notice and ledger
   flags as for `preview`. The ledger is private (`0600`), with a separate
   profile for each root path and inode, server principal and caller chain.
   `ack` pins the output directory, takes an exclusive ledger lock, reads
   the notice and mapping again, repeats the preview, and checks the inputs
   again before recording a new receipt. A changed baseline, mapping, note
   checksum, local graph or principal invalidates the token. Lost access
   prevents acknowledgement. The only writes by `ack` are to the ledger
   and its adjacent private lock file.
4. **Decide locally.** Reopen the affected local notes with `read` and record
   whatever local decision (`[supersedes]`, `[decision]`, `[contradiction]`, or
   no change) fits your project via your normal `note_append` workflow. A
   remote notice is advisory only and never holds write authority over your
   root.

## What crosses the boundary

| In the notice | Automatically withheld structured metadata |
|---|---|
| `schema`, `origin_id` (opaque hex), `stable_ref` | Origin root path, `organisation` / principal name |
| `sequence`, `revision`, `superseded_sequence`, `superseded_revision` (opaque `rev:...`) | Vault names, note paths, note titles, line numbers, raw `line_id`s |
| `effective_date` (`YYYY-MM-DD`) | Raw observation text, source note titles, code anchors |
| `review` (`reviewed: true`, `basis`: `human-authored` or `human-endorsed`, `reviewed_date`) | Author or reviewer actor names, author IDs, delegation chains |
| `explanation` (operator-reviewed free text, <= 240 chars, checked against URI schemes and known internal identifiers) | Callback URLs, endpoints, or any recipient information |
| `notice_id` (`sha256:...` digest of the canonical payload) | Any other notes or observations in the origin root |

## Delivery states, verification status, and exit codes

| `delivery` | Meaning | `local_refs_checked` | `complete` | `action_needed` | Exit code |
|---|---|---|---|---|---|
| `applicable` | In-order next correction (`superseded_sequence == highest_sequence` and revision matches) | `true` (or `false` if server unavailable) | `true` if all refs verified, else `false` | `true` | `0` if `complete`, `2` if `incomplete`/`unavailable` |
| `out_of_order` | Newer correction (`sequence > highest_sequence`), or a lower-sequence gap notice whose forward recorded chain does not reach `highest_sequence` (`disconnected_from_highest: true`) | `true` (or `false` if server unavailable) | `true` if all refs verified, else `false` | `true` | `0` if `complete`, `2` if `incomplete`/`unavailable` |
| `duplicate` (`mapping_changed: false`) | Exact `notice_id` already recorded for the same sorted `local_refs` | `false` | `null` (not checked) | `false` | `0` |
| `duplicate` (`mapping_changed: true`) | Exact `notice_id` already recorded, but `local_refs` changed since ack; re-previews all current refs and issues a fresh `ack_token` | `true` (or `false` if server unavailable) | `true` if all refs verified, else `false` | `true` | `0` if `complete`, `2` if `incomplete`/`unavailable` |
| `stale` (`fills_gap: false`) | At or before `baseline_sequence` | `false` | `null` (not checked) | `false` | `0` |
| `stale` (`fills_gap: true`) | Provably connected along recorded edges all the way to `highest_sequence` (`superseded_by_recorded`); verifies recipient access/refs before issuing `ack_token` without regressing `highest_sequence` | `true` (or `false` if server unavailable) | `true` if all refs verified, else `false` | `false` | `0` if `complete`, `2` if `incomplete`/`unavailable` |
| `unknown_publisher` | `origin_id` is not in `mappings.json`; recipient root and state are never opened | `false` | `null` (not checked) | `false` | `1` |
| `unmapped_reference` | `origin_id` is known, but `(origin_id, stable_ref)` is not in `mappings.json`; recipient root and state are never opened | `false` | `null` (not checked) | `false` | `1` |
| `conflict` | Sequence/revision bijection, same-sequence digest, or sequence gap bound (`> 256` from baseline) disagrees with baseline or recorded history | `false` | `null` (not checked) | `false` | `1` |

### Missing data vs. negative result

- **Verified negative result:** `status: "ok"`, `local_refs_checked: true`,
  `complete: true`, exit `0`, and for a mapped local reference `status: "ok"`
  with `dependents: []`. Every mapped reference was read completely across two
  matching full-mapping passes, `status` reported zero skipped
  unreadable/oversize files and no config error, and exhaustive link pagination
  returned no downstream dependents.
- **Missing or inaccessible data:** `status: "incomplete"` or `"unavailable"`,
  `complete: false`, exit `2`, no `ack_token`, and any unreadable/missing
  mapped reference reports `{"ref": "...", "status": "unavailable",
  "dependents": null}` (never `dependents: []`). No note title, text, excerpt,
  or existence distinction is revealed for inaccessible vaults.
- **Metadata-only classification (no mapped note inspection):** unchanged
  `duplicate`, at-or-before-baseline `stale`, `unknown_publisher`,
  `unmapped_reference`, and `conflict` report `local_refs_checked: false` and
  `complete: null` so unchecked references are never confused with a verified
  vault inspection. Mapped deliveries still use local `status` to identify the
  principal before consulting that caller's receipts.

## Limitations

- **Offline operation.** The only transfer is the descriptor and notice from
  publisher to recipient. The example opens no callback or remote connection
  and supplies no notice data to a network client. Use roots without configured
  remote repositories as in the replay, or run disconnected. The existing
  `exograph serve` process can update its derived index and fetch repositories
  independently according to the root's own configuration.

- **No cryptographic signature:** `notice_id` detects accidental corruption and
  identifies duplicates, but it is a plain SHA-256 digest, not a digital
  signature. Deliver notices over an authenticated channel or sign and verify
  the notice file out-of-band before running `preview`.
- **Operator review of free-text explanation:** structured origin metadata is
  omitted automatically and known internal identifiers are blocked, but the
  automated check cannot classify arbitrary prose. Always review `explanation`
  before passing `--confirm`.
- **Explicit mapping only:** the recipient inspects only references listed in
  `mappings.json` and their incoming same-vault line relations (`mentions`,
  `supersedes`, `contradicts`, including explicit `mentions` pointers from
  non-observation Markdown lines). Informal prose mentions without Exograph
  line pointers, whole-note links, cross-vault links, and code drift are not
  followed.
- **Salted vs. unsalted revision IDs:** if `--salt-file` is omitted, `rev:...`
  is derived from `(origin_id, stable_ref, line_id)`. Because Exograph computes
  `line_id` from the raw observation line, someone who guesses the exact
  Markdown line (including author stamp and date) could test guesses against
  unsalted revision IDs. Pass an owner-only `--salt-file` (16..1,024 raw bytes)
  with random contents on the publisher side to prevent offline guessing.
- **Bounded budgets and file safety:**
  - Exceeding a read, graph or file limit exits with `2`. For a single
    mapped reference, that entry is `unavailable` and the preview is
    `incomplete`. Failure to verify the session or load a required file
    makes the whole operation `unavailable`.
  - Limits include notes over 2,000 lines or the server byte cap (`cut`),
    more than eight pages of 100 relations per line, more than 64 distinct
    source lines (including the mapped observation and every line in a prose
    span) or 128 incoming edges per mapped reference, more than 64 publisher
    revisions across both directions, notices over 16 KiB, mappings/state over 512 KiB,
    non-regular or symlinked files (e.g. FIFOs), or hard-linked private files
    (`--salt-file`, `--state`, `.lock`, `--out`).
  - Sequence validation rejects `sequence > 10,000` with
    `status: "invalid_notice"` / `"invalid_mappings"` (exit `2`) or
    `status: "unavailable"` (in state), and delivery classification rejects a
    sequence jump `> 256` above baseline with `delivery: "conflict"` (exit `1`).
- **No atomic multi-tool snapshot in MCP:** both publisher and recipient
  compare two read-only passes and re-verify `status` before and
  after each pass. This detects edits or revocations that persist between
  passes. An edit made and reverted between reads or made after the last
  check may go undetected. Keep the mapping and notice stable during review.
- **Local identity trust:** local `--as` trusts the OS user. Keep roots,
  `mappings.json`, `--salt-file`, and `--state` in private directories (`0700`)
  and private files (`0600`). Destination parent directories for `--out` and
  `--state` must exist already. The example opens each resolved directory
  component without following symlinks and uses a pinned descriptor outside
  the active root. Keep these directories separate from all vaults. This
  assumes trusted local directories, with no bind mounts into vaults or
  concurrent moves of the directories themselves.

## Replay

```sh
EXOGRAPH_BINARY=exograph python3 -m unittest discover -s examples/correction-exchange -p 'test_*.py' -v
```

The tests run two disposable schema-2 roots in isolated temporary homes
(`HOME` and `XDG_CONFIG_HOME` patched before any fixture server starts,
compatible with Python 3.10+) against the real `exograph` binary with no model
calls. They verify reviewed vs. unreviewed emission, unreviewed-ancestor
rejection, `--historical` re-export and target fork detection, forked
supersession rejection, per-identifier explanation leak filters (including
ancestor line IDs, author IDs, 2-char source titles, general URI schemes, and
raw line IDs in `--stable-ref`), binary salt files and `--out`/`--salt-file`
overwrite protection, hidden local decisions, origin root deletion plus blocked
Python `socket` creation and (when `strace` is present on Linux) zero
`AF_INET`/`AF_INET6` `connect()` syscalls across the recipient process tree,
index rebuild invariance, within-root access boundaries, missing data vs.
negative results, out-of-order/multi-gap/partially-connected/duplicate/stale
delivery, unknown publishers (including with `--state` and a nonexistent root),
unmapped references, conflicting histories, sequence bounds, isolated
baseline-bound and note-checksum-bound ack tokens (including edits beyond the
160-char excerpt boundary), principal changes, mapping edits during lock acquisition or verification,
single root-identity resolution across `ack`,
real-server and contract-checked non-observation incoming `mentions` and
64-line budget boundaries, mid-pass snapshot mismatches, pinned destination
directory symlink-swap protection, hard-linked lock protection, and
non-blocking FIFO rejection.
